"""GitHub App user authorization, independent of platform authentication."""

import base64
import hashlib
import json
import re
import secrets
import sys
import time
from urllib.parse import urlencode

import httpx
from cryptography.fernet import InvalidToken
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from .auth import Current, cookie, digest, session_user
from .config import settings
from .db import DB, GitHubApp, LoginSession, User, engine, now
from .integrations import vault

router = APIRouter()
PREFIX = "app:"


def callback_url():
    origin = settings.studio_public_url.rstrip("/")
    if not re.fullmatch(r"https://[A-Za-z0-9.-]+(:[0-9]+)?", origin):
        raise HTTPException(503, "请配置平台 HTTPS 地址")
    return origin + "/api/github/callback"


def configure():
    # Bootstrap from stdin, never from command-line arguments or the browser.
    data = json.load(sys.stdin)
    if (
        data["GITHUB_CALLBACK_URL"] != callback_url()
        or not re.fullmatch("[a-z0-9-]+", data["GITHUB_APP_SLUG"])
        or not re.fullmatch("[a-zA-Z0-9_.-]+", data["GITHUB_CLIENT_ID"])
        or not data["GITHUB_CLIENT_SECRET"]
    ):
        raise SystemExit("GitHub App 配置无效")
    with Session(engine) as db, db.begin():
        app_id = int(data["GITHUB_APP_ID"])
        app = db.scalar(select(GitHubApp).with_for_update())
        if app and (app.id != app_id or app.client_id != data["GITHUB_CLIENT_ID"]):
            raise SystemExit("已有其他 GitHub App，未覆盖")
        app = app or GitHubApp(id=app_id, client_id=data["GITHUB_CLIENT_ID"])
        app.slug = data["GITHUB_APP_SLUG"]
        app.encrypted_secret = (
            vault().encrypt(data["GITHUB_CLIENT_SECRET"].encode()).decode()
        )
        db.add(app)
    print("GitHub App configured")


def get_app(db):
    app = db.scalar(select(GitHubApp))
    if not app:
        raise HTTPException(503, "管理员尚未配置 GitHub App")
    return app


def exchange(app, **params):
    try:
        secret = vault().decrypt(app.encrypted_secret.encode()).decode()
        with httpx.Client(
            timeout=15, follow_redirects=False, trust_env=False
        ) as client:
            response = client.post(
                "https://github.com/login/oauth/access_token",
                data={"client_id": app.client_id, "client_secret": secret, **params},
                headers={"Accept": "application/json"},
            )
            response.raise_for_status()
            body = response.json()
        access = body["access_token"]
        ttl = int(body["expires_in"])
        refresh = body["refresh_token"]
        if not access or not refresh or ttl <= 120:
            raise ValueError
        return {"access": access, "refresh": refresh, "expires": time.time() + ttl}
    except (httpx.HTTPError, InvalidToken, ValueError, KeyError, TypeError):
        raise HTTPException(409, "GitHub 授权失效，请重新绑定账号") from None


def seal(grant):
    return PREFIX + vault().encrypt(json.dumps(grant).encode()).decode()


def unpack(value):
    return json.loads(vault().decrypt(value[len(PREFIX) :].encode()))


def token(user):
    value = user.github_key
    if not value:
        return None
    try:
        if not value.startswith(PREFIX):
            return vault().decrypt(value.encode()).decode()
        grant = unpack(value)
        if time.time() < grant["expires"] - 120:
            return grant["access"]
        # GitHub rotates refresh tokens. Serialize renewal across API and Worker
        # and commit independently of the caller's read-only transaction.
        with Session(engine) as db, db.begin():
            current = db.get(User, user.id, with_for_update=True)
            if (
                not current
                or not current.active
                or current.must_change_password
                or current.github_login != user.github_login
                or not (current.github_key or "").startswith(PREFIX)
            ):
                raise HTTPException(409, "GitHub 账号已变化，请重新连接")
            latest = unpack(current.github_key)
            if latest["id"] != grant["id"]:
                raise HTTPException(409, "GitHub 授权已变化")
            if time.time() >= latest["expires"] - 120:
                latest.update(
                    exchange(
                        get_app(db),
                        grant_type="refresh_token",
                        refresh_token=latest["refresh"],
                    )
                )
                current.github_key = seal(latest)
            return latest["access"]
    except (InvalidToken, ValueError, KeyError, TypeError):
        raise HTTPException(409, "GitHub 授权已失效，请重新连接") from None


@router.post("/github/authorize")
def authorize(request: Request, user: Current, db: DB):
    app = get_app(db)
    session = db.get(
        LoginSession, digest(request.cookies[cookie]), with_for_update=True
    )
    if not session or session.user_id != user.id:
        raise HTTPException(401, "请重新登录")
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
    session.github_flow = (
        vault()
        .encrypt(
            json.dumps(
                {
                    "state": state,
                    "verifier": verifier,
                    "prior": digest(user.github_key or ""),
                }
            ).encode()
        )
        .decode()
    )
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        .decode()
        .rstrip("=")
    )
    query = urlencode(
        {
            "client_id": app.client_id,
            "redirect_uri": callback_url(),
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "scope": "offline_access",
        }
    )
    db.commit()
    return {"url": "https://github.com/login/oauth/authorize?" + query}


def finish(db, request, state, code):
    from .forge import call, github

    user = session_user(db, request)
    if not user or not user.active or user.must_change_password:
        return "expired"
    session = db.get(
        LoginSession, digest(request.cookies[cookie]), with_for_update=True
    )
    if not session or not session.github_flow or not state or not state.isascii():
        return "invalid"
    flow = json.loads(vault().decrypt(session.github_flow.encode(), ttl=600))
    if not secrets.compare_digest(flow["state"], state):
        return "invalid"
    uid, sid = user.id, session.token_hash
    session.github_flow = None
    db.commit()
    if not code or len(code) > 512:
        return "cancelled"
    grant = exchange(
        get_app(db),
        code=code,
        code_verifier=flow["verifier"],
        redirect_uri=callback_url(),
    )
    with github(grant["access"]) as client:
        account = call(client, "/user")
    if not re.fullmatch(r"[A-Za-z0-9-]{1,39}", account["login"]):
        return "invalid"
    current = db.get(User, uid, with_for_update=True, populate_existing=True)
    session = db.get(LoginSession, sid, with_for_update=True, populate_existing=True)
    if (
        not current
        or not current.active
        or current.must_change_password
        or not session
        or session.expires <= now()
        or session.github_flow
        or session.user_id != uid
        or digest(current.github_key or "") != flow["prior"]
    ):
        return "expired"
    current.github_login = account["login"]
    current.github_key = seal({**grant, "id": int(account["id"])})
    db.commit()
    return "connected"


@router.get("/github/callback", include_in_schema=False)
def callback(request: Request, db: DB, code: str = "", state: str = ""):
    try:
        # Installation callbacks may arrive without a platform-issued state.
        # Prompt for a fresh authorization instead of trusting their code.
        if not state and request.query_params.get("installation_id"):
            result = "installed"
        else:
            result = finish(db, request, state, code)
    except (HTTPException, InvalidToken, KeyError, TypeError, ValueError):
        result = "failed"
    return RedirectResponse(
        "/?github=" + result,
        status_code=303,
        headers={"Referrer-Policy": "no-referrer"},
    )


if __name__ == "__main__":
    configure()
