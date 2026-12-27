"""Conversation turn submission and account-scoped model resolution."""

import json
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from .auth import Current
from .config import settings
from .costs import quote
from .db import DB, Project, Run, RunEvent, now
from .forge import IssueRef, read_issues, token
from .integrations import get_connection
from .library import agents, catalog
from .rooms import branch_of, idle, room_for, writable
from .runs import ACTIVE, Summary
from .snapshots import RunError
from .team import Task, parse_plan

router = APIRouter()


class Turn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    head: str
    branch: str
    mode: Literal["solo", "plan", "team", "check", "ask", "preview", "ide"] = "solo"
    folder: str = Field(default=".", max_length=320)
    leader: str = Field(default="", max_length=200)
    members: list[str] = Field(default_factory=list, max_length=6)
    tasks: list[Task] = Field(default_factory=list, max_length=6)
    skills: list[str] | None = Field(default=None, max_length=10)
    prompt: str = Field(default="", max_length=6000)
    share: bool = False
    dialogue: bool = True
    smart: bool = False
    engine: Literal["codex", "pi"] = "codex"
    member_engine: Literal["codex", "pi"] = "codex"
    remember: bool = False
    issue: IssueRef | None = None


def resolve(db, uid, profiles, key, fallback=False):
    if key.startswith("@"):
        if key[1:] not in profiles:
            raise RunError("所选角色已不存在")
        row = profiles[key[1:]].copy()
    else:
        vendor, _, model = key.partition("/")
        row = {"vendor": vendor, "model": model}
    conn = get_connection(db, uid, row["vendor"])
    if not conn or not conn.checked_at or row["model"] not in conn.models:
        raise RunError("请先验证所选模型连接")
    if row.get("fallback") and not fallback:
        backup = resolve(db, uid, profiles, "@" + row["fallback"], True)
        row["backup"] = {k: backup[k] for k in ("vendor", "model", "rates")}
    return row


@router.post("/rooms/{cid}/turns", response_model=Summary, status_code=202)
def submit(cid: int, form: Turn, user: Current, db: DB):
    uid = user.id
    issue = None
    if form.issue:
        original = room_for(db, uid, cid).repository
        if not original:
            raise RunError("会话未关联仓库")
        secret = token(user)
        db.rollback()
        issue = read_issues(original, secret, form.issue.number)["items"][0]
        if issue["version"] != form.issue.version:
            raise HTTPException(409, "Issue 已变化，请重新选择")
    db.refresh(user, with_for_update=True)
    if not user.active or user.must_change_password:
        raise HTTPException(403, "账号不可用")
    room = room_for(db, uid, cid, True)
    branch = branch_of(room, form.branch, form.head)
    writable(room, branch)
    idle(db, room)
    if db.scalar(
        select(Run.id).where(Run.owner_id == uid, Run.status.in_(ACTIVE)).limit(1)
    ):
        raise HTTPException(409, "已有任务正在执行")
    project = db.get(Project, room.project_id)
    mode = form.mode
    if "\\u0000" in form.model_dump_json():
        raise RunError("内容包含无效字符")
    team = None
    prompt = form.prompt.strip()
    if issue:
        prompt = f"GitHub Issue #{issue['number']} · {issue['title']}\n" + prompt
    if mode == "check" and not issue:
        issue = next(
            (
                i
                for i in db.scalars(
                    select(Run.issue)
                    .where(Run.room_id == cid, Run.status == "succeeded")
                    .order_by(Run.id.desc())
                    .limit(12)
                )
                if i
            ),
            None,
        )
    if mode == "ide":
        if form.folder != "." and (
            form.folder.startswith("/")
            or "\\" in form.folder
            or any(p in ("", ".", "..", ".git") for p in form.folder.split("/"))
        ):
            raise HTTPException(422, "无效目录")
        lead = {"vendor": "local", "model": "IDE"}
        prompt = "开发沙箱 · " + form.folder
        selected = []
    elif mode == "preview":
        lead = {"vendor": "local", "model": "Chromium"}
        prompt = "预览页面 · " + form.folder
        selected = []
    elif mode == "check":
        lead = (
            resolve(db, uid, {a["name"]: a for a in agents(user, db)}, form.leader)
            if form.leader
            else {"vendor": "local", "model": "沙箱检查"}
        )
        prompt = "检查当前分支并生成完整补丁"
        selected = []
    else:
        if not form.share or not prompt or "\0" in prompt:
            raise RunError("请填写需求并确认发送上下文")
        profiles = {a["name"]: a for a in agents(user, db)}
        lead = resolve(db, uid, profiles, form.leader)
        selected = project.skills if form.skills is None else form.skills
        if mode in ("team", "plan"):
            if branch != room.branches[0]:
                raise RunError("请在集成分支上发起协作")
            pool = [resolve(db, uid, profiles, k) for k in form.members] or [lead]
            team = {
                "pool": pool,
                "agents": [],
                "limit": settings.studio_team_limit,
                "phase": "queued",
                "dialogue": form.dialogue,
                "smart": form.smart,
                "member_engine": form.member_engine,
            }
            if form.tasks:
                raw = {"tasks": [t.model_dump() for t in form.tasks]}
                tasks = parse_plan(json.dumps(raw), len(pool), manual=True)
                for t in tasks:
                    if pool[t.slot - 1].get("readonly") and not (
                        t.analysis or t.review
                    ):
                        raise RunError("只读角色不能承担开发任务")
                team["manual"] = [t.model_dump() for t in tasks]
    session = {
        "mode": mode,
        "engine": form.engine,
        "remember": form.remember and mode in ("ask", "team", "plan", "solo"),
        "folder": form.folder,
        "branch": form.branch,
        "head": form.head,
        "lead": lead,
        "skills": selected,
    }
    names = set(selected)
    for profile in [lead, *(team or {}).get("pool", [])]:
        names.update(profile.get("skills", []))
    for t in form.tasks:
        names.update(t.skills)
    available = catalog(db, uid)
    if not names <= available.keys():
        raise RunError("所选技能已失效")
    run = Run(
        owner_id=uid,
        room_id=cid,
        project_id=room.project_id,
        repository=room.repository,
        issue=issue,
        vendor=lead["vendor"],
        model=lead["model"],
        prompt=prompt,
        team=team,
        session=session,
        skills={k: available[k]["revision"] for k in sorted(names)},
    )
    db.add(run)
    db.flush()
    if mode not in ("check", "preview") and room.title == "新对话":
        room.title = prompt.splitlines()[0][:45]
    room.updated = now()
    db.add(RunEvent(run_id=run.id, kind="status", message="已入队 · " + branch["name"]))
    db.commit()
    return run


