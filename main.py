"""Earbook: your audiobook and ebook library, with a private podcast feed for each person."""

import asyncio
import logging
import os
import re
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Optional
from urllib.parse import unquote

from fastapi import FastAPI, HTTPException, Depends, Request, UploadFile, File
from fastapi.responses import HTMLResponse, Response, FileResponse, RedirectResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

import accounts
import covers
from auth import AuthMiddleware, COOKIE, current_user, admin_user, client_ip
from config import get_config
from database import init_database, get_database
from file_watcher import setup_file_watcher
from media_scanner import get_media_scanner
from media_type import mime_type, proper_filename, probe
from rss_generator import get_rss_generator

logger = logging.getLogger(__name__)
config = get_config()
templates = Jinja2Templates(directory="templates")
VERSION = "1.0.0"


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Starting Earbook %s", VERSION)
    await init_database()
    loop = asyncio.get_running_loop()

    def initial_scan():
        try:
            get_media_scanner().update_database()
            logger.info("Library scan finished")
        except Exception as e:
            logger.error("Library scan failed: %s", e)
        covers.worker.start()
        queued = covers.worker.queue_missing()
        if queued:
            logger.info("Looking for %s covers in the background", queued)

    loop.run_in_executor(None, initial_scan)
    try:
        watcher = setup_file_watcher()
        watcher.start_watching()
    except Exception as e:
        logger.error("Couldn't start the folder watcher: %s", e)
        watcher = None
    yield
    if watcher:
        try:
            watcher.stop_watching()
        except Exception:
            pass


app = FastAPI(title="Earbook", version=VERSION, lifespan=lifespan, docs_url=None, redoc_url=None)
app.add_middleware(AuthMiddleware)
app.mount("/static", StaticFiles(directory=config.static_path), name="static")


# ---------------------------------------------------------------- helpers

def base_url(request: Request) -> str:
    return accounts.get_setting("public_url").rstrip("/") or str(request.base_url).rstrip("/")


def feed_url(request: Request, user: accounts.User) -> str:
    return f"{base_url(request)}/feed/{user.feed_key}.xml"


def _inside(folder: str, path: str) -> bool:
    folder, path = os.path.realpath(folder), os.path.realpath(path)
    return os.path.commonpath([folder, path]) == folder


def page(request: Request, name: str, **ctx):
    user = getattr(request.state, "user", None)
    return templates.TemplateResponse(request, name, {"user": user, "feed_title": accounts.get_setting("feed_title"), **ctx})


def _set_cookie(response: Response, request: Request, token: str):
    response.set_cookie(COOKIE, token, httponly=True, samesite="lax",
                        secure=request.url.scheme == "https", max_age=accounts.SESSION_DAYS * 86400)


def _local_only(url: str) -> bool:
    """True if the address only works inside a home network (private IP, localhost, a bare name)."""
    import ipaddress
    from urllib.parse import urlparse
    host = (urlparse(url).hostname or "").lower()
    if not host or host == "localhost" or host.endswith((".local", ".lan", ".home", ".internal")) or "." not in host:
        return True
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_private or ip.is_loopback or ip.is_link_local
    except ValueError:
        return False


def me_json(request: Request, user: accounts.User) -> dict:
    return {
        "feed_local_only": _local_only(feed_url(request, user)),
        "username": user.username,
        "is_admin": user.is_admin,
        "feed_url": feed_url(request, user),
        "kindle_email": user.kindle_email or "",
        "send_to_kindle": accounts.email_configured(),
        "kindle_sender": accounts.get_setting("from_email") if accounts.email_configured() else "",
    }


def _book(kind: str, book_id: int):
    db = get_database()
    book = db.get_audiobook_by_id(book_id) if kind == "audiobook" else db.get_ebook_by_id(book_id)
    root = config.audiobook_path if kind == "audiobook" else config.ebook_path
    if not book or not _inside(root, book.file_path) or not os.path.isfile(book.file_path):
        raise HTTPException(status_code=404, detail="Not found")
    return book


# ---------------------------------------------------------------- health, icons

@app.get("/health")
async def health():
    try:
        get_database().get_audiobook_by_id(0)
        return {"status": "healthy"}
    except Exception as e:
        logger.error("Health check failed: %s", e)
        return JSONResponse({"status": "unhealthy"}, status_code=503)


