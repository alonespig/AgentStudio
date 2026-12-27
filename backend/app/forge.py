"""GitHub REST transport. Tokens are never included in run payloads or errors."""

import json
import re
from contextlib import contextmanager
from hashlib import sha256

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from .auth import Current
from .db import DB, GitHubApp, Project
from .github_app import PREFIX, token
from .integrations import KeyInput, vault

router = APIRouter()


@contextmanager
def github(secret=None):
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "AgentStudio"}
    if secret:
        headers["Authorization"] = "Bearer " + secret
    try:
        with httpx.Client(
            base_url="https://api.github.com",
            headers=headers,
            timeout=15,
            follow_redirects=False,
            trust_env=False,
        ) as client:
            yield client
    except (httpx.HTTPError, KeyError, TypeError, ValueError, IndexError) as exc:
        raise HTTPException(502, "GitHub 请求异常，请核对授权和网络后重试") from exc


def call(client, path, *, data=None, params=None, missing=False, patch=False):
    if not path.startswith(("/repos/", "/user")) or "://" in path:
        raise HTTPException(422, "无效的 GitHub 请求")
    r = (
        client.get(path, params=params)
        if data is None
        else (client.patch if patch else client.post)(path, json=data)
    )
    if r.status_code == 404 and missing:
        return None
    if r.status_code == 401:
        raise HTTPException(422, "GitHub 令牌无效或已过期")
    if r.status_code in (403, 429):
        raise HTTPException(429, "GitHub 拒绝访问，请检查仓库授权和请求限额")
    if r.status_code == 404:
        raise HTTPException(404, "找不到 GitHub 资源或无权访问")
    if r.status_code in (409, 422):
        raise HTTPException(409, "GitHub 拒绝修改，请检查分支、仓库规则和已有 PR")
    r.raise_for_status()
    return r.json()


@router.get("/github")
def connection(user: Current, db: DB):
    app = db.scalar(select(GitHubApp))
    return {
        "login": user.github_login,
        "via_app": (user.github_key or "").startswith(PREFIX),
        "install_url": f"https://github.com/apps/{app.slug}/installations/new"
        if app
        else None,
    }


@router.get("/github/repositories")
def repositories(user: Current, db: DB):
    if not (user.github_key or "").startswith(PREFIX):
        raise HTTPException(409, "请先绑定 GitHub App")
    secret = token(user)
    app_id = db.scalar(select(GitHubApp.id))
    db.rollback()
    return authorized_repositories(secret, app_id)


def authorized_repositories(secret, app_id):
    items = {}
    with github(secret) as client:
        # Only enumerate installations granted to this user and this app.
        def pages(path, field):
            for page in range(1, 11):
                rows = call(client, path, params={"per_page": 100, "page": page})[field]
                yield from rows
                if len(rows) < 100:
                    return

        for entry in pages("/user/installations", "installations"):
            if entry.get("suspended_at") or entry["app_id"] != app_id:
                continue
            path = f"/user/installations/{int(entry['id'])}/repositories"
            for repo in pages(path, "repositories"):
                if not repo.get("archived") and not repo.get("disabled"):
                    name = repo["full_name"]
                    repo_path(name)
                    items[name] = {
                        "id": repo["id"],
                        "name": name,
                        "private": bool(repo["private"]),
                        "description": (repo.get("description") or "")[:500],
                        "default_branch": repo["default_branch"],
                    }
                if len(items) >= 1000:
                    return sorted(items.values(), key=lambda row: row["name"].lower())
    return sorted(items.values(), key=lambda row: row["name"].lower())


@router.put("/github")
def connect(user: Current, db: DB, form: KeyInput):
    secret = form.key.get_secret_value().strip()
    if not re.fullmatch("[a-zA-Z0-9_]+", secret):
        raise HTTPException(422, "请输入有效的 GitHub Token")
    with github(secret) as client:
        login = call(client, "/user")["login"]
        if not re.fullmatch("[a-zA-Z0-9-]{1,39}", login):
            raise ValueError
    user.github_key = vault().encrypt(secret.encode()).decode()
    user.github_login = login
    db.commit()
    return {"login": login}


@router.delete("/github")
def disconnect(user: Current, db: DB):
    user.github_key = user.github_login = None
    db.commit()
    return {"login": None}


class IssueRef(BaseModel):
    model_config = ConfigDict(extra="forbid")
    number: int = Field(gt=0, le=2147483647)
    version: str = Field(pattern="^[0-9a-f]{64}$")


def digest(value):
    return sha256(
        json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode()
    ).hexdigest()


def repo_path(name):
    if not re.fullmatch(
        "[A-Za-z0-9-]{1,39}/[A-Za-z0-9_.-]{1,100}", name
    ) or not name.split("/")[1].strip("."):
        raise HTTPException(422, "仓库名称无效")
    return "/repos/" + name


def verify_repo(client, repo):
    name = repo["full_name"]
    info = call(client, repo_path(name))
    if (
        info["private"] != bool(repo.get("private"))
        or info["full_name"].lower() != name.lower()
        or info.get("archived")
        or (repo.get("id") and info["id"] != repo["id"])
    ):
        raise HTTPException(409, "仓库身份、可见性或归档状态已变化，请重新关联仓库")


def read_issues(repo, secret, number=None, page=1):
    name = repo["full_name"]
    base = repo_path(name)
    with github(secret) as client:
        verify_repo(client, repo)
        path = base + "/issues"
        if number:
            entries = [call(client, path + "/" + str(number))]
        else:
            entries = call(
                client, path, params={"state": "open", "per_page": 30, "page": page}
            )
        result = []
        for row in entries:
            if "pull_request" in row or row["state"] != "open":
                continue
            n = int(row["number"])
            if number and number != n:
                raise ValueError
            title = row["title"].strip()
            body = (row.get("body") or "").strip()
            result.append(
                {
                    "number": n,
                    "title": title[:256],
                    "url": f"https://github.com/{name}/issues/{n}",
                    "body": body[:4800],
                    "truncated": len(body) > 4800,
                    "version": digest([name, n, title, body, row.get("updated_at")]),
                }
            )
        if number and not result:
            raise HTTPException(422, "只能导入开放的 Issue，不能导入 PR 或已关闭的问题")
        return {"items": result, "more": not number and len(entries) == 30}


def resolve_issue(ref, repo, secret):
    item = read_issues(repo, secret, ref.number)["items"][0]
    if item["version"] != ref.version:
        raise HTTPException(409, "Issue 在预览后已更新，请重新导入")
    return {k: item[k] for k in ("number", "title", "url", "version")}


@router.get("/projects/{pid}/issues")
def issues(pid: int, db: DB, user: Current, number: int | None = None, page: int = 1):
    if (number is not None and not 1 <= number <= 2147483647) or not 1 <= page <= 1000:
        raise HTTPException(422, "Issue 编号或页码无效")
    project = db.scalar(
        select(Project).where(Project.owner_id == user.id, Project.id == pid)
    )
    if not project:
        raise HTTPException(404, "项目不存在")
    if not project.repository:
        raise HTTPException(409, "请先关联仓库")
    repo = project.repository
    secret = token(user)
    db.rollback()
    return read_issues(repo, secret, number, page)
