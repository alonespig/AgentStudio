import asyncio
import importlib.util
import json
import os
from pathlib import Path

import pytest

from app import environments
from app.checks import check_project
from app.environments import Environment, plan
from app.sandbox import Sandbox
from app.snapshots import RunError, b64

spec = importlib.util.spec_from_file_location(
    "cache_host", Path(__file__).resolve().parents[2] / "sandbox" / "cache.py"
)
cache = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cache)


def project(version="19.2.0"):
    manifest = {
        "scripts": {
            "postinstall": "echo never",
            "build": "vite build",
            "test": "node check.cjs",
        },
        "dependencies": {"react": version, "react-dom": version, "vite": "7.3.0"},
    }
    return {
        "web/package.json": b64(json.dumps(manifest).encode()),
        "api/requirements.txt": b64(b"fastapi==0.121.0\nhttpx==0.28.1\n"),
    }


def test_manifest_scope_invalidation_and_minimal_input():
    files = project()
    raw, folders, python = plan(files, [1, 2])
    assert folders == ["web"] and python
    assert b"postinstall" not in raw and b"never" not in raw
    assert plan({**files, "src/index.ts": b64(b"secret")}, [1, 2])[0] == raw
    assert all(plan(files, scope)[0] != raw for scope in ([2, 2], [1, 3]))
    assert plan(project("19.1.0"), [1, 2])[0] != raw
    assert plan({"main.py": b64(b"pass")}, [1, 2]) is None


@pytest.mark.parametrize(
    "unsafe",
    [
        "git+ssh://remote/app",
        "https://example.org/package.tgz",
        "file:../temp",
        "link:/demo",
        "npm:other@1",
    ],
)
def test_unsupported_sources(unsafe):
    with pytest.raises(RunError):
        plan(project(unsafe), [1, 2])


@pytest.mark.parametrize(
    "line",
    [
        "-e .",
        "--index-url https://example.org",
        "demo @ https://example.org/a.whl",
        "-r ../outside.txt",
        "abc def",
    ],
)
def test_unsafe_python(line):
    with pytest.raises(RunError):
        plan({"requirements.txt": b64(line.encode())}, [1, 2])


def test_lock_integrity():
    lock = {
        "lockfileVersion": 3,
        "packages": {
            "": {},
            "node_modules/react": {
                "resolved": "https://example.org/react/-/react-1.tgz",
                "integrity": "sha512-abc",
            },
        },
    }
    for field, value in [
        ("resolved", "https://example.org/react/-/react-1.tgz"),
        ("integrity", ""),
    ]:
        lock["packages"]["node_modules/react"]["resolved"] = (
            "https://registry.npmjs.org/react/-/react-1.tgz"
        )
        lock["packages"]["node_modules/react"][field] = value
        with pytest.raises(RunError):
            plan(
                {**project(), "web/package-lock.json": b64(json.dumps(lock).encode())},
                [1, 2],
            )


@pytest.mark.parametrize(
    "path",
    [
        "//evil.org",
        "/npm/foo/../bar",
        "/npm/a%2f..%2fb",
        "/simple/a?cmd",
        "/packages/example.sh",
        "/npm/example/-/x.tgz?key=1",
        "/npm/%0d%0a",
    ],
)
def test_registry_gateway(path):
    with pytest.raises(ValueError):
        cache.registry(path)
    assert cache.registry("/npm/@types%2freact") == (
        "registry.npmjs.org",
        "/@types%2freact",
    )
    assert cache.registry("/simple/fastapi/") == ("pypi.org", "/simple/fastapi/")


