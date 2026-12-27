import asyncio
import json
from datetime import timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from github_stub import BASE, COMMIT, FIX, KEY, ForgeStub
from sqlalchemy import text
from sqlalchemy.orm import Session
from test_platform import initialize

from app import ci, publisher, team
from app.db import Run, database, now
from app.main import app
from app.snapshots import SAMPLE, RunError, b64

pytest_plugins = ["test_platform"]

BEFORE = {"orders.mjs": b64(SAMPLE.encode())}
AFTER = {"orders.mjs": b64(b"new\n")}


@pytest.fixture
def forge(monkeypatch):
    stub = ForgeStub()
    stub.install(monkeypatch.setattr)
    return stub


@pytest.fixture
def job(client, forge, monkeypatch):
    initialize(client)
    response = client.put("/api/github", json={"key": KEY})
    assert response.json() == {"login": "octo"}
    assert KEY not in client.get("/api/auth/session").text
    gen = app.dependency_overrides[database]()
    db = next(gen)
    conn = db.get_bind()
    assert KEY not in db.scalar(text("select github_key from users"))
    gen.close()
    monkeypatch.setattr(
        publisher,
        "Session",
        lambda engine, **opts: Session(
            conn, join_transaction_mode="create_savepoint", **opts
        ),
    )

    pid = client.post("/api/projects", json={"name": "Orders"}).json()["id"]
    root = f"/api/projects/{pid}"
    assert (
        client.put(
            root + "/repository", json={"url": "https://github.com/org/demo"}
        ).status_code
        == 200
    )
    items = client.get(root + "/issues").json()["items"]
    assert len(items) == 1
    for number in (8, 9):
        assert client.get(root + f"/issues?number={number}").status_code == 422
    client.put("/api/providers/openai", json={"key": "only_for_test_01234567"})
    assert client.post("/api/providers/openai/test").json()["models"] == ["sample"]
    form = {
        "vendor": "openai",
        "model": "sample",
        "share": True,
        "sha": BASE,
        "prompt": items[0]["body"],
        "issue": {"number": 7, "version": items[0]["version"]},
    }
    forge.issue["title"] += " (updated)"
    assert client.post(root + "/runs", json=form).status_code == 409
    forge.issue["title"] = items[0]["title"]
    response = client.post(root + "/runs", json=form)
    assert response.status_code == 202
    data = response.json()
    assert data["issue"]["number"] == 7 and data["prompt"].startswith("GitHub Issue #7")
    path = "/api/runs/" + str(data["id"])
    assert (
        client.post(
            path + "/decision", json={"decision": "approved", "fingerprint": "0" * 64}
        ).status_code
        == 409
    )
    with publisher.Session(None) as db, db.begin():
        run = db.get(Run, data["id"])
        run.status = "succeeded"
        run.diff = "sample diff"
        run.paths = list(BEFORE)
    digest = client.get(path).json()["fingerprint"]
    approve = {"decision": "approved", "fingerprint": digest}
    publish = {
        "fingerprint": digest,
        "confirm": True,
        "login": "octo",
        "title": "fix pagination",
    }
    return path, approve, publish


