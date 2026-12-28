"""Resolve the next action from the workspace, independent of chat pagination."""

from fastapi import HTTPException
from sqlalchemy import case, select

from .db import Project, Run
from .integration import eligible, sources


def current_check(db, room):
    main = room.branches[0]
    # A repeated check must never hide an already published or in-flight PR.
    publishing = (
        Run.delivery["state"].as_string().in_(("pending", "publishing", "published"))
    )
    return db.scalar(
        select(Run)
        .where(
            Run.owner_id == room.owner_id,
            Run.room_id == room.id,
            Run.session["mode"].as_string() == "check",
            Run.session["branch"].as_string() == main["name"],
            Run.session["head"].as_string() == main["head"],
        )
        .order_by(case((publishing, 1), else_=0).desc(), Run.id.desc())
        .limit(1)
    )


def handoff(db, room):
    main = room.branches[0]
    result = {"head": main["head"], "action": "clean"}
    if room.archived:
        return {**result, "action": "archived"}
    pending = [b for b in room.branches[1:] if b["state"] in ("open", "approved")]
    # Never offer an empty branch created by a planner as a completed task.
    pending = [b for b in pending if b.get("has_changes", True)]
    candidates = select(Run).where(
        Run.room_id == room.id, Run.owner_id == room.owner_id
    )
    if pending:
        ids = {b["run"] for b in pending if b.get("run")}
        for run in db.scalars(
            candidates.where(
                Run.id.in_(ids),
                Run.status == "succeeded",
                Run.session["head"].as_string() == main["head"],
            ).order_by(Run.id.desc())
        ):
            rid = run.id
            if run.session.get("integration"):
                continue
            try:
                eligible(run)
                rows = sources(room, run)
            except HTTPException:
                continue
            return {
                **result,
                "action": "team",
                "run": rid,
                "branches": [b["name"] for b in rows],
                "files": len(run.paths),
            }
        result.update(action="branches", branches=[b["name"] for b in pending])
    if main["head"] == main["base"]:
        return result
    check = current_check(db, room)
    if (
        room.repository
        and db.scalar(
            select(Project.repository).where(
                Project.id == room.project_id, Project.owner_id == room.owner_id
            )
        )
        != room.repository
    ):
        result["publication"] = {"action": "stale"}
    elif check:
        result["publication"] = publication(check, main)
    else:
        result["publication"] = {"action": "check"}
    if not pending:
        result.update(result.pop("publication"))
    return result


def publication(check, main):
    checks = (check.checks or {}).get("state")
    item = {"run": check.id, "files": len(check.paths), "checks": checks}
    if (
        check.status != "succeeded"
        or check.verified is False
        or checks not in ("skipped", "passed", None)
        or check.session.get("publish_head") != main["head"]
    ):
        return {**item, "action": "failed"}
    if not check.paths or not check.repository:
        return {**item, "action": "local"}
    delivery = check.delivery or {}
    return {
        **item,
        "action": delivery.get("state", "review"),
        "url": (delivery.get("result") or {}).get("url"),
    }
