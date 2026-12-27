"""User-owned project knowledge with bounded retrieval and provenance."""

import re
from uuid import uuid4

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from .auth import Current
from .db import DB, Asset, Project, Run, now

router = APIRouter()


def owned_project(db, uid, pid, lock=False):
    stmt = select(Project).where(Project.owner_id == uid, Project.id == pid)
    if not db.scalar(stmt.with_for_update() if lock else stmt):
        raise HTTPException(404, "项目不存在")


def records(db, uid, pid):
    return db.scalars(
        select(Asset)
        .where(Asset.owner_id == uid, Asset.kind == "memory", Asset.name == str(pid))
        .order_by(Asset.id.desc())
    ).all()


def view(row):
    return {**row.data, "id": row.id, "enabled": row.active}


def words(text):
    lower = text.lower()
    result = set(re.findall(r"[a-z0-9_./-]{2,}", lower))
    for chunk in re.findall(r"[一-鿿]+", lower):
        result.update(chunk[i : i + 2] for i in range(len(chunk) - 1))
    return result


def recall(rows, prompt):
    wanted = words(prompt)
    scored = []
    for row in rows:
        if row.active:
            match = len(words(row.data["text"]) & wanted)
            if row.data["pin"] or match:
                scored.append((row.data["pin"], match, row.id, row.data["text"]))
    return [{"id": i, "text": s} for _, _, i, s in sorted(scored, reverse=True)[:5]]


def snapshot(db, run):
    if (
        not run.session
        or not run.session.get("remember")
        or run.status != "succeeded"
        or run.verified is not True
        or not run.paths
    ):
        return
    if run.session["mode"] not in ("solo", "team"):
        return
    steps = [
        s["name"]
        for s in (run.checks or {}).get("steps", [])
        if s.get("state") == "passed"
    ]
    if not steps:
        return
    rows = records(db, run.owner_id, run.project_id)
    text = (
        "历史验证记录（不代表已合入当前分支） · "
        + ", ".join(run.paths[:10])[:500]
        + " · "
        + "、".join(steps)[:400]
    )
    if any(r.data["text"] == text for r in rows):
        return
    auto = [r for r in rows if r.data.get("automatic")]
    for stale in auto[19:]:
        db.delete(stale)
    db.add(
        Asset(
            owner_id=run.owner_id,
            kind="memory",
            name=str(run.project_id),
            revision=uuid4().hex,
            data={
                "text": text,
                "pin": False,
                "automatic": True,
                "source": run.id,
                "time": now().isoformat(),
            },
        )
    )


class Note(BaseModel):
    text: str = Field(min_length=1, max_length=1200)
    enabled: bool = True
    pin: bool = False
    source: int | None = None


@router.get("/projects/{pid}/memory")
def notes(pid: int, user: Current, db: DB):
    owned_project(db, user.id, pid)
    return [view(r) for r in records(db, user.id, pid)]


@router.put("/projects/{pid}/memory")
def save(pid: int, note: Note, user: Current, db: DB, mid: int | None = None):
    owned_project(db, user.id, pid, True)
    rows = records(db, user.id, pid)
    if not note.text.strip() or "\0" in note.text:
        raise HTTPException(422, "请填写有效文本")
    if note.source and not db.scalar(
        select(Run.id).where(
            Run.project_id == pid, Run.id == note.source, Run.owner_id == user.id
        )
    ):
        raise HTTPException(404, "找不到来源任务")
    if note.pin and sum(r.data["pin"] and r.id != mid for r in rows) >= 3:
        raise HTTPException(409, "最多置顶三条约定")
    if mid is None:
        if sum(not r.data.get("automatic") for r in rows) >= 80:
            raise HTTPException(409, "项目记忆已满")
        row = Asset(
            owner_id=user.id, kind="memory", name=str(pid), revision=uuid4().hex
        )
        db.add(row)
    else:
        row = next((r for r in rows if r.id == mid), None)
        if not row:
            raise HTTPException(404, "记忆已删除")
    automatic = bool(
        row.data
        and row.data.get("automatic")
        and row.data["text"] == note.text
        and not note.pin
    )
    row.active = note.enabled
    row.data = {
        "text": note.text.strip(),
        "pin": note.pin,
        "time": now().isoformat(),
        "source": note.source,
        "automatic": automatic,
    }
    db.commit()
    return view(row)


@router.delete("/projects/{pid}/memory/{mid}")
def remove(pid: int, mid: int, user: Current, db: DB):
    owned_project(db, user.id, pid, True)
    for row in records(db, user.id, pid):
        if row.id == mid:
            db.delete(row)
            db.commit()
            return {"deleted": mid}
    raise HTTPException(404, "记忆不存在")
