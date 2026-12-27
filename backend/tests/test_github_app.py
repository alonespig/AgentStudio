import base64
import hashlib
import secrets
import time
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_platform import initialize

from app import github_app as auth
from app.db import GitHubApp, LoginSession, User, database
from app.integrations import vault
from app.main import app
from app.snapshots import RunError, private_archive

pytest_plugins = ["test_platform"]


@pytest.fixture
def registered(client, monkeypatch):
    initialize(client)
    monkeypatch.setattr(
        auth.settings, "studio_public_url", "https://studio.example.com"
    )
    gen = app.dependency_overrides[database]()
    db = next(gen)
    conn = db.get_bind()
    db.add(
        GitHubApp(
            id=77,
            slug="studio",
            client_id="app-test",
            encrypted_secret=vault().encrypt(b"sample").decode(),
        )
    )
    db.commit()
    gen.close()
    monkeypatch.setattr(
        auth,
        "Session",
        lambda _: Session(conn, join_transaction_mode="create_savepoint"),
    )
    return conn


def start(client):
    r = client.post("/api/github/authorize", json={})
    assert r.status_code == 200
    url = urlparse(r.json()["url"])
    assert url.netloc == "github.com"
    query = parse_qs(url.query)
    assert query["redirect_uri"] == ["https://studio.example.com/api/github/callback"]
    assert query["code_challenge_method"] == ["S256"]
    return {k: v[0] for k, v in query.items()}


def callback(client, state, code="example"):
    r = client.get(
        "/api/github/callback",
        params={"state": state, "code": code},
        follow_redirects=False,
    )
    assert r.status_code == 303
    return r.headers["location"]


def test_session_bound(client, registered):
    flow = start(client)
    assert callback(client, "wrong") == "/?github=invalid"
    assert callback(client, flow["state"], "") == "/?github=cancelled"
    assert callback(client, flow["state"]) == "/?github=invalid"
    flow = start(client)
    client.post("/api/auth/logout")
    assert callback(client, flow["state"]) == "/?github=expired"
    assert client.post("/api/github/authorize", json={}).status_code == 401


