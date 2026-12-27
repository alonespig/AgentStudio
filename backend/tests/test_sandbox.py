import asyncio
import io
import json
import os
import secrets
import sys
from zipfile import ZipFile

import httpx
import pytest

from app import sandbox
from app.fixture import response_events
from app.integrations import available_skills
from app.snapshots import (
    SAMPLE,
    SAMPLE_TASK,
    RunError,
    b64,
    unpack_public,
    validate_files,
)


def archive(name):
    buf = io.BytesIO()
    with ZipFile(buf, "w") as output:
        output.comment = b"a" * 40
        output.writestr("root/" + name, SAMPLE)
    # zipfile normalizes backslashes on Windows during writing. Preserve raw ZIP names.
    return buf.getvalue().replace(name.replace("\\", "/").encode(), name.encode())


@pytest.mark.parametrize(
    "name", ["../secret", ".git/config", "dir/.env", "/abs", "foo\\bar", "secret.pem"]
)
def test_unsafe_archive(name):
    with pytest.raises(RunError):
        unpack_public(archive(name))
    with pytest.raises(RunError):
        validate_files({name: b64(b"bad")})


def test_rootless_target(monkeypatch, tmp_path):
    monkeypatch.setattr(sandbox.settings, "studio_ssh", "")
    monkeypatch.setattr(sandbox.settings, "studio_rootless_dir", None)
    with pytest.raises(RunError, match="STUDIO_ROOTLESS_DIR"):
        sandbox.rootless_command()
    monkeypatch.setattr(sandbox.settings, "studio_rootless_dir", tmp_path)
    assert sandbox.rootless_command() == [sys.executable, str(tmp_path / "rootless.py")]
    monkeypatch.setattr(sandbox.settings, "studio_ssh", "developer@ubuntu")
    assert sandbox.rootless_command() == ["python3", "agentstudio/rootless.py"]


def test_model_restricted():
    async def attempt():
        async for _ in sandbox.model_chunks(
            "openai", "allowed", {"model": "other"}, "unused", 1
        ):
            pytest.fail("unauthorized request")

    with pytest.raises(RunError):
        asyncio.run(attempt())


docker = pytest.mark.skipif(
    os.getenv("STUDIO_DOCKER_TEST") != "1", reason="requires local sandbox image"
)


@docker
def test_fixture():
    events = []
    skills = {k: v["revision"] for k, v in available_skills().items()}
    patch, names, verified = asyncio.run(
        sandbox.execute(
            100,
            "fixture",
            "studio-fixture",
            SAMPLE_TASK,
            None,
            skills,
            "",
            lambda k, v: events.append((k, v)),
        )
    )
    assert names == ["orders.mjs"] and verified
    assert "+    .slice" in patch and "-    .slice" in patch
    assert {v for k, v in events if k == "skill"} == set(skills)
    assert any(k == "output" and "3, 4" in v for k, v in events)


@docker
def test_git_new_removed_binary():
    box = sandbox.Sandbox(101, lambda *_: None)
    result = asyncio.run(
        box.run(
            {
                "kind": "diff",
                "before": {"gone.txt": b64(b"old")},
                "after": {"nested/new.bin": b64(b"\0\xff")},
            }
        )
    )
    assert result["paths"] == ["gone.txt", "nested/new.bin"]
    assert (
        "deleted file mode" in result["diff"] and "GIT binary patch" in result["diff"]
    )


@docker
@pytest.mark.parametrize("vendor", ["openai", "deepseek"])
def test_mock_provider_with_repository(monkeypatch, vendor):
    # Real App Server and git, mocked GitHub and model HTTP boundaries. No API key required.
    token = secrets.token_hex(16)
    sha = "a" * 40
    calls = []
    events = []

    class Incremental(httpx.AsyncByteStream):
        async def __aiter__(self):
            for part in response_events(3, {}):
                yield part
                if b"event: response.output_item.done" in part:
                    # Delay response.completed until live output arrives, exposing a blocking proxy.
                    async with asyncio.timeout(4):
                        while not any(k == "text" for k, _ in events):
                            await asyncio.sleep(0.03)

    def respond(request):
        if request.method == "GET":
            assert (
                str(request.url) == f"https://codeload.github.com/org/project/zip/{sha}"
            )
            assert "authorization" not in request.headers
            return httpx.Response(200, content=archive("orders.mjs"))
        assert str(request.url) == sandbox.ENDPOINTS[vendor]
        assert request.headers["authorization"] == "Bearer " + token
        assert token.encode() not in request.content
        body = json.loads(request.content)
        assert body["store"] is False and body["stream"] is True
        assert body["model"] == "studio-fixture"
        calls.append(request.url)
        if len(calls) == 3:
            return httpx.Response(200, stream=Incremental())
        return httpx.Response(200, content=b"".join(response_events(len(calls), body)))

    client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: client(transport=httpx.MockTransport(respond), **kwargs),
    )
    report = {}
    patch, names, verified = asyncio.run(
        sandbox.execute(
            102,
            vendor,
            "studio-fixture",
            SAMPLE_TASK,
            {"sha": sha, "full_name": "org/project"},
            {},
            token,
            lambda k, v: events.append((k, v)),
            report,
        )
    )
    assert (
        len(calls) == 3
        and names == ["orders.mjs"]
        and verified is True
        and report["state"] == "passed"
        and [r["name"] for r in report["steps"]] == ["JavaScript 语法检查"]
        and token not in patch
    )


