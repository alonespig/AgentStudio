"""Runs in a disposable, networkless guest. Only registry GETs cross the stdio bridge."""

import json
import os
import queue
import shutil
import subprocess
import sys
import tarfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

pending = {}
guard = threading.Lock()
root = Path("/work/layer")


def message(**value):
    print(json.dumps(value), flush=True)


def replies():
    while line := sys.stdin.buffer.readline():
        request, status, length = map(int, line.split())
        body = sys.stdin.buffer.read(length)
        with guard:
            if request in pending:
                pending[request].put((status, body))


class Registry(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        request = id(self)
        answer = queue.SimpleQueue()
        with guard:
            pending[request] = answer
            message(request=request, path=self.path)
        try:
            status, body = answer.get(timeout=60)
        finally:
            with guard:
                pending.pop(request, None)
        content = "application/octet-stream"
        if self.path.startswith("/simple/"):
            content = "text/html; charset=UTF-8"
            body = body.replace(
                b"https://files.pythonhosted.org/", origin.encode() + b"/"
            )
        elif self.path.startswith("/npm/") and not self.path.endswith(".tgz"):
            content = "application/json"
            body = body.replace(
                b"https://registry.npmjs.org/", origin.encode() + b"/npm/"
            )
        self.send_response(status)
        self.send_header("Content-Type", content)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def install(cmd, folder, tool):
    env = {
        "PATH": os.environ["PATH"],
        "HOME": "/tmp/home",
        "LANG": "C.UTF-8",
        "CI": "true",
        "PYTHONDONTWRITEBYTECODE": "1",
        "npm_config_cache": "/tmp/npm",
        "PYTHONPATH": "/opt/studio/pip-25.3-py3-none-any.whl",
    }
    proc = subprocess.run(
        cmd,
        check=False,
        cwd=folder,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=200,
    )
    if proc.returncode:
        lines = proc.stdout.decode(errors="replace").splitlines()
        hint = next(
            (line for line in lines if "ERROR:" in line or "npm error" in line.lower()),
            "依赖不兼容",
        )
        message(error=tool, detail=hint[:220])
        os._exit(1)


def prepare(spec):
    root.mkdir()
    Path("/tmp/home").mkdir()
    for i, item in enumerate(spec["npm"]):
        folder = root / f"node{i}"
        folder.mkdir()
        pkg = folder / "package.json"
        pkg.write_text(json.dumps(item["manifest"]))
        lock = folder / "package-lock.json"
        if item["lock"]:
            lock.write_text(
                json.dumps(item["lock"]).replace(
                    "https://registry.npmjs.org/", origin + "/npm/"
                )
            )
        install(
            [
                "npm",
                "ci" if item["lock"] else "install",
                "--ignore-scripts",
                "--no-audit",
                "--no-fund",
                "--no-update-notifier",
                "--registry",
                origin + "/npm/",
                "--replace-registry-host=never",
                "--fetch-retries=1",
                "--fetch-retry-mintimeout=1000",
                "--include=dev",
            ],
            folder,
            "npm",
        )
        pkg.unlink()
        lock.unlink(missing_ok=True)
        (folder / "node_modules").mkdir(exist_ok=True)
        shutil.rmtree("/tmp/npm", ignore_errors=True)
    if spec["python"]:
        file = Path("/tmp/requirements.txt")
        file.write_text("\n".join(spec["python"]))
        install(
            [
                "python3",
                "-m",
                "pip",
                "--disable-pip-version-check",
                "--no-input",
                "install",
                "--index-url",
                origin + "/simple/",
                "--trusted-host",
                "127.0.0.1",
                "--no-cache-dir",
                "--no-compile",
                "--only-binary=:all:",
                "--target",
                str(root / "python"),
                "-r",
                str(file),
            ],
            "/tmp",
            "PyPI",
        )
    size = count = 0
    out = Path("/work/layer.tgz")
    with tarfile.open(out, "w:gz", compresslevel=1) as archive:
        for path in root.rglob("*"):
            count += 1
            if path.is_symlink():
                if not path.resolve().is_relative_to(root):
                    raise ValueError("unsafe link")
            elif path.is_file():
                size += path.stat().st_size
            elif not path.is_dir():
                raise ValueError("unsupported entry")
            if size > 300 * 1024**2 or count > 60000:
                raise ValueError("layer too large")
            archive.add(path, arcname=str(path.relative_to(root)), recursive=False)
    message(archive=out.stat().st_size, unpacked=size)
    with out.open("rb") as stream:
        shutil.copyfileobj(stream, sys.stdout.buffer)
    sys.stdout.buffer.flush()


if __name__ == "__main__":
    config = json.loads(sys.stdin.buffer.readline())
    server = ThreadingHTTPServer(("127.0.0.1", 0), Registry)
    origin = f"http://127.0.0.1:{server.server_port}"
    threading.Thread(target=replies, daemon=True).start()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        prepare(config)
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        message(error="环境构建", detail=str(exc)[:160])
        os._exit(1)
    os._exit(0)