@app.get("/robots.txt")
async def robots():
    return Response("User-agent: *\nDisallow: /\n", media_type="text/plain")


@app.middleware("http")
async def no_indexing(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Robots-Tag"] = "noindex, nofollow, noarchive"
    return response


@app.get("/favicon.ico")
async def favicon():
    return FileResponse(os.path.join(config.static_path, "icon-32.png"), media_type="image/png")


@app.get("/manifest.webmanifest")
async def manifest():
    return JSONResponse({
        "name": "Earbook", "short_name": "Earbook", "start_url": "/", "display": "standalone",
        "background_color": "#121212", "theme_color": "#121212",
        "icons": [{"src": "/static/icon-192.png", "sizes": "192x192", "type": "image/png"},
                  {"src": "/static/icon-512.png", "sizes": "512x512", "type": "image/png"}],
    }, media_type="application/manifest+json")


# ---------------------------------------------------------------- setup and sign-in

class SetupIn(BaseModel):
    username: str
    password: str
    feed_title: Optional[str] = None
    public_url: Optional[str] = None


class LoginIn(BaseModel):
    username: str
    password: str


USERNAME_RE = re.compile(r"^[a-z0-9._-]{2,32}$")


def _check_new_login(username: str, password: str):
    if not USERNAME_RE.match(username.strip().lower()):
        raise HTTPException(400, "Usernames are 2 to 32 letters, numbers, dots, dashes or underscores.")
    if len(password) < 8:
        raise HTTPException(400, "Use a password of at least 8 characters.")


def _check_url(url: str) -> str:
    url = (url or "").strip().rstrip("/")
    if url and not re.match(r"^https?://[^\s/]+", url):
        raise HTTPException(400, "The public address should start with http:// or https://")
    return url


@app.get("/setup", response_class=HTMLResponse)
async def setup_page(request: Request):
    return page(request, "setup.html", library={
        "audiobooks": config.audiobook_path, "ebooks": config.ebook_path,
        "audiobooks_ok": os.path.isdir(config.audiobook_path), "ebooks_ok": os.path.isdir(config.ebook_path),
    })


@app.post("/api/setup")
async def setup(data: SetupIn, request: Request):
    if accounts.user_count() > 0:
        raise HTTPException(409, "Earbook is already set up")
    _check_new_login(data.username, data.password)
    accounts.set_settings({"feed_title": (data.feed_title or "").strip() or "Earbook",
                           "public_url": _check_url(data.public_url)})
    user = accounts.create_user(data.username, data.password, is_admin=True)
    resp = JSONResponse({"status": "ok"})
    _set_cookie(resp, request, accounts.create_session(user.id))
    return resp


@app.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
    if accounts.user_count() == 0:
        return RedirectResponse("/setup", status_code=303)
    return page(request, "login.html")


@app.post("/api/login")
async def login(data: LoginIn, request: Request):
    ip = client_ip(request)
    if accounts.limiter.blocked(ip):
        raise HTTPException(429, "Too many tries. Wait 15 minutes and try again.")
    user = accounts.authenticate(data.username, data.password)
    if not user:
        accounts.limiter.fail(ip)
        raise HTTPException(401, "That username and password don't match.")
    accounts.limiter.clear(ip)
    resp = JSONResponse({"status": "ok"})
    _set_cookie(resp, request, accounts.create_session(user.id))
    return resp


@app.post("/api/logout")
async def logout(request: Request):
    accounts.end_session(request.cookies.get(COOKIE))
    resp = JSONResponse({"status": "ok"})
    resp.delete_cookie(COOKIE)
    return resp


# ---------------------------------------------------------------- pages

@app.get("/", response_class=HTMLResponse)
async def home(request: Request):
    return page(request, "home.html")


@app.get("/library", response_class=HTMLResponse)
async def library_page(request: Request):
    return page(request, "library.html")


@app.get("/ebooks")
async def ebooks_redirect():
    return RedirectResponse("/library?type=ebook")


@app.get("/settings", response_class=HTMLResponse)
async def settings_page(request: Request):
    return page(request, "settings.html")


# ---------------------------------------------------------------- feed

def _feed_response(request: Request, user: accounts.User) -> Response:
    xml = get_rss_generator().generate_feed(base_url(request), user.feed_key)
    return Response(xml, media_type="application/rss+xml; charset=utf-8",
                    headers={"Cache-Control": "no-cache"})


@app.get("/feed/{key}.xml")
async def personal_feed(key: str, request: Request):
    user = accounts.user_by_feed_key(key)
    if not user:
        raise HTTPException(404, "Feed not found")
    return _feed_response(request, user)


@app.get("/podcast.xml")
async def legacy_feed(request: Request):
    """The old single feed address, kept so existing subscriptions keep working."""
    return _feed_response(request, current_user(request))


def _audio_response(path: str) -> FileResponse:
    return FileResponse(path, media_type=mime_type(path), filename=proper_filename(path),
                        content_disposition_type="inline",
                        headers={"Cache-Control": "private, max-age=3600"})


@app.get("/audio/{audiobook_id}/{name}")
async def audio(audiobook_id: int, name: str):
    return _audio_response(_book("audiobook", audiobook_id).file_path)


@app.get("/audiobooks/{file_path:path}")
async def legacy_audio(file_path: str):
    full = os.path.join(config.audiobook_path, unquote(file_path))
    if not _inside(config.audiobook_path, full) or not os.path.isfile(full):
        raise HTTPException(404, "Not found")
    return _audio_response(full)


@app.get("/cover/{kind}/{book_id}.jpg")
async def cover(kind: str, book_id: int):
    if kind not in ("audiobook", "ebook"):
        raise HTTPException(404)
    path = covers.cached_cover(kind, book_id)
    if path:
        return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})
    book = _book(kind, book_id)
    if not covers._marker(kind, book_id).get("local_tried"):
        found = await asyncio.get_running_loop().run_in_executor(None, covers.find_local, kind, book)
        if found:
            return FileResponse(covers.cached_cover(kind, book_id), media_type="image/jpeg")
    if accounts.covers_online() and not covers._marker(kind, book_id).get("online_tried"):
        covers.worker.enqueue(kind, book_id)
    path = await asyncio.get_running_loop().run_in_executor(None, covers.generated_jpeg, kind, book)
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "no-cache"})


