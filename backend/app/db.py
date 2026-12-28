from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Annotated

from fastapi import Depends
from sqlalchemy import (
    JSON,
    DateTime,
    ForeignKey,
    String,
    UniqueConstraint,
    create_engine,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

from .config import settings

engine = create_engine(settings.database_url.get_secret_value(), pool_pre_ping=True)


def database() -> Iterator[Session]:
    with Session(engine, expire_on_commit=False) as session:
        yield session


DB = Annotated[Session, Depends(database)]


def now() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(254), unique=True)
    must_change_password: Mapped[bool] = mapped_column(default=True)
    password_hash: Mapped[str]
    github_key: Mapped[str | None] = mapped_column(deferred=True)
    github_login: Mapped[str | None]
    is_admin: Mapped[bool] = mapped_column(default=False)
    active: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class LoginSession(Base):
    __tablename__ = "login_sessions"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    expires: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    github_flow: Mapped[str | None] = mapped_column(deferred=True)


class GitHubApp(Base):
    __tablename__ = "github_apps"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    slug: Mapped[str]
    client_id: Mapped[str]
    encrypted_secret: Mapped[str] = mapped_column(deferred=True)


class Project(Base):
    __tablename__ = "projects"
    __table_args__ = (UniqueConstraint("owner_id", "name"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    name: Mapped[str] = mapped_column(String(80))
    repository: Mapped[dict | None] = mapped_column(JSON)
    skills: Mapped[list[str]] = mapped_column(JSON, default=list)
    description: Mapped[str] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Provider(Base):
    __tablename__ = "providers"
    __table_args__ = (UniqueConstraint("owner_id", "vendor"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    vendor: Mapped[str] = mapped_column(String(32))
    encrypted_key: Mapped[str]
    suffix: Mapped[str] = mapped_column(String(4))
    models: Mapped[list[str]] = mapped_column(JSON, default=list)
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Asset(Base):
    __tablename__ = "assets"
    __table_args__ = (UniqueConstraint("owner_id", "kind", "name", "revision"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    kind: Mapped[str]
    name: Mapped[str]
    revision: Mapped[str]
    data: Mapped[dict] = mapped_column(JSON)
    payload: Mapped[dict | None] = mapped_column(JSON, deferred=True)
    active: Mapped[bool] = mapped_column(default=True)


class Room(Base):
    __tablename__ = "rooms"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    title: Mapped[str]
    repository: Mapped[dict | None] = mapped_column(JSON)
    pinned: Mapped[bool] = mapped_column(default=False)
    archived: Mapped[bool] = mapped_column(default=False)
    memory: Mapped[str] = mapped_column(default="")
    updated: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    branches: Mapped[list] = mapped_column(JSON, default=list)
    bundle: Mapped[bytes] = mapped_column(deferred=True, default=b"")


class Run(Base):
    __tablename__ = "runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    room_id: Mapped[int | None] = mapped_column(
        ForeignKey("rooms.id", ondelete="CASCADE"), index=True
    )
    session: Mapped[dict | None] = mapped_column(JSON)
    prompt: Mapped[str]
    vendor: Mapped[str]
    model: Mapped[str]
    repository: Mapped[dict | None] = mapped_column(JSON)
    skills: Mapped[dict] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(index=True, default="queued")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    heartbeat: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    diff: Mapped[str] = mapped_column(default="", deferred=True)
    paths: Mapped[list[str]] = mapped_column(JSON, default=list)
    verified: Mapped[bool | None]
    team: Mapped[dict | None] = mapped_column(JSON)
    issue: Mapped[dict | None] = mapped_column(JSON)
    checks: Mapped[dict | None] = mapped_column(JSON)
    repair: Mapped[dict | None] = mapped_column(JSON)
    ci_next: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), index=True
    )
    delivery: Mapped[dict | None] = mapped_column(JSON)
    patches: Mapped[dict | None] = mapped_column(JSON, deferred=True)


class Draft(Base):
    __tablename__ = "run_drafts"
    run_id: Mapped[int] = mapped_column(
        ForeignKey("runs.id", ondelete="CASCADE"), primary_key=True
    )
    actor: Mapped[str] = mapped_column(String(16), primary_key=True)
    base: Mapped[str] = mapped_column(String(64))
    edits: Mapped[dict] = mapped_column(JSON)
    saved: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class RunEvent(Base):
    __tablename__ = "run_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(
        ForeignKey("runs.id", ondelete="CASCADE"), index=True
    )
    actor: Mapped[str | None] = mapped_column(String(36))
    kind: Mapped[str]
    message: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
