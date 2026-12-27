"""Create per-project, content-addressed dependency sets from declarative inputs only."""

import asyncio
import base64
import hashlib
import json
import re
import sys
import tomllib
from pathlib import Path

from .config import settings
from .snapshots import RunError

ABI = "alpine-x64-node22-py314-pip25.3-v1"
HELPER = Path(__file__).resolve().parents[2] / "sandbox" / "cache.py"
FOLDER = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]{0,90}")
PACKAGE = r"(?:@[a-zA-Z0-9_.-]+/)?[a-zA-Z0-9_][a-zA-Z0-9._-]*"
NPM_VERSION = r"[a-zA-Z0-9.*~^><=+| -]{1,120}"
PY_NAME = r"[a-zA-Z0-9][a-zA-Z0-9._-]*"
PY_SPEC = rf"{PY_NAME}(?:\[{PY_NAME}(?:,{PY_NAME})*\])?(?:(?:==|>=|<=|~=|!=|>|<)[A-Za-z0-9*_.+!-]+,?)*"


def read(files, path):
    try:
        return base64.b64decode(files[path], validate=True).decode("utf-8-sig")
    except (ValueError, UnicodeError) as exc:
        raise RunError("依赖文件不是有效 UTF-8 · " + path) from exc


def obj(files, path):
    try:
        value = json.loads(read(files, path))
        if isinstance(value, dict):
            return value
    except (ValueError, RecursionError):
        pass
    raise RunError("依赖文件格式无效 · " + path)


def npm_plan(files, prefix):
    package = obj(files, prefix + "package.json")
    if package.get("workspaces"):
        raise RunError("暂不支持 npm workspaces，请使用独立项目清单")
    manifest = {"name": "studio", "private": True}
    for field in (
        "dependencies",
        "devDependencies",
        "optionalDependencies",
        "peerDependencies",
    ):
        deps = package.get(field, {})
        if not isinstance(deps, dict):
            raise RunError("npm 依赖格式无效")
        if not deps:
            continue
        for name, version in deps.items():
            if (
                not re.fullmatch(PACKAGE, name)
                or len(name) > 214
                or name in ("__proto__", "constructor", "node_modules")
                or not isinstance(version, str)
                or not re.fullmatch(NPM_VERSION, version)
            ):
                raise RunError(
                    "仅支持 npm 公共包名与版本范围，不支持 Git、URL 或本地依赖"
                )
        manifest[field] = deps
    if len(manifest) == 2:
        return None
    lock = None
    path = prefix + "package-lock.json"
    if path in files:
        data = obj(files, path)
        packages = data.get("packages")
        if (
            data.get("lockfileVersion") not in (2, 3)
            or not isinstance(packages, dict)
            or "" not in packages
            or len(packages) > 1800
        ):
            raise RunError("需要 npm v2/v3 锁文件，最多 1800 个包")
        for location, meta in packages.items():
            if not location:
                continue
            if (
                not isinstance(meta, dict)
                or meta.get("link")
                or len(location) > 512
                or ".." in location
                or not re.fullmatch(
                    rf"(?:node_modules/{PACKAGE}/)*node_modules/{PACKAGE}", location
                )
            ):
                raise RunError("npm 锁文件包含非法路径或本地链接")
            url = meta.get("resolved", "")
            if not isinstance(url, str) or not re.fullmatch(
                rf"https://registry\.(?:npmjs\.org|npmmirror\.com)/{PACKAGE}/-/[A-Za-z0-9._+-]+\.tgz",
                url,
            ):
                raise RunError("锁文件只能引用 npm 官方包或可映射到官方源的镜像包")
            if not re.fullmatch(
                r"sha(?:512|384|256)-[A-Za-z0-9+/]+=*", str(meta.get("integrity", ""))
            ):
                raise RunError("锁文件缺少可信的包完整性摘要")
            meta["resolved"] = url.replace(
                "registry.npmmirror.com", "registry.npmjs.org"
            )
        lock = {"lockfileVersion": 3, "packages": packages}
    return {"folder": prefix.rstrip("/") or ".", "manifest": manifest, "lock": lock}


