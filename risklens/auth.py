from html import escape
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .accounts import Accounts, SESSION_SECONDS
from .database.store import Store
from .sources import WORKSPACE

COOKIE = "risklens_session"
STATIC = Path(__file__).resolve().parent.parent / "static"
public = APIRouter()


def directory(request: Request):
    return Accounts(request.app.state.store.path)


class Credentials(BaseModel):
    login: str = Field(max_length=128)
    password: str = Field(max_length=128)
    setup_code: str = Field("", max_length=80)


class PasswordChange(BaseModel):
    current: str = Field(max_length=128)
    new: str = Field(max_length=128)


def _issue(response, session):
    token, identity = session
    response.set_cookie(COOKIE, token, max_age=SESSION_SECONDS, httponly=True, samesite="strict", path="/")
    return identity.public()


def _current(request):
    return directory(request).current(request.cookies.get(COOKIE))


async def require_user(request: Request, x_risklens_session: Annotated[str | None, Header()] = None):
    identity = await run_in_threadpool(_current, request)
    if not identity or identity.context != x_risklens_session:
        raise HTTPException(401, "Сеанс завершён или аккаунт изменился. Войдите снова.")
    request.state.identity = identity
    path = directory(request).workspace(identity)
    request.state.workspace = path
    reset = WORKSPACE.set(path.parent)
    try:
        yield
    finally:
        WORKSPACE.reset(reset)


def get_store(request: Request):
    if request.state.identity.original:
        yield request.app.state.store
    else:
        store = Store(request.state.workspace)
        try:
            yield store
        finally:
            store.engine.dispose()


@public.get("/", response_class=HTMLResponse)
def home(request: Request):
    user = _current(request)
    if user:
        html = (STATIC / "index.html").read_text(encoding="utf-8")
        return html.replace("{{context}}", user.context).replace("{{login}}", escape(user.login))
    setup = directory(request).setup()
    html = (STATIC / "login.html").read_text(encoding="utf-8")
    return html.replace("{{mode}}", "register" if setup["first"] else "login").replace(
        "{{setup}}", escape(setup["setup_file"] or ""))


@public.get("/api/auth/session")
def status(request: Request):
    user = _current(request)
    return {"user": user.public()} if user else {"user": None, **directory(request).setup()}


def _anonymous(request):
    if _current(request):
        raise HTTPException(409, "В браузере уже открыт аккаунт. Обновите страницу.")


@public.post("/api/auth/register", status_code=201)
def register(data: Credentials, request: Request, response: Response):
    _anonymous(request)
    return _issue(response, directory(request).register(data.login, data.password, data.setup_code))


@public.post("/api/auth/login")
def login(data: Credentials, request: Request, response: Response):
    _anonymous(request)
    return _issue(response, directory(request).login(data.login, data.password))


private = APIRouter(dependencies=[Depends(require_user)])


@private.post("/api/auth/logout", status_code=204)
def logout(request: Request):
    directory(request).logout(request.cookies[COOKIE])
    response = Response(status_code=204)
    response.delete_cookie(COOKIE, path="/", httponly=True, samesite="strict")
    return response


@private.post("/api/auth/password")
def password(data: PasswordChange, request: Request, response: Response):
    return _issue(response, directory(request).change_password(request.state.identity, data.current, data.new))


def install(app: FastAPI):
    @app.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        if request.url.path.startswith("/api/auth/"):
            return JSONResponse({"detail": "Проверьте логин и пароль."}, status_code=422)
        return await request_validation_exception_handler(request, exc)

    @app.middleware("http")
    async def guard(request, call_next):
        origin = request.headers.get("origin")
        if request.method not in {"GET", "HEAD"}:
            if origin and origin != str(request.base_url).rstrip("/"):
                return JSONResponse({"detail": "Недопустимый источник запроса."}, status_code=403)
            if request.url.path in {"/api/auth/register", "/api/auth/login", "/api/auth/password"}:
                if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
                    return JSONResponse({"detail": "Ожидается JSON."}, status_code=415)
        response = await call_next(request)
        if not request.url.path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-store"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        if request.url.path == "/":
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; "
                "frame-ancestors 'none'; style-src 'self' 'unsafe-inline'; img-src 'self' data:")
        return response

    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])
    app.include_router(public)
    app.include_router(private)
