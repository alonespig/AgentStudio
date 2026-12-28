"""Durable polling per published commit. No model or repository code has access to the token."""

import asyncio
import json
import logging
import re
from datetime import datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from .checks import clean
from .config import settings
from .db import Run, RunEvent, User, engine, now
from .delivery import same_project
from .forge import call, github, repo_path, token, verify_repo
from .runs import ACTIVE
from .snapshots import RunError

log = logging.getLogger("actions")
MAX_ROUNDS = 2
POLL = 20


def diagnostics(client, prefix, workflow):
    """Read only structured failures. Never follow log redirects or arbitrary API URLs."""
    errors = []
    try:
        jobs = call(
            client,
            prefix + f"/actions/runs/{workflow['id']}/jobs",
            params={"filter": "latest", "per_page": 100},
        )
        for job in jobs["jobs"]:
            if job.get("conclusion") != "failure":
                continue
            steps = [
                clean(s["name"], 120)
                for s in job.get("steps", [])
                if s.get("conclusion") == "failure"
            ]
            row = {
                "job": clean(job["name"], 120),
                "steps": steps[:4],
                "annotations": [],
            }
            errors.append(row)
            match = re.search(r"/check-runs/([0-9]+)$", job.get("check_run_url") or "")
            if match:
                try:
                    notes = call(
                        client,
                        prefix + "/check-runs/" + match[1] + "/annotations",
                        params={"per_page": 30},
                    )
                    for note in notes:
                        if note.get("annotation_level") != "failure":
                            continue
                        row["annotations"].append(
                            {
                                "path": clean(note.get("path", ""), 320),
                                "line": note.get("start_line"),
                                "message": clean(note.get("message", ""), 400),
                            }
                        )
                        if len(row["annotations"]) >= 4:
                            break
                except HTTPException:
                    pass
            if len(errors) >= 4:
                break
    except HTTPException:
        pass
    return errors


def inspect_actions(repo, delivery, secret):
    name = repo["full_name"]
    prefix = repo_path(name)
    number = delivery["result"]["number"]
    sha = delivery["result"]["commit"]
    with github(secret) as client:
        verify_repo(client, repo)

        def matches():
            pr = call(client, prefix + f"/pulls/{number}")
            return (
                pr["state"] == "open"
                and pr["head"]["sha"] == sha
                and pr["head"]["ref"] == delivery["head"]
                and pr["base"]["ref"] == delivery["base"]
                and (pr["head"]["repo"] or {}).get("full_name", "").lower()
                == name.lower()
            )

        if not matches():
            return {
                "state": "stopped",
                "message": "PR 已关闭或分支发生变化，停止跟踪旧提交",
                "runs": [],
            }
        data = call(
            client, prefix + "/actions/runs", params={"head_sha": sha, "per_page": 100}
        )
        if data["total_count"] > len(data["workflow_runs"]):
            raise RunError("工作流数量超过上限，请在 GitHub 核对")
        runs = []
        for item in data["workflow_runs"]:
            if (
                item["head_sha"] != sha
                or item["head_branch"] != delivery["head"]
                or item["event"] not in ("push", "pull_request")
                or (item.get("head_repository") or {}).get("full_name", name).lower()
                != name.lower()
            ):
                continue
            if item.get("pull_requests") and not any(
                p["number"] == number for p in item["pull_requests"]
            ):
                continue
            wid = int(item["id"])
            result = item.get("conclusion") if item["status"] == "completed" else None
            runs.append(
                {
                    "id": wid,
                    "name": clean(item["name"], 120),
                    "status": item["status"],
                    "result": result,
                    "attempt": int(item.get("run_attempt", 1)),
                    "url": f"https://github.com/{name}/actions/runs/{wid}",
                }
            )
        runs.sort(key=lambda r: r["id"])
        if not runs:
            return {"state": "waiting", "runs": []}
        if any(not r["result"] for r in runs):
            return {"state": "running", "runs": runs}

        # Allow late push/PR workflows to appear before acting on a finished set.
        def signatures(rows):
            return [(r["id"], r["attempt"], r["result"]) for r in rows]

        if signatures(runs) != signatures(delivery["ci"]["runs"]):
            return {"state": "settling", "runs": runs}
        failed = [r for r in runs if r["result"] == "failure"]
        if failed:
            for workflow in failed[:3]:
                workflow["errors"] = diagnostics(client, prefix, workflow)
            if not matches():
                return {
                    "state": "stopped",
                    "message": "PR 已变化，跳过返工",
                    "runs": runs,
                }
            return {"state": "failed", "runs": runs}
        conclusions = {r["result"] for r in runs}
        passed = "success" in conclusions and conclusions <= {
            "success",
            "skipped",
            "neutral",
        }
        return {"state": "passed" if passed else "incomplete", "runs": runs}