def test_approval_and_publication(client, job, forge, monkeypatch):
    path, approve, publish = job
    decision = path + "/decision"
    post = path + "/publish"
    assert client.post(post, json=publish).status_code == 409
    assert (
        client.post(decision, json={**approve, "fingerprint": "0" * 64}).status_code
        == 409
    )
    assert client.post(decision, json=approve).json()["delivery"]["state"] == "approved"
    assert client.post(decision, json=approve).status_code == 409
    assert client.post(post, json={**publish, "confirm": False}).status_code == 409
    assert client.post(post, json={**publish, "login": "different"}).status_code == 409
    assert not forge.posts
    first = client.post(post, json=publish).json()["delivery"]
    assert first["state"] == "pending"
    assert client.get(path + "/delivery").json() == first
    assert client.post(post, json=publish).json()["delivery"] == first
    run = publisher.claim_delivery()
    assert run.delivery["state"] == "publishing"
    assert publisher.claim_delivery() is None

    async def rebuild(run):
        return BEFORE, AFTER

    monkeypatch.setattr(publisher, "reconstruct", rebuild)
    forge.lose_response = True
    asyncio.run(publisher.process_delivery(run))
    assert client.get(path).json()["delivery"]["state"] == "error"
    assert client.post(post, json=publish).status_code == 202
    asyncio.run(publisher.process_delivery(publisher.claim_delivery()))
    published = client.get(path).json()["delivery"]
    assert published["state"] == "published"
    assert published["result"]["url"] == "https://github.com/org/demo/pull/42"
    assert client.post(post, json=publish).json()["delivery"] == published
    assert publisher.claim_delivery() is None
    assert [d["body"] for p, d in forge.posts if p == "/pulls"] == ["\n\nRefs #7"]
    assert sum(p == "/git/refs" for p, d in forge.posts) == 1
    assert forge.updated["orders.mjs"]["mode"] == "100755"


def test_reject(client, job, forge):
    path, approve, publish = job
    reject = {**approve, "decision": "rejected"}
    assert client.post(path + "/decision", json=reject).status_code == 422
    assert (
        client.post(path + "/decision", json={**reject, "note": "请补测试"}).status_code
        == 200
    )
    assert client.post(path + "/decision", json=approve).status_code == 409
    assert client.post(path + "/publish", json=publish).status_code == 409
    assert not forge.posts


def test_invalidated_approval(client, job, forge):
    path, approve, publish = job
    client.post(path + "/decision", json=approve)
    with publisher.Session(None) as db, db.begin():
        run = db.get(Run, int(path.split("/")[-1]))
        run.diff = "different diff"
    assert client.post(path + "/publish", json=publish).status_code == 409
    assert not forge.posts


def test_revoked_token(client, job, forge):
    path, approve, publish = job
    client.post(path + "/decision", json=approve)
    client.post(path + "/publish", json=publish)
    assert client.delete("/api/github").json() == {"login": None}
    asyncio.run(publisher.process_delivery(publisher.claim_delivery()))
    assert client.get(path).json()["delivery"]["state"] == "error"
    assert not forge.posts


def test_prevent_remote_changes(forge):
    run = SimpleNamespace(
        id=8,
        issue=None,
        repository={"full_name": "org/demo", "sha": BASE},
        paths=list(BEFORE),
        delivery={
            "base": "main",
            "head": "agentstudio/run-8",
            "fingerprint": "0" * 64,
            "login": "octo",
            "title": "task",
            "body": "",
        },
    )

    def attempt():
        return publisher.push(run, KEY, BEFORE, AFTER, lambda: None)

    forge.base = "f" * 40
    with pytest.raises(RunError, match="目标分支已更新"):
        attempt()
    assert not forge.posts
    forge.base = BASE
    forge.lose_response = True
    with pytest.raises(HTTPException):
        attempt()
    forge.commit["message"] = "someone else's work"
    with pytest.raises(RunError, match="不会覆盖"):
        attempt()
    assert sum(path == "/git/refs" for path, _ in forge.posts) == 1


def test_missing_team_review_is_blocked(client, job):
    path, approve, _ = job
    with publisher.Session(None) as db, db.begin():
        run = db.get(Run, int(path.split("/")[-1]))
        run.team = {"agents": []}
    assert client.post(path + "/decision", json=approve).status_code == 409


def test_newly_private_repo_blocks_issue_reads_and_writes(client, job, forge):
    path, approve, publish = job
    client.post(path + "/decision", json=approve)
    client.post(path + "/publish", json=publish)
    run = publisher.claim_delivery()
    forge.private = True
    with pytest.raises(HTTPException, match="可见性"):
        publisher.push(run, KEY, BEFORE, AFTER, lambda: None)
    pid = client.get("/api/projects").json()[0]["id"]
    assert client.get(f"/api/projects/{pid}/issues").status_code == 409
    assert not forge.posts


