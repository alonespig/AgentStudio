"""Credential-free Docker transport. The host accepts no URL, command or mount from a job."""

import asyncio
import base64
import json
import re
import sys
from contextlib import suppress
from uuid import uuid4

import httpx

from .checks import check_project
from .config import settings
from .environments import Environment
from .fixture import response_events
from .limits import HARNESS_SECONDS
from .snapshots import RunError, b64, load_skills, source, validate_files

IMAGE = "agentstudio-sandbox:0.180.0-team1"
HARNESS_OUTPUT_TOKENS = 65_536
ENDPOINTS = {
    "openai": "https://api.openai.com/v1/responses",
    "deepseek": "https://api.deepseek.com/responses",
}
BODY_FIELDS = {
    "model",
    "instructions",
    "input",
    "tools",
    "tool_choice",
    "parallel_tool_calls",
    "reasoning",
    "text",
    "max_output_tokens",
    "include",
    "temperature",
    "top_p",
    "truncation",
}


def messages_body(request, allowed):
    """The guest may choose a verified model, never a URL, credential or hosted tool."""
    if not isinstance(request, dict) or request.get("model") not in allowed:
        raise RunError("Harness 请求的模型未获授权")
    fields = (
        "model",
        "messages",
        "system",
        "max_tokens",
        "thinking",
        "output_config",
        "temperature",
        "stop_sequences",
        "tools",
    )
    body = {k: request[k] for k in fields if k in request}
    if not isinstance(body.get("messages"), list) or not isinstance(
        body.get("tools", []), list
    ):
        raise RunError("Harness 消息格式无效")
    for tool in body.get("tools", []):
        if not isinstance(tool, dict) or "type" in tool or "input_schema" not in tool:
            raise RunError("Harness 仅允许本地工具")
    # Honor smaller context-aware caps from DSH, never allow a guest to raise ours.
    requested = body.get("max_tokens", HARNESS_OUTPUT_TOKENS)
    if type(requested) is not int or requested < 1:
        raise RunError("Harness 单次输出额度无效")
    body.update(stream=True, max_tokens=min(requested, HARNESS_OUTPUT_TOKENS))
    return body


def check_request_budget(number, harness):
    limit = 120 if harness else 40
    if number > limit:
        raise RunError(
            f"单轮已达 {limit} 次模型请求上限，请缩小任务或从已保存的改动继续"
        )


async def model_chunks(vendor, model, request, key, number, *, members=None):
    if members:
        if vendor != "deepseek" or not key:
            raise RunError("需要有效的 DeepSeek 连接")
        body = messages_body(request, [model, *members])
        async for part in upstream(
            "https://api.deepseek.com/anthropic/v1/messages",
            body,
            key,
            {
                "anthropic-version": "2023-06-01",
                "anthropic-beta": "mid-conversation-tool-changes-2026-07-01",
            },
        ):
            yield part
        return
    if vendor == "fixture":
        for part in response_events(number, request, model):
            yield part
        return
    if vendor not in ENDPOINTS or not key or request.get("model") != model:
        raise RunError("请求的供应商或模型未获授权")
    body = {k: v for k, v in request.items() if k in BODY_FIELDS}
    body.update(stream=True, store=False)
    # No hosted tools, remote MCP or network destinations delegated by the sandbox.
    body["tools"] = [
        t
        for t in body.get("tools", [])
        if t.get("type") in ("function", "custom", "namespace")
    ]
    async for part in upstream(ENDPOINTS[vendor], body, key, {}):
        yield part


async def upstream(endpoint, body, key, headers):
    try:
        async with (
            httpx.AsyncClient(
                trust_env=False, timeout=90, follow_redirects=False
            ) as client,
            client.stream(
                "POST",
                endpoint,
                json=body,
                headers={
                    "Authorization": "Bearer " + key,
                    "Accept": "text/event-stream",
                    **headers,
                },
            ) as response,
        ):
            if response.status_code != 200:
                raise RunError(
                    f"模型请求失败（HTTP {response.status_code}），请核对密钥、模型和调用权限"
                )
            async for chunk in response.aiter_bytes():
                yield chunk
    except httpx.TimeoutException as exc:
        from .limits import ExecutionLimit

        raise ExecutionLimit(
            "模型连接" if isinstance(exc, httpx.ConnectTimeout) else "等待模型数据", 90
        ) from exc
    except httpx.HTTPError as exc:
        raise RunError("模型连接中断，请检查服务商状态") from exc


def host_cli():
    # All remote shell arguments must be server-owned constants or restricted identifiers.
    target = settings.studio_ssh
    if not target:
        return []
    if not re.fullmatch(
        r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*@[a-zA-Z0-9][a-zA-Z0-9.-]*", target
    ):
        raise RunError("执行主机配置无效")
    return [
        "ssh",
        "-T",
        "-o",
        "BatchMode=yes",
        "-o",
        "ConnectTimeout=8",
        "-o",
        "StrictHostKeyChecking=yes",
        "-o",
        "ServerAliveInterval=15",
        "-o",
        "ServerAliveCountMax=3",
        target,
    ]


