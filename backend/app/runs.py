"""Authenticated run submission, history and incremental SSE replay."""

import asyncio
import json
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from .auth import Current, session_user
from .config import settings
from .db import DB, Project, Run, RunEvent, User, now
from .fixture import DEMO_TASK
from .forge import IssueRef, digest, resolve_issue, token
from .harness import new_team
from .integrations import get_connection
from .library import catalog as skill_catalog
from .snapshots import SAMPLE_TASK
from .team import TeamInput

router = APIRouter()
ACTIVE = ("queued", "running", "cancelling")


class Submission(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    team: TeamInput | None = None
    issue: IssueRef | None = None
    vendor: Literal["fixture", "openai", "deepseek"]
    model: str = Field(default="", max_length=140, pattern=r"^[A-Za-z0-9._:-]*$")
    prompt: str = Field(default="", max_length=6000)
    share: bool = False
    sha: str | None = None
    skills: list[str] = Field(default_factory=list, max_length=10)


class Summary(BaseModel):
    room_id: int | None = None
    session: dict | None = None
    checks: dict | None
    repair: dict | None
    issue: dict | None
    delivery: dict | None
    team: dict | None
    id: int
    status: str
    prompt: str
    vendor: str
    model: str
    skills: dict
    repository: dict | None
    created_at: datetime
    finished_at: datetime | None
    verified: bool | None
    paths: list[str]


def fingerprint(run):
    parts = [run.owner_id, run.id, run.repository, run.issue, run.diff, run.paths]
    if run.repair:
        parts.append(run.repair)
    return digest(parts)


class Detail(Summary):
    diff: str
    fingerprint: str


def owned(db, uid, rid, lock=False):
    stmt = select(Run).where(Run.owner_id == uid, Run.id == rid)
    run = db.scalar(stmt.with_for_update() if lock else stmt)
    if not run:
        raise HTTPException(404, "任务不存在")
    return run


@router.post("/projects/{project_id}/runs", response_model=Summary, status_code=202)
def submit(project_id: int, form: Submission, user: Current, db: DB):
    uid = user.id
    issue = None
    if form.issue:
        target = db.scalar(
            select(Project).where(Project.owner_id == uid, Project.id == project_id)
        )
        if not target:
            raise HTTPException(404, "项目不存在")
        if form.vendor == "fixture" or not target.repository:
            raise HTTPException(422, "仅关联仓库的模型任务支持 Issue")
        original = target.repository
        secret = token(user)
        db.rollback()
        issue = resolve_issue(form.issue, original, secret)
    db.scalar(select(User.id).where(User.id == uid).with_for_update())
    project = db.scalar(
        select(Project)
        .where(Project.id == project_id, Project.owner_id == uid)
        .with_for_update()
    )
    if not project:
        raise HTTPException(404, "项目不存在")
    if issue and project.repository != original:
        raise HTTPException(409, "仓库已更新，请刷新重试")
    if not user.active or user.must_change_password:
        raise HTTPException(403, "账号不可用")
    if db.scalar(
        select(Run.id).where(Run.owner_id == uid, Run.status.in_(ACTIVE)).limit(1)
    ):
        raise HTTPException(409, "已有任务正在排队或执行，请先完成或取消")
    catalog = skill_catalog(db, uid)
    if not set(project.skills).issubset(catalog):
        raise HTTPException(409, "项目技能不可用，请更新项目设置")
    repo = None
    prompt, model = SAMPLE_TASK, "studio-fixture"
    if form.vendor != "fixture":
        if not form.share or not form.prompt or "\0" in form.prompt:
            raise HTTPException(422, "请填写任务并确认向模型发送代码和技能")
        if (
            form.sha != (project.repository or {}).get("sha")
            or form.skills != project.skills
        ):
            raise HTTPException(409, "项目基线或技能已更新，请刷新确认")
        conn = get_connection(db, uid, form.vendor)
        if not conn or not conn.checked_at or form.model not in conn.models:
            raise HTTPException(422, "请先测试供应商连接并选择已发现的模型")
        if project.repository:
            repo = {
                k: project.repository[k]
                for k in ("full_name", "branch", "sha", "id", "private")
                if k in project.repository
            }
        prompt, model = form.prompt, form.model
        if issue:
            prompt = f"GitHub Issue #{issue['number']} · {issue['title']}\n" + prompt
    team = None
    if form.team:
        if form.vendor == "fixture":
            if form.team.pool:
                raise HTTPException(422, "离线模式不使用外部模型")
            prompt, model = DEMO_TASK, "规划自检"
            pool = [
                {"vendor": "fixture", "model": name}
                for name in ("实现自检", "测试自检")
            ]
        else:
            pool = [x.model_dump() for x in form.team.pool]
            if not pool or len({(x["vendor"], x["model"]) for x in pool}) != len(pool):
                raise HTTPException(422, "请选择 1 到 4 个不重复的子模型")
            for choice in pool:
                conn = get_connection(db, uid, choice["vendor"])
                if (
                    not conn
                    or not conn.checked_at
                    or choice["model"] not in conn.models
                ):
                    raise HTTPException(422, "子模型不在当前账号已验证的连接中")
        team = {
            "pool": pool,
            "limit": settings.studio_team_limit,
            "phase": "queued",
            "agents": [],
        }
        if form.vendor != "fixture":
            if form.vendor != "deepseek":
                raise HTTPException(422, "协作需要 DeepSeek 主模型")
            team = new_team(pool)
    run = Run(
        team=team,
        issue=issue,
        owner_id=uid,
        project_id=project_id,
        vendor=form.vendor,
        model=model,
        prompt=prompt,
        repository=repo,
        skills={name: catalog[name]["revision"] for name in project.skills},
    )
    db.add(run)
    db.flush()
    db.add(RunEvent(run_id=run.id, kind="status", message="已入队，等待执行进程接收"))
    db.commit()
    return run


@router.get("/projects/{project_id}/runs", response_model=list[Summary])
def history(project_id: int, user: Current, db: DB):
    return db.scalars(
        select(Run)
        .where(Run.project_id == project_id, Run.owner_id == user.id)
        .order_by(Run.id.desc())
        .limit(30)
    ).all()


@router.get("/runs/{rid}", response_model=Detail)
def detail(rid: int, user: Current, db: DB):
    run = owned(db, user.id, rid)
    return {
        **Summary.model_validate(run, from_attributes=True).model_dump(),
        "diff": run.diff,
        "fingerprint": fingerprint(run),
    }


@router.get("/runs/{rid}/patch")
def download(rid: int, user: Current, db: DB, agent: str | None = None):
    run = owned(db, user.id, rid)
    if agent and (not run.team or agent not in (run.patches or {})):
        raise HTTPException(404, "子任务补丁不存在")
    patch = run.patches[agent] if agent else run.diff
    if not patch:
        raise HTTPException(404, "暂无补丁")
    return Response(
        patch,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f'attachment; filename="agentstudio-{rid}{("-" + agent) if agent else ""}.patch"'
        },
    )


