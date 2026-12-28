"""Run against a migrated PostgreSQL instance in isolated temporary tables."""

import secrets

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.cli import manage
from app.config import settings
from app.db import database, engine
from app.main import app, attempts

headers = {"X-Studio-Request": "1"}
owner = "lead@example.com"
member = {"email": "member@example.com"}


@pytest.fixture
def client(monkeypatch):
    attempts.clear()
    monkeypatch.setattr(settings, "cookie_secure", False)
    monkeypatch.setattr(
        settings, "provider_key", SecretStr(Fernet.generate_key().decode())
    )
    with engine.connect() as conn:
        tx = conn.begin()
        for table in (
            "users",
            "login_sessions",
            "github_apps",
            "projects",
            "providers",
            "assets",
            "rooms",
            "runs",
            "run_events",
            "run_drafts",
        ):
            conn.execute(
                text(f"CREATE TEMP TABLE {table} (LIKE public.{table} INCLUDING ALL)")
            )

        def db():
            with Session(
                conn, expire_on_commit=False, join_transaction_mode="create_savepoint"
            ) as s:
                yield s

        app.dependency_overrides[database] = db
        try:
            with TestClient(app, headers=headers) as session:
                yield session
        finally:
            app.dependency_overrides.clear()
            tx.rollback()


def login(client, email, password):
    return client.post("/api/auth/login", json={"email": email, "password": password})


def initialize(client):
    # CLI service shares the test transaction with the request handlers.
    gen = app.dependency_overrides[database]()
    db = next(gen)
    issued = manage(db, "init-admin", owner)
    with pytest.raises(ValueError):
        manage(db, "init-admin", "other@example.com")
    gen.close()
    temp = issued.temporary_password
    first = login(client, owner, temp)
    assert first.status_code == 200
    assert "httponly" in first.headers["set-cookie"].lower()
    assert first.json()["must_change_password"] and first.json()["is_admin"]
    assert client.get("/api/admin/users").status_code == 403
    assert client.get("/api/projects").status_code == 403
    changed = client.post(
        "/api/auth/password",
        json={"current": temp, "password": secrets.token_urlsafe(20)},
    )
    assert changed.status_code == 200 and not changed.json()["must_change_password"]
    return changed.json()


def test_no_registration_or_web_bootstrap(client):
    assert client.get("/api/auth/session").json() == {"user": None}
    for route in ("setup", "register"):
        assert client.post("/api/auth/" + route, json=member).status_code == 404
    assert client.post("/api/admin/users", json=member).status_code == 401
    admin = initialize(client)
    assert (
        client.patch(
            f"/api/admin/users/{admin['id']}", json={"active": False}
        ).status_code
        == 403
    )
    assert client.post("/api/auth/logout").status_code == 204
    assert client.get("/api/auth/session").json()["user"] is None


def test_account_lifecycle(client):
    initialize(client)
    assert (
        client.post("/api/admin/users", json={**member, "is_admin": True}).status_code
        == 422
    )
    assert client.post("/api/admin/users", json={"email": "invalid"}).status_code == 422
    issued = client.post("/api/admin/users", json=member)
    assert issued.status_code == 201
    password = issued.json()["temporary_password"]
    assert password not in client.get("/api/admin/users").text
    assert (
        client.post(
            "/api/admin/users", json={"email": member["email"].upper()}
        ).status_code
        == 409
    )
    path = "/api/admin/users/" + str(issued.json()["account"]["id"])
    assert client.post("/api/projects", json={"name": "private"}).status_code == 201
    assert (
        client.put(
            "/api/providers/openai", json={"key": secrets.token_hex(16)}
        ).status_code
        == 200
    )
    with TestClient(app, headers=headers) as other:
        assert login(other, member["email"], password).status_code == 200
        assert other.get("/api/providers").status_code == 403
        assert (
            other.post(
                "/api/auth/password", json={"current": password, "password": password}
            ).status_code
            == 422
        )
        new = secrets.token_urlsafe(20)
        assert (
            other.post(
                "/api/auth/password", json={"current": password, "password": new}
            ).status_code
            == 200
        )
        assert login(other, member["email"], password).status_code == 401
        assert other.get("/api/admin/users").status_code == 403
        assert other.get("/api/providers").json() == []
        assert other.get("/api/projects").json() == []
        pid = client.get("/api/projects").json()[0]["id"]
        queue = f"/api/projects/{pid}/runs"
        assert other.post(queue, json={"vendor": "fixture"}).status_code == 404
        rid = client.post(queue, json={"vendor": "fixture"}).json()["id"]
        path_run = f"/api/runs/{rid}"
        assert other.get(queue).json() == []
        for suffix in ("", "/events", "/patch", "/delivery"):
            assert other.get(path_run + suffix).status_code == 404
        assert other.get(f"/api/projects/{pid}/issues").status_code == 404
        digest = {"fingerprint": "0" * 64}
        assert (
            other.post(
                path_run + "/decision", json={**digest, "decision": "approved"}
            ).status_code
            == 404
        )
        assert (
            other.post(
                path_run + "/publish",
                json={**digest, "login": "test", "title": "test", "confirm": True},
            ).status_code
            == 404
        )
        assert other.post(path_run + "/cancel").status_code == 404
        assert client.post(path_run + "/cancel").status_code == 200
        assert (
            other.post(
                "/api/projects", json={"name": "private", "owner_id": 1}
            ).status_code
            == 422
        )
        assert (
            other.put(
                "/api/projects/" + str(client.get("/api/projects").json()[0]["id"]),
                json={"name": "mine"},
            ).status_code
            == 404
        )
        assert client.patch(path, json={"active": False}).status_code == 200
        assert other.get("/api/projects").status_code == 401
        assert login(other, member["email"], new).status_code == 401
        assert client.patch(path, json={"active": True}).status_code == 200
        assert login(other, member["email"], new).status_code == 200
        changed = client.post(path + "/reset-password").json()["temporary_password"]
        assert other.get("/api/projects").status_code == 401
        assert login(other, member["email"], new).status_code == 401
        assert login(other, member["email"], changed).json()["must_change_password"]


