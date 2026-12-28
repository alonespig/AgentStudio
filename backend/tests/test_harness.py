import asyncio
import os
from types import SimpleNamespace

import pytest

from app.harness import Projection, new_team
from app.sandbox import check_request_budget, messages_body
from app.snapshots import RunError


def projection(**legacy):
    team = new_team([{"vendor": "deepseek", "model": "flash"}])
    team.update(legacy)
    run = SimpleNamespace(team=team, prompt="make changes", model="pro")
    return Projection(run, lambda *a: None, SimpleNamespace(observe=lambda *a: None))


def test_harness_delegation_is_optional():
    p = projection()
    p.complete()
    assert list(p.members) == ["lead"]
    assert p.members["lead"]["status"] == "succeeded"
    assert not p.team["board"]


def test_native_membership_inbox_tasks_and_billing():
    p = projection(limit=8)
    assert "limit" not in p.team
    for i in range(1, 13):
        p.record({"event": "start", "actor": f"A{i}"})
    p.record({"event": "label", "actor": "A12", "title": "Tests", "name": "tester"})
    p.record(
        {
            "event": "task",
            "actor": "lead",
            "key": "task-9",
            "state": "pending",
            "title": "Test",
        }
    )
    p.record(
        {
            "event": "task",
            "actor": "lead",
            "key": "task-9",
            "state": "completed",
            "title": "Test",
            "owner": "A12",
        }
    )
    assert p.team["board"] == {
        "task-9": {"title": "Test", "status": "completed", "owner": "A12"}
    }
    p.record({"event": "peer", "actor": "A2", "target": "tester", "text": "Ready"})
    assert p.team["messages"][0]["target"] == "A12"
    with pytest.raises(RunError):
        p.complete()
    for i in range(1, 13):
        p.record({"event": "finish", "actor": f"A{i}", "success": True})
    for _ in range(2):
        p.record(
            {
                "event": "usage",
                "actor": "A12",
                "model": "flash",
                "usage": {"inputTokens": 11, "outputTokens": 4, "cacheReadTokens": 5},
            }
        )
    p.complete()
    assert p.usage["A12", "flash"]["totalTokens"] == 40
    assert p.usage["A12", "flash"]["cachedInputTokens"] == 10
    assert not any("branch" in a for a in p.members.values())


@pytest.mark.parametrize(
    "record",
    [
        {"event": "start", "actor": "../invalid"},
        {"event": "model", "actor": "A1", "model": "unknown"},
    ],
)
def test_untrusted_events(record):
    with pytest.raises(RunError):
        projection().record(record)


@pytest.mark.parametrize(
    "member",
    [
        {"model": "other", "vendor": "openai"},
        {"model": "flash", "vendor": "deepseek", "name": "limited", "readonly": True},
    ],
)
def test_cannot_silently_drop_role_constraints(member):
    with pytest.raises(RunError):
        new_team([member])


def test_relay_only_allows_selected_models_and_local_tools():
    request = {
        "model": "flash",
        "messages": [],
        "stream": False,
        "baseURL": "https://invalid",
        "headers": {},
        "tools": [{"name": "read", "input_schema": {}}],
    }
    body = messages_body(request, ["flash"])
    assert "baseURL" not in body and "headers" not in body and body["stream"]
    with pytest.raises(RunError):
        messages_body(request, ["pro"])
    with pytest.raises(RunError):
        messages_body({**request, "tools": [{"type": "web_search"}]}, ["flash"])


@pytest.mark.parametrize("harness,limit", [(True, 120), (False, 40)])
def test_model_budget_is_independent_of_delegation(harness, limit):
    check_request_budget(limit, harness)
    with pytest.raises(RunError, match="模型请求上限"):
        check_request_budget(limit + 1, harness)


def native_tokens(model, sequence, tool=None):
    """Only the network is faked. The SDK, team tools, Bash and sandbox are real."""
    import json

    def block(kind, **fields):
        return (
            "event: "
            + kind
            + "\ndata: "
            + json.dumps({"type": kind, **fields})
            + "\n\n"
        ).encode()

    yield block(
        "message_start",
        message={
            "id": f"msg{sequence}",
            "model": model,
            "type": "message",
            "role": "assistant",
            "content": [],
            "usage": {"input_tokens": 50, "output_tokens": 0},
        },
    )
    for index, call in enumerate(tool if isinstance(tool, list) else [tool]):
        if call:
            name, attrs = call
            start = {
                "type": "tool_use",
                "id": f"tool{sequence}_{index}",
                "name": name,
                "input": {},
            }
            delta = {"type": "input_json_delta", "partial_json": json.dumps(attrs)}
        else:
            start = {"type": "text", "text": ""}
            delta = {"type": "text_delta", "text": "done"}
        yield block("content_block_start", index=index, content_block=start)
        yield block("content_block_delta", index=index, delta=delta)
        yield block("content_block_stop", index=index)
    yield block(
        "message_delta",
        delta={
            "stop_reason": "tool_use" if tool else "end_turn",
            "stop_sequence": None,
        },
        usage={"output_tokens": 7},
    )
    yield block("message_stop")


