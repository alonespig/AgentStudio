import asyncio
from types import SimpleNamespace

import pytest

from app.peers import Peers
from app.snapshots import RunError, b64


@pytest.mark.parametrize(
    "case", ["ok", "write", "self", "unknown", "repeat", "broadcast"]
)
def test_consult(case):
    rows = {
        i: {
            "id": f"A{i}",
            "title": "task",
            "task": "contract",
            "model": "pro" if i == 2 else "flash",
        }
        for i in (1, 2)
    }
    queue = asyncio.Queue()
    peers = Peers({}, rows, SimpleNamespace(channels={"A2": queue}), lambda *_: None)

    async def invoke(row, files, prompt, mode):
        if mode == "assist":
            assert row["read_only"] and row["model"] == "pro"
            return {
                "answer": "interface",
                "files": ({"x": b64(b"bad")} if case == "write" else files),
            }
        if "interface" in prompt and case != "repeat":
            return {"answer": "done", "files": files}
        signal = {"self": "ASK A1", "unknown": "ASK A6", "broadcast": "SEND A2"}.get(
            case, "ASK A2"
        )
        return {"answer": "STUDIO_" + signal + " help", "files": files}

    task = peers.develop(rows[1], {}, "goal", "dev", invoke)
    if case in ("ok", "broadcast"):
        result = asyncio.run(task)
        if case == "ok":
            assert result["answer"] == "done" and [
                m["kind"] for m in peers.messages
            ] == ["ask", "reply"]
        else:
            assert "help" in queue.get_nowait()
    else:
        with pytest.raises(RunError):
            asyncio.run(task)
    assert "asking" not in rows[1]