def test_cache_atomic_reuse_and_corruption(tmp_path, monkeypatch):
    if os.name == "nt" and len(str(tmp_path)) > 140:
        tmp_path = Path("\\\\?\\" + str(tmp_path.resolve()))
    calls = []

    def build(mode, raw, stage):
        calls.append(raw)
        (stage / "layer.tgz").write_bytes(raw)
        if raw == b"failed":
            raise ValueError
        return {
            "requests": 1,
            "size": len(raw),
            "checksum": cache.hashlib.sha256(raw).hexdigest(),
        }

    monkeypatch.setattr(cache, "build", build)
    layer = cache.prepare(tmp_path, "docker", b"ready")
    assert not layer["hit"] and cache.prepare(tmp_path, "docker", b"ready")["hit"]
    file = Path(layer["path"]) / "layer.tgz"
    file.chmod(0o644)
    file.write_bytes(b"other")
    assert not cache.prepare(tmp_path, "docker", b"ready")["hit"]
    assert len(calls) == 2
    with pytest.raises(ValueError):
        cache.prepare(tmp_path, "docker", b"failed")
    assert len(list(tmp_path.iterdir())) == 1


def test_same_run_coalesces_parallel_requests(monkeypatch):
    calls = []

    async def prepare(raw, host):
        calls.append(raw)
        await asyncio.sleep(0.02)
        return {"hit": False, "size": 15, "requests": 1}

    monkeypatch.setattr(environments, "prepare", prepare)

    async def run():
        env = Environment([1, 2], {}, lambda *_: None)
        a, b = await asyncio.gather(
            env.resolve(project(), []), env.resolve(project(), [])
        )
        assert a is b and len(calls) == 1
        await env.resolve(project("19.1.0"), [])
        assert len(calls) == 2

    asyncio.run(run())


@pytest.mark.skipif(
    os.getenv("STUDIO_DEPENDENCY_TEST") != "1",
    reason="downloads public npm and PyPI packages in a separate build sandbox",
)
def test_react_fastapi_and_isolation():
    files = project()
    files.update(
        {
            "web/index.html": b64(
                b'<div id="root"></div><script type="module" src="/index.jsx"></script>'
            ),
            "web/index.jsx": b64(
                b"import React from 'react';import {createRoot} from 'react-dom/client';createRoot(document.getElementById('root')).render(<div>AgentStudio</div>)"
            ),
            "web/check.cjs": b64(b"""const fs=require('fs'), assert=require('node:assert')
assert(require('react').version==='19.2.0')
assert.throws(()=>fs.writeFileSync('/opt/environment/new','bad'))
assert(!fs.existsSync('node_modules/sentinel'))
fs.writeFileSync('node_modules/sentinel','one')
assert.deepStrictEqual(Object.keys(require('node:os').networkInterfaces()).filter(x=>x!=='lo'),[])
"""),
            "api/test_health.py": b64(b"""from fastapi import FastAPI
from fastapi.testclient import TestClient
def test_route():
    app=FastAPI()
    @app.get("/ping")
    def ping(): return {"ok":True}
    assert TestClient(app).get("/ping").json()=={"ok":True}
"""),
        }
    )

    async def scenario():
        report = {}
        scope = ["integration", "react-fastapi"]
        env = Environment(scope, report, lambda *_: None)
        box = Sandbox(806, lambda *_: None, env)
        assert await check_project(box, files, files, report, lambda *_: None), report
        assert {s["name"] for s in report["steps"]} >= {"npm run build · web", "pytest"}
        second = Sandbox(807, lambda *_: None, Environment(scope, {}, lambda *_: None))
        assert (await second.prepare(files))["requests"] == 0
        req = {"kind": "project-check", "tool": "test", "folder": "web", "files": files}
        results = await asyncio.gather(box.run(req), second.run(req))
        assert all(r["code"] == 0 for r in results), results

    asyncio.run(scenario())


def test_static_python_metadata():
    files = {
        "backend/pyproject.toml": b64(
            b'[project]\ndependencies=["fastapi >= 0.115, < 1"]\n[dependency-groups]\ntest=["httpx"]'
        )
    }
    assert json.loads(plan(files, [1, 2])[0])["python"] == [
        "fastapi>=0.115,<1",
        "httpx",
    ]
    files["backend/requirements.txt"] = b64(b"fastapi==0.121.0\n")
    assert json.loads(plan(files, [1, 2])[0])["python"] == ["fastapi==0.121.0"]
