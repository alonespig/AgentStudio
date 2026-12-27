"""Personal skill packages and scoped agent profiles."""

import base64
import io
import json
import re
import stat
from hashlib import sha256
from typing import Literal
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile

import httpx
from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .auth import Current
from .db import DB, Asset, Project, User, engine
from .integrations import SKILLS, available_skills
from .snapshots import RunError, b64, load_skills, validate_path

router = APIRouter()


def assets(db, uid, kind):
    return select(Asset).where(
        Asset.owner_id == uid, Asset.kind == kind, Asset.active.is_(True)
    )


def catalog(db, uid):
    return {
        **available_skills(),
        **{a.name: a.data for a in db.scalars(assets(db, uid, "skill"))},
    }


@router.get("/skills")
def skills(user: Current, db: DB):
    return list(catalog(db, user.id).values())


class Package(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: str = Field(default="", max_length=400)
    archive: str = Field(default="", max_length=900000)
    text: str = Field(default="", max_length=200000)
    confirm: str = ""


def read_zip(data, prefix):
    files = {}
    try:
        with ZipFile(io.BytesIO(data)) as z:
            size = 0
            for item in z.infolist():
                if item.is_dir():
                    continue
                path = item.filename
                if prefix is not None:
                    _, _, path = path.partition("/")
                    if not path.startswith(prefix):
                        continue
                    path = path[len(prefix) :]
                if (
                    item.orig_filename != item.filename
                    or stat.S_ISLNK(item.external_attr >> 16)
                    or path in files
                ):
                    raise RunError("不支持链接或重复文件")
                validate_path(path)
                size += item.file_size
                if size > 1024 * 1024 or len(files) >= 100:
                    raise RunError("单个技能最多 1 MiB 和 100 个文件")
                files[path] = b64(z.read(item))
    except (BadZipFile, ValueError, RuntimeError, NotImplementedError) as exc:
        raise RunError("无法读取 ZIP 文件") from exc
    if "SKILL.md" not in files and files and len({k.split("/")[0] for k in files}) == 1:
        files = {k.partition("/")[2]: v for k, v in files.items()}
    return files


def package(form):
    if sum(bool(x) for x in (form.url, form.archive, form.text)) != 1:
        raise RunError("请选择一种导入方式")
    if form.url:
        match = re.fullmatch(
            r"https://github\.com/([\w.-]+/[\w.-]+)(?:/tree/([\w.-]+)(?:/([\w./-]+))?)?/?",
            form.url,
        )
        if not match or ".." in form.url:
            raise RunError("请填写公开 GitHub 仓库或技能子目录链接")
        repo, ref, path = match.groups()
        buf = bytearray()
        try:
            with httpx.stream(
                "GET",
                f"https://codeload.github.com/{repo}/zip/{ref or 'HEAD'}",
                trust_env=False,
                timeout=20,
            ) as r:
                r.raise_for_status()
                for chunk in r.iter_bytes():
                    buf.extend(chunk)
                    if len(buf) > 12 * 1024 * 1024:
                        raise RunError("仓库过大，请上传技能目录 ZIP")
        except httpx.HTTPError as exc:
            raise RunError("下载失败，请检查 GitHub 公开链接") from exc
        files = read_zip(buf, path.rstrip("/") + "/" if path else "")
    elif form.archive:
        try:
            data = base64.b64decode(form.archive, validate=True)
        except ValueError:
            raise RunError("无效的 ZIP 编码") from None
        files = read_zip(data, None)
    else:
        files = {"SKILL.md": b64(form.text.encode())}
    for p in files:
        validate_path(p)
        if p != "SKILL.md" and p.split("/")[0] not in {
            "scripts",
            "references",
            "assets",
            "reference",
            "data",
            "agents",
            "LICENSE",
            "LICENSE.txt",
            "README.md",
        }:
            raise RunError("技能包包含不支持的路径 " + p)
    try:
        body = (
            base64.b64decode(files["SKILL.md"])
            .decode("utf-8-sig")
            .replace("\r\n", "\n")
        )
    except (KeyError, UnicodeError):
        raise RunError("根目录需要 UTF-8 的 SKILL.md") from None
    parts = body.split("---\n", 2)
    if len(parts) != 3 or parts[0] or "\0" in body:
        raise RunError("需要包含 name 和 description 的 YAML 头")
    meta = {
        k: v.strip().strip("'\"")
        for k, v in re.findall(
            r"^(name|description):[ \t]*(.+)$", parts[1], re.MULTILINE
        )
    }
    name = meta.get("name", "")
    if (
        not re.fullmatch("[a-z0-9][a-z0-9-]{0,62}", name)
        or name in SKILLS
        or not meta.get("description")
    ):
        raise RunError("请检查技能名、系统重名和描述")
    revision = sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()
    return (
        {
            "id": name,
            "title": name,
            "description": meta["description"][:400],
            "personal": True,
            "revision": revision,
            "url": form.url,
            "files": sorted(files),
        },
        files,
        body,
    )


def put(db, uid, kind, name, revision, data, payload=None):
    db.scalar(select(User).where(User.id == uid).with_for_update())
    q = select(Asset).where(
        Asset.owner_id == uid, Asset.kind == kind, Asset.name == name
    )
    row = db.scalar(q.where(Asset.revision == revision))
    if not row:
        if (
            len(
                db.scalars(
                    select(Asset.id)
                    .where(Asset.owner_id == uid, Asset.kind == kind)
                    .limit(200)
                ).all()
            )
            >= 200
        ):
            raise HTTPException(409, "个人资源已达到 200 个版本的上限")
        row = Asset(owner_id=uid, name=name, kind=kind, revision=revision)
        db.add(row)
    with db.no_autoflush:
        for old in db.scalars(q.where(Asset.active.is_(True))):
            old.active = False
    row.data, row.payload, row.active = data, payload, True
    db.commit()


@router.post("/skills")
def install(form: Package, user: Current, db: DB):
    data, files, body = package(form)
    if not form.confirm:
        return {**data, "text": body}
    if form.confirm != data["revision"]:
        raise HTTPException(409, "来源内容已变更，请重新预览")
    put(db, user.id, "skill", data["id"], form.confirm, data, files)
    return data


def bundle(db, uid, revisions):
    files = load_skills({n: r for n, r in revisions.items() if n in SKILLS})
    for name, rev in revisions.items():
        if name in SKILLS:
            continue
        row = db.scalar(
            select(Asset).where(
                Asset.kind == "skill",
                Asset.owner_id == uid,
                Asset.name == name,
                Asset.revision == rev,
            )
        )
        if not row:
            raise RunError("个人技能版本不可用")
        files.update({name + "/" + k: v for k, v in row.payload.items()})
    if sum(map(len, files.values())) > 16 * 1024 * 1024:
        raise RunError("所选技能总大小超过限制")
    return files


def worker_bundle(uid, revisions):
    if set(revisions) <= SKILLS.keys():
        return load_skills(revisions)
    with Session(engine) as db:
        return bundle(db, uid, revisions)


@router.get("/skills/{name}/download")
def download(name: str, user: Current, db: DB):
    meta = catalog(db, user.id).get(name)
    if not meta:
        raise HTTPException(404, "找不到技能")
    data = io.BytesIO()
    with ZipFile(data, "w", compression=ZIP_DEFLATED) as z:
        for path, raw in bundle(db, user.id, {name: meta["revision"]}).items():
            z.writestr(path, base64.b64decode(raw))
    return Response(
        data.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{name}.zip"'},
    )


class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=40, pattern=r"^[\w.-]+$")
    vendor: Literal["openai", "deepseek"]
    model: str = Field(pattern=r"^[A-Za-z0-9._:-]{1,140}$")
    instructions: str = Field(default="", max_length=1600)
    readonly: bool = False
    tools: bool = True
    skills: list[str] = Field(default_factory=list, max_length=10)
    paths: list[str] = Field(default_factory=list, max_length=20)
    timeout: int = Field(default=300, ge=30, le=600)
    retries: int = Field(default=0, ge=0, le=2)
    fallback: str = Field(default="", max_length=40)
    rates: list[float] = Field(
        default_factory=lambda: [0, 0, 0], min_length=3, max_length=3
    )