@router.post("/runs/{rid}/cancel", response_model=Summary)
def cancel(rid: int, user: Current, db: DB):
    run = owned(db, user.id, rid, lock=True)
    if run.status in ("queued", "running"):
        if run.status == "queued":
            run.status = "cancelled"
            if run.team:
                run.team = {**run.team, "phase": "cancelled"}
            run.finished_at = now()
        else:
            run.status = "cancelling"
        db.add(RunEvent(run_id=rid, kind="status", message="已请求取消任务"))
        db.commit()
    return run


@router.get("/runs/{rid}/events")
def events(rid: int, request: Request, user: Current, db: DB, after: int = 0):
    uid = user.id
    owned(db, uid, rid)
    bind = db.get_bind()
    db.rollback()
    try:
        cursor = max(after, int(request.headers.get("last-event-id", "0")))
        if not 0 <= cursor <= 2147483647:
            raise ValueError
    except ValueError:
        raise HTTPException(400, "无效的事件编号") from None

    def read_page(offset):
        # Release the PostgreSQL connection between polls and recheck revoked sessions.
        with Session(bind) as session:
            account = session_user(session, request)
            if not account or account.id != uid or account.must_change_password:
                return "revoked", None, None, []
            run = owned(session, uid, rid)
            rows = session.scalars(
                select(RunEvent)
                .where(RunEvent.run_id == rid, RunEvent.id > offset)
                .order_by(RunEvent.id)
                .limit(100)
            ).all()
            return run.status, run.team, run.checks, rows

    async def stream(offset):
        last = None
        last_team = last_checks = None
        ticks = 0
        while True:
            state, team, checks, rows = await run_in_threadpool(read_page, offset)
            if state != last:
                yield f"event: state\ndata: {state}\n\n"
                last = state
            if checks and checks != last_checks:
                yield f"event: checks\ndata: {json.dumps(checks)}\n\n"
                last_checks = checks
            if team and last_team != team:
                yield f"event: team\ndata: {json.dumps(team)}\n\n"
                last_team = team
            for row in rows:
                offset = row.id
                data = json.dumps(
                    {
                        "id": offset,
                        "actor": row.actor,
                        "kind": row.kind,
                        "message": row.message,
                        "time": row.created_at.isoformat(),
                    },
                    ensure_ascii=False,
                )
                yield f"id: {offset}\ndata: {data}\n\n"
            if len(rows) == 100:
                continue
            if state not in ACTIVE:
                yield f"event: end\ndata: {state}\n\n"
                return
            ticks += 1
            if ticks % 30 == 0:
                yield ": heartbeat\n\n"
            await asyncio.sleep(0.35)

    return StreamingResponse(
        stream(cursor),
        media_type="text/event-stream",
        headers={"X-Accel-Buffering": "no"},
    )


@router.get("/runs/{rid}/preview/{width}")
def screenshot(rid: int, width: int, user: Current, db: DB):
    import base64

    run = owned(db, user.id, rid)
    if (
        width not in (1280, 390)
        or not (run.session or {}).get("preview")
        or str(width) not in (run.patches or {})
    ):
        raise HTTPException(404, "截图不存在")
    return Response(
        base64.b64decode(run.patches[str(width)]),
        media_type="image/jpeg",
        headers={"X-Content-Type-Options": "nosniff"},
    )
