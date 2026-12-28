import asyncio
from types import SimpleNamespace

import pytest

from app.harness import Projection, new_team
from app.sandbox import messages_body, model_chunks
from app.snapshots import RunError


def projection():
    team = new_team([{"vendor": "deepseek", "model": "flash"}])
    run = SimpleNamespace(team=team, prompt="make changes", model="pro")
    return Projection(run, lambda *a: None, SimpleNamespace(observe=lambda *a: None))


def test_harness_delegation_is_optional():
    p = projection()
    p.complete()
    assert list(p.members) == ["lead"]
    assert p.members["lead"]["status"] == "succeeded"
    assert not p.team["board"]


def test_native_membership_inbox_tasks_and_billing():
    p = projection()
    for i in range(1, 9):
        p.record({"event": "start", "actor": f"A{i}"})
    p.record({"event": "label", "actor": "A7", "title": "Tests", "name": "tester"})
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
            "owner": "A7",
        }
    )
    assert p.team["board"] == {
        "task-9": {"title": "Test", "status": "completed", "owner": "A7"}
    }
    p.record({"event": "peer", "actor": "A2", "target": "tester", "text": "Ready"})
    assert p.team["messages"][0]["target"] == "A7"
    with pytest.raises(RunError):
        p.complete()
    for i in range(1, 9):
        p.record({"event": "finish", "actor": f"A{i}", "success": True})
    for _ in range(2):
        p.record(
            {
                "event": "usage",
                "actor": "A7",
                "model": "flash",
                "usage": {"inputTokens": 11, "outputTokens": 4, "cacheReadTokens": 5},
            }
        )
    p.complete()
    assert p.usage["A7", "flash"]["totalTokens"] == 40
    assert p.usage["A7", "flash"]["cachedInputTokens"] == 10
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
    with pytest.raises(RunError):
        asyncio.run(
            anext(
                model_chunks("deepseek", "pro", request, "test", 121, members=["flash"])
            )
        )