def test_oauth_and_repositories(client, registered, monkeypatch):
    query = start(client)

    def fake_post(self, url, **kwargs):
        assert url == "https://github.com/login/oauth/access_token"
        form = kwargs["data"]
        assert form["client_secret"] == "sample"
        challenge = hashlib.sha256(form["code_verifier"].encode()).digest()
        assert (
            base64.urlsafe_b64encode(challenge).decode().rstrip("=")
            == query["code_challenge"]
        )
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={
                "access_token": "fake-access",
                "refresh_token": "fake-refresh",
                "expires_in": 28800,
            },
        )

    def fake_get(self, path, **kwargs):
        assert self.headers["Authorization"] == "Bearer fake-access"
        rows = {
            "/user": {"login": "octo", "id": 12},
            "/user/installations": {
                "installations": [
                    {"app_id": 77, "id": 101},
                    {"app_id": 20, "id": 102},
                    {"app_id": 77, "id": 103, "suspended_at": "yesterday"},
                ]
            },
            "/user/installations/101/repositories": {
                "repositories": [
                    {
                        "id": 1,
                        "full_name": "demo/repo",
                        "private": False,
                        "default_branch": "main",
                        "description": "From GitHub",
                    },
                    {
                        "id": 2,
                        "full_name": "demo/hidden",
                        "private": True,
                        "default_branch": "dev",
                    },
                    {"archived": True},
                ]
            },
            "/repos/demo/repo": {
                "id": 1,
                "full_name": "demo/repo",
                "private": False,
                "default_branch": "main",
                "description": "From GitHub",
            },
            "/repos/demo/repo/branches/main": {
                "commit": {"sha": "a" * 40, "commit": {"tree": {"sha": "b" * 40}}}
            },
            "/repos/demo/repo/git/trees/" + "b" * 40: {"tree": [], "truncated": False},
        }
        if path.endswith("/branches/missing"):
            return httpx.Response(404, request=httpx.Request("GET", path))
        return httpx.Response(200, json=rows[path], request=httpx.Request("GET", path))

    def intercept(self, request):
        if request.method == "POST":
            return fake_post(
                self,
                str(request.url),
                data={k: v[0] for k, v in parse_qs(request.content.decode()).items()},
            )
        assert request.url.host == "api.github.com"
        return fake_get(request, request.url.path)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", intercept)
    assert callback(client, query["state"]) == "/?github=connected"
    assert callback(client, query["state"]) == "/?github=invalid"
    assert client.get("/api/github").json() == {
        "login": "octo",
        "via_app": True,
        "install_url": "https://github.com/apps/studio/installations/new",
    }
    assert client.get("/api/github/repositories").json() == [
        {
            "id": 2,
            "name": "demo/hidden",
            "private": True,
            "description": "",
            "default_branch": "dev",
        },
        {
            "id": 1,
            "name": "demo/repo",
            "private": False,
            "description": "From GitHub",
            "default_branch": "main",
        },
    ]
    url = "/api/projects/import"
    form = {"repository_id": 1, "name": "local name", "description": "my local note"}
    assert client.post(url, json={**form, "repository_id": 55}).status_code == 403
    assert client.post(url, json={**form, "branch": "missing"}).status_code == 404
    assert client.get("/api/projects").json() == []
    result = client.post(url, json=form)
    assert result.status_code == 201
    project = result.json()
    assert project["description"] == "my local note"
    assert project["repository"]["description"] == "From GitHub"
    assert project["repository"]["branch"] == "main"
    assert project["repository"]["sha"] == "a" * 40
    assert client.post(url, json=form).status_code == 409
    assert len(client.get("/api/projects").json()) == 1
    assert "fake-" not in registered.scalar(select(User.github_key))
    assert registered.scalar(select(LoginSession.github_flow)) is None
    assert client.delete("/api/github").status_code == 200
    assert client.post(url, json=form).status_code == 409
    assert client.get("/api/github/repositories").status_code == 409


def test_refresh(registered, monkeypatch):
    with auth.Session(None) as db, db.begin():
        user = db.scalar(select(User))
        user.github_login = "octo"
        user.github_key = auth.seal(
            {"id": 123, "expires": 0, "refresh": "old", "access": "expired"}
        )
    calls = []

    def refresh(app, **form):
        calls.append(form["refresh_token"])
        return {
            "access": "renewed",
            "refresh": "rotated",
            "expires": time.time() + 1000,
        }

    monkeypatch.setattr(auth, "exchange", refresh)
    with auth.Session(None) as db:
        stale = db.scalar(select(User))
        assert stale.github_key.startswith(auth.PREFIX)
        db.expunge(stale)
    # Simulate two requests that both loaded the old grant before rotation.
    assert auth.token(stale) == "renewed"
    assert auth.token(stale) == "renewed"
    assert calls == ["old"]
    assert (
        auth.unpack(registered.scalar(select(User.github_key)))["refresh"] == "rotated"
    )


def test_private_download_requires_live_app():
    with pytest.raises(RunError, match="GitHub App"):
        private_archive({"private": True}, None)


def test_expired_authorization(client, registered):
    state = start(client)["state"]
    with auth.Session(None) as db, db.begin():
        session = db.scalar(select(LoginSession))
        session.github_flow = (
            vault()
            .encrypt_at_time(
                vault().decrypt(session.github_flow.encode()), int(time.time()) - 610
            )
            .decode()
        )
    assert callback(client, state) == "/?github=failed"
    assert client.get("/api/github").json()["login"] is None


def test_callback_cannot_switch_session(client, registered):
    from test_platform import login, member

    state = start(client)["state"]
    tmp = client.post("/api/admin/users", json=member).json()["temporary_password"]
    client.post("/api/auth/logout")
    login(client, member["email"], tmp)
    assert client.post(
        "/api/auth/password",
        json={"current": tmp, "password": secrets.token_urlsafe(20)},
    ).is_success
    assert callback(client, state) == "/?github=invalid"
    assert not client.get("/api/github").json()["login"]