def rootless_command():
    if settings.studio_ssh:
        return ["python3", "agentstudio/rootless.py"]
    folder = settings.studio_rootless_dir
    if not folder or not folder.is_absolute():
        raise RunError("请设置本地 gVisor 目录 STUDIO_ROOTLESS_DIR")
    return [sys.executable, str(folder / "rootless.py")]


async def stop_container(name):
    proc = await asyncio.create_subprocess_exec(
        *host_cli(),
        *(
            [*rootless_command(), "stop"]
            if settings.studio_runtime == "rootless"
            else ["docker", "rm", "-f"]
        ),
        name,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        await asyncio.wait_for(proc.wait(), timeout=12)
    except TimeoutError:
        proc.kill()
        await proc.wait()


class Sandbox:
    def __init__(self, run_id, emit, environment=None):
        self.harness_event = None
        self.model_progress = None
        self.steering = None
        self.checkpoint = None
        self.environment = environment
        self.run_id = run_id
        self.emit = emit

    async def prepare(self, files):
        if self.environment:
            return await self.environment.resolve(files, host_cli())
        return None

    async def run(self, job, vendor="", key=""):
        if (
            settings.studio_runtime not in ("", "runsc", "rootless")
            or not str(self.run_id).isdecimal()
        ):
            raise RunError("运行时配置无效")
        layer = (
            await self.prepare(job["files"])
            if job["kind"] in ("run", "project-check", "preview", "ide")
            and job.get("tool") not in ("compile", "ruff", "syntax", "manifest")
            else None
        )
        if layer:
            job = {**job, "layer": {"node": layer["node"], "python": layer["python"]}}
        harness = job.get("engine") == "dsh" and job["kind"] == "run"
        if harness:
            job = {
                **job,
                "max_tokens": HARNESS_OUTPUT_TOKENS,
                "hard_timeout": HARNESS_SECONDS + 40,
            }
        name = "agentstudio-" + uuid4().hex
        command = (
            [
                *rootless_command(),
                "harness" if harness else "run",
                name,
                *([layer["key"]] if layer else []),
            ]
            if settings.studio_runtime == "rootless"
            else [
                "docker",
                "run",
                "--rm",
                *(["--runtime=runsc"] if settings.studio_runtime == "runsc" else []),
                "-i",
                "--name",
                name,
                "--pull=never",
                "--label",
                f"agentstudio.run={self.run_id}",
                "--network=none",
                "--read-only",
                "--cap-drop=ALL",
                "--security-opt=no-new-privileges",
                "--user",
                "1000:1000",
                "--cpus=2",
                "--memory=1g",
                "--memory-swap=1g",
                "--pids-limit=160",
                "--tmpfs",
                "/work:rw,nosuid,nodev,uid=1000,gid=1000,size="
                + ("450m" if layer else "192m"),
                *(
                    [
                        "--mount",
                        "type=bind,source="
                        + layer["path"]
                        + ",target=/opt/environment,readonly",
                    ]
                    if layer
                    else []
                ),
                "--tmpfs",
                "/tmp:rw,nosuid,nodev,uid=1000,gid=1000,size=128m",
                "--log-driver=none",
                IMAGE,
            ]
        )
        process = await asyncio.create_subprocess_exec(
            *host_cli(),
            *command,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            limit=20 * 1024 * 1024,
        )

        async def write(data):
            process.stdin.write(json.dumps(data, ensure_ascii=False).encode() + b"\n")
            await process.stdin.drain()

        slots = asyncio.Semaphore(3)

        async def relay(request_id, body, number):
            options = {"members": job["members"]} if harness else {}
            async with slots:
                async for chunk in model_chunks(
                    vendor, job["model"], body, key, number, **options
                ):
                    if (
                        harness
                        and self.model_progress
                        and b"content_block_delta" in chunk
                    ):
                        self.model_progress()
                    await write({"kind": "chunk", "id": request_id, "data": b64(chunk)})
                await write({"kind": "chunk", "id": request_id, "done": True})

        # Drain tool and token notifications even while an upstream SSE response is open.
        async def steer():
            while True:
                item = await self.steering.get()
                if job["kind"] == "ide":
                    await write({"kind": "control", "control": item})
                else:
                    await write({"kind": "steer", **turn, "text": item})

        listener = None
        outgoing = {}
        reading = None
        turn = None
        calls = 0
        total = 0
        try:
            await write(job)
            while True:
                reading = asyncio.create_task(process.stdout.readline())
                while outgoing:
                    await asyncio.wait(
                        {reading, *outgoing.values()},
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    for rid, task in list(outgoing.items()):
                        if task.done():
                            del outgoing[rid]
                            task.result()
                    if reading.done():
                        break
                raw = await reading
                if not raw:
                    break
                total += len(raw)
                if total > 96 * 1024 * 1024:
                    raise RunError("沙箱输出超过上限")
                msg = json.loads(raw)
                kind = msg["kind"]
                if kind == "model" and job["kind"] == "run":
                    calls += 1
                    # Bound the queue before allocating work, independently of team size.
                    check_request_budget(calls, harness)
                    body = json.loads(base64.b64decode(msg["body"], validate=True))
                    if harness:
                        messages_body(body, [job["model"], *job["members"]])
                    self.emit(
                        "status",
                        f"第 {calls} 轮 · "
                        + (
                            "离线模拟模型响应" if vendor == "fixture" else body["model"]
                        ),
                    )
                    rid = msg["id"]
                    if (
                        type(rid) is not int
                        or rid in outgoing
                        or (not harness and outgoing)
                    ):
                        raise RunError("重复或超额的并行模型请求")
                    if job.get("tools") is False:
                        body.update(tools=[], tool_choice="none")
                    outgoing[rid] = asyncio.create_task(relay(rid, body, calls))
                elif kind == "harness" and harness and self.harness_event:
                    self.harness_event(msg)
                elif (
                    kind == "checkpoint" and job.get("checkpoints") and self.checkpoint
                ):
                    self.checkpoint(msg.get("edits"))
                elif kind == "frame" and job["kind"] == "ide":
                    self.emit(kind, msg["image"])
                elif kind == "started":
                    turn = {"thread": msg["thread"], "turn": msg["turn"]}
                    if self.steering is not None and listener is None:
                        listener = asyncio.create_task(steer())
                elif (
                    kind
                    == {
                        "run": "snapshot",
                        "diff": "diff",
                        "apply": "applied",
                        "check": "check",
                        "project-check": "checked",
                        "preview": "preview",
                        "ide": "closed",
                        "merge": "merge",
                    }[job["kind"]]
                ):
                    if outgoing:
                        raise RunError("模型尚未完成，拒绝提前保存工作区")
                    return msg
                elif kind == "error":
                    raise RunError(
                        (
                            "Harness 执行中断："
                            if harness
                            else "Codex / Docker 执行中断："
                        )
                        + str(msg["message"])[:380]
                    )
                elif kind in (
                    "status",
                    "skill",
                    "command",
                    "output",
                    "edit",
                    "exit",
                    "text",
                    "warning",
                    "usage",
                    "summary",
                ):
                    self.emit(kind, str(msg["message"])[:8192])
            if process.returncode == 124:
                from .limits import ExecutionLimit

                raise ExecutionLimit(
                    "沙箱进程", job["hard_timeout"] if harness else 640
                )
            if settings.studio_ssh:
                raise RunError("远程沙箱未返回结果，请检查虚拟机、SSH 和隔离运行时")
            raise RunError("沙箱提前退出，请检查 Docker、镜像与资源限制")
        except asyncio.CancelledError:
            if turn:
                with suppress(OSError, TimeoutError):
                    await asyncio.wait_for(write({"kind": "interrupt", **turn}), 0.5)
            raise
        finally:
            tasks = [t for t in (reading, *outgoing.values(), listener) if t]
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            process.stdin.close()
            try:
                await asyncio.wait_for(process.communicate(), timeout=2)
            except (TimeoutError, OSError):
                await stop_container(name)
                if process.returncode is None:
                    process.kill()
                    await process.wait()


async def execute(
    run_id, vendor, model, prompt, repo, skills, key, emit, report=None, scope=None
):
    report = report if report is not None else {}
    box = Sandbox(
        run_id, emit, Environment(scope or [run_id], report, emit) if repo else None
    )
    emit("status", "准备只读输入与技能包")
    files = (
        await source(repo, scope[0] if scope else None)
        if (repo or {}).get("private")
        else await source(repo)
    )
    from .library import worker_bundle

    bundle = (
        worker_bundle(scope[0], skills) if scope and skills else load_skills(skills)
    )
    if not repo:
        baseline = await box.run({"kind": "check", "files": files})
        if baseline["passed"]:
            raise RunError("样例基线应当未通过测试")
        emit("test", "基线测试未通过，已复现分页错误")
    emit("status", f"启动断网沙箱 · {len(files)} 个文件 · {len(skills)} 项技能")
    result = await box.run(
        {
            "kind": "run",
            "files": files,
            "skills": bundle,
            "names": list(skills),
            "prompt": prompt,
            "model": model,
        },
        vendor,
        key,
    )
    after = validate_files(result["files"])
    return await finalize(box, files, after, repo, emit, report)


async def compare(box, files, after):
    changes = await box.run({"kind": "diff", "before": files, "after": after})
    if len(changes["diff"].encode()) > 2 * 1024 * 1024:
        raise RunError("补丁超过 2 MiB")
    return changes


async def finalize(box, files, after, repo, emit, report=None):
    emit("status", "在新容器中从原始快照重建 Git 索引")
    changes = await compare(box, files, after)
    emit("diff", f"共变更 {len(changes['paths'])} 个文件")
    checked = None
    if not repo:
        try:
            check = await box.run({"kind": "check", "files": after})
            checked = check["passed"]
        except RunError:
            checked = False
        emit("test", "订单分页回归测试通过" if checked else "回归测试失败，请检查补丁")
    else:
        checked = await check_project(
            box, files, after, report if report is not None else {}, emit
        )
    return changes["diff"], changes["paths"], checked