class Directive(BaseModel):
    actor: str = Field(default="all", pattern="^(all|solo|lead|audit|A[1-6])$")
    message: str = Field(min_length=1, max_length=1800)


@router.post("/runs/{rid}/steer", status_code=202)
def steer(rid: int, form: Directive, user: Current, db: DB):
    from .runs import owned

    run = owned(db, user.id, rid, lock=True)
    if (
        run.status != "running"
        or not run.room_id
        or run.session["mode"] in ("check", "preview", "ide")
    ):
        raise HTTPException(409, "当前任务未在执行，请发起下一轮")
    if not form.message.strip() or "\0" in form.message:
        raise HTTPException(422, "请输入补充指令")
    if (
        len(
            db.scalars(
                select(RunEvent.id)
                .where(RunEvent.kind == "steer", RunEvent.run_id == rid)
                .limit(16)
            ).all()
        )
        >= 16
    ):
        raise HTTPException(409, "当前回合补充次数已达上限")
    db.add(RunEvent(run_id=rid, kind="steer", actor=form.actor, message=form.message))
    db.commit()
    return {"queued": True}


@router.get("/metrics")
def metrics(user: Current, db: DB):
    rows = db.scalars(
        select(Run)
        .where(
            Run.owner_id == user.id,
            Run.room_id.is_not(None),
            Run.finished_at.is_not(None),
            Run.session["mode"].as_string().in_(("solo", "team", "ask", "plan")),
        )
        .order_by(Run.id.desc())
        .limit(200)
    )
    return [
        {
            "id": r.id,
            "project": r.project_id,
            "room": r.room_id,
            "mode": r.session["mode"],
            "prompt": r.prompt,
            "base": r.session["head"],
            "leader": r.model,
            "status": r.status,
            "usage": [quote(v, r.created_at) for v in r.session.get("usage", [])],
            "created": r.created_at,
            "verified": r.verified,
            "seconds": round((r.finished_at - r.created_at).total_seconds(), 1),
            "reviews": len((r.team or {}).get("reviews", [])),
            "paths": len(r.paths),
        }
        for r in rows
    ]