def test_provider_key_storage(client, monkeypatch):
    initialize(client)
    key = secrets.token_hex(25)
    path = "/api/providers/deepseek"
    saved = client.put(path, json={"key": key})
    assert (
        saved.status_code == 200
        and saved.json()["suffix"] == key[-4:]
        and key not in saved.text
    )
    assert key not in client.get("/api/providers").text
    gen = app.dependency_overrides[database]()
    assert key not in next(gen).scalar(text("select encrypted_key from providers"))
    gen.close()

    def get(url, **opts):
        assert opts["headers"]["Authorization"] == "Bearer " + key
        assert url == "https://api.deepseek.com/models"
        return httpx.Response(
            200, json={"data": [{"id": "sample"}]}, request=httpx.Request("GET", url)
        )

    monkeypatch.setattr(httpx, "get", get)
    assert client.post(path + "/test").json()["models"] == ["sample"]
    project = client.post("/api/projects", json={"name": "real-model"}).json()
    queue = f"/api/projects/{project['id']}/runs"
    form = {"prompt": "task", "vendor": "deepseek", "model": "sample", "share": True}
    assert client.post(queue, json={**form, "model": "wrong"}).status_code == 422
    job = client.post(queue, json=form)
    assert job.status_code == 202 and job.json()["model"] == "sample"
    assert "encrypted_key" not in job.text
    client.post("/api/runs/" + str(job.json()["id"]) + "/cancel")
    assert client.delete(path).status_code == 204
    assert client.get("/api/providers").json() == []


def test_skills(client, tmp_path, monkeypatch):
    initialize(client)
    monkeypatch.setattr(settings, "skills_dir", tmp_path)
    skill = tmp_path / "frontend-design"
    skill.mkdir()
    (skill / "SKILL.md").write_text("a test skill")
    assert len(client.get("/api/skills").json()) == 1
    assert (
        client.post(
            "/api/projects", json={"name": "x", "skills": ["../../private"]}
        ).status_code
        == 422
    )
    project = client.post(
        "/api/projects", json={"name": "x", "skills": ["frontend-design"]}
    ).json()
    assert project["skills"] == ["frontend-design"]


def test_csrf_and_validation(client):
    creds = {"email": owner, "password": secrets.token_hex(24)}
    assert (
        client.post(
            "/api/auth/login", json=creds, headers={"Sec-Fetch-Site": "cross-site"}
        ).status_code
        == 403
    )
    client.headers.clear()
    assert client.post("/api/auth/login", json=creds).status_code == 403
    bad = client.post(
        "/api/auth/login", json={**creds, "email": "bad"}, headers=headers
    )
    assert bad.status_code == 422 and creds["password"] not in bad.text


