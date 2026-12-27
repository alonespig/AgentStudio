"""Trusted publisher. A sandbox reconstructs the approved bytes without seeing credentials."""

import asyncio
import base64
import logging
import re
from datetime import timedelta
from hashlib import sha1
from urllib.parse import quote

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, undefer

from .db import Run, RunEvent, User, engine, now
from .delivery import eligible, same_project, validate_base
from .forge import call, github, repo_path, token, verify_repo
from .runs import fingerprint
from .sandbox import Sandbox
from .snapshots import RunError, source, validate_files, validate_path

log = logging.getLogger("publisher")


def oid(data):
    # GitHub's Git data API uses Git blob object IDs for content comparison.
    return sha1(
        f"blob {len(data)}\0".encode() + data, usedforsecurity=False
    ).hexdigest()


def claim_delivery():
    with Session(engine, expire_on_commit=False) as db, db.begin():
        status = Run.delivery["state"].as_string()
        for old in db.scalars(
            select(Run)
            .where(status == "publishing", Run.heartbeat < now() - timedelta(minutes=6))
            .with_for_update(skip_locked=True)
        ):
            old.delivery = {
                **old.delivery,
                "state": "error",
                "error": "上次发布中断，请重试以核对已有分支和 PR",
            }
        run = db.scalar(
            select(Run)
            .options(undefer(Run.diff))
            .where(status == "pending")
            .order_by(Run.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if run:
            run.delivery = {**run.delivery, "state": "publishing"}
            run.heartbeat = now()
        return run


def authorized(db, run):
    user = db.get(User, run.owner_id)
    item = run.delivery
    if (
        not user
        or not user.active
        or user.must_change_password
        or not user.github_key
        or user.github_login != item["login"]
    ):
        raise RunError("发布账号已停用或 GitHub 授权已变化")
    eligible(run)
    same_project(db, run)
    if (
        run.vendor == "fixture"
        or item["state"] != "publishing"
        or item["reviewer"] != run.owner_id
        or item["fingerprint"] != fingerprint(run)
        or not run.repository
    ):
        raise RunError("审批凭据已失效")
    validate_base((run.repair or {}).get("original", run.repository), item["base"])
    return token(user)


async def reconstruct(run):
    before = await source(run.repository, run.owner_id)
    box = Sandbox(run.id, lambda *_: None)
    result = await box.run({"kind": "apply", "before": before, "patch": run.diff})
    after = validate_files(result["files"])
    changed = {p for p in before.keys() | after.keys() if before.get(p) != after.get(p)}
    if result["paths"] != run.paths or changed != set(run.paths):
        raise RunError("补丁复核的文件清单不匹配，请重新生成任务")
    return before, after


def push(run, secret, before, after, check_access):
    item = run.delivery
    repo = run.repository
    name = repo["full_name"]
    prefix = repo_path(name)
    sha = repo["sha"]
    repair = getattr(run, "repair", None)
    base, head = item["base"], item["head"]
    message = f"AgentStudio task {run.id}\n\nReviewed: {item['fingerprint']}"
    with github(secret) as client:

        def api(path, **kw):
            return call(client, prefix + path, **kw)

        def ref(branch, missing=False):
            obj = api("/git/ref/heads/" + quote(branch, safe="/"), missing=missing)
            if obj is None:
                return None
            if (
                obj["ref"] != "refs/heads/" + branch
                or obj["object"]["type"] != "commit"
            ):
                raise RunError("远端分支引用异常")
            return obj["object"]["sha"]

        def check_base():
            if ref(base) != (repair["original"]["sha"] if repair else sha):
                raise RunError("目标分支已更新，请更新项目版本后重新运行并审批")

        if call(client, "/user")["login"] != item["login"]:
            raise RunError("GitHub 身份与发布确认不一致")
        verify_repo(client, repo)

        def open_pull(expected):
            pr = api("/pulls/" + str(repair["number"]))
            if (
                pr["state"] != "open"
                or pr["head"]["ref"] != head
                or pr["head"]["sha"] != expected
                or pr["base"]["ref"] != base
                or pr["head"]["repo"]["full_name"].lower() != name.lower()
            ):
                raise RunError("原 PR 已关闭或分支发生变化，请重新检查")
            return pr

        check_base()
        if repair:
            if (
                head != repair["head"]
                or not head.startswith("agentstudio/run-")
                or head == base
            ):
                raise RunError("无效的返工目标")
            open_pull(ref(head))
        parent = api("/git/commits/" + sha)["tree"]["sha"]
        listing = api("/git/trees/" + parent, params={"recursive": "1"})
        if listing["truncated"]:
            raise RunError("远端文件列表不完整，停止发布")
        entries = {e["path"]: e for e in listing["tree"]}
        tree = []
        for path in run.paths:
            validate_path(path)
            old = entries.get(path)
            if (old is None) != (path not in before) or (
                old
                and (
                    old["type"] != "blob"
                    or old["mode"] not in ("100644", "100755")
                    or old["sha"] != oid(base64.b64decode(before[path]))
                )
            ):
                raise RunError("远端原始文件与补丁基线不一致 · " + path)
            components = path.split("/")
            if any(
                entries.get("/".join(components[:n]), {}).get("type", "tree") != "tree"
                for n in range(1, len(components))
            ):
                raise RunError("不支持文件与目录互换")
            tree.append(
                {"path": path, "type": "blob", "mode": old["mode"] if old else "100644"}
            )
        check_access()
        # The base tree preserves all omitted files, including workflows and executable modes.
        for entry in tree:
            path = entry["path"]
            if path not in after:
                entry["sha"] = None
                continue
            raw = base64.b64decode(after[path])
            try:
                if b"\0" in raw:
                    raise ValueError
                entry["content"] = raw.decode()
            except ValueError:
                blob = api(
                    "/git/blobs", data={"content": after[path], "encoding": "base64"}
                )
                if blob["sha"] != oid(raw):
                    raise RunError("GitHub 二进制文件校验失败")
                entry["sha"] = blob["sha"]
        target = api("/git/trees", data={"base_tree": parent, "tree": tree})["sha"]
        if not re.fullmatch("[a-f0-9]{40}", target):
            raise RunError("无效的远端文件树")
        # Compare all blob IDs before exposing a new branch.
        built = api("/git/trees/" + target, params={"recursive": "1"})

        def leaves(rows):
            return {
                e["path"]: (e["mode"], e["sha"]) for e in rows if e["type"] != "tree"
            }

        expected = leaves(listing["tree"])
        for entry in tree:
            path = entry["path"]
            if path in after:
                expected[path] = (entry["mode"], oid(base64.b64decode(after[path])))
            else:
                expected.pop(path)
        if built["truncated"] or leaves(built["tree"]) != expected:
            raise RunError("远端文件树与审批内容不一致，已阻止创建分支")
        commit = ref(head, missing=True)
        if commit and not (repair and commit == sha):
            existing = api("/git/commits/" + commit)
            if (
                existing["tree"]["sha"] != target
                or existing["message"] != message
                or [p["sha"] for p in existing["parents"]] != [sha]
            ):
                raise RunError("同名分支已有其他改动，不会覆盖")
        else:
            commit = api(
                "/git/commits",
                data={"tree": target, "message": message, "parents": [sha]},
            )["sha"]
            check_access()
            check_base()
            if repair:
                open_pull(sha)
                if ref(head) != sha:
                    raise RunError("工作分支已更新，禁止覆盖")
                api(
                    "/git/refs/heads/" + quote(head, safe="/"),
                    data={"sha": commit, "force": False},
                    patch=True,
                )
            else:
                api("/git/refs", data={"ref": "refs/heads/" + head, "sha": commit})

        def matches(pr):
            return (
                pr["head"]["sha"] == commit
                and pr["head"]["ref"] == head
                and pr["base"]["ref"] == base
                and pr["head"]["repo"]["full_name"].lower() == name.lower()
            )

        existing = (
            [open_pull(commit)]
            if repair
            else api(
                "/pulls",
                params={
                    "state": "all",
                    "head": name.split("/")[0] + ":" + head,
                    "base": base,
                },
            )
        )
        if existing:
            pr = existing[0]
        else:
            check_access()
            check_base()
            if ref(head) != commit:
                raise RunError("工作分支已变化，已停止创建 PR")
            body = item["body"]
            if run.issue:
                body += f"\n\nRefs #{run.issue['number']}"
            pr = api(
                "/pulls",
                data={"base": base, "head": head, "title": item["title"], "body": body},
            )
        if not matches(pr):
            raise RunError("远端 PR 与已审批提交不一致，请人工检查")
        number = int(pr["number"])
        return {
            "number": number,
            "url": f"https://github.com/{name}/pull/{number}",
            "commit": commit,
        }


def publish_verified(run, before, after):
    def check():
        with Session(engine) as db:
            current = db.get(Run, run.id)
            if current.delivery.get("request") != run.delivery["request"]:
                raise RunError("发布请求已变化")
            return authorized(db, current)

    return push(run, check(), before, after, check)


async def process_delivery(run):
    error = None
    published = None
    try:
        with Session(engine) as db:
            authorized(db, run)
        async with asyncio.timeout(90):
            before, after = await reconstruct(run)
        published = await asyncio.to_thread(publish_verified, run, before, after)
    except HTTPException as exc:
        error = str(exc.detail)
    except RunError as exc:
        error = str(exc)
    except Exception as exc:  # noqa: BLE001 - never persist raw HTTP exceptions
        log.error("Publication %s failed (%s)", run.id, type(exc).__name__)
        error = "发布失败，请检查 GitHub 连接和执行环境后重试"
    with Session(engine) as db, db.begin():
        current = db.get(Run, run.id, with_for_update=True)
        if current.delivery.get("request") != run.delivery["request"]:
            return
        current.delivery = {
            **current.delivery,
            "state": "error" if error else "published",
            "error": error,
            "result": published,
            "completed_at": now().isoformat(),
        }
        if published:
            current.ci_next = now()
            current.delivery = {
                **current.delivery,
                "ci": {"state": "waiting", "runs": [], "started": now().isoformat()},
            }
        db.add(
            RunEvent(
                run_id=run.id,
                kind="approval",
                message=error
                or f"已{'更新' if run.repair else '创建'} PR #{published['number']}",
            )
        )
