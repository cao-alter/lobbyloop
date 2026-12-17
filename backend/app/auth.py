"""Password login with an HttpOnly cookie. The password itself is only in the environment."""

from __future__ import annotations

import hashlib
import hmac
import math
import secrets
from time import time

from fastapi import HTTPException, Request, Response

from app.config import get_settings
from app.db import connect
from app.repo import create_session, delete_session, session_valid

_WINDOW = 600
_LIMIT = 12
_ACCOUNT_LIMIT = 24
_MAX_BACKOFF = 8
COOKIE = "lobbyloop_session"


def client_ip(request: Request) -> str:
    if request.client is None:
        return "unknown"
    return request.client.host or "unknown"


def login(password: str, ip: str) -> str:
    settings = get_settings()
    source = hashlib.sha256(ip.encode()).digest()
    # Serialize the check and update across workers sharing the SQLite file.
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        now = time()
        conn.execute("DELETE FROM login_failures WHERE failed_at <= ? OR failed_at > ?", (now - _WINDOW, now))
        count, first = conn.execute(
            "SELECT COUNT(*), MIN(failed_at) FROM login_failures WHERE source = ?", (source,)
        ).fetchone()
        total, last = conn.execute("SELECT COUNT(*), MAX(failed_at) FROM login_failures").fetchone()
        retry_at = first + _WINDOW if count >= _LIMIT else now
        # The dashboard has one admin. Keep account-wide delays short and never
        # extend a cooldown when rejecting a request during it.
        if total >= _ACCOUNT_LIMIT:
            delay = min(_MAX_BACKOFF, 2 ** (total - _ACCOUNT_LIMIT))
            retry_at = max(retry_at, last + delay)
        if retry_at > now:
            seconds = math.ceil(retry_at - now)
            raise HTTPException(
                status_code=429,
                detail=f"尝试次数过多，请在 {seconds} 秒后再试",
                headers={"Retry-After": str(seconds)},
            )
        expected = settings.admin_password
        valid = bool(expected) and hmac.compare_digest(password.encode(), expected.encode())
        if valid:
            conn.execute("DELETE FROM login_failures WHERE source = ?", (source,))
        else:
            conn.execute("INSERT INTO login_failures (source, failed_at) VALUES (?, ?)", (source, now))
    # Commit the failure before raising, and release the DB lock before creating a session.
    if not valid:
        raise HTTPException(status_code=401, detail="密码不正确")
    token = secrets.token_urlsafe(32)
    create_session(_session_key(token, expected), settings.session_days)
    return token


def _session_key(token: str, password: str) -> str:
    # Bind the lookup to both secrets. SQLite stores neither the bearer token
    # nor a standalone password verifier. Legacy plaintext sessions fail closed.
    return "v2:" + hmac.digest(token.encode(), password.encode(), "sha256").hex()


def token_from(request: Request) -> str:
    header = request.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        return header[7:].strip()
    return request.cookies.get(COOKIE, "")


def require_admin(request: Request) -> None:
    path = request.url.path
    if request.method in {"POST", "PUT", "PATCH", "DELETE"} and path.startswith("/api/") and not path.startswith("/api/tv/"):
        if request.headers.get("x-requested-with") != "signage":
            raise HTTPException(status_code=403, detail="缺少管理请求头")
    token = token_from(request)
    if not token or not session_valid(_session_key(token, get_settings().admin_password)):
        raise HTTPException(status_code=401, detail="请先登录")


def _secure_cookie(request: Request) -> bool:
    return request.url.scheme == "https" or get_settings().session_cookie_secure


def set_session_cookie(request: Request, response: Response, token: str) -> None:
    settings = get_settings()
    response.set_cookie(
        COOKIE,
        token,
        secure=_secure_cookie(request),
        httponly=True,
        samesite="lax",
        max_age=settings.session_days * 86400,
        path="/",
    )


def clear_session_cookie(request: Request, response: Response) -> None:
    response.delete_cookie(COOKIE, path="/", secure=_secure_cookie(request), httponly=True, samesite="lax")


def logout(request: Request) -> None:
    delete_session(_session_key(token_from(request), get_settings().admin_password))


def require_tv(request: Request) -> None:
    expected = get_settings().tv_api_token
    provided = request.headers.get("x-tv-token", "")
    if not expected or not hmac.compare_digest(provided.encode(), expected.encode()):
        raise HTTPException(status_code=401, detail="播放器令牌不正确")
