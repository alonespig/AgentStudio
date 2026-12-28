"""User-owned conversations, writable branch heads and optimistic editing."""

import asyncio
import base64
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from .auth import Current
from .db import DB, Project, Room, Run, RunEvent, now
from .forge import digest
from .gitstore import repository
from .snapshots import RunError, b64, source

router = APIRouter()


class Info(BaseModel):
    id: int
    project_id: int
    title: str
    pinned: bool
    archived: bool
    updated: datetime


class Create(BaseModel):
    title: str = Field(default="新对话", min_length=1, max_length=100)
    fork: int | None = None
    replay: int | None = None
    branch: str | None = None


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str | None = Field(default=None, min_length=1, max_length=100)
    pinned: bool | None = None
    archived: bool | None = None
    memory: str | None = Field(default=None, max_length=4000)


class Change(BaseModel):
    model_config = ConfigDict(extra="forbid")
    branch: str
    head: str
    action: Literal[
        "write", "rename", "delete", "restore", "branch", "merge", "reject", "review"
    ]
    path: str = ""
    value: str = Field(default="", max_length=1048576)
    target: str = ""
    resolutions: dict[str, str | None] = Field(default_factory=dict, max_length=100)
    note: str = Field(default="", max_length=800)


def room_for(db, uid, cid, lock=False):
    q = select(Room).where(Room.owner_id == uid, Room.id == cid)
    room = db.scalar(q.with_for_update() if lock else q)
    if not room:
        raise HTTPException(404, "会话不存在")
    return room


def idle(db, room, editing=None):
    if db.scalar(
        select(Run.id).where(
            Run.room_id == room.id,
            Run.delivery["state"].as_string().in_(("pending", "publishing")),
        )
    ):
        raise HTTPException(409, "发布中，请稍后再试")
    if db.scalar(
        select(Run.id).where(
            Run.room_id == room.id,
            Run.status.in_(("queued", "running", "cancelling")),
            Run.id != (editing or -1),
        )
    ):
        raise HTTPException(409, "执行中，请先停止或等待任务完成")


def branch_of(room, name=None, head=None):
    branch = next((b for b in room.branches if not name or b["name"] == name), None)
    if branch is None:
        raise HTTPException(404, "分支不存在")
    if head is not None and branch["head"] != head:
        raise HTTPException(409, "分支已更新，请重新加载后比较修改")
    return branch


def writable(room, branch):
    if room.archived or branch["state"] in ("merged", "obsolete"):
        raise HTTPException(409, "会话已归档或分支已合并，请恢复或新建分支")


def add_branch(room, git, base, files, title, slug, **extra):
    name = f"task/{room.id}/{slug}"
    if len(room.branches) >= 100 or any(b["name"] == name for b in room.branches):
        raise RunError("分支重名或已达 100 个分支上限")
    sha = git.commit(name, files, title, base)
    row = dict(
        name=name,
        head=sha,
        base=base,
        title=title,
        state="open",
        has_changes=False,
        **extra,
    )
    room.branches = [*room.branches, row]
    return row


def advance(room, git, branch, files, title, *parents):
    sha = git.commit(branch["name"], files, title, branch["head"], *parents)
    branch = {
        **branch,
        "head": sha,
        "state": "main" if branch["state"] == "main" else "open",
    }
    if branch["state"] != "main":
        branch["has_changes"] = files != git.files(branch["base"])
    branch.pop("review", None)
    room.branches = [
        branch if b["name"] == branch["name"] else b for b in room.branches
    ]
    room.updated = now()
    return sha


@router.get("/rooms", response_model=list[Info])
def rooms(user: Current, db: DB):
    return db.scalars(
        select(Room)
        .where(Room.owner_id == user.id)
        .order_by(Room.pinned.desc(), Room.updated.desc())
    ).all()


