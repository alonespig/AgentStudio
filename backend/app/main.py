from collections import defaultdict, deque
from datetime import datetime
from time import monotonic

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from .auth import Admin, Current, router
from .costs import router as costs
from .db import DB, GitHubApp, Project
from .delivery import router as delivery
from .desktop import router as desktop
from .forge import authorized_repositories, token
from .forge import router as forge
from .github import import_public_repo
from .github_app import PREFIX
from .github_app import router as github_app
from .integration import router as integration
from .integrations import router as integrations
from .library import catalog
from .library import router as library
from .memory import router as memory
from .recovery import router as recovery
from .rooms import router as rooms
from .runs import router as runs
from .runtime import probe_codex
from .snapshots import RunError
from .turns import router as turns

app = FastAPI(title="AgentStudio", version="0.1.0")
app.include_router(runs, prefix="/api")
app.include_router(turns, prefix="/api")
app.include_router(rooms, prefix="/api")
app.include_router(recovery, prefix="/api")
app.include_router(library, prefix="/api")
app.include_router(integration, prefix="/api")
app.include_router(memory, prefix="/api")
app.include_router(costs, prefix="/api")
app.include_router(desktop, prefix="/api")


@app.exception_handler(RunError)
async def workspace_error(request: Request, exc: RunError):
    return JSONResponse({"detail": str(exc)}, 422)


app.include_router(forge, prefix="/api")
app.include_router(github_app, prefix="/api")
app.include_router(delivery, prefix="/api")
app.include_router(router, prefix="/api")
app.include_router(integrations, prefix="/api")
# Local single-process development server. Use a shared limiter before scaling out.
attempts: dict[str, deque] = defaultdict(deque)


@app.middleware("http")
async def guard(request: Request, call_next):
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        # Same-origin clients only. No CORS middleware or cross-origin preflight grants.
        if (
            request.headers.get("X-Studio-Request") != "1"
            or request.headers.get("Sec-Fetch-Site") == "cross-site"
        ):
            return JSONResponse({"detail": "请求来源无效"}, 403)
        if request.url.path.rstrip("/") in ("/api/auth/login", "/api/auth/password"):
            times = attempts[request.client.host if request.client else "unknown"]
            current = monotonic()
            while times and times[0] < current - 60:
                times.popleft()
            if len(times) >= 15:
                return JSONResponse({"detail": "尝试次数过多，请稍后再试"}, 429)
            times.append(current)
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(RequestValidationError)
async def invalid_input(request: Request, exc: RequestValidationError):
    # Avoid echoing invalid credentials into responses.
    return JSONResponse({"detail": "输入格式不正确，请检查账号、密码或表单内容"}, 422)


@app.get("/api/health")
def health(db: DB):
    db.execute(text("SELECT 1"))
    return {"status": "ok", "database": "postgresql"}


@app.post("/api/admin/runtime/probe")
def runtime(admin: Admin):
    return probe_codex()


class ProjectInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    skills: list[str] = Field(default_factory=list, max_length=10)
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=300)


class ProjectInfo(ProjectInput):
    repository: dict | None
    id: int
    created_at: datetime


class GithubImport(ProjectInput):
    repository_id: int = Field(gt=0, strict=True)
    branch: str = Field(default="", max_length=240)


@app.get("/api/projects", response_model=list[ProjectInfo])
def projects(user: Current, db: DB):
    return db.scalars(
        select(Project).where(Project.owner_id == user.id).order_by(Project.id.desc())
    ).all()


@app.post("/api/projects", response_model=ProjectInfo, status_code=201)
def new_project(form: ProjectInput, user: Current, db: DB):
    validate_skills(form.skills, db, user.id)
    project = Project(owner_id=user.id, **form.model_dump())
    return save_project(db, project)


@app.post("/api/projects/import", response_model=ProjectInfo, status_code=201)
def import_project(form: GithubImport, user: Current, db: DB):
    validate_skills(form.skills, db, user.id)
    if not (user.github_key or "").startswith(PREFIX):
        raise HTTPException(409, "请先通过 GitHub App 绑定账号")
    secret = token(user)
    app_id = db.scalar(select(GitHubApp.id))
    owner, login = user.id, user.github_login
    db.rollback()
    repos = authorized_repositories(secret, app_id)
    choice = next((r for r in repos if r["id"] == form.repository_id), None)
    if not choice:
        raise HTTPException(403, "该仓库未授权，请刷新仓库列表")
    meta = import_public_repo(
        "https://github.com/" + choice["name"], form.branch, secret, via_app=True
    )
    if meta["id"] != choice["id"] or meta["private"] != choice["private"]:
        raise HTTPException(409, "仓库信息已变化，请刷新后重试")
    db.refresh(user, with_for_update=True)
    if (
        not user.active
        or user.must_change_password
        or user.github_login != login
        or not (user.github_key or "").startswith(PREFIX)
    ):
        raise HTTPException(409, "账号授权已变化，请重新导入")
    return save_project(
        db,
        Project(
            owner_id=owner,
            repository=meta,
            name=form.name,
            description=form.description,
            skills=form.skills,
        ),
    )


def save_project(db, project):
    db.add(project)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "项目名称已存在，请修改名称后重试") from None
    return project


def validate_skills(ids: list[str], db, uid):
    if len(set(ids)) != len(ids) or not set(ids).issubset(catalog(db, uid)):
        raise HTTPException(422, "技能已失效，请重新选择")


@app.put("/api/projects/{project_id}", response_model=ProjectInfo)
def edit_project(project_id: int, form: ProjectInput, user: Current, db: DB):
    project = db.scalar(
        select(Project).where(Project.owner_id == user.id, Project.id == project_id)
    )
    if not project:
        raise HTTPException(404, "项目不存在")
    validate_skills(form.skills, db, user.id)
    project.name, project.description, project.skills = (
        form.name,
        form.description,
        form.skills,
    )
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "项目名称已存在") from None
    return project


class RepositoryInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    url: str = Field(max_length=220)
    branch: str = Field(default="", max_length=240)


@app.put("/api/projects/{project_id}/repository", response_model=ProjectInfo)
def link_repository(project_id: int, form: RepositoryInput, user: Current, db: DB):
    owner_id = user.id
    owned = select(Project).where(
        Project.id == project_id, Project.owner_id == owner_id
    )
    if not db.scalar(owned):
        raise HTTPException(404, "项目不存在")
    secret = token(user)
    via_app = (user.github_key or "").startswith(PREFIX)
    db.rollback()
    metadata = import_public_repo(form.url, form.branch, secret, via_app=via_app)
    project = db.scalar(owned.with_for_update())
    if not project or not user.active:
        raise HTTPException(403, "项目不可用")
    project.repository = metadata
    db.commit()
    return project


@app.delete("/api/projects/{project_id}/repository", response_model=ProjectInfo)
def unlink_repository(project_id: int, user: Current, db: DB):
    project = db.scalar(
        select(Project).where(Project.id == project_id, Project.owner_id == user.id)
    )
    if not project:
        raise HTTPException(404, "项目不存在")
    project.repository = None
    db.commit()
    return project
