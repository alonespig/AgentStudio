"""Deadlines belong to a phase. Preserve nested timeout causes and cancellation."""

import asyncio
from contextlib import asynccontextmanager, suppress

from .snapshots import RunError

# Leave room for final checks within the hour-long team job.
HARNESS_SECONDS = 2700


class ExecutionLimit(RunError):
    def __init__(self, phase, seconds):
        self.phase = phase
        self.seconds = seconds
        super().__init__(f"{phase}达到 {seconds:g} 秒时限，已停止本轮执行")


def task_seconds(run):
    options = getattr(run, "session", None) or {}
    mode = options.get("mode")
    if mode == "team" or (getattr(run, "team", None) or {}).get("engine") == "dsh":
        return 3600
    if mode in ("solo", "plan", "check", "ask"):
        return 1200
    return 600


@asynccontextmanager
async def phase(name, seconds):
    timer = asyncio.timeout(seconds)
    try:
        async with timer:
            yield
    except TimeoutError as exc:
        if not timer.expired():
            raise
        raise ExecutionLimit(name, seconds) from exc


class RoleBudget:
    """Extend only active jobs, respecting explicit role deadlines."""

    def __init__(self, actor, profile, log, *, progress_ceiling=600):
        self.actor = actor
        self.limit = profile.get("timeout") or 480
        self.ceiling = self.limit if profile.get("timeout") else progress_ceiling
        self.log = log
        self.last = None
        self.last_command = None
        self.repeats = 0

    def progress(self):
        self.last = asyncio.get_running_loop().time()

    def observe(self, kind, message):
        if kind == "command":
            self.repeats = self.repeats + 1 if self.last_command == message else 1
            self.last_command = message
            if self.repeats == 4:
                self.log("warning", "连续四次执行同一命令，请检查是否需要补充指令")
        if kind == "edit" or (kind == "exit" and message == "0" and self.repeats < 4):
            self.progress()
        if kind == "edit":
            self.repeats = 0

    async def watch(self, timer, start):
        await asyncio.sleep(self.limit * 0.8)
        if self.ceiling <= self.limit:
            self.log("status", f"{self.actor} 本轮已用 80% 时间，正在等待收尾")
        loop = asyncio.get_running_loop()
        while self.limit < self.ceiling:
            before = self.limit
            await asyncio.sleep(max(0, start + before - 24 - loop.time()))
            self.extend(timer, start, loop.time())
            if self.limit == before:
                self.log("status", "近期没有检测到进展，本轮即将到达时限")
                return

    def extend(self, timer, start, at):
        if self.ceiling <= self.limit or at >= start + self.limit or timer.expired():
            return
        if self.last is not None and self.last >= start + self.limit - 144:
            self.limit = min(self.ceiling, self.limit + 480)
            timer.reschedule(start + self.limit)
            self.log("status", f"近期仍有有效进展，已延长到 {self.limit} 秒")
            self.log(
                "budget",
                f"{self.actor} {self.limit} {round(at - start)}",
            )

    @asynccontextmanager
    async def running(self):
        start = asyncio.get_running_loop().time()
        timer = asyncio.timeout_at(start + self.limit)
        self.log("budget", f"{self.actor} {self.limit} 0")
        watchdog = asyncio.create_task(self.watch(timer, start))
        try:
            async with timer:
                yield
        except TimeoutError as exc:
            if not timer.expired():
                raise
            raise ExecutionLimit(f"{self.actor} 单轮执行", self.limit) from exc
        finally:
            watchdog.cancel()
            with suppress(asyncio.CancelledError):
                await watchdog
            self.log("budget", f"{self.actor} 0 0")
