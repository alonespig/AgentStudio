from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db import Run
from app.gitstore import repository
from app.handoff import handoff
from app.integration import Batch, assemble
from app.snapshots import b64


def test_handoff_ignores_later_conversations_and_rejects_changed_version():
    engine = create_engine("sqlite://")
    Run.__table__.create(engine)
    main = {"name": "work", "base": "base", "head": "current"}
    room = SimpleNamespace(
        owner_id=1, id=4, archived=False, repository=None, branches=[main]
    )
    with Session(engine) as db:
        for i in range(19, 55):
            db.add(
                Run(
                    id=i,
                    owner_id=1,
                    room_id=4,
                    project_id=5,
                    status="succeeded",
                    vendor="deepseek",
                    model="test",
                    prompt="task",
                    skills={},
                    paths=["x"],
                    repository={"branch": "main"},
                    delivery={"state": "approved"},
                    checks={"state": "skipped"},
                    session={
                        "branch": "work",
                        "head": "current",
                        "mode": "check" if i == 19 else "solo",
                        "publish_head": "current",
                    },
                )
            )
        db.flush()
        status = handoff(db, room)
        assert status["run"] == 19 and status["action"] == "approved"
        assert status["checks"] == "skipped"
        main["head"] = "new"
        assert handoff(db, room)["action"] == "check"
        main["head"] = "current"
        db.get(Run, 19).checks = {"state": "failed"}
        assert handoff(db, room)["action"] == "failed"
        latest = db.get(Run, 54)
        latest.session = {**latest.session, "mode": "check"}
        assert handoff(db, room)["run"] == 54
        previous = db.get(Run, 19)
        previous.checks = {"state": "passed"}
        previous.delivery = {
            "state": "published",
            "result": {"url": "https://github.com/example/repo/pull/1"},
        }
        assert handoff(db, room)["run"] == 19
        assert handoff(db, room)["action"] == "published"


def test_conflict_resolution_bound_to_reviewed_heads():
    room = SimpleNamespace(id=1, bundle=b"")
    with repository(room) as git:
        head = git.commit("task/1/integration", {"f": b64(b"original")}, "base")
        room.branches = [{"state": "main", "head": head}]
        heads = {}
        for k in ["a", "b"]:
            name = "task/1/" + k
            heads[name] = git.commit(name, {"f": b64(k.encode())}, k, head)
            room.branches.append(
                {"name": name, "head": heads[name], "base": head, "state": "open"}
            )
        room.branches[2]["requires"] = ["task/1/a"]
        form = Batch(target=head, heads=heads)
        with pytest.raises(HTTPException):
            assemble(
                git, room, Batch(target=head, heads={"task/1/b": heads["task/1/b"]})
            )
        preview = assemble(git, room, form)[2]
        assert preview["conflicts"]["f"]["theirs"] == b64(b"b")
        form.resolutions = {"task/1/b": {"f": b64(b"both")}}
        preview = assemble(git, room, form)[2]
        assert "+both" in preview["patch"]
        form.confirm = True
        form.fingerprint = preview["fingerprint"]
        assert assemble(git, room, form)[1] == {"f": b64(b"both")}
        form.resolutions["task/1/b"]["f"] = b64(b"edited")
        with pytest.raises(HTTPException):
            assemble(git, room, form)
        form.target = "0" * 40
        with pytest.raises(HTTPException):
            assemble(git, room, form)
