"""Run with python -m app.worker on a trusted Docker host, separately from HTTP."""

import asyncio
import logging
import sys
from copy import deepcopy
from datetime import timedelta
from time import monotonic

from sqlalchemy import select
from sqlalchemy.orm import Session

from .ci import monitor
from .db import Run, RunEvent, User, engine, now
from .harness import run_harness
from .integrations import get_connection, vault
from .limits import ExecutionLimit, phase, task_seconds
from .publisher import claim_delivery, process_delivery
from .recovery import mark_finished
from .sandbox import execute
from .snapshots import RunError
from .team import collaborate, finish_team, repair_prompt
from .work import Workspace

log = logging.getLogger("worker")


def event(run, kind, message, actor=None):
    return RunEvent(
        run_id=run.id,
        actor=actor,
        kind=kind,
        message=message.replace("\0", "").encode("utf8", "replace").decode(),
    )


def claim():
    with Session(engine, expire_on_commit=False) as db, db.begin():
        stale = select(Run).where(
            Run.status.in_(("running", "cancelling")),
            Run.heartbeat < now() - timedelta(seconds=90),
        )
        for run in db.scalars(stale.with_for_update(skip_locked=True)):
            run.status = "cancelled" if run.status == "cancelling" else "failed"
            run.finished_at = now()
            if (run.session or {}).get("mode") == "ide":
                run.patches = None
            if run.team:
                state = deepcopy(run.team)
                finish_team(state, run.status)
                run.team = state
            mark_finished(db, run)
            db.add(event(run, "warning", "执行进程失联，任务已停止"))
        run = db.scalar(
            select(Run)
            .where(Run.status == "queued")
            .order_by(Run.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if run:
            run.heartbeat = now()
            run.status = "running"
        return run


def allowed(db, run):
    user = db.get(User, run.owner_id)
    return user and user.active and not user.must_change_password


def credentials(run):
    with Session(engine) as db:
        if not allowed(db, run):
            raise RunError("账号不可用")
        if run.vendor == "fixture":
            return {"fixture": ""}
        if getattr(run, "room_id", None) and run.session["mode"] in (
            "check",
            "preview",
            "ide",
        ):
            return {}
        result = {}
        choices = [
            (getattr(run, "session", None) or {}).get("lead")
            or {"vendor": run.vendor, "model": run.model},
            *(run.team or {}).get("pool", []),
        ]
        for choice in choices + [c["backup"] for c in choices if c.get("backup")]:
            vendor = choice["vendor"]
            conn = get_connection(db, run.owner_id, vendor)
            if not conn or not conn.checked_at or choice["model"] not in conn.models:
                raise RunError("模型连接已失效")
            result[vendor] = vault().decrypt(conn.encrypted_key.encode()).decode()
        return result


def persist(
    rid,
    buffer,
    result=None,
    error=None,
    team=None,
    patches=None,
    checks=None,
    workspace=None,
    routing=None,
):
    with Session(engine) as db, db.begin():
        run = db.get(Run, rid, with_for_update=True)
        if not run or run.status not in ("running", "cancelling"):
            return False
        if checks:
            run.checks = deepcopy(checks)
        if team:
            run.team = deepcopy(team)
        if run.status == "cancelling" or not allowed(db, run):
            # Publish cancellation only after the sandbox task has returned.
            if result is None and error is None:
                return False
            run.status = "cancelled"
            db.add(event(run, "status", "任务已取消"))
        else:
            if routing:
                routing.route(db)
                if getattr(routing, "desktop", None):
                    routing.desktop.flush(run)
            if workspace:
                workspace.finish(db, run)
            db.add_all(buffer)
            buffer.clear()
            if error:
                db.add(event(run, "warning", error))
                run.status = "failed"
            elif result is not None:
                run.diff, run.paths, run.verified = result
                run.status = "failed" if run.verified is False else "succeeded"
            else:
                run.heartbeat = now()
                return True
        if team:
            finish_team(team, run.status)
            run.team = deepcopy(team)
            if run.status != "cancelled":
                run.patches = patches
        if run.checks and run.checks["state"] in ("running", "preparing"):
            run.checks = {
                **run.checks,
                "state": "interrupted",
                "steps": [
                    {**r, "state": "interrupted"} if r["state"] == "running" else r
                    for r in run.checks["steps"]
                ],
            }
        if workspace and run.room_id and run.status == "cancelled":
            run.session = workspace.options
        if (run.session or {}).get("mode") == "ide":
            run.patches = None
        run.finished_at = now()
        mark_finished(db, run)
        if workspace:
            from .memory import snapshot

            snapshot(db, run)
        return False


async def process(run):
    buffer = []
    count = size = 0
    truncated = False

    patches = {}
    run.checks = {}

    def emit(kind, message, actor=None):
        nonlocal count, size, truncated
        if size + len(message) > 524288 or count >= 4000:
            if not truncated:
                buffer.append(event(run, "status", "详细日志已截断，任务继续执行"))
                truncated = True
            if (
                kind not in {"budget", "checkpoint", "warning", "review"}
                or size + len(message) > 600000
                or count >= 4300
            ):
                return
        size += len(message)
        if (
            kind in ("text", "output")
            and buffer
            and buffer[-1].kind == kind
            and buffer[-1].actor == actor
            and len(buffer[-1].message) < 8192
        ):
            buffer[-1].message += event(run, kind, message).message
        else:
            buffer.append(event(run, kind, message, actor))
            count += 1

    result = None
    error = None
    task = None
    workspace = None
    try:
        keys = credentials(run)
        if getattr(run, "room_id", None):
            workspace = Workspace(run, keys, emit)
        task = asyncio.create_task(
            workspace.execute(patches)
            if workspace
            else run_harness(run, keys, emit)
            if run.team
            and (
                run.team.get("engine") == "dsh"
                or (not run.repair and run.vendor != "fixture")
            )
            else collaborate(run, keys, emit, patches)
            if run.team
            else execute(
                run.id,
                run.vendor,
                run.model,
                run.prompt + repair_prompt(run.repair),
                run.repository,
                run.skills,
                keys[run.vendor],
                emit,
                run.checks,
                [run.owner_id, run.project_id, (run.repository or {}).get("full_name")],
            )
        )
        async with phase("任务总执行时间", task_seconds(run)):
            while not task.done():
                await asyncio.wait({task}, timeout=0.3)
                if not persist(
                    run.id, buffer, team=run.team, checks=run.checks, routing=workspace
                ):
                    error = "任务已中止"
                    break
            if not error:
                result = task.result()
    except ExecutionLimit as exc:
        error = str(exc)
        if workspace:
            workspace.options["stop_reason"] = {
                "phase": exc.phase,
                "seconds": exc.seconds,
            }
    except RunError as exc:
        error = str(exc)
    except TimeoutError:
        error = "执行中的内部操作超时，请查看最后一条工具记录"
    except FileNotFoundError:
        error = "找不到 SSH、Docker 或所需文件"
    except Exception as exc:  # noqa: BLE001 - sanitize failures at the job boundary
        log.error("Run %s failed (%s)", run.id, type(exc).__name__)
        error = "执行失败，请检查 Docker、镜像与模型连接"
    finally:
        if task:
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)
    try:
        persist(run.id, buffer, result, error, run.team, patches, run.checks, workspace)
    except RunError as exc:
        persist(run.id, [], None, str(exc), run.team, patches, run.checks)


async def consume(once=False):
    start = monotonic()
    while True:
        try:
            publication = claim_delivery()
            if publication:
                await process_delivery(publication)
                if once:
                    return
                continue
            run = claim()
            if run:
                await process(run)
                if once:
                    return
            elif once and monotonic() - start > 90:
                raise SystemExit("No queued task")
            else:
                await asyncio.sleep(0.7)
        except Exception as exc:
            if once:
                raise
            log.error("Worker unavailable (%s)", type(exc).__name__)
            await asyncio.sleep(5)


async def main(once=False):
    if once:
        return await consume(True)
    await asyncio.gather(consume(), monitor())


if __name__ == "__main__":
    asyncio.run(main("--once" in sys.argv))
