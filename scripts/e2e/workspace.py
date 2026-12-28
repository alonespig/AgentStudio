"""From the project root, run with the backend venv after frontend build and npm ci --prefix scripts/e2e."""

import asyncio
import json
import os
import secrets
import socket
import sys
from pathlib import Path
from types import SimpleNamespace

import uvicorn
from cryptography.fernet import Fernet
from dotenv import dotenv_values
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

ROOT = Path(__file__).resolve().parents[2]


async def scenario(schema):
    # Load the application only after selecting a fresh schema and ephemeral key.
    sys.path.insert(0, str(ROOT / "backend"))
    from app import sandbox, worker
    from app.auth import Identity, make_user
    from app.db import Base, Project, Provider, engine, now
    from app.gitstore import repository
    from app.integrations import vault
    from app.main import app
    from app.snapshots import RunError, b64

    with engine.begin() as conn:
        if conn.scalar(text("select current_schema()")) != schema:
            raise RuntimeError("Test database schema mismatch")
        Base.metadata.create_all(conn)

    with Session(engine) as db, db.begin():
        account = make_user(Identity(email="lead@example.com"), db, admin=True)
        uid = account.account.id
        db.add(
            Provider(
                owner_id=uid,
                vendor="deepseek",
                models=["deepseek-v4-pro", "deepseek-flash"],
                suffix="test",
                checked_at=now(),
                encrypted_key=vault().encrypt(b"fixture").decode(),
            )
        )
        db.add(Project(owner_id=uid, name="Workspace", description="Browser test"))

    async def fake_run(self, job, *args):
        kind = job["kind"]
        if kind == "ide":
            while True:
                ctl = await self.steering.get()
                if ctl["action"] == "stop":
                    return {"kind": "closed"}
                if ctl["action"] == "command":
                    self.emit("output", "console-ok")
        if kind == "project-check":
            return {"code": 0, "output": "fixture", "ms": 1}
        if kind == "diff":
            before, after = job["before"], job["after"]
            paths = sorted(
                p for p in before.keys() | after.keys() if before.get(p) != after.get(p)
            )
            with repository(SimpleNamespace(bundle=None)) as git:
                base = git.commit("task/1/base", before, "base")
                new = git.commit("task/1/new", after, "new", base)
                return {"diff": git.diff(base, new), "paths": paths}
        if kind != "run":
            raise AssertionError(kind)
        self.emit("command", "ls")
        await asyncio.sleep(0.3)
        files = job["files"].copy()
        self.emit(
            "usage",
            json.dumps(
                {
                    "inputTokens": 1100,
                    "cachedInputTokens": 100,
                    "outputTokens": 100,
                    "totalTokens": 1200,
                }
            ),
        )
        if "legacy-token-test" in job["prompt"]:
            raise RunError("Harness 执行中断：主会话中断 · max-tokens")
        if "recovery-test" in job["prompt"]:
            if "draft.py" not in files:
                self.checkpoint({"draft.py": b64(b"saved = 42\n")})
                await asyncio.sleep(30)
                raise AssertionError("Expected a pause")
            assert files["draft.py"] == b64(b"saved = 42\n")
            files["draft.py"] = b64(b"saved = 42\nverified = True\n")
            answer = "Recovered draft"
        elif "add-test" in job["prompt"]:
            assert job["engine"] == "dsh" and job["members"][0] == "deepseek-flash"
            emit = self.harness_event
            for actor in ["A1", "A2"]:
                emit({"event": "start", "actor": actor})
                emit({"event": "model", "actor": actor, "model": job["members"][0]})
                emit(
                    {
                        "event": "label",
                        "actor": actor,
                        "title": "后端开发" if actor == "A1" else "补充测试",
                    }
                )
            emit(
                {"event": "peer", "actor": "A1", "target": "A2", "text": "contract-42"}
            )
            emit(
                {
                    "event": "task",
                    "actor": "lead",
                    "key": "task-1",
                    "state": "completed",
                    "owner": "A1",
                    "title": "实现接口",
                }
            )
            assert "main.py" in files
            files["test_main.py"] = b64(
                b"from main import answer\n\ndef test_answer():\n    assert answer() == 42\n"
            )
            for actor in ["A1", "A2"]:
                emit({"event": "finish", "actor": actor, "success": True})
            answer = "Both files verified"
        else:
            files["main.py"] = b64(b"def answer():\n    return 42\n")
            answer = "Code added"
        self.emit("text", answer)
        return {"files": files, "answer": answer}

    sandbox.Sandbox.run = fake_run
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        server = uvicorn.Server(
            uvicorn.Config(app, log_level="warning", access_log=False)
        )
        serving = asyncio.create_task(server.serve(sockets=[sock]))
        consuming = asyncio.create_task(worker.consume())
        try:
            async with asyncio.timeout(15):
                while not server.started:
                    if serving.done():
                        await serving
                        raise RuntimeError("API unavailable")
                    await asyncio.sleep(0.05)
            client = await asyncio.create_subprocess_exec(
                "node",
                "workspace.mjs",
                cwd=Path(__file__).parent,
                env={
                    **{
                        k: v
                        for k, v in os.environ.items()
                        if k not in {"DATABASE_URL", "PROVIDER_KEY"}
                    },
                    "E2E_API": f"http://127.0.0.1:{port}",
                    "TEMP_PASS": account.temporary_password,
                },
            )
            if await client.wait():
                raise RuntimeError("Workspace regression failed")
        finally:
            server.should_exit = True
            consuming.cancel()
            await asyncio.gather(consuming, return_exceptions=True)
            await serving
            engine.dispose()


def main():
    url = make_url(
        os.getenv("E2E_DATABASE_URL") or dotenv_values(ROOT / ".env")["DATABASE_URL"]
    )
    if (
        url.host not in ("127.0.0.1", "localhost", "::1")
        or url.query
        or not url.drivername.startswith("postgresql")
    ):
        raise RuntimeError("Use a local PostgreSQL database without URL options")
    schema = "e2e_" + secrets.token_hex(12)
    admin = create_engine(url)
    with admin.begin() as conn:
        conn.execute(text(f'CREATE SCHEMA "{schema}"'))
    try:
        os.environ.update(
            DATABASE_URL=url.update_query_dict(
                {"options": f"-csearch_path={schema}"}
            ).render_as_string(hide_password=False),
            COOKIE_SECURE="false",
            PROVIDER_KEY=Fernet.generate_key().decode(),
            STUDIO_TEAM_LIMIT="2",
        )
        asyncio.run(scenario(schema))
    finally:
        with admin.begin() as conn:
            conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin.dispose()


if __name__ == "__main__":
    main()
