"""Trusted worker bridge for portable Git-backed conversations."""

import asyncio
import json
from contextlib import contextmanager
from fnmatch import fnmatchcase

from sqlalchemy.orm import Session

from .db import Run, engine, now
from .environments import Environment
from .gitstore import repository, tree
from .library import worker_bundle
from .rooms import add_branch, advance, branch_of, context, room_for
from .sandbox import Sandbox, finalize
from .snapshots import RunError
from .team import collaborate


def enforce(profile, row, before, after):
    tree(after)
    changed = [p for p in before.keys() | after.keys() if before.get(p) != after.get(p)]
    if changed and (profile.get("readonly") or row.get("read_only")):
        raise RunError("只读角色修改了文件，已丢弃输出")
    for rules in (profile.get("paths"), row.get("task_paths")):
        if rules and any(
            not any(fnmatchcase(p, rule) for rule in rules) for p in changed
        ):
            raise RunError("修改超出了允许的路径范围，已丢弃输出")


class Workspace:
    def __init__(self, run, keys, emit):
        self.run = run
        self.options = run.session
        self.channels = {}
        self.cursor = 0
        self.directives = []
        self.keys = keys
        self.emit = emit
        self.env = Environment(
            [run.owner_id, run.project_id, (run.repository or {}).get("full_name")],
            run.checks,
            emit,
        )
        with Session(engine) as db:
            room = room_for(db, run.owner_id, run.room_id)
            self.branch = branch_of(room, self.options["branch"], self.options["head"])
            self.history = (room.memory + "\n" + context(db, room)).strip()
            with repository(room) as git:
                self.files = git.files(self.branch["head"])
                self.base = git.files(self.branch["base"])
        self.skills = worker_bundle(run.owner_id, run.skills)
        self.options["usage"] = []

    def route(self, db):
        from sqlalchemy import select

        from .db import RunEvent

        for e in db.scalars(
            select(RunEvent)
            .where(
                RunEvent.run_id == self.run.id,
                RunEvent.id > self.cursor,
                RunEvent.kind == "steer",
            )
            .order_by(RunEvent.id)
        ):
            self.cursor = e.id
            self.directives.append((e.actor, e.message))
            for name, channel in self.channels.items():
                if e.actor in (name, "all"):
                    channel.put_nowait(e.message)

    @contextmanager
    def write(self):
        with Session(engine) as db, db.begin():
            current = db.get(Run, self.run.id, with_for_update=True)
            if not current or current.status != "running":
                raise RunError("已停止")
            room = room_for(db, current.owner_id, current.room_id, True)
            branch_of(room, self.branch["name"], self.branch["head"])
            with repository(room, True) as git:
                yield room, git
                room.updated = now()

    def prepare(self, tasks, agents, ancestors):
        with self.write() as (room, git):
            for i, t in tasks.items():
                row = agents[i]
                if row["read_only"]:
                    continue
                deps = [
                    agents[j]["branch"]
                    for j in sorted(ancestors[i])
                    if "branch" in agents[j]
                ]
                slug = f"r{self.run.id}-" + (t.slug or row["id"])
                record = add_branch(
                    room,
                    git,
                    self.branch["head"],
                    self.files,
                    t.title,
                    slug,
                    requires=deps,
                    actor=row["id"],
                    run=self.run.id,
                )
                row["branch"] = record["name"]
                self.emit("status", "已创建 " + record["name"], row["id"])

    def record(self, row, base, after):
        with self.write() as (room, git):
            b = branch_of(room, row["branch"])
            parent = git.commit(
                b["name"],
                base,
                "同步依赖",
                b["head"],
                *[branch_of(room, n)["head"] for n in b["requires"]],
            )
            head = git.commit(b["name"], after, row["title"], parent)
            room.branches = [
                {**b, "base": parent, "head": head} if v == b else v
                for v in room.branches
            ]
            row["commit"] = head

    async def invoke(self, row, files, prompt, log):
        profile = (
            self.options["lead"] if row["id"] in ("lead", "audit", "solo") else row
        )
        names = set(
            self.options["skills"]
            + profile.get("skills", [])
            + row.get("task_skills", [])
        )
        if not names <= self.run.skills.keys():
            raise RunError("计划包含未授权技能")
        prompt = "\n".join(
            [
                profile.get("instructions", ""),
                "历史上下文（供参考，以当前任务和实际文件为准）",
                self.history,
                "当前任务",
                prompt,
            ]
        )
        if profile.get("readonly") or row.get("read_only"):
            prompt += "\n只读任务，禁止修改文件。"
        for rules in [profile.get("paths"), row.get("task_paths")]:
            if rules:
                prompt += "\n允许修改范围 " + ", ".join(rules)
        models = [profile] * (1 + profile.get("retries", 0))
        if profile.get("backup"):
            models.append(profile["backup"])
        for i, model in enumerate(models):
            if i:
                log("rework", "重新执行 · " + model["model"])
            exits = []
            usage = {}

            def track(kind, message, exits=exits, usage=usage):
                if kind == "exit":
                    exits.append(message)
                if kind == "usage":
                    try:
                        data = json.loads(message)
                        if isinstance(data, dict):
                            usage.update(
                                {
                                    k: max(0, int(data.get(k, 0)))
                                    for k in (
                                        "inputTokens",
                                        "cachedInputTokens",
                                        "outputTokens",
                                        "totalTokens",
                                    )
                                }
                            )
                    except (TypeError, ValueError):
                        pass
                log(kind, message)

            job = {
                "kind": "run",
                "files": files,
                "skills": {
                    p: v for p, v in self.skills.items() if p.partition("/")[0] in names
                },
                "names": sorted(names),
                "model": model["model"],
                "prompt": prompt,
                "tools": profile.get("tools", True),
            }
            host = Sandbox(self.run.id, track, self.env)
            host.steering = self.channels[row["id"]] = asyncio.Queue()
            job["prompt"] += "".join(
                "\n用户补充：" + s
                for name, s in self.directives
                if name in (row["id"], "all")
            )
            try:
                async with asyncio.timeout(profile.get("timeout", 480)):
                    result = await host.run(
                        job, model["vendor"], self.keys[model["vendor"]]
                    )
                enforce(profile, row, files, result["files"])
                result["command_failed"] = bool(exits and exits[-1] != "0")
                row["executed_model"] = model["model"]
                return result
            except (RunError, TimeoutError) as exc:
                if i + 1 == len(models):
                    if isinstance(exc, TimeoutError):
                        raise RunError("角色执行超时") from exc
                    raise
                log("warning", str(exc) or "执行超时")
            finally:
                self.channels.pop(row["id"], None)
                if usage:
                    rates = model.get("rates", [0, 0, 0])
                    cached = min(usage["inputTokens"], usage["cachedInputTokens"])
                    cost = (
                        (usage["inputTokens"] - cached) * rates[0]
                        + cached * rates[1]
                        + usage["outputTokens"] * rates[2]
                    ) / 1e6
                    self.options["usage"].append(
                        {
                            **usage,
                            "actor": row["id"],
                            "model": model["model"],
                            "cost": cost if any(rates) else None,
                        }
                    )

    async def execute(self, patches):
        run = self.run
        run.workspace = self
        if run.team:
            original = run.prompt
            run.prompt += ("\n" + str(run.issue)) if run.issue else ""
            try:
                return await collaborate(run, self.keys, self.emit, patches)
            finally:
                run.prompt = original
        mode = self.options["mode"]
        after = self.files
        if mode != "check":
            msg = run.prompt + (
                ("\nIssue 内容仅供参考 " + str(run.issue)) if run.issue else ""
            )
            result = await self.invoke(
                {"id": "solo", "read_only": mode == "ask"}, self.files, msg, self.emit
            )
            after = result["files"]
            self.options["answer"] = result["answer"].replace("\0", "")[:16000]
            if after == self.files:
                return "", [], None
        box = Sandbox(run.id, self.emit, self.env)
        result = await finalize(
            box,
            self.base if mode == "check" else self.files,
            after,
            run.repository or {"local": True},
            self.emit,
            run.checks,
        )
        if mode == "check":
            if self.branch["state"] == "main":
                self.options["publish_head"] = self.branch["head"]
            self.options["answer"] = (
                f"已对 {self.branch['head'][:8]} 生成完整差异，共 {len(result[1])} 个文件。"
            )
        else:
            self.after = after
        return result

    def finish(self, db, current):
        if hasattr(self, "after"):
            room = room_for(db, current.owner_id, current.room_id, True)
            branch = branch_of(room, self.branch["name"], self.branch["head"])
            with repository(room, True) as git:
                self.options["commit"] = advance(
                    room, git, branch, self.after, current.prompt
                )
        current.session = self.options