# ---------------------------------------------------------------- library

def _audiobook_json(b) -> dict:
    ext = os.path.splitext(b.file_path)[1].lower().lstrip(".") or "m4b"
    return {"id": b.id, "type": "audiobook", "title": b.title, "author": b.author, "format": ext,
            "size": b.file_size, "duration": b.duration, "year": b.year, "series": b.series,
            "series_number": b.series_number, "description": b.description,
            "added": (b.file_created_at or b.created_at).isoformat() if (b.file_created_at or b.created_at) else None,
            "cover": f"/cover/audiobook/{b.id}.jpg"}


def _ebook_json(e) -> dict:
    return {"id": e.id, "type": "ebook", "title": e.title, "author": e.author, "format": (e.format or "epub").lower(),
            "size": e.file_size, "year": e.year, "description": e.description,
            "added": e.created_at.isoformat() if e.created_at else None,
            "cover": f"/cover/ebook/{e.id}.jpg"}


@app.get("/api/library")
async def library(type: str = "all"):
    db = get_database()
    items = []
    if type in ("all", "audiobook"):
        items += [_audiobook_json(b) for b in db.get_all_audiobooks()]
    if type in ("all", "ebook"):
        items += [_ebook_json(e) for e in db.get_all_ebooks()]
    return items


@app.get("/api/library/stats")
async def library_stats():
    db = get_database()
    a, e = db.get_all_audiobooks(), db.get_all_ebooks()
    return {"audiobooks": len(a), "ebooks": len(e),
            "hours": round(sum(b.duration or 0 for b in a) / 3600),
            "size_bytes": sum(b.file_size or 0 for b in a) + sum(x.file_size or 0 for x in e),
            "authors": len({(b.author or "").strip().lower() for b in list(a) + list(e) if b.author})}


@app.get("/api/audiobooks/{book_id}")
async def audiobook_details(book_id: int):
    b = _book("audiobook", book_id)
    real, mismatch, moov_first = probe(b.file_path)
    data = _audiobook_json(b)
    data.update({"file_name": os.path.basename(b.file_path), "real_type": real,
                 "name_mismatch": mismatch, "streams_quickly": moov_first is not False})
    return data


