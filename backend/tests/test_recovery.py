from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app import recovery
from app.db import Base, Draft, Room, Run, User
from app.forge import digest
from app.gitstore import repository
from app.recovery import Consent, apply, delta, preview, restore, resume
from app.snapshots import RunError, b64


def test_recover_create_delete_and_reject_diverging_base():
    start = {"old": b64(b"old")}
    end = {"new": b64(b"new")}
    draft = SimpleNamespace(base=digest(start), edits=delta(start, end))
    assert restore(start, draft) == end
    with pytest.raises(RunError):
        restore({}, draft)
    for path in [
        "../escape",
        ".git/config",
        ".env.local",
        "secret.pem",
        "node_modules/a",
    ]:
        with pytest.raises(RunError):
            apply(start, {path: b64(b"noop")})


@pytest.fixture
def store(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    monkeypatch.setattr(recovery, "engine", engine)
    with Session(engine, expire_on_commit=False) as db:
        user = User(
            id=1,
            email="test@example.com",
            password_hash="!",
            active=True,
            must_change_password=False,
        )
        room = Room(id=1, owner_id=1, project_id=1, title="test", bundle=b"")
        name = "task/1/integration"
        with repository(room, True) as git:
            head = git.commit(name, {}, "start")
        room.branches = [{"head": head, "name": name, "base": head, "state": "main"}]
        run = Run(
            id=1,
            owner_id=1,
            project_id=1,
            room_id=1,
            prompt="test",
            vendor="deepseek",
            model="m",
            status="running",
            skills={},
            session={
                "head": head,
                "mode": "solo",
                "branch": name,
                "lead": {"vendor": "deepseek", "model": "m"},
                "skills": [],
            },
        )
        db.add_all([user, room, run])
        db.commit()
        ws = SimpleNamespace(
            run=run, origins={"solo": {}}, emit=lambda *_: None, saved=set()
        )
        recovery.save(ws, {"id": "solo"}, {}, {}, {"ok": b64(b"yes")})
        recovery.save(
            ws, {"id": "solo"}, {"paths": ["other"]}, {}, {"ok": b64(b"forbidden")}
        )
        recovery.save(ws, {"id": "solo"}, {}, {}, {".env": b64(b"secret")})
        run.status = "failed"
        recovery.mark_finished(db, run)
        db.commit()
        yield db, user, run, room


def test_draft_survives_failure_and_resume_is_single_use(store):
    db, user, run, room = store
    assert run.session["recovery"]["drafts"] == ["solo"]
    with pytest.raises(HTTPException) as error:
        preview(1, SimpleNamespace(id=2), db)
    assert error.value.status_code == 404
    result = preview(1, user, db)
    assert "+yes" in result["drafts"][0]["patch"]
    consent = Consent(confirm=True, fingerprint=result["fingerprint"])
    child = resume(1, consent, user, db)
    assert child.session["resumed_from"] == 1
    assert restore({}, db.get(Draft, (child.id, "solo"))) == {"ok": b64(b"yes")}
    with pytest.raises(HTTPException):
        resume(1, consent, user, db)
    assert len(room.branches) == 1


def test_changed_head_never_overwritten_and_requires_new_preview(store):
    db, user, _run, room = store
    key = preview(1, user, db)["fingerprint"]
    with repository(room, True) as git:
        head = git.commit(
            room.branches[0]["name"],
            {"ok": b64(b"manual")},
            "manual",
            room.branches[0]["head"],
        )
    room.branches = [{**room.branches[0], "head": head}]
    db.commit()
    with pytest.raises(HTTPException):
        resume(1, Consent(confirm=True, fingerprint=key), user, db)
    result = preview(1, user, db)
    assert result["stale"]
    resume(
        1, Consent(confirm=True, fingerprint=result["fingerprint"], fork=True), user, db
    )
    assert room.branches[0]["head"] == head
    assert room.branches[1]["has_changes"]