def original_team(db, run):
    """Resolve only the exact source of an approved, merged workspace check."""
    session = getattr(run, "session", None) or {}
    if not session.get("source_run"):
        return run
    source = db.get(Run, session["source_run"])
    if (
        not source
        or not run.room_id
        or source.room_id != run.room_id
        or source.owner_id != run.owner_id
        or source.project_id != run.project_id
        or source.repository != run.repository
        or source.status != "succeeded"
        or not source.team
        or not source.session
        or source.team.get("audit", {}).get("status") != "succeeded"
    ):
        raise RunError("无法核实合并前的团队任务")
    integration = source.session.get("integration") or {}
    if (
        integration.get("check") != run.id
        or not session.get("publish_head")
        or integration.get("sha") != session["publish_head"]
    ):
        raise RunError("合并提交与交付检查不匹配")
    return source


def repair_plan(run, ci, source=None):
    source = source or run
    previous = run.repair or {}
    d = run.delivery
    by_id = {row["id"]: dict(row) for row in previous.get("agents", [])}
    for row in (source.team or {}).get("agents", []):
        if row.get("read_only") or not re.fullmatch("A[1-6]", row["id"]):
            continue
        info = {k: row[k] for k in ("id", "title", "task", "vendor", "model")}
        for key in ("role_paths", "task_paths", "tools"):
            if key in row:
                info[key] = row[key]
        info["paths"] = sorted(
            set(row["paths"] + by_id.get(row["id"], {}).get("paths", []))
        )
        by_id[row["id"]] = info
    errors = [
        {"workflow": w["name"], "jobs": w.get("errors", [])}
        for w in ci["runs"]
        if w["result"] == "failure"
    ]
    paths = {
        note["path"] for e in errors for job in e["jobs"] for note in job["annotations"]
    }
    owners = [i for i, a in by_id.items() if paths.intersection(a["paths"])]
    return {
        "round": previous.get("round", 0) + 1,
        "leader_tools": previous.get(
            "leader_tools",
            (getattr(source, "session", None) or {}).get("lead", {}).get("tools", True),
        ),
        "parent": run.id,
        "original": previous.get("original", run.repository),
        "head": d["head"],
        "base": d["base"],
        "login": d["login"],
        "number": d["result"]["number"],
        "agents": list(by_id.values()),
        "owners": owners,
        "feedback": json.dumps(errors, ensure_ascii=False)[:6400],
    }


def enqueue(db, run, ci):
    d = run.delivery
    if not d.get("auto_repair"):
        ci["message"] = "本次发布未启用自动返工"
        return
    source = original_team(db, run)
    repair = repair_plan(run, ci, source)
    if repair["round"] > MAX_ROUNDS:
        ci["message"] = "已达到 2 轮 CI 返工上限，请人工排查"
        return
    if source.team and source.team.get("engine") != "dsh" and not repair["agents"]:
        ci["message"] = "缺少原开发任务记录，请人工排查"
        return
    if db.scalar(
        select(Run.id)
        .where(Run.owner_id == run.owner_id, Run.status.in_(ACTIVE))
        .limit(1)
    ):
        ci.update(state="busy", message="账号有任务执行中，稍后复查")
        return
    repo = {**run.repository, "sha": d["result"]["commit"]}
    team = (
        {
            "pool": [
                {key: member[key] for key in ("vendor", "model")}
                for member in source.team["pool"]
            ],
            "limit": settings.studio_team_limit,
            "phase": "queued",
            "agents": [],
        }
        if source.team
        else None
    )
    if team and source.team.get("engine") == "dsh":
        from .harness import new_team

        team = new_team(team["pool"])
    child = Run(
        project_id=run.project_id,
        owner_id=run.owner_id,
        repository=repo,
        repair=repair,
        team=team,
        issue=run.issue,
        vendor=run.vendor,
        model=run.model,
        prompt=source.prompt,
        skills=run.skills,
    )
    db.add(child)
    db.flush()
    ci.update(repair_id=child.id, message="已创建独立返工任务，修改后需重新审批")
    db.add(
        RunEvent(
            run_id=child.id,
            kind="rework",
            message=f"PR #{repair['number']} · GitHub Actions 失败，第 {repair['round']} 轮返工",
        )
    )