@pytest.fixture
def published(client, job, monkeypatch, forge):
    monkeypatch.setattr(ci, "Session", publisher.Session)
    monkeypatch.setattr(ci, "POLL", 0)

    async def reconstruct(run):
        return (AFTER, {"orders.mjs": b64(b"fix\n")}) if run.repair else (BEFORE, AFTER)

    monkeypatch.setattr(publisher, "reconstruct", reconstruct)
    path, approve, publish = job
    with publisher.Session(None) as db, db.begin():
        run = db.get(Run, int(path.split("/")[-1]))
        model = {"vendor": "openai", "model": "sample"}
        run.team = {
            "pool": [model],
            "audit": {"status": "succeeded"},
            "agents": [
                {
                    **model,
                    "id": "A1",
                    "title": "test",
                    "task": "write tests",
                    "paths": ["test.js"],
                },
                {
                    **model,
                    "id": "A2",
                    "title": "fix",
                    "task": "fix orders",
                    "paths": ["orders.mjs"],
                },
                {**model, "id": "A3", "read_only": True, "paths": ["orders.mjs"]},
            ],
        }
    assert client.post(path + "/decision", json=approve).status_code == 200
    assert (
        client.post(
            path + "/publish", json={**publish, "auto_repair": True}
        ).status_code
        == 202
    )
    asyncio.run(publisher.process_delivery(publisher.claim_delivery()))
    assert client.get(path + "/delivery").json()["ci"]["state"] == "waiting"
    return path


def test_ci_loop(client, published, forge, monkeypatch, job):
    forge.conclusion = None
    assert ci.poll_one()
    assert client.get(published + "/delivery").json()["ci"]["state"] == "running"
    forge.conclusion = "failure"
    assert ci.poll_one() and ci.poll_one() and not ci.poll_one()
    info = client.get(published + "/delivery").json()["ci"]
    assert len(info["runs"]) == 1 and info["state"] == "failed"
    assert client.post(published + "/ci/refresh").status_code == 409
    path = f"/api/runs/{info['repair_id']}"
    task = client.get(path).json()
    assert task["status"] == "queued" and task["delivery"] is None
    assert task["repair"]["owners"] == ["A2"] and task["repository"]["sha"] == COMMIT
    calls = []

    async def source(repo):
        assert repo["sha"] == COMMIT
        return AFTER

    async def sandbox(self, payload, *args):
        if payload["kind"] == "diff":
            return {"diff": "review this correction", "paths": ["orders.mjs"]}
        if payload["kind"] == "project-check":
            return {"code": 0, "ms": 3, "output": "checked"}
        prompt = payload["prompt"]
        assert "Expected paid page" in prompt
        calls.append(prompt)
        if "最终代码审查" in prompt:
            return {
                "files": payload["files"],
                "answer": json.dumps(
                    {"approved": True, "findings": [], "summary": "ok"}
                ),
            }
        assert "fix orders" in prompt and "write tests" not in prompt
        return {"files": {"orders.mjs": b64(b"fix\n")}, "answer": "done"}

    monkeypatch.setattr(team, "source", source)
    monkeypatch.setattr(team.Sandbox, "run", sandbox)
    with publisher.Session(None) as db, db.begin():
        run = db.get(Run, info["repair_id"])
        run.team = dict(run.team)
        run.diff, run.paths, run.verified = asyncio.run(
            team.collaborate(run, {"openai": "key"}, lambda *_: None, {})
        )
        run.status = "succeeded"
    assert len(calls) == 2
    task = client.get(path).json()
    assert task["checks"]["state"] == "passed"
    publish = {**job[2], "fingerprint": task["fingerprint"]}
    assert client.post(path + "/publish", json=publish).status_code == 409
    assert forge.head == COMMIT
    assert (
        client.post(
            path + "/decision",
            json={"fingerprint": task["fingerprint"], "decision": "approved"},
        ).status_code
        == 200
    )
    assert client.post(path + "/publish", json=publish).status_code == 202
    asyncio.run(publisher.process_delivery(publisher.claim_delivery()))
    result = client.get(path + "/delivery").json()
    assert result["state"] == "published", result
    assert result["result"]["commit"] == FIX and result["result"]["number"] == 42
    assert [p for p, _ in forge.posts].count("/pulls") == 1
    assert forge.posts[-1][1] == {"force": False, "sha": FIX}
    assert ci.poll_one() and ci.poll_one() and not ci.poll_one()
    assert client.get(path + "/delivery").json()["ci"]["state"] == "passed"
    assert client.post(path + "/ci/refresh").status_code == 200
    assert client.post(path + "/ci/refresh").status_code == 409


