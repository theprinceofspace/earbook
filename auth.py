"""Who is asking? Works out the signed-in user for every request.

- Web pages: a sign-in cookie (kept in the database, so restarts don't sign people out).
- Podcast apps: the personal feed link carries a key; audio and artwork links carry it too.
- Anything else (older podcast subscriptions, scripts): HTTP Basic with a username and password.
"""

import base64
import hmac
import logging
from typing import Optional

from fastapi import Request, HTTPException
from fastapi.responses import RedirectResponse, JSONResponse, Response
from starlette.middleware.base import BaseHTTPMiddleware

import accounts
from config import get_config

logger = logging.getLogger(__name__)

COOKIE = "earbook_session"
PUBLIC = ("/health", "/login", "/api/login", "/manifest.webmanifest", "/favicon.ico", "/robots.txt")
SETUP = ("/setup", "/api/setup")
KEYED = ("/feed/", "/audio/", "/audiobooks/", "/cover/")


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _basic_user(request: Request) -> Optional[accounts.User]:
    header = request.headers.get("Authorization", "")
    if not header.startswith("Basic "):
        return None
    ip = client_ip(request)
    if accounts.limiter.blocked(ip):
        return None
    try:
        username, password = base64.b64decode(header[6:]).decode("utf-8").split(":", 1)
    except Exception:
        return None
    user = accounts.authenticate(username, password)
    if user is None:
        # Older installs used one shared password with any username. Keep that working
        # if EARBOOK_PASSWORD is still set, acting as the first admin.
        legacy = get_config().password
        if legacy and hmac.compare_digest(password.encode(), legacy.encode()):
            user = next((u for u in accounts.list_users() if u.is_admin), None)
    if user is None:
        accounts.limiter.fail(ip)
    return user


def resolve_user(request: Request) -> Optional[accounts.User]:
    user = accounts.user_for_session(request.cookies.get(COOKIE))
    if user:
        return user
    path = request.url.path
    if path.startswith(KEYED):
        key = request.query_params.get("key")
        if not key and path.startswith("/feed/"):
            key = path[len("/feed/"):].removesuffix(".xml")
        user = accounts.user_by_feed_key(key) if key else None
        if user:
            return user
    return _basic_user(request)


class AuthMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        request.state.user = None

        if path.startswith("/static/") or path in PUBLIC or path.startswith(("/invite/", "/api/invite/")):
            return await call_next(request)

        if accounts.user_count() == 0:
            if path in SETUP:
                return await call_next(request)
            if path.startswith("/api/"):
                return JSONResponse({"detail": "Earbook isn't set up yet"}, status_code=409)
            return RedirectResponse("/setup", status_code=303)
        if path in SETUP:
            return RedirectResponse("/", status_code=303)

        user = resolve_user(request)
        if user is None:
            if path.startswith(KEYED) or path == "/podcast.xml":
                return Response("Sign-in required", status_code=401,
                                headers={"WWW-Authenticate": 'Basic realm="Earbook"'})
            if path.startswith("/api/"):
                return JSONResponse({"detail": "Not signed in"}, status_code=401)
            return RedirectResponse("/login", status_code=303)

        request.state.user = user
        return await call_next(request)


def current_user(request: Request) -> accounts.User:
    user = getattr(request.state, "user", None)
    if user is None:
        raise HTTPException(status_code=401, detail="Not signed in")
    return user


def admin_user(request: Request) -> accounts.User:
    user = current_user(request)
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="Only the admin can do that")
    return user