def test_public_repository(client, monkeypatch):
    initialize(client)
    created = client.post("/api/projects", json={"name": "project"}).json()
    path = "/api/projects/" + str(created["id"]) + "/repository"
    assert (
        client.put(path, json={"url": "http://127.0.0.1/owner/repo"}).status_code == 422
    )
    assert (
        client.put(
            path, json={"url": "https://github.com/owner/repo/issues"}
        ).status_code
        == 422
    )
    sha = "a" * 40
    tree = "b" * 40
    responses = [
        {
            "private": False,
            "full_name": "owner/repo",
            "id": 10,
            "default_branch": "main",
        },
        {"commit": {"sha": sha, "commit": {"tree": {"sha": tree}}}},
        {"tree": [{"path": "src", "type": "tree"}], "truncated": False},
    ]
    original = httpx.Client.get

    def fake(self, url, **kwargs):
        if not url.startswith("https://api.github.com/"):
            return original(self, url, **kwargs)
        return httpx.Response(
            200, json=responses.pop(0), request=httpx.Request("GET", url)
        )

    monkeypatch.setattr(httpx.Client, "get", fake)
    linked = client.put(path, json={"url": "https://github.com/owner/repo.git"}).json()
    assert linked["repository"]["sha"] == sha
    assert linked["repository"]["entries"] == [{"name": "src", "folder": True}]
    assert client.delete(path).json()["repository"] is None


def test_queue_cancel_replay(client):
    initialize(client)
    pid = client.post("/api/projects", json={"name": "run"}).json()["id"]
    queue = f"/api/projects/{pid}/runs"
    live = {"vendor": "openai", "model": "test", "prompt": "modify"}
    assert client.post(queue, json=live).status_code == 422
    assert (
        client.post(queue, json={**live, "share": True, "sha": "stale"}).status_code
        == 409
    )
    assert client.post(queue, json={**live, "share": True}).status_code == 422
    job = client.post(queue, json={"vendor": "fixture", "prompt": "ignored"})
    assert job.status_code == 202
    run = job.json()
    assert run["status"] == "queued" and "orders.mjs" in run["prompt"]
    assert client.post(queue, json={"vendor": "fixture"}).status_code == 409
    path = "/api/runs/" + str(run["id"])
    assert client.post(path + "/cancel").json()["status"] == "cancelled"
    assert client.get(path + "/patch").status_code == 404
    assert client.get(path).json()["diff"] == ""
    replay = client.get(path + "/events")
    assert replay.text.count("id: ") == 2 and "event: end" in replay.text
    first = next(
        line[4:] for line in replay.text.splitlines() if line.startswith("id: ")
    )
    response = client.get(path + "/events", headers={"Last-Event-ID": first})
    assert response.text.count("id: ") == 1 and "已入队" not in response.text
    assert (
        client.get(path + "/events", headers={"Last-Event-ID": "invalid"}).status_code
        == 400
    )


@pytest.mark.parametrize("limit", [1, 2])
def test_team_settings(client, monkeypatch, limit):
    monkeypatch.setattr(settings, "studio_team_limit", limit)
    initialize(client)
    pid = client.post("/api/projects", json={"name": "parallel"}).json()["id"]
    uri = f"/api/projects/{pid}/runs"
    assert (
        client.post(uri, json={"vendor": "fixture", "team": {"limit": 99}}).status_code
        == 422
    )
    assert (
        client.post(
            uri,
            json={
                "vendor": "fixture",
                "team": {"pool": [{"vendor": "openai", "model": "x"}]},
            },
        ).status_code
        == 422
    )
    run = client.post(uri, json={"vendor": "fixture", "team": {}}).json()
    assert run["team"]["limit"] == limit and run["team"]["agents"] == []
    path = f"/api/runs/{run['id']}"
    assert client.get(path + "/patch?agent=A1").status_code == 404
    assert client.post(path + "/cancel").json()["team"]["phase"] == "cancelled"
    stream = client.get(path + "/events").text
    assert "event: team" in stream and "event: end" in stream


def make_room(client):
    initialize(client)
    pid = client.post("/api/projects", json={"name": "workspace"}).json()["id"]
    cid = client.post(f"/api/projects/{pid}/rooms", json={}).json()["id"]
    return f"/api/rooms/{cid}", pid


