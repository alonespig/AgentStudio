"""Human decisions are separate from the explicit, owner-only publish command."""

import re
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from .auth import Current
from .db import DB, Project, RunEvent, now
from .runs import Summary, fingerprint, owned

router = APIRouter()


class Action(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)
    fingerprint: str = Field(pattern="^[0-9a-f]{64}$")


class Decision(Action):
    decision: Literal["approved", "rejected"]
    note: str = Field(default="", max_length=800)
    base: str = Field(default="", max_length=240)


class Publish(Action):
    confirm: bool
    auto_repair: bool = False
    login: str = Field(min_length=1, max_length=39)
    title: str = Field(min_length=1, max_length=180)
    body: str = Field(default="", max_length=3000)


def eligible(run):
    if getattr(run, "room_id", None) and not run.session.get("publish_head"):
        raise HTTPException(409, "请在集成分支运行交付检查")
    if (
        run.status != "succeeded"
        or not run.paths
        or not run.diff
        or run.verified is False
        or (run.checks and run.checks.get("state") not in {"passed", "skipped"})
    ):
        raise HTTPException(409, "只能审批执行成功且包含补丁的任务")
    if (
        run.team is not None
        and (run.team.get("audit") or {}).get("status") != "succeeded"
    ):
        raise HTTPException(409, "主 Agent 未通过审查")


def same_project(db, run):
    if getattr(run, "room_id", None):
        from .rooms import room_for

        room = room_for(db, run.owner_id, run.room_id, True)
        if room.archived or run.session.get("publish_head") != room.branches[0]["head"]:
            raise HTTPException(409, "请先合并分支并对当前集成版本重新运行检查")
        from .handoff import current_check

        latest = current_check(db, room)
        if not latest or latest.id != run.id:
            raise HTTPException(
                409, "该版本已有更新的检查或已提交 PR，请从工作区顶部查看"
            )
    original = (run.repair or {}).get("original", run.repository)
    project = db.scalar(
        select(Project).where(
            Project.id == run.project_id, Project.owner_id == run.owner_id
        )
    )
    if (
        not project
        or not project.repository
        or not run.repository
        or bool(project.repository.get("private"))
        != bool(run.repository.get("private"))
        or (
            run.repository.get("id")
            and project.repository.get("id") != run.repository["id"]
        )
        or any(
            project.repository.get(k) != original[k]
            for k in ("full_name", "sha", "branch")
        )
    ):
        raise HTTPException(409, "项目仓库或版本已变化，请在新基线上重新运行并审批")


def validate_base(repo, branch):
    if not repo:
        return ""
    if repo["branch"] != repo["sha"]:
        if branch and branch != repo["branch"]:
            raise HTTPException(409, "目标分支与任务不一致")
        branch = repo["branch"]
    if (
        not branch
        or branch.startswith(("-", "/"))
        or branch.endswith(".")
        or any(x in branch for x in ("..", "@{", "\\", "//"))
        or any(
            not part or part.startswith(".") or part.endswith(".lock")
            for part in branch.split("/")
        )
        or re.search(r"[\x00-\x20\x7f~^:?*\[]", branch)
    ):
        raise HTTPException(422, "请填写有效的目标分支名")
    return branch


@router.get("/runs/{rid}/delivery")
def delivery_status(rid: int, user: Current, db: DB):
    return owned(db, user.id, rid).delivery


@router.post("/runs/{rid}/decision", response_model=Summary)
def decide(rid: int, form: Decision, user: Current, db: DB):
    run = owned(db, user.id, rid, lock=True)
    eligible(run)
    if run.delivery:
        raise HTTPException(409, "已有审批结果，请刷新任务")
    if form.fingerprint != fingerprint(run):
        raise HTTPException(409, "补丁已变化，请重新审查")
    if "\0" in form.note or (form.decision == "rejected" and not form.note):
        raise HTTPException(422, "请填写有效的驳回原因")
    base = ""
    if form.decision == "approved" and run.repository:
        same_project(db, run)
        base = validate_base(
            (run.repair or {}).get("original", run.repository),
            (run.repair or {}).get("base", form.base),
        )
    run.delivery = {
        "state": form.decision,
        "reviewer": user.id,
        "reviewed_at": now().isoformat(),
        "note": form.note,
        "fingerprint": form.fingerprint,
        "base": base,
        "head": run.repair["head"]
        if run.repair
        else f"agentstudio/run-{rid}-{form.fingerprint[:12]}",
    }
    db.add(
        RunEvent(
            run_id=rid,
            kind="approval",
            message="人工审批通过，尚未发布"
            if form.decision == "approved"
            else "人工驳回",
        )
    )
    db.commit()
    return run


@router.post("/runs/{rid}/publish", response_model=Summary, status_code=202)
def publish(rid: int, form: Publish, user: Current, db: DB):
    run = owned(db, user.id, rid, lock=True)
    eligible(run)
    state = run.delivery or {}
    if not form.confirm or not run.repository or run.vendor == "fixture":
        raise HTTPException(409, "请确认向关联的真实仓库发布")
    if (
        state.get("reviewer") != user.id
        or state.get("fingerprint") != form.fingerprint
        or fingerprint(run) != form.fingerprint
    ):
        raise HTTPException(409, "尚未审批或补丁已变化")
    if state["state"] in ("pending", "publishing", "published"):
        return run
    if state["state"] not in ("approved", "error"):
        raise HTTPException(409, "必须先通过人工审批")
    same_project(db, run)
    if run.vendor == "local" and form.auto_repair:
        raise HTTPException(409, "请指定 CI 返工模型，或关闭自动返工")
    if run.repair and form.login != run.repair["login"]:
        raise HTTPException(409, "请使用原 PR 的发布账号")
    if not user.github_key or user.github_login != form.login:
        raise HTTPException(409, "GitHub 连接变化，请重新确认发布账号")
    if any(ord(c) < 32 for c in form.title) or "\0" in form.body:
        raise HTTPException(422, "PR 标题或说明格式无效")
    run.delivery = {
        **state,
        "state": "pending",
        "login": form.login,
        "auto_repair": form.auto_repair,
        "title": form.title,
        "body": form.body,
        "request": uuid4().hex,
        "requested_at": now().isoformat(),
        "error": None,
    }
    db.add(
        RunEvent(
            run_id=rid,
            kind="approval",
            message="用户确认更新原 PR，等待发布"
            if run.repair
            else "用户确认创建分支和 PR，等待发布",
        )
    )
    db.commit()
    return run


@router.post("/runs/{rid}/ci/refresh")
def refresh_ci(rid: int, user: Current, db: DB):
    run = owned(db, user.id, rid, lock=True)
    item = run.delivery or {}
    prior = item.get("ci", {})
    if (
        item.get("state") != "published"
        or not prior
        or prior.get("repair_id")
        or run.ci_next
    ):
        raise HTTPException(409, "当前发布无法重新检查，刷新任务查看最新结果")
    if user.github_login != item["login"] or not user.github_key:
        raise HTTPException(409, "请重新连接发布使用的 GitHub 账号")
    same_project(db, run)
    run.ci_next = now()
    run.delivery = {
        **item,
        "ci": {"state": "waiting", "runs": [], "started": now().isoformat()},
    }
    db.commit()
    return run.delivery