@pytest.mark.parametrize(
    "case", ["closed", "moved", "cancelled", "opt_out", "limit", "empty", "disabled"]
)
def test_no_false_repairs(case, client, published, forge):
    if case == "closed":
        forge.pr["state"] = "closed"
    elif case == "moved":
        forge.pr["head"]["sha"] = "0" * 40
    elif case == "cancelled":
        forge.conclusion = "cancelled"
    elif case == "disabled":
        client.delete("/api/github")
    else:
        with publisher.Session(None) as db, db.begin():
            run = db.get(Run, int(published.split("/")[-1]))
            if case == "limit":
                run.repair = {"round": 2}
            if case == "opt_out":
                run.delivery = {**run.delivery, "auto_repair": False}
            if case == "empty":
                forge.empty = True
                run.delivery = {
                    **run.delivery,
                    "ci": {
                        "started": (now() - timedelta(minutes=6)).isoformat(),
                        "runs": [],
                        "state": "waiting",
                    },
                }
    assert ci.poll_one()
    ci.poll_one()
    info = client.get(published + "/delivery").json()["ci"]
    assert "repair_id" not in info and not ci.poll_one()
    assert info["state"] == {
        "closed": "stopped",
        "moved": "stopped",
        "cancelled": "incomplete",
        "disabled": "stopped",
        "empty": "none",
    }.get(case, "failed")


def test_cannot_approve_failed_checks(client, job):
    path, approve, _ = job
    with publisher.Session(None) as db, db.begin():
        db.get(Run, int(path.split("/")[-1])).checks = {"state": "failed"}
    assert client.post(path + "/decision", json=approve).status_code == 409


@pytest.mark.parametrize("choice", ["A2", "lead", "A6", ""])
def test_diagnose_without_annotations(choice):
    model = {"vendor": "deepseek", "model": "coder"}
    repair = {
        "agents": [{**model, "id": "A2", "task": "fix orders", "title": "orders"}],
        "owners": [],
        "feedback": "failed assertion",
    }

    async def invoke(row, files, prompt, mode):
        assert mode == "route" and "failed assertion" in prompt
        return {
            "files": files,
            "answer": json.dumps({"agents": [choice] if choice else []}),
        }

    work = team.route_repair(repair, {}, {}, invoke, [model])
    if choice == "A2":
        assert list(asyncio.run(work)) == [2]
    else:
        with pytest.raises(RunError):
            asyncio.run(work)


def test_ci_does_not_start_during_other_work(client, published, forge):
    with publisher.Session(None) as db, db.begin():
        root = db.get(Run, int(published.split("/")[-1]))
        busy = Run(
            project_id=root.project_id,
            owner_id=root.owner_id,
            prompt="other",
            skills={},
            vendor="fixture",
            model="demo",
        )
        db.add(busy)
        db.flush()
        busy_id = busy.id
    ci.poll_one()
    ci.poll_one()
    assert client.get(published + "/delivery").json()["ci"]["state"] == "busy"
    client.post(f"/api/runs/{busy_id}/cancel")
    forge.pr["state"] = "closed"
    ci.poll_one()
    result = client.get(published + "/delivery").json()["ci"]
    assert result["state"] == "stopped" and "repair_id" not in result