@router.post("/projects/{pid}/rooms", response_model=Info, status_code=201)
def create(pid: int, form: Create, user: Current, db: DB):
    project = db.scalar(
        select(Project).where(Project.owner_id == user.id, Project.id == pid)
    )
    if not project:
        raise HTTPException(404, "项目不存在")
    if "\0" in form.title or not form.title.strip():
        raise HTTPException(422, "请输入有效名称")
    uid, repo = user.id, project.repository
    memory = ""
    if form.fork:
        parent = room_for(db, uid, form.fork)
        if parent.project_id != pid:
            raise HTTPException(409, "只能在当前项目内派生")
        repo, memory = parent.repository, parent.memory
        with repository(parent) as git:
            root = git.files(parent.branches[0]["base"])
            if form.replay:
                turn = db.scalar(
                    select(Run).where(Run.id == form.replay, Run.room_id == parent.id)
                )
                if not turn:
                    raise HTTPException(404, "找不到执行记录")
                files = git.files(turn.session["head"])
            else:
                files = git.files(branch_of(parent, form.branch)["head"])
        memory = (memory + "\n派生自 " + parent.title + "\n" + context(db, parent))[
            -4000:
        ]
        if form.replay:
            memory = turn.session.get("context", "")[-4000:]
    else:
        db.rollback()
        root = files = asyncio.run(source(repo, uid)) if repo else {}
        db.refresh(project)
        if project.repository != repo or not user.active:
            raise HTTPException(409, "项目版本或账号已变化")
    room = Room(
        owner_id=uid, project_id=pid, title=form.title, repository=repo, memory=memory
    )
    db.add(room)
    db.flush()
    name = f"task/{room.id}/integration"
    with repository(room, True) as git:
        base = git.commit(name, root, "导入 " + (repo or {}).get("sha", "空项目"))
        head = base if files == root else git.commit(name, files, "派生工作区", base)
        room.branches = [
            {
                "name": name,
                "base": base,
                "head": head,
                "title": "集成分支",
                "state": "main",
            }
        ]
    db.commit()
    return room


@router.patch("/rooms/{cid}", response_model=Info)
def settings(cid: int, form: Settings, user: Current, db: DB):
    room = room_for(db, user.id, cid, True)
    if form.archived:
        idle(db, room)
    for k, v in form.model_dump(exclude_none=True).items():
        if isinstance(v, str) and ("\0" in v or k == "title" and not v.strip()):
            raise HTTPException(422, "请输入有效内容")
        setattr(room, k, v)
    db.commit()
    return room


@router.delete("/rooms/{cid}", status_code=204)
def remove(cid: int, user: Current, db: DB):
    room = room_for(db, user.id, cid, True)
    idle(db, room)
    if not room.archived or any(
        row
        for row in db.scalars(select(Run.delivery).where(Run.room_id == cid))
        if row and row.get("state") != "rejected"
    ):
        raise HTTPException(409, "仅可删除已归档且无发布记录的会话")
    db.delete(room)
    db.commit()


def context(db, room):
    rows = db.scalars(
        select(Run)
        .where(
            Run.room_id == room.id,
            Run.status == "succeeded",
            Run.session["mode"].as_string().in_(("ask", "plan", "team", "solo")),
        )
        .order_by(Run.id.desc())
        .limit(8)
    ).all()
    return "\n".join(
        f"用户 {r.prompt[:1000]}\n用户补充 {str((r.session or {}).get('directives', []))[:1000]}\n执行结果 {(r.session or {}).get('answer', '')[:1500]}\n改动 {str(r.paths)[:400]}"
        for r in reversed(rows)
    )[-12000:]


@router.get("/rooms/{cid}")
def detail(cid: int, user: Current, db: DB, branch: str = "", before: int = 2147483647):
    from .handoff import handoff
    from .runs import Summary

    room = room_for(db, user.id, cid)
    row = branch_of(room, branch)
    with repository(room) as git:
        files = git.files(row["head"])
        history = git.history(row["head"])
    runs = db.scalars(
        select(Run)
        .where(Run.room_id == room.id, Run.id < before)
        .order_by(Run.id.desc())
        .limit(25)
    ).all()
    return dict(
        **Info.model_validate(room, from_attributes=True).model_dump(),
        memory=room.memory,
        handoff=handoff(db, room),
        repository=room.repository,
        branches=room.branches,
        files=sorted(files),
        history=history,
        runs=[Summary.model_validate(r, from_attributes=True) for r in reversed(runs)],
    )


@router.get("/rooms/{cid}/events")
def events(cid: int, user: Current, db: DB, rid: int):
    room = room_for(db, user.id, cid)
    return [
        {
            "id": e.id,
            "actor": e.actor,
            "kind": e.kind,
            "message": e.message,
            "time": e.created_at,
        }
        for e in db.scalars(
            select(RunEvent)
            .join(Run)
            .where(Run.room_id == room.id, Run.id == rid)
            .order_by(RunEvent.id)
        )
    ]


@router.get("/rooms/{cid}/file")
def read(cid: int, user: Current, db: DB, branch: str, path: str, head: str):
    room = room_for(db, user.id, cid)
    branch_of(room, branch, head)
    with repository(room) as git:
        files = git.files(head)
    if path not in files:
        raise HTTPException(404, "文件不存在")
    data = base64.b64decode(files[path])
    try:
        if len(data) <= 1048576 and b"\0" not in data:
            return {"text": data.decode(), "size": len(data)}
    except UnicodeError:
        pass
    return {"text": None, "size": len(data)}


