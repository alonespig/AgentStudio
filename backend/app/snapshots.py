"""Bounded inputs for the isolated execution worker. Never extract untrusted paths on the host."""

import asyncio
import base64
import io
import re
import stat
from hashlib import sha256
from zipfile import BadZipFile, ZipFile

import httpx

from .config import settings
from .integrations import SKILLS

LIMIT = 8 * 1024 * 1024
SAMPLE = """const orders = ['pending', 'pending', 'paid', 'paid', 'paid']
export function page(status, number) {
  const start = (number - 1) * 2
  return orders.map((state, i) => ({ state, id: i + 1 }))
    .slice(start, start + 2)
    .filter(order => !status || order.state === status)
    .map(order => order.id)
}
"""
SAMPLE_TASK = "修复 orders.mjs 中订单状态筛选发生在分页之后的错误。仅交换 filter 和 slice 的顺序，运行 Node 检查 paid 的第 1 页。"


class RunError(Exception):
    """Only user-safe error details may be exposed on the event stream."""


def b64(data: bytes):
    return base64.b64encode(data).decode("ascii")


def validate_path(name: str):
    parts = name.split("/")
    if (
        not name
        or len(name) > 320
        or len(parts) > 28
        or "\\" in name
        or any(ord(c) < 32 for c in name)
    ):
        raise RunError("工作区包含不安全的路径")
    if any(
        s.lower()
        in (
            "",
            ".",
            "..",
            ".git",
            ".github",
            ".codex",
            ".agents",
            ".ssh",
            ".aws",
            "node_modules",
            ".venv",
            ".npmrc",
            ".netrc",
            ".pypirc",
        )
        or s.lower().startswith(".env")
        or s.lower().endswith((".key", ".pem", ".p12"))
        for s in parts
    ):
        raise RunError("工作区包含受限路径")


def validate_files(files: dict):
    total = 0
    if not isinstance(files, dict) or len(files) > 1000:
        raise RunError("快照超过 1000 个文件")
    for name, value in files.items():
        validate_path(name)
        if not isinstance(value, str):
            raise RunError("无效的工作区文件")
        raw = base64.b64decode(value, validate=True)
        total += len(raw)
        if total > LIMIT:
            raise RunError("快照超过 8 MiB")
    return files


def unpack_public(content: bytes, expected_sha: str | None = None):
    files = {}
    size = 0
    try:
        with ZipFile(io.BytesIO(content)) as archive:
            if expected_sha and archive.comment != expected_sha.encode("ascii"):
                raise RunError("下载的快照与提交 SHA 不匹配")
            entries = archive.infolist()
            if len(entries) > 2400:
                raise RunError("仓库条目太多，请选择小型项目")
            for item in entries:
                if item.orig_filename != item.filename or "\\" in item.orig_filename:
                    raise RunError("仓库包含非标准文件名")
                if item.is_dir():
                    continue
                _, _, name = item.filename.partition("/")
                if stat.S_ISLNK(item.external_attr >> 16):
                    raise RunError("暂不支持包含符号链接的仓库")
                if name.startswith(
                    (".github/", ".agents/", ".codex/")
                ) or name.endswith(".env.example"):
                    continue
                validate_path(name)
                if name in files or name == ".gitmodules":
                    raise RunError("不支持重复文件或 Git 子模块")
                size += item.file_size
                if size > LIMIT or len(files) >= 1000:
                    raise RunError("仓库超出 8 MiB 或 1000 个文件的限制")
                files[name] = b64(archive.read(item))
    except (BadZipFile, RuntimeError, NotImplementedError) as exc:
        raise RunError("无法读取仓库归档") from exc
    if not files:
        raise RunError("没有可用的仓库文件")
    return validate_files(files)


def private_archive(repo, owner_id):
    from fastapi import HTTPException
    from sqlalchemy.orm import Session

    from .db import User, engine
    from .forge import github, repo_path, verify_repo
    from .github_app import PREFIX, token

    try:
        with Session(engine) as db:
            user = db.get(User, owner_id) if owner_id else None
            if (
                not user
                or not user.active
                or user.must_change_password
                or not (user.github_key or "").startswith(PREFIX)
            ):
                raise RunError("请重新绑定 GitHub App 以访问私有仓库")
            secret = token(user)
        with github(secret) as client:
            verify_repo(client, repo)
            r = client.get(repo_path(repo["full_name"]) + "/zipball/" + repo["sha"])
            url = r.headers.get("location", "")
            if r.status_code != 302 or not url.startswith(
                "https://codeload.github.com/"
            ):
                raise RunError("GitHub 未返回有效的仓库下载链接")
            return url
    except HTTPException:
        raise RunError("无法下载私有仓库，请检查 GitHub App 授权") from None


async def source(repo: dict | None, owner_id=None):
    if not repo:
        return {"orders.mjs": b64(SAMPLE.encode())}
    name, sha = repo["full_name"], repo["sha"]
    if not re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9_.-]+", name) or not re.fullmatch(
        r"[a-f0-9]{40}", sha
    ):
        raise RunError("仓库或基线无效")
    content = bytearray()
    # The signed download URL and credentials never leave the trusted Worker.
    url = (
        await asyncio.to_thread(private_archive, repo, owner_id)
        if repo.get("private")
        else f"https://codeload.github.com/{name}/zip/{sha}"
    )
    try:
        async with (
            httpx.AsyncClient(trust_env=False, timeout=25) as client,
            client.stream("GET", url) as response,
        ):
            response.raise_for_status()
            async for chunk in response.aiter_bytes():
                content.extend(chunk)
                if len(content) > LIMIT:
                    raise RunError("仓库压缩包超过 8 MiB")
    except httpx.HTTPError as exc:
        raise RunError("GitHub 版本下载失败，请检查网络和仓库访问权限") from exc
    return unpack_public(bytes(content), sha)


def load_skills(revisions: dict):
    files = {}
    root = settings.skills_dir.resolve()
    size = 0
    for name, expected in revisions.items():
        if name not in SKILLS:
            raise RunError("技能不在许可清单中")
        folder = root / name
        if not folder.resolve().is_relative_to(root) or folder.is_symlink():
            raise RunError("技能目录无效")
        for path in folder.rglob("*"):
            relative = path.relative_to(folder)
            # Never export arbitrary user config, credentials or caches.
            if relative.as_posix() != "SKILL.md" and relative.parts[0] not in {
                "scripts",
                "reference",
                "references",
                "data",
                "assets",
            }:
                continue
            if (
                not path.is_file()
                or path.is_symlink()
                or not path.resolve().is_relative_to(folder)
            ):
                continue
            if any(
                part.startswith(".") or part in ("__pycache__", "node_modules")
                for part in relative.parts
            ):
                continue
            if path.suffix.lower() not in (
                ".md",
                ".py",
                ".js",
                ".mjs",
                ".csv",
                ".json",
                ".sh",
                ".txt",
                ".css",
                ".html",
                "",
            ):
                continue
            validate_path(relative.as_posix())
            size += path.stat().st_size
            if size > 12 * 1024 * 1024 or len(files) > 600:
                raise RunError("技能包超出限制")
            files[f"{name}/{relative.as_posix()}"] = b64(path.read_bytes())
        body = files.get(f"{name}/SKILL.md")
        if not body or sha256(base64.b64decode(body)).hexdigest()[:12] != expected:
            raise RunError("技能已变更或缺失，请重新创建任务")
    return files
