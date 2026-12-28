"""Authenticated input queue and latest-frame transport for disposable IDEs."""

import asyncio
import base64
from typing import Literal

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field

from .auth import Current
from .db import DB
from .runs import owned
from .sandbox import Sandbox
from .snapshots import RunError

router = APIRouter()


class Input(BaseModel):
    action: Literal[
        "command",
        "preview",
        "click",
        "text",
        "key",
        "scroll",
        "close",
        "stop",
        "refresh",
    ]
    text: str = Field(default="", max_length=4000)
    x: float = Field(default=0, ge=0, le=1, allow_inf_nan=False)
    y: float = Field(default=0, ge=0, le=1, allow_inf_nan=False)
    delta: int = Field(default=0, ge=-1200, le=1200)
    width: Literal[390, 1280] = 1280


def online(run):
    return run.room_id and run.status == "running" and run.session.get("mode") == "ide"


def enqueue(run, item):
    state = run.patches or {}
    pending = state.get("input", [])
    if len(pending) >= 24:
        raise HTTPException(429, "输入过快，请稍候")
    run.patches = {**state, "input": [*pending, item]}


@router.post("/runs/{rid}/input")
def send(rid: int, form: Input, user: Current, db: DB):
    run = owned(db, user.id, rid, lock=True)
    if not online(run):
        raise HTTPException(409, "开发沙箱未运行")
    if "\0" in form.text or (
        form.action == "key"
        and form.text
        not in {
            "Enter",
            "Escape",
            "Tab",
            "Backspace",
            "ArrowLeft",
            "ArrowRight",
            "ArrowUp",
            "ArrowDown",
            "Space",
            "Control+a",
        }
    ):
        raise HTTPException(422, "无效输入")
    enqueue(run, form.model_dump())
    db.commit()
    return {"queued": True}


@router.get("/runs/{rid}/frame")
def frame(rid: int, user: Current, db: DB):
    run = owned(db, user.id, rid)
    data = (run.patches or {}).get("image") if online(run) else None
    if not data:
        raise HTTPException(404, "暂无画面")
    return Response(
        base64.b64decode(data),
        media_type="image/jpeg",
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


class Desktop:
    def __init__(self):
        self.queue = asyncio.Queue(maxsize=48)
        self.image = None

    def flush(self, run):
        state = run.patches or {}
        for item in state.get("input", []):
            if self.queue.full():
                raise RunError("沙箱输入已积压")
            self.queue.put_nowait(item)
        if self.image or state.get("input"):
            run.patches = {"image": self.image or state.get("image")}
            self.image = None

    async def run(self, ws):
        def receive(kind, message):
            if kind != "frame":
                ws.emit(kind, message)
                return
            if len(message) > 1200000 or not base64.b64decode(
                message, validate=True
            ).startswith(b"\xff\xd8\xff"):
                raise RunError("预览图像无效")
            self.image = message
            ws.emit("frame", "预览已刷新")

        box = Sandbox(ws.run.id, receive, ws.env)
        box.steering = self.queue
        from .limits import phase

        async with phase("在线开发环境", 520):
            await box.run(
                {"kind": "ide", "files": ws.files, "folder": ws.options["folder"]}
            )
        ws.options["answer"] = "开发沙箱已关闭，终端临时文件已释放。"
        return "", [], None
