"""Bounded, private checkpoints. A draft is never a committed or publishable result."""

import base64
import difflib
from copy import deepcopy
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .auth import Current
from .db import DB, Draft, Run, RunEvent, engine, now
from .forge import digest
from .gitstore import repository, tree
from .rooms import add_branch, branch_of, idle, room_for, writable
from .runs import ACTIVE, Summary, owned
from .snapshots import RunError, validate_path

router = APIRouter()


def delta(base, after):
    return {
        p: [base.get(p), after.get(p)]
        for p in sorted(base.keys() | after.keys())
        if base.get(p) != after.get(p)
    }


def apply(base, edits):
    if not isinstance(edits, dict) or len(edits) > 2000:
        raise RunError("草稿格式无效")
    files = dict(base)
    for path, value in edits.items():
        validate_path(path)
        if value is None:
            files.pop(path, None)
        else:
            files[path] = value
    return tree(files)


def restore(base, draft):
    if digest(base) != draft.base:
        raise RunError("草稿和当前依赖版本不符，已保留原始草稿")
    return apply(base, {path: values[1] for path, values in draft.edits.items()})


def save(ws, row, profile, files, edits):
    from .work import enforce

    actor = row["id"]
    origin = ws.origins.get(actor, files)
    try:
        after = apply(files, edits)
        enforce(profile, row, origin, after)
    except (ValueError, TypeError, RunError):
        ws.emit("warning", "草稿未通过文件或权限校验，保留上次成功版本", actor)
        return
    changes = delta(origin, after)
    if not changes and actor not in ws.saved:
        return
    with Session(engine) as db, db.begin():
        run = db.get(Run, ws.run.id, with_for_update=True)
        if not run or run.status not in ("running", "cancelling"):
            return
        if changes:
            db.merge(
                Draft(
                    run_id=run.id,
                    actor=actor,
                    base=digest(origin),
                    edits=changes,
                    saved=now(),
                )
            )
        else:
            db.execute(
                delete(Draft).where(Draft.run_id == run.id, Draft.actor == actor)
            )
        msg = (
            f"草稿已保存 · {len(changes)} 个文件"
            if changes
            else "改动已撤销，草稿已清空"
        )
        db.add(RunEvent(run_id=run.id, actor=actor, kind="checkpoint", message=msg))
    if changes:
        ws.saved.add(actor)
    else:
        ws.saved.discard(actor)


def mark_finished(db, run):
    if not run.room_id or (run.session or {}).get("mode") not in ("solo", "team"):
        return
    drafts = select(Draft.actor).where(Draft.run_id == run.id)
    if run.status == "succeeded" or run.session.get("commit"):
        db.execute(delete(Draft).where(Draft.run_id == run.id))
        return
    completed = [
        a["id"]
        for a in (run.team or {}).get("agents", [])
        if a.get("commit") and a["status"] == "succeeded"
    ]
    if completed:
        db.execute(
            delete(Draft).where(Draft.run_id == run.id, Draft.actor.in_(completed))
        )
    saved = list(db.scalars(drafts))
    run.session = {**run.session, "recovery": {"drafts": saved, "completed": completed}}


def preview_files(edits):
    lines = []

    def text(value):
        return (
            base64.b64decode(value).decode().splitlines(keepends=True)
            if value is not None
            else []
        )

    for path, (before, after) in edits.items():
        if (len(before or "") + len(after or "")) > 280000:
            lines.append(f"{path} · 大文件\n")
            continue
        try:
            lines.extend(
                difflib.unified_diff(
                    text(before), text(after), fromfile="a/" + path, tofile="b/" + path
                )
            )
        except UnicodeError:
            lines.append(f"{path} · 二进制修改\n")
    return "".join(lines)[:300000]