@app.post("/api/library/scan")
async def scan_library(user=Depends(admin_user)):
    await asyncio.get_running_loop().run_in_executor(None, get_media_scanner().update_database)
    covers.worker.queue_missing()
    return {"status": "ok"}


@app.get("/api/audiobooks/{book_id}/download")
async def download_audiobook(book_id: int):
    b = _book("audiobook", book_id)
    return FileResponse(b.file_path, media_type=mime_type(b.file_path), filename=proper_filename(b.file_path))


@app.get("/api/ebooks/{book_id}/download")
async def download_ebook(book_id: int):
    e = _book("ebook", book_id)
    return FileResponse(e.file_path, media_type="application/epub+zip", filename=os.path.basename(e.file_path))


class KindleIn(BaseModel):
    kindle_email: Optional[str] = None


KINDLE_RE = re.compile(r"^[^@\s]+@(free\.)?kindle\.com$", re.I)


@app.post("/api/ebooks/{book_id}/send-to-kindle")
async def send_to_kindle(book_id: int, data: KindleIn, user=Depends(current_user)):
    from email_service import send_to_kindle as send
    address = (data.kindle_email or user.kindle_email or "").strip()
    if not KINDLE_RE.match(address):
        raise HTTPException(400, "Enter your Kindle address. It ends in @kindle.com.")
    e = _book("ebook", book_id)
    if address != user.kindle_email:
        accounts.update_user(user.id, kindle_email=address)
    result = await asyncio.get_running_loop().run_in_executor(None, send, e.file_path, address)
    if not result["success"]:
        raise HTTPException(502, result["error"])
    return result


# ---------------------------------------------------------------- your account

class MeIn(BaseModel):
    kindle_email: Optional[str] = None
    current_password: Optional[str] = None
    new_password: Optional[str] = None


@app.get("/api/me")
async def me(request: Request, user=Depends(current_user)):
    return me_json(request, user)


@app.put("/api/me")
async def update_me(data: MeIn, request: Request, user=Depends(current_user)):
    fields = {}
    if data.kindle_email is not None:
        k = data.kindle_email.strip()
        if k and not KINDLE_RE.match(k):
            raise HTTPException(400, "Kindle addresses end in @kindle.com.")
        fields["kindle_email"] = k or None
    if data.new_password:
        if not accounts.check_password(data.current_password or "", user.password_hash):
            raise HTTPException(400, "Your current password isn't right.")
        if len(data.new_password) < 8:
            raise HTTPException(400, "Use a password of at least 8 characters.")
        fields["password"] = data.new_password
    user = accounts.update_user(user.id, **fields)
    resp = JSONResponse(me_json(request, user))
    if "password" in fields:  # changing it signs out other devices; keep this one signed in
        _set_cookie(resp, request, accounts.create_session(user.id))
    return resp


@app.post("/api/me/reset-feed")
async def reset_feed(request: Request, user=Depends(current_user)):
    user = accounts.update_user(user.id, reset_feed_key=True)
    return me_json(request, user)


# ---------------------------------------------------------------- admin: settings

SETTING_KEYS = ("public_url", "feed_title", "smtp_server", "smtp_port", "smtp_username", "from_email", "covers_online")


@app.get("/api/settings")
async def get_settings(user=Depends(admin_user)):
    data = {k: accounts.get_setting(k) for k in SETTING_KEYS}
    data["smtp_password_set"] = bool(accounts.get_setting("smtp_password"))
    data["library"] = {"audiobooks": config.audiobook_path, "ebooks": config.ebook_path}
    data["version"] = VERSION
    return data


@app.put("/api/settings")
async def put_settings(data: dict, user=Depends(admin_user)):
    clean = {}
    for k in SETTING_KEYS + ("smtp_password",):
        if k not in data or data[k] is None:
            continue
        v = str(data[k]).strip()
        if k == "public_url":
            v = _check_url(v)
        if k == "smtp_port" and v and not v.isdigit():
            raise HTTPException(400, "The email port should be a number, usually 587.")
        if k == "covers_online":
            v = "on" if v in ("on", "true", "1") else "off"
        if k == "smtp_password" and v == "":
            continue  # blank means keep the saved one
        clean[k] = v
    accounts.set_settings(clean)
    if clean.get("covers_online") == "on":
        covers.worker.queue_missing()
    return await get_settings(user)


