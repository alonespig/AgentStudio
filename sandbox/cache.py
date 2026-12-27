"""Trusted host process. Broker public registry GETs and store opaque, immutable environment layers."""

import hashlib
import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import unquote

HOME = Path(__file__).resolve().parent
MIB = 1024**2
IMAGE = "agentstudio-sandbox:0.180.0-team1"
MAX_LAYER = 140 * MIB


def registry(path):
    if not isinstance(path, str) or len(path) > 512 or not path.isascii():
        raise ValueError("registry")
    path = unquote(path)
    if ".." in path:
        raise ValueError("registry")
    if re.fullmatch(
        r"/npm/(?:@[A-Za-z0-9._-]+/)?[A-Za-z0-9._-]+(?:/-/[A-Za-z0-9.+_-]+\.tgz)?", path
    ):
        value = path[5:]
        if value.startswith("@") and "/-/" not in value:
            value = value.replace("/", "%2f")
        return "registry.npmjs.org", "/" + value
    if re.fullmatch(r"/simple/[a-z0-9][a-z0-9-]*/", path):
        return "pypi.org", path
    if re.fullmatch(
        r"/packages/[a-f0-9]{2}/[a-f0-9]{2}/[a-f0-9]{60}/[\w.+-]+\.whl(?:\.metadata)?",
        path,
        re.ASCII,
    ):
        return "files.pythonhosted.org", path
    raise ValueError("registry")


def fetch(path):
    host, target = registry(path)
    for _ in range(2):
        conn = http.client.HTTPSConnection(host, timeout=16)
        try:
            headers = {"User-Agent": "AgentStudio-dependencies/1"}
            if host == "pypi.org":
                headers["Accept"] = "text/html"
            if host == "registry.npmjs.org" and not target.endswith(".tgz"):
                headers["Accept"] = "application/vnd.npm.install-v1+json"
            conn.request("GET", target, headers=headers)
            res = conn.getresponse()
            if res.status != 200:
                return (404 if res.status == 404 else 502), b""
            body = res.read(32 * MIB + 1)
            return (200, body) if len(body) <= 32 * MIB else (413, b"")
        except (OSError, http.client.HTTPException):
            continue
        finally:
            conn.close()
    return 502, b""


