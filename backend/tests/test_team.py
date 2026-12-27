import asyncio
import json
import os
from types import SimpleNamespace

import httpx
import pytest

from app import sandbox
from app.fixture import DEMO_TASK, response_events
from app.sandbox import Sandbox
from app.snapshots import RunError, b64
from app.team import collaborate, integrate, parse_plan

docker = pytest.mark.skipif(
    os.getenv("STUDIO_DOCKER_TEST") != "1", reason="requires sandbox image"
)


@pytest.mark.parametrize(
    "change",
    [
        {"depends_on": [2]},
        {"depends_on": [0]},
        {"depends_on": [1, 1]},
        {"slot": 3},
        {"vendor": "other"},
        {"task": ""},
    ],
)
def test_plan_rejects_invalid(change):
    task = {"title": "work", "task": "change files"}
    with pytest.raises(RunError):
        parse_plan(json.dumps({"tasks": [task, {**task, **change}]}), 2)


def test_dependencies():
    root = {"x": "YQ=="}
    branch = {"x": "Yg=="}
    last = {"x": "Yw=="}
    changes = {1: (root, branch), 2: (branch, last)}
    assert asyncio.run(integrate(None, root, changes, [2, 1])) == last
    assert root == {"x": "YQ=="}
    with pytest.raises(RunError, match="合并冲突"):
        asyncio.run(integrate(None, root, {1: (root, branch), 2: (root, {})}, [1, 2]))


@docker
def test_three_way():
    box = Sandbox(204, lambda *_: None)

    def version(text):
        return {"file.txt": b64(text.encode())}

    base = version("a\nb\nc\n")
    left = version("A\nb\nc\n")
    right = version("a\nb\nC\n")
    assert asyncio.run(
        integrate(box, base, {1: (base, left), 2: (base, right)}, [1, 2])
    ) == version("A\nb\nC\n")
    with pytest.raises(RunError, match="冲突"):
        asyncio.run(
            integrate(
                box, base, {1: (base, left), 2: (base, version("d\nb\nc\n"))}, [1, 2]
            )
        )


def demo():
    return SimpleNamespace(
        id=201,
        vendor="fixture",
        model="leader",
        repository=None,
        skills={},
        prompt=DEMO_TASK,
        team={
            "limit": 2,
            "agents": [],
            "pool": [{"vendor": "fixture", "model": x} for x in ["dev", "qa"]],
        },
    )


@docker
def test_team():
    job = demo()
    events = []
    patches = {}

    def log(*args):
        print(*args)
        events.append(args)

    patch, paths, passed = asyncio.run(collaborate(job, {"fixture": ""}, log, patches))
    assert (
        passed
        and set(paths) == {"orders.mjs", "orders.test.mjs"}
        and "+    .slice" in patch
    )
    assert set(patches) == {"A1", "A2"}
    assert "page('paid', 2)" in patches["A2"]
    assert [r["approved"] for r in job.team["reviews"]] == [False, True]
    assert [a["attempt"] for a in job.team["agents"][1:]] == [1, 2, 2]
    leader, dev, qa, review = job.team["agents"]
    assert leader["status"] == review["status"] == "succeeded"
    first = qa["history"][0]
    assert min(dev["finished"], first["finished"]) > max(
        dev["started"], first["started"]
    )
    assert review["history"][0]["started"] >= max(dev["finished"], first["finished"])
    assert qa["started"] > review["history"][0]["finished"]
    assert review["started"] >= max(dev["finished"], qa["finished"])
    assert any(e[0] == "output" and e[-1] == "A3" and "pass 1" in e[1] for e in events)


@docker
def test_multiple_providers(monkeypatch):
    job = demo()
    job.vendor, job.model = "openai", "planner"
    job.team["pool"] = [
        {"vendor": "openai", "model": "fix"},
        {"vendor": "deepseek", "model": "tests"},
    ]
    keys = {"openai": "mock-planner-key", "deepseek": "mock-tester-key"}
    calls = {}

    def reply(request):
        data = json.loads(request.content)
        model = data["model"]
        vendor = "deepseek" if model == "tests" else "openai"
        assert str(request.url) == sandbox.ENDPOINTS[vendor]
        assert request.headers["authorization"] == "Bearer " + keys[vendor]
        assert not any(k.encode() in request.content for k in keys.values())
        calls[model] = calls.get(model, 0) + 1
        index = calls[model]
        mode = model
        if model == "planner" and index > 1:
            mode = "audit" if index <= 3 else "reaudit"
            index -= 1 if index <= 3 else 3
        if model == "tests" and index > 2:
            mode = "repair"
            index -= 2
        if model == "fix" and index > 3:
            mode = "review"
            index -= 3 if index <= 5 else 5
        return httpx.Response(200, content=b"".join(response_events(index, data, mode)))

    client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: client(transport=httpx.MockTransport(reply), **kwargs),
    )
    patches = {}
    patch, paths, verified = asyncio.run(
        collaborate(job, keys, lambda *_: None, patches)
    )
    assert verified and len(paths) == 2 and "orders.test.mjs" in patch
    assert calls == {"planner": 5, "fix": 7, "tests": 4}


def test_cancel_all_running_agents(monkeypatch):
    from app.fixture import DEMO_PLAN

    job = demo()
    active = set()
    stop = set()
    ready = asyncio.Event()

    async def fake(self, req, *_):
        if req["kind"] == "check":
            return {"passed": False}
        if req["model"] == "planner":
            return {"answer": json.dumps(DEMO_PLAN), "files": req["files"]}
        active.add(req["model"])
        if len(active) == 2:
            ready.set()
        try:
            await asyncio.sleep(4)
        finally:
            stop.add(req["model"])

    monkeypatch.setattr(Sandbox, "run", fake)

    async def check():
        work = asyncio.create_task(
            collaborate(job, {"fixture": ""}, lambda *_: None, {})
        )
        await asyncio.wait_for(ready.wait(), 2)
        work.cancel()
        with pytest.raises(asyncio.CancelledError):
            await work

    asyncio.run(check())
    assert active == stop == {"fix", "tests"}
