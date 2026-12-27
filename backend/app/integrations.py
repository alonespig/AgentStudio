"""Per-account provider connections and approved local frontend skill metadata."""

from datetime import datetime
from hashlib import sha256
from typing import Literal

import httpx
from cryptography.fernet import Fernet, InvalidToken
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from .auth import Current
from .config import settings
from .db import DB, Provider, now

router = APIRouter()
SKILLS = {
    "frontend-design": ("Frontend Design", "建立界面风格，设计版式、配色和组件层次。"),
    "impeccable": ("Impeccable", "调整留白、排版与交互，审查界面完成度。"),
    "ui-ux-pro-max": (
        "UI UX Pro Max",
        "为技术栈选择设计规范，核对响应式布局和无障碍体验。",
    ),
}


def available_skills():
    result = {}
    root = settings.skills_dir.resolve()
    for key, (title, description) in SKILLS.items():
        try:
            source = (root / key / "SKILL.md").resolve(strict=True)
            if (
                not source.is_relative_to(root)
                or not source.is_file()
                or source.stat().st_size > 512000
            ):
                continue
            result[key] = {
                "id": key,
                "title": title,
                "description": description,
                "revision": sha256(source.read_bytes()).hexdigest()[:12],
            }
        except OSError:
            continue
    return result


@router.get("/skills")
def skills(user: Current):
    return list(available_skills().values())


Vendor = Literal["openai", "deepseek"]
ENDPOINTS = {
    "openai": "https://api.openai.com/v1/models",
    "deepseek": "https://api.deepseek.com/models",
}


class KeyInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: SecretStr = Field(min_length=12, max_length=512)


class Connection(BaseModel):
    vendor: Vendor
    suffix: str
    models: list[str]
    checked_at: datetime | None


def vault() -> Fernet:
    try:
        return Fernet(settings.provider_key.get_secret_value().encode())
    except ValueError:
        raise HTTPException(503, "请先在服务端配置 PROVIDER_KEY") from None


def get_connection(db, owner, vendor):
    return db.scalar(
        select(Provider).where(Provider.owner_id == owner, Provider.vendor == vendor)
    )


@router.get("/providers", response_model=list[Connection])
def list_connections(db: DB, user: Current):
    return db.scalars(select(Provider).where(Provider.owner_id == user.id)).all()


@router.put("/providers/{vendor}", response_model=Connection)
def save(vendor: Vendor, data: KeyInput, user: Current, db: DB):
    value = data.key.get_secret_value()
    if not value.isascii() or not value.isprintable() or " " in value:
        raise HTTPException(422, "请输入有效的 API Key")
    record = get_connection(db, user.id, vendor)
    if not record:
        record = Provider(owner_id=user.id, vendor=vendor)
        db.add(record)
    record.encrypted_key = vault().encrypt(value.encode()).decode()
    record.suffix = value[-4:]
    record.models = []
    record.checked_at = None
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "配置已变化，请刷新重试") from None
    return record


@router.delete("/providers/{vendor}", status_code=204)
def remove(vendor: Vendor, user: Current, db: DB):
    record = get_connection(db, user.id, vendor)
    if record:
        db.delete(record)
        db.commit()


@router.post("/providers/{vendor}/test", response_model=Connection)
def test_connection(vendor: Vendor, user: Current, db: DB):
    record = get_connection(db, user.id, vendor)
    if not record:
        raise HTTPException(404, "请先保存密钥")
    ciphertext = record.encrypted_key
    db.rollback()
    try:
        secret = vault().decrypt(ciphertext.encode()).decode()
        result = httpx.get(
            ENDPOINTS[vendor],
            headers={"Authorization": "Bearer " + secret},
            follow_redirects=False,
            timeout=10,
            trust_env=False,
        )
        if result.status_code in (401, 403):
            raise HTTPException(400, "密钥无效或没有查看模型列表的权限")
        result.raise_for_status()
        models = sorted(
            {row["id"] for row in result.json()["data"] if isinstance(row["id"], str)}
        )
    except InvalidToken:
        raise HTTPException(409, "无法解密，请重新配置密钥") from None
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        raise HTTPException(502, "未能获取模型列表，请检查网络和供应商状态") from None
    current = db.scalar(
        select(Provider)
        .where(Provider.owner_id == user.id, Provider.vendor == vendor)
        .with_for_update()
    )
    if not current or current.encrypted_key != ciphertext:
        raise HTTPException(409, "连接配置已变更，请重新测试")
    current.models = models
    current.checked_at = now()
    db.commit()
    return current
