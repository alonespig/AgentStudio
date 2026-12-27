import asyncio
import json
from types import SimpleNamespace

import pytest

from app import team
from app.review import MAX_REWORK, inspect_candidate, parse_verdict
from app.snapshots import RunError, b64


def verdict(agent=None):
    return {
        "approved": not agent,
        "summary": "Review",
        "findings": [{"agent": agent, "feedback": "address missing case"}]
        if agent
        else [],
    }


@pytest.mark.parametrize(
    "data",
    [
        {"approved": True},
        verdict("A7"),
        verdict("A2"),
        {**verdict("A1"), "approved": True},
        {**verdict(), "approved": False},
        {**verdict(), "approved": "true"},
        {**verdict("A1"), "findings": verdict("A1")["findings"] * 2},
        {**verdict(), "model": "foreign"},
    ],
)
def test_bad_review(data):
    with pytest.raises(RunError):
        parse_verdict(json.dumps(data), {"A1"})


@pytest.mark.parametrize("case", ["ok", "write", "empty", "noop"])
def test_read_only_analysis(monkeypatch, case):
    tasks = [
        {"title": "核查仓库结构与现有信息", "task": "研究仓库", "analysis": True},
        {"title": "开发", "task": "完成实现", "depends_on": [1]},
    ]
    job = SimpleNamespace(
        id=88,
        vendor="deepseek",
        model="leader",
        repository={"sha": "test"},
        skills={},
        prompt="goal",
        team={
            "limit": 1,
            "agents": [],
            "pool": [{"vendor": "deepseek", "model": "dev"}],
        },
    )

    async def snapshot(_):
        return {}

    async def fake(self, request, *args):
        if request["kind"] == "project-check":
            return {"code": 0, "output": "", "ms": 4}
        if request["kind"] == "diff":
            return {"paths": list(request["after"]), "diff": "patch"}
        prompt = request["prompt"]
        files = request["files"].copy()
        if request["model"] == "leader":
            if "任务拆分" in prompt:
                answer = json.dumps({"tasks": tasks})
            else:
                assert "入口在 app.py" in prompt
                answer = json.dumps(verdict())
        elif "研究仓库" in prompt:
            assert "只读分析" in prompt
            answer = "" if case == "empty" else "入口在 app.py"
            if case == "write":
                files["bad"] = b64(b"write")
        else:
            assert "入口在 app.py" in prompt
            answer = "done"
            if case != "noop":
                files["app.py"] = b64(b"pass")
        return {"files": files, "answer": answer}

    monkeypatch.setattr(team, "source", snapshot)
    monkeypatch.setattr(team.Sandbox, "run", fake)
    patches = {}
    execute = team.collaborate(job, {"deepseek": "test"}, lambda *_: None, patches)
    if case != "ok":
        with pytest.raises(
            RunError,
            match={
                "noop": "没有生成代码",
                "write": "只读分析产生",
                "empty": "未完成分析",
            }[case],
        ):
            asyncio.run(execute)
        assert not patches
        return
    assert asyncio.run(execute)[1] == ["app.py"]
    analysis = job.team["agents"][1]
    assert analysis["read_only"] and analysis["validation"] == "入口在 app.py"
    assert analysis["status"] == "succeeded" and not analysis["paths"]
    assert set(patches) == {"A2"}


@pytest.mark.parametrize("scenario", ["edited", "failed_test", "rejected", "empty"])
def test_cannot_publish_invalid_snapshot(scenario):
    state = {"audit": {}, "reviews": []}
    agents = {
        1: {
            "read_only": False,
            "id": "A1",
            "status": "rejected" if scenario == "rejected" else "succeeded",
        }
    }

    async def invoke(*_):
        return {
            "files": {"x": "changed"} if scenario == "edited" else {},
            "answer": json.dumps(verdict()),
        }

    result = ("patch", [] if scenario == "empty" else ["x"], scenario != "failed_test")
    with pytest.raises(RunError):
        asyncio.run(
            inspect_candidate(
                state,
                SimpleNamespace(prompt="goal"),
                agents,
                {},
                result,
                invoke,
                lambda *_: None,
            )
        )
    assert state["audit"]["status"] == "failed" and not state["reviews"]


@pytest.mark.parametrize("scenario", ["limit", "noop", "accept"])
def test_dependent_replay(monkeypatch, scenario):
    # A1 edits a file, A2 depends on it, A3 is unrelated, A4 is a read-only check.
    tasks = [
        {"title": n, "task": n, "depends_on": deps, "review": n == "check"}
        for n, deps in [
            ("producer", []),
            ("consumer", [1]),
            ("unrelated", []),
            ("check", [2, 3]),
        ]
    ]
    job = SimpleNamespace(
        id=33,
        vendor="openai",
        model="planner",
        repository={"sha": "test"},
        skills={},
        prompt="goal",
        team={
            "limit": 2,
            "agents": [],
            "pool": [{"vendor": "deepseek", "model": "dev"}],
        },
    )
    count = 0
    attempts = []

    async def snapshot(_):
        return {}

    async def fake(self, request, vendor="", key=""):
        nonlocal count
        if request["kind"] == "diff":
            names = sorted(
                k for k, v in request["after"].items() if request["before"].get(k) != v
            )
            return {"paths": names, "diff": ",".join(names)}
        data = request["files"].copy()
        prompt = request["prompt"]
        answer = "ok"
        if request["model"] == "planner":
            assert vendor == "openai" and key == "L"
            if "任务拆分" in prompt:
                answer = json.dumps({"tasks": tasks})
            else:
                count += 1
                assert "producer" in prompt and "consumer" in prompt
                answer = json.dumps(
                    verdict("A1" if count == 1 or scenario == "limit" else None)
                )
        else:
            assert vendor == "deepseek" and key == "D"
            task = prompt.split("分配给你的任务\n")[1].splitlines()[0]
            attempts.append(task)
            if task == "producer":
                if count:
                    assert "address missing case" in prompt
                    assert data["p"] == b64(bytes([count - 1]))
                if not count or scenario != "noop":
                    data["p"] = b64(bytes([count]))
            elif task == "consumer":
                assert data["p"] == b64(bytes([count]))
                if count:
                    assert data["c"] == b64(bytes([count - 1]))
                data["c"] = data["p"]
            elif task == "check":
                assert data["p"] == data["c"]
                answer = "PASS" if count else "missing case"
            else:
                data["u"] = b64(b"unrelated")
        return {"files": data, "answer": answer}

    monkeypatch.setattr(team, "source", snapshot)
    monkeypatch.setattr(team.Sandbox, "run", fake)
    patches = {}
    task = team.collaborate(
        job, {"openai": "L", "deepseek": "D"}, lambda *_: None, patches
    )
    if scenario == "accept":
        assert asyncio.run(task)[1] == ["c", "p", "u"]
        assert attempts.count("consumer") == 2 and attempts.count("check") == 2
    else:
        with pytest.raises(RunError, match="上限" if scenario == "limit" else "未产生"):
            asyncio.run(task)
        if scenario == "limit":
            assert count == MAX_REWORK + 1
    assert attempts.count("unrelated") == 1
    assert set(patches) == {"A1", "A2", "A3"}
