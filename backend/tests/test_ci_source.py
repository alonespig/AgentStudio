from types import SimpleNamespace

import pytest

from app.ci import enqueue, original_team
from app.db import Run
from app.snapshots import RunError, b64
from app.work import enforce


def records():
    scope = {
        "room_id": 10,
        "owner_id": 11,
        "project_id": 8,
        "repository": {"sha": "abc"},
    }
    model = {"vendor": "deepseek", "model": "flash"}
    row = dict(
        id="A2",
        title="UI",
        task="update icons",
        paths=["ui/icon.ts"],
        role_paths=["ui/**"],
        task_paths=["**/*.ts"],
        tools=False,
        **model,
    )
    source = SimpleNamespace(
        id=40,
        **scope,
        status="succeeded",
        prompt="original goal",
        team={
            "pool": [{**model, "instructions": "private role"}],
            "agents": [row, {"id": "A3", "read_only": True}],
            "audit": {"status": "succeeded"},
        },
        session={
            "lead": {"tools": False},
            "integration": {"check": 41, "sha": "merged"},
        },
    )
    check = SimpleNamespace(
        id=41,
        **scope,
        team=None,
        repair=None,
        skills={},
        vendor="deepseek",
        model="pro",
        issue=None,
        session={"source_run": 40, "publish_head": "merged"},
        delivery={
            "auto_repair": True,
            "head": "pr",
            "base": "main",
            "login": "test",
            "result": {"number": 1, "commit": "new"},
        },
    )
    return source, check


def test_integrated_ci_restores_agent_and_limits():
    source, check = records()
    saved = []

    def add(obj):
        if isinstance(obj, Run):
            obj.id = 42
            saved.append(obj)

    db = SimpleNamespace(
        get=lambda model, key: source,
        scalar=lambda *_: None,
        add=add,
        flush=lambda: None,
    )
    ci = {
        "runs": [
            {
                "name": "test",
                "result": "failure",
                "errors": [{"annotations": [{"path": "ui/icon.ts"}]}],
            }
        ]
    }
    enqueue(db, check, ci)
    child = saved[0]
    assert child.prompt == source.prompt and child.repository["sha"] == "new"
    assert child.team["pool"] == [{"vendor": "deepseek", "model": "flash"}]
    assert child.repair["owners"] == ["A2"] and child.repair["parent"] == check.id
    row = child.repair["agents"][0]
    assert not row["tools"] and not child.repair["leader_tools"]
    enforce(row, row, {}, {"ui/next.ts": b64(b"ok")})
    for p in ("api/next.ts", "ui/other.js"):
        with pytest.raises(RunError):
            enforce(row, row, {}, {p: b64(b"bad")})


@pytest.mark.parametrize(
    "field",
    [
        "room_id",
        "owner_id",
        "project_id",
        "repository",
        "status",
        "team",
        "sha",
        "check",
    ],
)
def test_changed_integrated_source_fails_closed(field):
    source, check = records()
    if field in ("sha", "check"):
        source.session["integration"][field] = None
    else:
        setattr(source, field, None)
    with pytest.raises(RunError):
        original_team(SimpleNamespace(get=lambda *_: source), check)
