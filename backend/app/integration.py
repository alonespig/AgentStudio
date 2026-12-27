"""Review an immutable team result, then merge and enqueue verification atomically."""

from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from .auth import Current
from .db import DB, Run, RunEvent, now
from .forge import digest
from .gitstore import repository
from .rooms import advance, branch_of, idle, room_for, writable
from .runs import ACTIVE, Summary, fingerprint, owned

router = APIRouter()


class Consent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm: Literal[True]
    fingerprint: str = Field(pattern="^[0-9a-f]{64}$")
    target: str = Field(pattern="^[0-9a-f]{40}$")
    note: str = Field(default="", max_length=800)


def eligible(run):
    reviews = (run.team or {}).get("reviews") or []
    if not (
        run.room_id
        and run.session["mode"] == "team"
        and run.status == "succeeded"
        and run.diff
        and run.paths
        and run.verified is not False
        and reviews
        and reviews[-1]["approved"]
        and run.team.get("audit", {}).get("status") == "succeeded"
    ):
        raise HTTPException(409, "需要有改动且通过主 Agent 审查的团队任务")


def sources(room, run):
    main = room.branches[0]
    writable(room, main)
    if main["head"] != run.session["head"] or main["name"] != run.session["branch"]:
        raise HTTPException(409, "集成分支有新提交，请逐个检查分支并重新合并")
    rows = []
    seen = set()
    for agent in run.team["agents"]:
        if agent["id"] == "lead" or agent.get("read_only"):
            continue
        if (
            not agent.get("commit")
            or not agent.get("branch")
            or agent["status"] != "succeeded"
        ):
            raise HTTPException(409, "缺少子任务提交，无法合并")
        b = branch_of(room, agent["branch"], agent["commit"])
        if (
            b.get("run") != run.id
            or b.get("actor") != agent["id"]
            or b["state"] not in {"open", "approved"}
            or not set(b.get("requires", [])) <= seen
            or b["name"] in seen
        ):
            raise HTTPException(409, "子任务已退回、已合并或依赖已变化，请重新审查")
        rows.append(b)
        seen.add(b["name"])
    if not rows:
        raise HTTPException(409, "没有待合并的开发分支")
    return rows


def merge_checked(git, main, rows, run):
    root = git.files(main["head"])
    files = root
    for row in rows:
        files, conflicts = git.merge(row["base"], files, row["head"], {})
        if conflicts:
            raise HTTPException(
                409, "存在冲突，请在分支面板解决：" + ", ".join(sorted(conflicts)[:4])
            )
    changed = {k for k in root.keys() | files.keys() if root.get(k) != files.get(k)}
    expected = run.session.get("candidate_digest")
    if expected:
        matches = digest(files) == expected
    else:
        # Older runs stored only the canonical patch. Never infer approval from filenames.
        check = git.commit(
            f"task/{run.room_id}/verify-{run.id}", files, "校验历史候选", main["head"]
        )
        patch = git.call(
            "-c",
            "core.quotePath=false",
            "diff",
            "--binary",
            "--no-renames",
            "--no-textconv",
            "--no-ext-diff",
            main["head"],
            check,
            "--",
        )
        git.call(
            "update-ref", "-d", f"refs/heads/task/{run.room_id}/verify-{run.id}", check
        )
        matches = patch == run.diff.encode()
    if not matches or changed != set(run.paths):
        raise HTTPException(409, "重建的文件与审查版本不同，未更新任何分支")
    return files


@router.post("/runs/{rid}/integrate", response_model=Summary, status_code=202)
def integrate(rid: int, form: Consent, user: Current, db: DB):
    db.refresh(user, with_for_update=True)
    if not user.active or user.must_change_password:
        raise HTTPException(403, "账号不可用")
    run = owned(db, user.id, rid, lock=True)
    eligible(run)
    if "\0" in form.note:
        raise HTTPException(422, "审查意见包含无效字符")
    if form.fingerprint != fingerprint(run) or form.target != run.session["head"]:
        raise HTTPException(409, "审查内容已更新，请刷新")
    prior = run.session.get("integration")
    if prior:
        return owned(db, user.id, prior["check"])
    room = room_for(db, user.id, run.room_id, True)
    idle(db, room)
    if db.scalar(
        select(Run.id).where(Run.owner_id == user.id, Run.status.in_(ACTIVE)).limit(1)
    ):
        raise HTTPException(409, "当前账号还有其他任务正在执行")
    main = room.branches[0]
    rows = sources(room, run)
    review = {
        "reviewer": user.id,
        "time": now().isoformat(),
        "target": form.target,
        "note": form.note,
        "fingerprint": form.fingerprint,
    }
    with repository(room, True) as git:
        files = merge_checked(git, main, rows, run)
        sha = advance(
            room,
            git,
            main,
            files,
            f"合并团队任务 #{rid} · " + room.title,
            *[b["head"] for b in rows],
        )
    room.branches = [
        {**b, "state": "merged", "merged": sha, "review": {**review, "head": b["head"]}}
        if b in rows
        else b
        for b in room.branches
    ]
    check = Run(
        owner_id=user.id,
        project_id=room.project_id,
        room_id=room.id,
        prompt=f"检查团队任务 #{rid} 的合并版本",
        vendor=run.vendor,
        model=run.model,
        skills={},
        issue=run.issue,
        repository=run.repository,
        session={
            "mode": "check",
            "head": sha,
            "branch": main["name"],
            "lead": run.session["lead"],
            "skills": [],
            "source_run": rid,
        },
    )
    db.add(check)
    db.flush()
    run.session = {
        **run.session,
        "integration": {**review, "sha": sha, "check": check.id},
        "answer": run.team["reviews"][-1]["summary"] + f" 已合并至 {sha[:8]}。",
    }
    db.add(
        RunEvent(
            run_id=rid,
            kind="approval",
            message=f"已确认并合并 {len(rows)} 个分支，提交 {sha[:8]}",
        )
    )
    db.add(
        RunEvent(run_id=check.id, kind="status", message=f"重新检查集成分支 {sha[:8]}")
    )
    db.commit()
    return check