def test_workspace_tools(client):
    import base64

    from app.db import Run
    from app.desktop import Desktop

    url, pid = make_room(client)
    root = f"/api/projects/{pid}/memory"
    added = client.put(root, json={"text": "API 统一约定", "pin": True})
    assert added.status_code == 200, added.text
    mid = added.json()["id"]
    assert client.get(root).json()[0]["pin"]
    assert client.get(f"/api/projects/{pid + 100}/memory").status_code == 404
    assert client.delete(f"{root}/{mid}").status_code == 200
    b = client.get(url).json()["branches"][0]
    target = {"branch": b["name"], "head": b["head"]}
    assert (
        client.post(
            url + "/turns", json={**target, "mode": "ide", "folder": "../"}
        ).status_code
        == 422
    )
    resp = client.post(url + "/turns", json={**target, "mode": "ide"})
    assert resp.status_code == 202, resp.text
    rid = resp.json()["id"]
    endpoint = f"/api/runs/{rid}"
    send = endpoint + "/input"
    assert client.post(send, json={"action": "stop"}).status_code == 409
    gen = app.dependency_overrides[database]()
    db = next(gen)
    task = db.get(Run, rid)
    task.status = "running"
    db.commit()
    assert client.post(send, json={"action": "sync"}).status_code == 422
    assert client.post(send, json={"action": "click", "x": 2}).status_code == 422
    assert (
        client.post(send, json={"action": "command", "text": "pwd"}).status_code == 200
    )
    assert (
        client.post(
            url + "/changes",
            json={**target, "action": "write", "path": "test.py", "value": "pass"},
        ).status_code
        == 200
    )
    assert (
        client.post(
            url + "/changes",
            json={**target, "action": "write", "path": "test.py", "value": "pass"},
        ).status_code
        == 409
    )
    db.refresh(task)
    desktop = Desktop()
    desktop.image = base64.b64encode(b"\\xff\\xd8\\xff").decode()
    desktop.flush(task)
    db.commit()
    assert [desktop.queue.get_nowait()["action"] for _ in range(2)] == [
        "command",
        "sync",
    ]
    assert client.get(endpoint + "/frame").status_code == 200
    task.status = "succeeded"
    task.finished_at = task.created_at
    task.session = {
        **task.session,
        "usage": [{"actor": "A1", "model": "example", "cost": None}],
    }
    db.commit()
    assert client.get(endpoint + "/frame").status_code == 404
    body = {"actor": "A1", "model": "example", "amount": 1.25}
    assert client.put(endpoint + "/cost/0", json=body).json()["actual"] == 1.25
    assert client.put(endpoint + "/cost/1", json=body).status_code == 409
    gen.close()


def test_workspace(client):
    url, pid = make_room(client)

    def edit(row, action, status=200, **extra):
        r = client.post(
            url + "/changes",
            json=dict(branch=row["name"], head=row["head"], action=action, **extra),
        )
        assert r.status_code == status, r.text
        return r.json()

    main = client.get(url).json()["branches"][0]
    first = edit(main, "write", path="src/文.txt", value="original")
    edit(main, "write", 409, path="changed")
    edit(first, "write", 422, path="../escape")
    sub = edit(first, "branch", value="修改")
    sub = edit(sub, "write", path="src/文.txt", value="other")
    current = edit(first, "write", path="src/文.txt", value="current")
    check = client.get(url + "/diff", params={"branch": sub["name"]}).json()
    assert "src/文.txt" in check["conflicts"]
    target = current["head"]
    edit(sub, "merge", 409, target=target)
    edit(sub, "review", target=target, resolutions={"src/文.txt": "b2s="})
    edit(sub, "merge", 409, target=target, resolutions={"src/文.txt": "YQ=="})
    edit(sub, "merge", 409, target=target)
    edit(sub, "merge", target=target, resolutions={"src/文.txt": "b2s="})
    merged = client.get(url).json()["branches"][0]
    assert (
        client.get(
            url + "/file",
            params={
                "branch": merged["name"],
                "head": merged["head"],
                "path": "src/文.txt",
            },
        ).json()["text"]
        == "ok"
    )
    restored = edit(merged, "restore", value=main["head"])
    assert restored["head"] != main["head"]
    assert client.get(url).json()["files"] == []
    assert client.get(url + "/bundle").content.startswith(b"# v")
    assert (
        client.post(
            f"/api/projects/{pid}/rooms", json={"fork": int(url.split("/")[-1])}
        ).status_code
        == 201
    )
    assert client.delete(url).status_code == 409
    assert client.patch(url, json={"archived": True}).status_code == 200
    assert client.delete(url).status_code == 204


def test_personal_library(client):
    initialize(client)
    form = {"text": "---\nname: inspect-form\ndescription: check\n---\nReview forms"}
    p = client.post("/api/skills", json=form).json()
    assert p["files"] == ["SKILL.md"]
    assert (
        client.post("/api/skills", json={**form, "confirm": "wrong"}).status_code == 409
    )
    assert (
        client.post("/api/skills", json={**form, "confirm": p["revision"]}).status_code
        == 200
    )
    assert client.get("/api/skills/inspect-form/download").content.startswith(b"PK")
    assert (
        client.put(
            "/api/agents",
            json={
                "name": "review",
                "vendor": "openai",
                "model": "test",
                "skills": ["inspect-form"],
            },
        ).status_code
        == 200
    )
    assert client.delete("/api/library/skill/inspect-form").status_code == 409
    assert client.delete("/api/library/agent/review").status_code == 204
    assert client.delete("/api/library/skill/inspect-form").status_code == 204
    assert client.get("/api/skills/inspect-form/download").status_code == 404