@app.post("/api/settings/test-email")
async def test_email(user=Depends(admin_user)):
    from email_service import test_connection
    result = await asyncio.get_running_loop().run_in_executor(None, test_connection)
    if not result["success"]:
        raise HTTPException(400, result["error"])
    return result


# ---------------------------------------------------------------- admin: users

class NewUserIn(BaseModel):
    username: str
    password: str
    is_admin: bool = False


class UserEditIn(BaseModel):
    password: Optional[str] = None
    is_admin: Optional[bool] = None
    reset_feed: bool = False


def _user_json(u: accounts.User) -> dict:
    return {"id": u.id, "username": u.username, "is_admin": u.is_admin,
            "created": u.created_at.date().isoformat() if u.created_at else None}


@app.get("/api/users")
async def users(user=Depends(admin_user)):
    return [_user_json(u) for u in accounts.list_users()]


@app.post("/api/users")
async def add_user(data: NewUserIn, user=Depends(admin_user)):
    _check_new_login(data.username, data.password)
    if accounts.find_user(data.username):
        raise HTTPException(400, "That username is taken.")
    return _user_json(accounts.create_user(data.username, data.password, data.is_admin))


def _admins_left_without(user_id: int) -> int:
    return sum(1 for u in accounts.list_users() if u.is_admin and u.id != user_id)


@app.put("/api/users/{user_id}")
async def edit_user(user_id: int, data: UserEditIn, user=Depends(admin_user)):
    fields = {}
    if data.password:
        if len(data.password) < 8:
            raise HTTPException(400, "Use a password of at least 8 characters.")
        fields["password"] = data.password
    if data.is_admin is not None:
        if not data.is_admin and _admins_left_without(user_id) == 0:
            raise HTTPException(400, "Earbook needs at least one admin.")
        fields["is_admin"] = data.is_admin
    if data.reset_feed:
        fields["reset_feed_key"] = True
    u = accounts.update_user(user_id, **fields)
    if not u:
        raise HTTPException(404, "No such user")
    return _user_json(u)


@app.delete("/api/users/{user_id}")
async def remove_user(user_id: int, user=Depends(admin_user)):
    if _admins_left_without(user_id) == 0 and accounts.get_user(user_id) and accounts.get_user(user_id).is_admin:
        raise HTTPException(400, "Earbook needs at least one admin.")
    accounts.delete_user(user_id)
    return {"status": "ok"}


# ---------------------------------------------------------------- admin: covers

@app.get("/api/covers/status")
async def covers_status(user=Depends(admin_user)):
    db = get_database()
    total = found = described = 0
    for kind, books in (("audiobook", db.get_all_audiobooks()), ("ebook", db.get_all_ebooks())):
        for b in books:
            total += 1
            found += bool(covers.cached_cover(kind, b.id))
            described += bool((b.description or "").strip())
    return {"total": total, "with_cover": found, "with_description": described, "searching": covers.worker.pending()}


@app.post("/api/covers/find-missing")
async def find_missing(user=Depends(admin_user)):
    n = covers.worker.queue_missing(retry_online=True)
    return {"queued": n}


@app.post("/api/covers/{kind}/{book_id}")
async def upload_cover(kind: str, book_id: int, file: UploadFile = File(...), user=Depends(admin_user)):
    if kind not in ("audiobook", "ebook"):
        raise HTTPException(404)
    _book(kind, book_id)
    data = await file.read(15 * 1024 * 1024 + 1)
    if len(data) > 15 * 1024 * 1024 or not covers.save_image(kind, book_id, data, "upload"):
        raise HTTPException(400, "That file isn't an image Earbook can use (JPEG, PNG or WebP, under 15 MB).")
    return {"status": "ok"}


@app.delete("/api/covers/{kind}/{book_id}")
async def reset_cover(kind: str, book_id: int, user=Depends(admin_user)):
    covers.remove_cover(kind, book_id)
    covers.worker.enqueue(kind, book_id)
    return {"status": "ok"}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host=config.host, port=config.port, log_level=config.log_level.lower(),
                proxy_headers=True, forwarded_allow_ips="*")
