import asyncio
from types import SimpleNamespace

import pytest

from app.limits import HARNESS_SECONDS, ExecutionLimit, RoleBudget, phase, task_seconds
from app.team import concurrency


def test_concurrency_respects_shared_host_headroom(tmp_path):
    info = tmp_path / "meminfo"
    assert concurrency(2, 2304, info) == 1
    info.write_text("MemAvailable: 2097152 kB")
    assert concurrency(2, 2304, info) == 1
    info.write_text("MemAvailable: 2516582 kB")
    assert concurrency(2, 2304, info) == 2
    assert concurrency(1, 2304, info) == 1
    assert concurrency(2, 0, info) == 2


def test_harness_must_keep_making_progress_and_honor_explicit_timeout():
    async def run():
        start = asyncio.get_running_loop().time()
        budget = RoleBudget(
            "lead", {}, lambda *_: None, progress_ceiling=HARNESS_SECONDS
        )
        async with asyncio.timeout_at(start + 480) as timer:
            budget.last = start + 450
            budget.extend(timer, start, start + 456)
            assert budget.limit == 960
            budget.extend(timer, start, start + 936)
            assert timer.when() == start + 960
            for _ in range(5):
                budget.last = start + budget.limit - 30
                budget.extend(timer, start, budget.last)
            await asyncio.sleep(0)
            assert timer.when() == start + HARNESS_SECONDS
            custom = RoleBudget(
                "lead",
                {"timeout": 240},
                lambda *_: None,
                progress_ceiling=HARNESS_SECONDS,
            )
            custom.last = start + 220
            custom.extend(timer, start, custom.last)
            assert custom.limit == 240
        assert task_seconds(SimpleNamespace(team={"engine": "dsh"})) > HARNESS_SECONDS

    asyncio.run(run())


def test_timeout_identity_and_nested_errors():
    async def run():
        with pytest.raises(ExecutionLimit, match="预览"):
            async with phase("总任务", 1), phase("预览", 0.01):
                await asyncio.sleep(0.2)
        with pytest.raises(TimeoutError):
            async with phase("总任务", 1):
                raise TimeoutError()
        with pytest.raises(ExecutionLimit, match="A2"):
            async with RoleBudget("A2", {"timeout": 0.01}, lambda *_: None).running():
                await asyncio.sleep(0.2)

    asyncio.run(run())


def test_default_role_extension_requires_recent_progress():
    async def run():
        events = []
        budget = RoleBudget("solo", {}, lambda *args: events.append(args))
        start = asyncio.get_running_loop().time()
        async with budget.running(), asyncio.timeout_at(start + 480) as timer:
            budget.extend(timer, start, start + 456)
            assert timer.when() == start + 480
            budget.last = start + 396
            budget.extend(timer, start, start + 456)
            assert timer.when() == start + 600
            await asyncio.sleep(0)
        assert any("已延长" in text for _, text in events)
        assert events[-1] == ("budget", "solo 0 0")
        assert task_seconds(SimpleNamespace(session={"mode": "team"})) > task_seconds(
            SimpleNamespace(session={"mode": "solo"})
        )

    asyncio.run(run())