def build(mode, raw, folder):
    name = "agentstudio-" + uuid.uuid4().hex
    if mode == "rootless":
        cmd = [sys.executable, str(HOME / "rootless.py"), "build", name]
    else:
        cmd = [
            "docker",
            "run",
            "--rm",
            "--name",
            name,
            "--pull=never",
            "-i",
            "--network=none",
            "--read-only",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--cpus=2",
            "--memory=1g",
            "--memory-swap=1g",
            "--user",
            "1000:1000",
            "--pids-limit=160",
            "--tmpfs",
            "/tmp:rw,nosuid,nodev,mode=1777,size=256m",
            "--tmpfs",
            "/work:rw,nosuid,nodev,mode=1777,size=450m",
            *(["--runtime=runsc"] if mode == "runsc" else []),
            "--entrypoint",
            "python3",
            IMAGE,
            "-I",
            "/opt/studio/build.py",
        ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    lock = threading.Lock()
    received = 0
    count = 0
    bad = []

    def respond(request, path):
        nonlocal received
        try:
            status, body = fetch(path)
        except ValueError:
            status, body = 403, b""
        with lock:
            received += len(body)
            if received > 360 * MIB:
                status, body = 413, b""
            if status != 200:
                bad.append(status)
            proc.stdin.write(f"{request} {status} {len(body)}\n".encode() + body)
            proc.stdin.flush()

    try:
        proc.stdin.write(raw + b"\n")
        proc.stdin.flush()
        with ThreadPoolExecutor(max_workers=8) as pool:
            while True:
                line = proc.stdout.readline(2048)
                if not line:
                    raise ValueError("依赖沙箱异常退出，请检查运行时与空间")
                msg = json.loads(line)
                if "archive" in msg:
                    break
                if "error" in msg:
                    reason = msg["detail"]
                    if bad:
                        reason += f" · 源请求 HTTP {bad[-1]}"
                    raise ValueError(f"{msg['error']} · {reason}")
                count += 1
                if count > 1300 or received > 360 * MIB:
                    raise ValueError("下载超出上限")
                pool.submit(respond, int(msg["request"]), msg["path"])
        left = int(msg["archive"])
        if not 0 < left <= MAX_LAYER:
            raise ValueError("压缩环境超过 140 MiB")
        digest = hashlib.sha256()
        with (folder / "layer.tgz").open("xb") as out:
            while left:
                chunk = proc.stdout.read(min(MIB, left))
                if not chunk:
                    raise ValueError("环境传输中断")
                out.write(chunk)
                digest.update(chunk)
                left -= len(chunk)
        if proc.wait(timeout=20) != 0:
            raise ValueError("构建未完成")
        return {
            "size": msg["archive"],
            "checksum": digest.hexdigest(),
            "requests": count,
        }
    finally:
        proc.stdin.close()
        proc.stdout.close()
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def valid(folder):
    try:
        meta = json.loads((folder / "info.json").read_text())
        file = folder / "layer.tgz"
        if file.stat().st_size != meta["size"]:
            return None
        digest = hashlib.sha256()
        with file.open("rb") as stream:
            while chunk := stream.read(MIB):
                digest.update(chunk)
        if digest.hexdigest() == meta["checksum"]:
            return meta
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def prune(store):
    total = 0
    for folder in sorted(
        store.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True
    ):
        if not re.fullmatch("[a-f0-9]{64}", folder.name) or folder.is_symlink():
            continue
        try:
            total += (folder / "layer.tgz").stat().st_size
            age = time.time() - folder.stat().st_mtime
            if age > 3600 and (age > 7 * 86400 or total > 3072 * MIB):
                shutil.rmtree(folder)
        except OSError:
            pass


def prepare(store, mode, raw):
    key = hashlib.sha256(raw).hexdigest()
    store.mkdir(parents=True, exist_ok=True)
    folder = store / key
    lock = store / (key + ".lock")
    started = time.monotonic()
    while True:
        try:
            lock.mkdir()
            break
        except FileExistsError:
            try:
                if time.time() - lock.stat().st_mtime > 900:
                    lock.rmdir()
                    continue
            except FileNotFoundError:
                continue
            if time.monotonic() - started > 290:
                raise ValueError("等待依赖环境超时")
            time.sleep(0.4)
    try:
        info = valid(folder)
        hit = bool(info)
        if not info:
            if folder.exists():
                shutil.rmtree(folder)
            stage = Path(tempfile.mkdtemp(dir=store, prefix=".building-"))
            try:
                info = build(mode, raw, stage)
                (stage / "info.json").write_text(json.dumps(info))
                stage.chmod(0o755)
                for file in stage.iterdir():
                    file.chmod(0o444 if os.name != "nt" else 0o644)
                stage.rename(folder)
            finally:
                if stage.exists():
                    shutil.rmtree(stage)
        os.utime(folder, None)
        try:
            prune(store)
        except OSError:
            pass
        return {
            "key": key,
            "path": str(folder),
            "hit": hit,
            "size": info["size"],
            "requests": 0 if hit else info["requests"],
        }
    finally:
        lock.rmdir()


if __name__ == "__main__":
    mode = sys.argv[1]
    os.umask(0o077)
    store = (
        HOME.parent / ".local" / "env-cache"
        if "--local" in sys.argv
        else HOME / "env-cache"
    )
    try:
        raw = sys.stdin.buffer.readline(4 * MIB + 1).rstrip(b"\r\n")
        if not raw or len(raw) > 4 * MIB or mode not in ("docker", "runsc", "rootless"):
            raise ValueError("无效的环境请求")
        result = prepare(store, mode, raw)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        result = {"error": str(exc)[:360]}
    print(json.dumps(result))
