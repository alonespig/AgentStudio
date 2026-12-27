from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.forge import digest
from app.gitstore import repository
from app.integration import merge_checked, sources
from app.snapshots import b64


def test_batch_merge_honors_review_and_original_heads():
    room = SimpleNamespace(bundle=b"", archived=False)
    with repository(room, True) as git:
        main = git.commit("task/1/integration", {}, "base")
        first = {"a": b64(b"hello")}
        second = {"b": b64(b"world")}
        a = git.commit("task/1/a", first, "A", main)
        b = git.commit("task/1/b", second, "B", main)
        room.branches = [
            {"name": "task/1/integration", "head": main, "state": "main"},
            {
                "name": "task/1/a",
                "base": main,
                "head": a,
                "run": 2,
                "actor": "A1",
                "state": "open",
            },
            {
                "name": "task/1/b",
                "base": main,
                "head": b,
                "run": 2,
                "actor": "A2",
                "state": "open",
            },
        ]
    run = SimpleNamespace(
        id=2,
        room_id=1,
        paths=["a", "b"],
        session={
            "head": main,
            "branch": "task/1/integration",
            "candidate_digest": digest(first | second),
        },
        team={
            "agents": [
                {
                    "id": v["actor"],
                    "status": "succeeded",
                    "branch": v["name"],
                    "commit": v["head"],
                }
                for v in room.branches[1:]
            ]
        },
    )
    with repository(room) as git:
        rows = sources(room, run)
        assert merge_checked(git, room.branches[0], rows, run) == first | second
        run.session["candidate_digest"] = digest(first)
        with pytest.raises(HTTPException):
            merge_checked(git, room.branches[0], rows, run)
        run.session.pop("candidate_digest")
        head = git.commit("task/1/compare", first | second, "compare", main)
        run.diff = git.diff(main, head)
        assert merge_checked(git, room.branches[0], rows, run) == first | second
        run.diff += "wrong"
        with pytest.raises(HTTPException):
            merge_checked(git, room.branches[0], rows, run)
    for index, key, value in [
        (0, "head", a),
        (2, "head", main),
        (2, "state", "rejected"),
        (1, "run", 4),
        (1, "requires", ["task/1/b"]),
    ]:
        saved = room.branches[index].copy()
        room.branches[index][key] = value
        with pytest.raises(HTTPException):
            sources(room, run)
        room.branches[index] = saved