def inspect(db, run, room):
    if (
        run.status not in ("cancelled", "failed")
        or not run.session.get("recovery")
        or run.session.get("continued")
    ):
        raise HTTPException(409, "这次运行无法继续，请刷新")
    drafts = list(
        db.scalars(select(Draft).where(Draft.run_id == run.id).order_by(Draft.actor))
    )
    s = run.session
    branch = branch_of(room, s["branch"])
    stale = branch["head"] != s["head"] or branch["state"] in ("merged", "obsolete")
    heads = {}
    agents = {
        a.get("branch"): a
        for a in (run.team or {}).get("agents", [])
        if a.get("branch")
    }
    for b in room.branches:
        if b["name"] in agents:
            a = agents[b["name"]]
            heads[b["name"]] = b["head"]
            if (
                b.get("run") != run.id
                or b["state"] != "open"
                or (a.get("commit") and a["commit"] != b["head"])
                or (not a.get("commit") and b.get("has_changes"))
            ):
                stale = True
    stale = stale or heads.keys() != agents.keys()
    key = digest(
        [
            run.id,
            s["head"],
            branch["head"],
            heads,
            [(d.actor, d.base, d.edits) for d in drafts],
        ]
    )
    return drafts, stale, key


@router.get("/runs/{rid}/recovery")
def preview(rid: int, user: Current, db: DB):
    run = owned(db, user.id, rid)
    room = room_for(db, user.id, run.room_id)
    drafts, stale, key = inspect(db, run, room)
    return {
        "fingerprint": key,
        "stale": stale,
        "drafts": [
            {
                "actor": d.actor,
                "files": list(d.edits),
                "time": d.saved,
                "patch": preview_files(d.edits),
            }
            for d in drafts
        ],
    }


class Consent(BaseModel):
    fingerprint: str = Field(pattern="^[a-f0-9]{64}$")
    confirm: Literal[True]
    fork: bool = False


@router.post("/runs/{rid}/resume", status_code=202)
def resume(rid: int, form: Consent, user: Current, db: DB):
    db.refresh(user, with_for_update=True)
    if not user.active or user.must_change_password:
        raise HTTPException(403, "账号不可用")
    run = owned(db, user.id, rid, lock=True)
    room = room_for(db, user.id, run.room_id, True)
    idle(db, room)
    if db.scalar(
        select(Run.id).where(Run.owner_id == user.id, Run.status.in_(ACTIVE)).limit(1)
    ):
        raise HTTPException(409, "已有任务正在执行")
    drafts, stale, key = inspect(db, run, room)
    s = run.session
    writable(room, room.branches[0])
    if form.fingerprint != key:
        raise HTTPException(409, "草稿或分支已变化，请重新核对")
    if (
        form.fork
        and stale
        and s["mode"] == "solo"
        and drafts
        and s["branch"] == room.branches[0]["name"]
    ):
        with repository(room, True) as git:
            files = restore(git.files(s["head"]), drafts[0])
            row = add_branch(
                room, git, s["head"], files, "恢复草稿 #" + str(rid), f"draft-{rid}"
            )
            room.branches = [
                {**b, "has_changes": True} if b == row else b for b in room.branches
            ]
        run.session = {**s, "continued": "branch"}
        room.updated = now()
        db.commit()
        return {"branch": row["name"]}
    if stale or form.fork:
        raise HTTPException(409, "分支已经改变，已阻止覆盖。请在新任务中核对草稿")
    options = {
        k: deepcopy(s[k])
        for k in (
            "mode",
            "lead",
            "skills",
            "head",
            "branch",
            "engine",
            "remember",
            "folder",
            "directives",
        )
        if k in s
    }
    options["resumed_from"] = run.id
    team = None
    if run.team:
        team = {
            k: deepcopy(run.team[k])
            for k in (
                "pool",
                "limit",
                "smart",
                "dialogue",
                "member_engine",
                "manual",
                "planned",
            )
            if k in run.team
        }
        team.update(agents=[], phase="queued")
    new = Run(
        owner_id=user.id,
        project_id=room.project_id,
        room_id=room.id,
        prompt=run.prompt,
        vendor=run.vendor,
        model=run.model,
        skills=run.skills,
        repository=run.repository,
        issue=run.issue,
        team=team,
        session=options,
    )
    db.add(new)
    db.flush()
    for d in drafts:
        db.add(
            Draft(
                run_id=new.id, actor=d.actor, base=d.base, edits=d.edits, saved=d.saved
            )
        )
    db.add(
        RunEvent(
            run_id=new.id, kind="status", message=f"从 #{rid} 继续，重新校验模型和分支"
        )
    )
    run.session = {**s, "continued": new.id}
    room.updated = now()
    db.commit()
    return Summary.model_validate(new, from_attributes=True)