@pytest.mark.skipif(
    os.getenv("STUDIO_DOCKER_TEST") != "1", reason="requires Harness sandbox"
)
def test_real_harness_shared_checkout(monkeypatch):
    from app import sandbox
    from app.snapshots import b64

    records = []
    calls = []
    lead = "deepseek-v4-pro"
    worker = "deepseek-flash"

    async def http(endpoint, body, key, headers):
        assert endpoint == "https://api.deepseek.com/anthropic/v1/messages"
        assert key == "test-credential" and key not in str(body)
        tools = {t["name"] for t in body["tools"]}
        assert {"subagent", "send_message", "team_task_create"} <= tools
        model = body["model"]
        calls.append(model)
        tool = None
        if calls == [lead]:
            tool = (
                "subagent",
                {
                    "name": "writer",
                    "description": "Write shared file",
                    "prompt": "write the file",
                },
            )
        elif model == worker and calls.count(worker) == 1:
            tool = ("bash", {"command": "cat input.txt > output.txt"})
        elif (
            model == lead
            and any(
                m.get("role") == "user" and "Background subagent" in str(m)
                for m in body["messages"]
            )
            and "cat output.txt" not in str(body["messages"])
        ):
            tool = ("bash", {"command": "cat output.txt"})
        assert len(calls) <= 9
        for part in native_tokens(model, len(calls), tool):
            yield part

    monkeypatch.setattr(sandbox, "upstream", http)
    box = sandbox.Sandbox(811, lambda *_: None)
    box.harness_event = records.append
    files = {"input.txt": b64(b"shared-output\n")}
    job = {
        "kind": "run",
        "engine": "dsh",
        "files": files,
        "skills": {},
        "names": [],
        "model": lead,
        "members": [worker],
        "prompt": "check collaboration",
    }
    result = asyncio.run(box.run(job, "deepseek", "test-credential"))
    assert result["files"] == {**files, "output.txt": files["input.txt"]}
    assert result["answer"] == "done" and worker in calls
    assert any(
        m["event"] == "finish" and m["success"] and m["actor"] == "A1" for m in records
    )
    assert any(
        m["event"] == "output" and m["actor"] == "lead" and "shared-output" in m["text"]
        for m in records
    )


@pytest.mark.skipif(
    os.getenv("STUDIO_DOCKER_TEST") != "1", reason="requires Harness sandbox"
)
def test_real_harness_queues_a_large_team_without_rejecting_children(monkeypatch):
    from app import sandbox

    count = 12
    lead, worker = "deepseek-v4-pro", "deepseek-flash"
    started, finished = set(), set()
    ready = asyncio.Event()
    active = peak = requests = 0

    def observe(event):
        actor = event["actor"]
        if actor == "lead":
            return
        if event["event"] == "start":
            started.add(actor)
            if len(started) == count:
                ready.set()
        elif event["event"] == "finish" and event["success"]:
            finished.add(actor)

    async def http(endpoint, body, key, headers):
        nonlocal requests, active, peak
        requests += 1
        seq = requests
        tools = None
        if seq == 1:
            assert body["model"] == lead
            tools = [
                (
                    "subagent",
                    {
                        "name": f"reader{i}",
                        "description": f"Check {i}",
                        "prompt": "ack",
                    },
                )
                for i in range(count)
            ]
        active += 1
        peak = max(peak, active)
        try:
            if body["model"] == worker:
                # No child can finish and free its slot before the full team exists.
                await asyncio.wait_for(ready.wait(), timeout=25)
                await asyncio.sleep(0.1)
            for part in native_tokens(body["model"], seq, tools):
                yield part
        finally:
            active -= 1

    monkeypatch.setattr(sandbox, "upstream", http)
    box = sandbox.Sandbox(812, lambda *_: None)
    box.harness_event = observe
    job = {
        "kind": "run",
        "engine": "dsh",
        "files": {},
        "skills": {},
        "names": [],
        "model": lead,
        "members": [worker],
        "prompt": "check team capacity",
    }
    result = asyncio.run(box.run(job, "deepseek", "test-credential"))
    assert result["answer"] == "done"
    assert started == finished == {f"A{i}" for i in range(1, count + 1)}
    assert peak == 3