def test_link_commit(monkeypatch):
    from app import github

    async def checkout(repo):
        assert repo["full_name"] == "org/demo"
        assert repo["sha"] == "b" * 40
        return {"app/a": "", "app/b": "", "index.html": ""}

    monkeypatch.setattr(github, "source", checkout)
    data = github.import_public_repo("https://github.com/org/demo.git", "B" * 40)
    assert data["entries"] == [
        {"name": "app", "folder": True},
        {"name": "index.html", "folder": False},
    ]


def test_mismatched_commit():
    with pytest.raises(RunError, match="SHA"):
        unpack_public(archive("orders.mjs"), "b" * 40)


@docker
def test_approved_patch_roundtrip():
    box = sandbox.Sandbox(145, lambda *_: None)
    before = {"a.txt": b64(b"old\n"), "del": b64(b"old")}
    after = {"a.txt": b64(b"new\n"), "nested/add.bin": b64(b"\0\xff")}
    diff = asyncio.run(box.run({"kind": "diff", "before": before, "after": after}))
    apply = {"kind": "apply", "before": before, "patch": diff["diff"]}
    result = asyncio.run(box.run(apply))
    assert result["files"] == after and result["paths"] == diff["paths"]
    with pytest.raises(RunError):
        asyncio.run(box.run({**apply, "patch": diff["diff"] + "\n"}))


@docker
def test_review_preserves_repository_blob_bytes():
    box = sandbox.Sandbox(146, lambda *_: None)
    before = {
        ".gitattributes": b64(b"*.txt text eol=crlf ident\n"),
        "a.txt": b64(b"old\n"),
    }
    after = {**before, "a.txt": b64(b"new $Id$\n")}
    patch = asyncio.run(box.run({"kind": "diff", "before": before, "after": after}))[
        "diff"
    ]
    result = asyncio.run(box.run({"kind": "apply", "before": before, "patch": patch}))
    assert result["files"] == after


@docker
def test_offline_project_checks_are_isolated():
    from app.checks import check_project

    box = sandbox.Sandbox(147, lambda *_: None)
    files = {
        "test_example.py": b64(
            b"import unittest\nclass Suite(unittest.TestCase):\n def test_ok(self): self.assertTrue(True)\n"
        ),
        "a.js": b64(b"console.log(1)\n"),
        "package.json": b64(
            json.dumps(
                {
                    "scripts": {
                        "lint": "touch changed && node --check a.js",
                        "test": "test ! -f changed && node a.js",
                    }
                }
            ).encode()
        ),
    }
    report = {}
    ok = asyncio.run(check_project(box, files, files, report, lambda *_: None))
    assert ok and len(report["steps"]) == 6, report
    broken = {
        "broken.test.mjs": b64(
            b"import test from 'node:test'; test('wrong',()=>{throw Error('broken')})"
        )
    }
    assert (
        asyncio.run(check_project(box, broken, broken, report, lambda *_: None))
        is False
    )
    assert (
        report["steps"][-1]["state"] == "failed"
        and "broken" in report["steps"][-1]["output"]
    )


@docker
def test_pytest_and_ruff_offline():
    from app.checks import check_project

    box = sandbox.Sandbox(148, lambda *_: None)
    files = {
        "test_ok.py": b64(b"def test_math():\n    assert 2+2 == 4\n"),
        "bad.py": b64(b"print(undefined_name)\n"),
    }
    report = {}
    assert (
        asyncio.run(check_project(box, files, files, report, lambda *_: None)) is False
    )
    assert [s["state"] for s in report["steps"]] == ["passed", "failed", "passed"], (
        report
    )
    assert "F821" in report["steps"][1]["output"]
    assert "1 passed" in report["steps"][2]["output"]
