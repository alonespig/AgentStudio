import asyncio
from types import SimpleNamespace

import pytest

from app.limits import ExecutionLimit, RoleBudget, phase, task_seconds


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
        budget.limit = 0.25
        budget.ceiling = 1
        async with budget.running():
            await asyncio.sleep(0.19)
            budget.observe("edit", "file")
            await asyncio.sleep(0.12)
        assert any("已延长" in text for _, text in events)
        assert events[-1] == ("budget", "solo 0 0")
        assert task_seconds(SimpleNamespace(session={"mode": "team"})) > task_seconds(
            SimpleNamespace(session={"mode": "solo"})
        )

    asyncio.run(run())