def plan(files, scope):
    nodes = []
    requirements = set()

    def requirement(line, path):
        if not isinstance(line, str):
            raise RunError("无效的依赖格式 · " + path)
        value = re.sub(r"\s*([\[\],<>=!~])\s*", r"\1", line.strip())
        if len(value) > 240 or not re.fullmatch(PY_SPEC, value):
            raise RunError("仅支持标准 PyPI 包名和版本约束 · " + path)
        requirements.add(value)

    for path in sorted(files):
        parts = path.split("/")
        if len(parts) > 2 or (len(parts) == 2 and not FOLDER.fullmatch(parts[0])):
            continue
        prefix = path.removesuffix(parts[-1])
        if parts[-1] == "package.json":
            item = npm_plan(files, prefix)
            if item:
                nodes.append(item)
        if parts[-1] == "pyproject.toml" and prefix + "requirements.txt" not in files:
            try:
                metadata = tomllib.loads(read(files, path))
                project = metadata.get("project", {})
                deps = project.get("dependencies", [])
                if not isinstance(deps, list):
                    raise TypeError
                for entry in deps:
                    requirement(entry, path)
                for group in ("test", "dev"):
                    for fields in (
                        project.get("optional-dependencies", {}),
                        metadata.get("dependency-groups", {}),
                    ):
                        extras = fields.get(group, [])
                        if not isinstance(extras, list):
                            raise TypeError
                        for extra in extras:
                            requirement(extra, path)
            except (ValueError, TypeError, AttributeError, RecursionError) as exc:
                raise RunError("pyproject.toml 依赖格式无效 · " + path) from exc
        if parts[-1] in (
            "requirements.txt",
            "requirements-dev.txt",
            "requirements-test.txt",
        ):
            for line in read(files, path).splitlines():
                line = line.partition("#")[0].strip()
                if not line:
                    continue
                if (
                    line in ("-r requirements.txt", "-r ./requirements.txt")
                    and prefix + "requirements.txt" in files
                ):
                    continue
                requirement(line, path)
    if not nodes and not requirements:
        return None
    if len(nodes) > 4 or len(requirements) > 150:
        raise RunError("依赖清单超过 4 个 npm 项目或 150 项 Python 依赖")
    data = {
        "version": ABI,
        "scope": scope,
        "npm": nodes,
        "python": sorted(requirements),
    }
    raw = json.dumps(data, separators=(",", ":"), sort_keys=True).encode("ascii")
    if len(raw) > 4 * 1024**2 - 2:
        raise RunError("依赖清单超过 4 MiB")
    return raw, [item["folder"] for item in nodes], bool(requirements)


async def prepare(raw, host):
    mode = settings.studio_runtime or "docker"
    if host:
        command = [*host, "python3", "agentstudio/cache.py", mode]
    elif mode == "rootless":
        folder = settings.studio_rootless_dir
        if not folder or not folder.is_absolute():
            raise RunError("请设置本地 gVisor 目录 STUDIO_ROOTLESS_DIR")
        command = [sys.executable, str(folder / "cache.py"), mode]
    else:
        command = [sys.executable, str(HELPER), mode, "--local"]
    proc = await asyncio.create_subprocess_exec(
        *command,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        async with asyncio.timeout(310):
            stdout, _ = await proc.communicate(raw + b"\n")
        info = json.loads(stdout)
        if "error" in info:
            raise RunError("依赖准备失败 · " + str(info["error"])[:320])
        if (
            info["key"] != hashlib.sha256(raw).hexdigest()
            or proc.returncode
            or not isinstance(info["path"], str)
            or any(c in info["path"] for c in ",\r\n")
            or (
                host
                and not re.fullmatch(
                    r"/[a-zA-Z0-9_./-]+/agentstudio/env-cache/[0-9a-f]{64}",
                    info["path"],
                )
            )
        ):
            raise ValueError
        return info
    except (ValueError, KeyError, TypeError, TimeoutError) as exc:
        raise RunError("依赖缓存服务不可用，请检查构建器和运行环境") from exc
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()


class Environment:
    def __init__(self, scope, report, emit):
        self.scope = scope
        self.report = report
        self.emit = emit
        self.layers = {}
        self.lock = asyncio.Lock()

    async def resolve(self, files, host):
        selection = plan(files, self.scope)
        if selection is None:
            self.report.pop("environment", None)
            return None
        raw, folders, python = selection
        key = hashlib.sha256(raw).hexdigest()
        async with self.lock:
            if key in self.layers:
                self.report["environment"] = self.layers[key]["meta"]
                return self.layers[key]
            if len(self.layers) >= 4:
                raise RunError("任务产生了过多不同的依赖环境")
            meta = {
                "id": key[:12],
                "node": folders,
                "python": python,
                "state": "preparing",
            }
            self.report.update(state="preparing", steps=[], environment=meta)
            self.emit("environment", "解析依赖并准备隔离环境 · " + key[:12])
            try:
                info = await prepare(raw, host)
            except RunError:
                self.report["state"] = meta["state"] = "failed"
                raise
            info.update(node=folders, python=python, meta=meta)
            self.layers[key] = info
            meta.update(
                state="ready",
                size=info["size"],
                hit=info["hit"],
                requests=info["requests"],
            )
            self.report["state"] = "ready"
            self.emit(
                "environment",
                ("命中项目缓存" if info["hit"] else "依赖环境已构建")
                + f" · {key[:12]} · {info['size'] / 1024**2:.1f} MiB",
            )
            return info