@router.get("/agents")
def agents(user: Current, db: DB):
    return [
        r.data for r in db.scalars(assets(db, user.id, "agent").order_by(Asset.name))
    ]


@router.put("/agents")
def save(form: Profile, user: Current, db: DB):
    if (
        not set(form.skills) <= catalog(db, user.id).keys()
        or any(not 0 <= v <= 100000 for v in form.rates)
        or any(len(p) > 320 for p in form.paths)
        or "\0" in str(form.model_dump_json()).replace("\\u0000", "\0")
    ):
        raise HTTPException(422, "请检查技能、路径和单价")
    put(db, user.id, "agent", form.name, "current", form.model_dump())
    return form


@router.delete("/library/{kind}/{name}", status_code=204)
def uninstall(kind: Literal["agent", "skill"], name: str, user: Current, db: DB):
    row = db.scalar(assets(db, user.id, kind).where(Asset.name == name))
    if not row:
        raise HTTPException(404, "找不到个人资源")
    if kind == "skill" and (
        any(
            name in p.skills
            for p in db.scalars(select(Project).where(Project.owner_id == user.id))
        )
        or any(name in a["skills"] for a in agents(user, db))
    ):
        raise HTTPException(409, "请先取消项目或 Agent 的技能关联")
    row.active = False
    db.commit()