def authorized(db, run, user, *, check_only=False):
    if (
        not user
        or not user.active
        or user.must_change_password
        or not user.github_key
        or user.github_login != run.delivery["login"]
    ):
        raise RunError("GitHub 授权或平台账号已变化")
    same_project(db, run)
    if not check_only:
        return token(user)


def poll_one():
    # Lease is committed before network I/O. An expired response cannot enqueue twice.
    with Session(engine, expire_on_commit=False) as db, db.begin():
        run = db.scalar(
            select(Run)
            .where(Run.ci_next <= now())
            .order_by(Run.ci_next)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if not run:
            return False
        lease = now() + timedelta(minutes=4)
        run.ci_next = lease
    prior = run.delivery["ci"]
    try:
        with Session(engine) as db:
            secret = authorized(db, run, db.get(User, run.owner_id))
        ci = inspect_actions(run.repository, run.delivery, secret)
    except RunError as exc:
        ci = {"state": "stopped", "message": str(exc), "runs": prior["runs"]}
    except (HTTPException, TypeError, KeyError, ValueError, AttributeError) as exc:
        log.info("Actions read failed on run %s (%s)", run.id, type(exc).__name__)
        errors = prior.get("errors", 0) + 1
        ci = {
            "state": "unavailable" if errors >= 3 else "retrying",
            "errors": errors,
            "runs": prior["runs"],
            "message": "无法读取 Actions，请核对令牌的 Actions 读取权限、仓库和网络",
        }
    with Session(engine) as db, db.begin():
        user = db.get(User, run.owner_id, with_for_update=True)
        current = db.get(Run, run.id, with_for_update=True)
        if current.ci_next != lease:
            return True
        age = (now() - datetime.fromisoformat(prior["started"])).total_seconds()
        if ci["state"] == "waiting" and age > 300:
            ci.update(state="none", message="5 分钟内未发现匹配提交的工作流")
        if age > 7200:
            ci.update(state="stopped", message="跟踪超过两小时，请手动刷新")
        if ci["state"] == "failed":
            try:
                authorized(db, current, user, check_only=True)
                enqueue(db, current, ci)
            except (RunError, HTTPException):
                ci.update(state="stopped", message="账号或项目版本变化，停止自动返工")
        stamp = now()
        ci.update(started=prior["started"], checked_at=stamp.isoformat())
        current.delivery = {**current.delivery, "ci": ci}
        current.ci_next = (
            (stamp + timedelta(seconds=POLL if ci["state"] != "retrying" else 60))
            if ci["state"] in ("waiting", "running", "retrying", "busy", "settling")
            else None
        )
        if ci["state"] != prior["state"]:
            db.add(
                RunEvent(
                    run_id=current.id,
                    kind="ci",
                    message="GitHub Actions · "
                    + ci["state"]
                    + " "
                    + ci.get("message", ""),
                )
            )
    return True


async def monitor():
    while True:
        try:
            active = await asyncio.to_thread(poll_one)
        except Exception as exc:  # noqa: BLE001 - keep the monitor alive across database outages
            log.error("CI monitor unavailable (%s)", type(exc).__name__)
            active = False
        await asyncio.sleep(0.5 if active else 3)
