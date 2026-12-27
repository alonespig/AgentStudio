import asyncio
from types import SimpleNamespace

import pytest

from app.review import inspect_candidate
from app.snapshots import RunError, b64


@pytest.mark.parametrize(
    "scenario",
    [
        "complete",
        "retry",
        "binary",
        "large",
        "skills",
        "later",
        "no_checks",
        "ci",
        "no_acceptance",
        "changed",
        "deleted",
        "modify",
        "context",
        "http",
        "timeout",
        "invalid",
    ],
)
def test_complete_review(scenario):
    base = {"readme": b64(b"original")}
    files = {**base, "app.py": b64(b"print(1)")}
    audit = {"id": "audit"}
    developer = {"id": "A1", "read_only": False, "status": "succeeded"}
    qa = {"id": "A2", "read_only": True, "status": "succeeded", "validation": "PASS"}
    team = {"agents": [developer, qa], "audit": audit, "reviews": []}
    run = SimpleNamespace(
        vendor="deepseek",
        prompt="goal",
        skills={},
        checks={"state": "passed"},
        team=team,
        workspace=SimpleNamespace(files=base),
    )
    paths = ["app.py"]
    if scenario == "binary":
        files["app.py"] = b64(b"\x00")
    if scenario == "large":
        files["app.py"] = b64(b"a" * 62000)
    if scenario == "skills":
        run.skills = {"local": "version"}
    if scenario == "later":
        team["reviews"].append({"round": 1})
    if scenario == "ci":
        run.repair = {"feedback": "fail"}
    if scenario == "no_checks":
        run.checks["state"] = "skipped"
    if scenario == "no_acceptance":
        qa["validation"] = ""
    if scenario == "changed":
        files["readme"] = b64(b"new")
    if scenario == "deleted":
        del files["readme"]
    if scenario == "modify":
        paths.append("readme")
    calls = []

    async def invoke(row, candidate, prompt, mode):
        calls.append(row["inline_review"])
        answer = '{"approved":true,"summary":"ok","findings":[]}'
        if calls[-1]:
            assert "print(1)" in prompt and "original" in prompt
            if scenario == "retry":
                return {"files": {}, "answer": "NEED_CONTEXT"}
            if scenario == "context":
                answer = "NEED_CONTEXT"
            if scenario == "invalid":
                answer = "not a verdict"
            if scenario == "http":
                raise RunError("HTTP 422")
            if scenario == "timeout":
                raise RunError("timeout")
        return {"files": candidate, "answer": answer}

    review = inspect_candidate(
        team,
        run,
        {1: developer, 2: qa},
        files,
        ("patch", paths, True),
        invoke,
        lambda *_: None,
    )
    if scenario in ("retry", "timeout", "invalid"):
        with pytest.raises(RunError):
            asyncio.run(review)
        assert audit["status"] == "failed" and calls == [True]
    else:
        assert asyncio.run(review) == {}
        assert calls == (
            [True, False]
            if scenario in ("context", "http")
            else [scenario == "complete"]
        )
        assert audit["status"] == "succeeded"
    assert audit["finished"] >= audit["started"]