@router.get("/rooms/{cid}/bundle")
def download(cid: int, user: Current, db: DB):
    return Response(
        room_for(db, user.id, cid).bundle,
        media_type="application/octet-stream",
        headers={"Content-Disposition": f'attachment; filename="studio-{cid}.bundle"'},
    )


@router.get("/rooms/{cid}/diff")
def diff(cid: int, user: Current, db: DB, branch: str):
    room = room_for(db, user.id, cid)
    row = branch_of(room, branch)
    main = room.branches[0]
    with repository(room) as git:
        patch = git.diff(row["base"], row["head"])
        conflicts = (
            {}
            if row == main
            else git.merge(row["base"], main["head"], row["head"], {})[1]
        )
    return {
        "head": row["head"],
        "target": main["head"],
        "patch": patch,
        "conflicts": conflicts,
    }


@router.post("/rooms/{cid}/changes")
def change(cid: int, form: Change, user: Current, db: DB):
    room = room_for(db, user.id, cid, True)
    desktop = None
    if form.action == "write":
        desktop = db.scalar(
            select(Run)
            .where(
                Run.owner_id == user.id,
                Run.room_id == cid,
                Run.status == "running",
                Run.session["mode"].as_string() == "ide",
                Run.session["branch"].as_string() == form.branch,
            )
            .with_for_update()
        )
    idle(db, room, desktop.id if desktop else None)
    row = branch_of(room, form.branch, form.head)
    writable(room, row)
    main = room.branches[0]
    act, path = form.action, form.path
    if "\0" in form.note + form.value:
        raise HTTPException(422, "内容无效")
    with repository(room, True) as git:
        files = git.files(row["head"])
        if act == "branch" and row != main:
            raise HTTPException(409, "请从集成分支新建子任务")
        if act == "branch":
            row = add_branch(
                room,
                git,
                row["head"],
                files,
                form.value[:80] or "新子任务",
                path or f"sub-{len(room.branches)}",
            )
        elif act in ("merge", "reject", "review"):
            if row == main or main["head"] != form.target:
                raise HTTPException(409, "目标分支已更新，请重新审查")
            updated = {
                **row,
                "review": {
                    "note": form.note,
                    "resolution": digest(form.resolutions),
                    "time": now().isoformat(),
                    "target": form.target,
                    "head": form.head,
                },
            }
            if act == "merge":
                if (
                    row["state"] != "approved"
                    or row["review"]["target"] != form.target
                    or row["review"].get("resolution") != digest(form.resolutions)
                ):
                    raise HTTPException(409, "需要先审查当前版本")
                for dep in row.get("requires", []):
                    if branch_of(room, dep)["state"] != "merged":
                        raise HTTPException(409, "请先合并依赖分支")
                try:
                    for raw in form.resolutions.values():
                        if raw is not None:
                            base64.b64decode(raw, validate=True)
                except ValueError:
                    raise HTTPException(422, "冲突内容无效") from None
                files, conflicts = git.merge(
                    row["base"], main["head"], row["head"], form.resolutions
                )
                if conflicts:
                    raise HTTPException(409, "仍有未解决的冲突")
                updated = {
                    **row,
                    "state": "merged",
                    "merged": advance(
                        room, git, main, files, "合并 " + row["title"], row["head"]
                    ),
                }
            else:
                updated["state"] = "approved" if act == "review" else "rejected"
            room.branches = [updated if b == row else b for b in room.branches]
        else:
            if act == "restore":
                if not any(r["sha"] == form.value for r in git.history(row["head"])):
                    raise HTTPException(409, "版本不存在")
                files = git.files(form.value)
            elif act == "write":
                files[path] = b64(form.value.encode())
                if desktop:
                    from .desktop import enqueue

                    enqueue(
                        desktop, {"action": "sync", "path": path, "data": files[path]}
                    )
            else:
                if path not in files:
                    raise HTTPException(404, "文件不存在")
                data = files.pop(path)
                if act == "rename":
                    if form.value in files:
                        raise HTTPException(409, "同名文件已存在")
                    files[form.value] = data
            advance(
                room,
                git,
                row,
                files,
                {
                    "write": "保存 ",
                    "restore": "恢复版本 ",
                    "rename": "重命名 ",
                    "delete": "删除 ",
                }[act]
                + (path or form.value),
            )
    room.updated = now()
    db.commit()
    return branch_of(room, row["name"])
