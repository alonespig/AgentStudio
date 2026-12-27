"""Read a public GitHub repository's root listing at an immutable revision."""

import asyncio
import re
from urllib.parse import quote

import httpx
from fastapi import HTTPException

from .snapshots import RunError, source

REPO = re.compile(r"https://github\.com/([A-Za-z0-9-]{1,39})/([A-Za-z0-9_.-]{1,104})/?")


def info(client, path: str):
    response = client.get(path)
    if response.status_code == 404:
        raise HTTPException(404, "找不到公开仓库或分支，请检查地址与分支名")
    if response.status_code in (403, 429):
        raise HTTPException(
            429, "GitHub 拒绝访问或已达到访问频率上限，请稍后重试或填写完整提交 SHA"
        )
    if response.is_redirect:
        raise HTTPException(422, "仓库或分支已迁移，请填写最新地址")
    response.raise_for_status()
    return response.json()


def import_public_repo(url: str, branch: str = "", secret: str | None = None) -> dict:
    match = REPO.fullmatch(url)
    if not match:
        raise HTTPException(
            422, "请填写 https://github.com/所有者/仓库名 格式的公开仓库地址"
        )
    owner, name = match.groups()
    name = name.removesuffix(".git")
    if not name.strip("."):
        raise HTTPException(422, "仓库名称无效")
    if re.fullmatch("[0-9a-fA-F]{40}", branch):
        # This handler runs on a synchronous FastAPI worker thread.
        meta = {
            "full_name": f"{owner}/{name}",
            "branch": branch.lower(),
            "sha": branch.lower(),
        }
        try:
            files = asyncio.run(source(meta))
        except RunError as exc:
            raise HTTPException(422, str(exc)) from exc
        roots = sorted({(path.partition("/")[0], "/" in path) for path in files})
        return {
            **meta,
            "truncated": len(roots) > 100,
            "entries": [{"name": key, "folder": folder} for key, folder in roots[:100]],
        }
    base = f"https://api.github.com/repos/{owner}/{name}"
    try:
        with httpx.Client(timeout=8, trust_env=False, follow_redirects=False) as client:
            if secret:
                client.headers["Authorization"] = "Bearer " + secret
            repo = info(client, base)
            if (
                repo["private"]
                or repo["full_name"].lower() != f"{owner}/{name}".lower()
            ):
                raise HTTPException(422, "仅支持地址匹配的公开仓库")
            ref = branch or repo["default_branch"]
            if (
                not ref
                or ".." in ref
                or ref.startswith(("/", "."))
                or any(p in ("", ".", "..") for p in ref.split("/"))
            ):
                raise HTTPException(422, "分支名无效")
            commit = info(client, base + "/branches/" + quote(ref, safe=""))["commit"]
            sha = commit["sha"]
            tree = commit["commit"]["tree"]["sha"]
            if not all(re.fullmatch("[0-9a-f]{40}", x) for x in [tree, sha]):
                raise ValueError
            listing = info(client, base + "/git/trees/" + tree)
            return {
                "id": repo["id"],
                "full_name": repo["full_name"],
                "branch": ref,
                "sha": sha,
                "truncated": bool(listing["truncated"] or len(listing["tree"]) > 100),
                "entries": [
                    {"name": item["path"], "folder": item["type"] == "tree"}
                    for item in listing["tree"][:100]
                ],
            }
    except (httpx.HTTPError, KeyError, ValueError, TypeError):
        raise HTTPException(
            502, "无法读取 GitHub 仓库信息，请检查网络或稍后重试"
        ) from None
