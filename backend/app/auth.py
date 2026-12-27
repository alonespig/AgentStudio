import hashlib
import secrets
from datetime import datetime, timedelta
from typing import Annotated

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, EmailStr, Field, SecretStr
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from .config import settings
from .db import DB, LoginSession, User, now

router = APIRouter()
cookie = "studio_session"
ttl = 12 * 60 * 60
hasher = PasswordHasher()
dummy_hash = hasher.hash(secrets.token_urlsafe())


class Identity(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: EmailStr = Field(max_length=254)


class Credentials(Identity):
    password: SecretStr = Field(min_length=1, max_length=128)


class Account(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    email: str
    is_admin: bool
    active: bool
    must_change_password: bool
    created_at: datetime


class Issued(BaseModel):
    account: Account
    temporary_password: str


class Status(BaseModel):
    user: Account | None


def digest(value: str):
    return hashlib.sha256(value.encode()).hexdigest()


def clear_session(db: DB, request: Request):
    token = request.cookies.get(cookie, "")
    db.execute(
        delete(LoginSession).where(
            (LoginSession.token_hash == digest(token)) | (LoginSession.expires <= now())
        )
    )


def sign_in(db: DB, request: Request, response: Response, user: User):
    clear_session(db, request)
    token = secrets.token_urlsafe(32)
    db.add(
        LoginSession(
            token_hash=digest(token),
            user_id=user.id,
            expires=now() + timedelta(seconds=ttl),
        )
    )
    db.commit()
    response.set_cookie(
        cookie,
        token,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        max_age=ttl,
        path="/api",
    )
    return user


def session_user(db: DB, request: Request):
    token = request.cookies.get(cookie)
    if not token:
        return None
    return db.scalar(
        select(User)
        .join(LoginSession)
        .where(
            LoginSession.token_hash == digest(token),
            LoginSession.expires > now(),
            User.active,
        )
    )


def authenticated(user: Annotated[User | None, Depends(session_user)]):
    if not user:
        raise HTTPException(401, "登录已过期，请重新登录")
    return user


SignedIn = Annotated[User, Depends(authenticated)]


def require_user(user: SignedIn):
    if user.must_change_password:
        raise HTTPException(403, "请先修改初始密码")
    return user


Current = Annotated[User, Depends(require_user)]


def require_admin(user: Current):
    if not user.is_admin:
        raise HTTPException(403, "需要管理员权限")
    return user


Admin = Annotated[User, Depends(require_admin)]


@router.get("/auth/session", response_model=Status)
def status(db: DB, request: Request):
    return Status(user=session_user(db, request))


def make_user(data: Identity, db: DB, *, admin=False) -> Issued:
    password = secrets.token_urlsafe(20)
    user = User(
        email=data.email.lower(),
        password_hash=hasher.hash(password),
        is_admin=admin,
        must_change_password=True,
    )
    db.add(user)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "这个邮箱已被使用") from None
    return Issued(account=Account.model_validate(user), temporary_password=password)


@router.post("/auth/login", response_model=Account)
def login(data: Credentials, db: DB, request: Request, response: Response):
    user = db.scalar(
        select(User).where(User.email == data.email.lower()).with_for_update()
    )
    try:
        hasher.verify(
            user.password_hash if user else dummy_hash, data.password.get_secret_value()
        )
    except VerifyMismatchError:
        raise HTTPException(401, "账号或密码错误，或账号已停用") from None
    if not user or not user.active:
        raise HTTPException(401, "账号或密码错误，或账号已停用")
    return sign_in(db, request, response, user)


@router.post("/auth/logout", status_code=204)
def logout(db: DB, request: Request, response: Response):
    clear_session(db, request)
    db.commit()
    response.delete_cookie(cookie, path="/api")


@router.get("/admin/users", response_model=list[Account])
def users(db: DB, admin: Admin):
    return db.scalars(select(User).order_by(User.id)).all()


@router.post("/admin/users", response_model=Issued, status_code=201)
def create_member(data: Identity, db: DB, admin: Admin):
    issued = make_user(data, db)
    db.commit()
    return issued


class UpdateAccount(BaseModel):
    model_config = ConfigDict(extra="forbid")
    active: bool


def lock_member(db: DB, user_id: int) -> User:
    user = db.get(User, user_id, with_for_update=True)
    if not user or user.is_admin:
        raise HTTPException(403, "只能管理普通账号")
    return user


def revoke(db: DB, user: User):
    db.execute(delete(LoginSession).where(LoginSession.user_id == user.id))


@router.patch("/admin/users/{user_id}", response_model=Account)
def update_member(user_id: int, data: UpdateAccount, db: DB, admin: Admin):
    user = lock_member(db, user_id)
    user.active = data.active
    if not user.active:
        revoke(db, user)
    db.commit()
    return user


def reset_password(db: DB, user: User):
    password = secrets.token_urlsafe(20)
    user.password_hash = hasher.hash(password)
    user.must_change_password = True
    revoke(db, user)
    db.commit()
    return Issued(account=Account.model_validate(user), temporary_password=password)


@router.post("/admin/users/{user_id}/reset-password", response_model=Issued)
def reset_member(user_id: int, db: DB, admin: Admin):
    return reset_password(db, lock_member(db, user_id))


class PasswordChange(BaseModel):
    current: SecretStr = Field(min_length=1, max_length=128)
    password: SecretStr = Field(min_length=12, max_length=128)


@router.post("/auth/password", response_model=Account)
def change_password(
    data: PasswordChange, db: DB, user: SignedIn, request: Request, response: Response
):
    db.refresh(user, with_for_update=True)
    if not user.active or not session_user(db, request):
        raise HTTPException(401, "会话失效，请重新登录")
    current = data.current.get_secret_value()
    password = data.password.get_secret_value()
    try:
        hasher.verify(user.password_hash, current)
    except VerifyMismatchError:
        raise HTTPException(400, "当前密码错误") from None
    if password == current or not password.strip():
        raise HTTPException(422, "请设置不同于原密码的新密码")
    user.password_hash = hasher.hash(password)
    user.must_change_password = False
    revoke(db, user)
    return sign_in(db, request, response, user)