def test_turn_worker_and_shared_harness(client, monkeypatch):
    import asyncio

    from app import recovery, work, worker
    from app.db import Provider, now
    from app.integrations import vault
    from app.sandbox import Sandbox
    from app.snapshots import b64

    url, _ = make_room(client)
    gen = app.dependency_overrides[database]()
    db = next(gen)
    conn = db.get_bind()
    uid = client.get("/api/auth/session").json()["user"]["id"]
    db.add(
        Provider(
            owner_id=uid,
            vendor="deepseek",
            models=["pro"],
            suffix="demo",
            checked_at=now(),
            encrypted_key=vault().encrypt(b"test").decode(),
        )
    )
    db.commit()
    gen.close()

    def session(_, **kwargs):
        return Session(conn, join_transaction_mode="create_savepoint", **kwargs)

    for mod in (worker, work, recovery):
        monkeypatch.setattr(mod, "Session", session)

    async def run(box, job, *args):
        if job["kind"] == "preview":
            return {
                "pages": [
                    {"image": b64(b"\xff\xd8\xfftest"), "overflow": False}
                    for _ in range(2)
                ]
            }
        if job["kind"] == "diff":
            return {"diff": "patch", "paths": ["foo.py"]}
        if job["kind"] == "run":
            files = job["files"].copy()
            if job.get("engine") == "dsh":
                assert job["members"] == ["pro"]
                assert job["checkpoints"] and "limit" not in job
                for i in range(1, 4):
                    box.harness_event({"actor": f"A{i}", "event": "start"})
                    box.harness_event(
                        {"actor": f"A{i}", "event": "finish", "success": True}
                    )
                files["bar.py"] = b64(b"print(1)")
            else:
                files["foo.py"] = b64(str(len(files)).encode())
            answer = "OK"
            return {"files": files, "answer": answer}
        return {"code": 0, "output": "", "ms": 1}

    async def prepare(*args):
        pass

    monkeypatch.setattr(Sandbox, "run", run)
    monkeypatch.setattr(Sandbox, "prepare", prepare)

    def turn(mode, **extra):
        branch = client.get(url).json()["branches"][0]
        form = {
            "leader": "deepseek/pro",
            "prompt": "测试",
            "share": True,
            "mode": mode,
            "head": branch["head"],
            "branch": branch["name"],
            **extra,
        }
        r = client.post(url + "/turns", json=form)
        assert r.status_code == 202, r.text
        job = worker.claim()
        asyncio.run(worker.process(job))
        return client.get("/api/runs/" + str(job.id)).json()

    assert turn("ask")["status"] == "failed"
    assert turn("solo")["status"] == "succeeded"
    assert client.get(url).json()["files"] == ["foo.py"]
    before = client.get(url).json()["branches"]
    team = turn("team")
    assert team["status"] == "succeeded", client.get(
        url + "/events?rid=" + str(team["id"])
    ).text
    assert team["session"]["engine"] == "dsh"
    assert "limit" not in team["team"]
    assert [a["id"] for a in team["team"]["agents"]] == ["lead", "A1", "A2", "A3"]
    assert all(
        a["status"] == "succeeded" and "branch" not in a for a in team["team"]["agents"]
    )
    room = client.get(url).json()
    branches = room["branches"]
    assert len(branches) == len(before) == 1
    assert branches[0]["name"] == before[0]["name"]
    assert branches[0]["head"] == team["session"]["commit"] != before[0]["head"]
    assert set(room["files"]) == {"foo.py", "bar.py"}
    assert turn("check")["session"]["publish_head"] == branches[0]["head"]
    merge = f"/api/runs/{team['id']}/integrate"
    consent = {
        "confirm": True,
        "target": branches[0]["head"],
        "fingerprint": team["fingerprint"],
    }
    assert client.post(merge, json=consent).status_code == 409
    assert client.get(url).json()["branches"] == branches
    samples = client.get("/api/metrics").json()
    assert len(samples) == 3 and samples[0]["mode"] == "team"
    preview = turn("preview")
    assert preview["status"] == "succeeded"
    assert (
        client.get(f"/api/runs/{preview['id']}/preview/390").headers["content-type"]
        == "image/jpeg"
    )
