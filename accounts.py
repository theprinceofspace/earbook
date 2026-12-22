"""Users, sign-in sessions and settings, all stored in Earbook's database."""

import hashlib
import hmac
import secrets
import time
import threading
from datetime import datetime, timedelta, timezone
from typing import Optional, List

from sqlalchemy import Column, Integer, String, DateTime, Boolean, Text

from config import get_config
from database import Base, get_db, close_db

SESSION_DAYS = 60
DEFAULT_FEED_DESCRIPTION = ("Your audiobooks from Earbook. Every book is an episode, newest first. This feed is private, so please don't share the link.")
PBKDF2_ROUNDS = 240_000


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True)
    username = Column(String, unique=True, nullable=False, index=True)
    password_hash = Column(String, nullable=False)
    is_admin = Column(Boolean, default=False, nullable=False)
    feed_key = Column(String, unique=True, nullable=False, index=True)
    kindle_email = Column(String, nullable=True)
    created_at = Column(DateTime, default=_now)
    feed_paused = Column(Boolean, default=False, nullable=False)
    paused_reason = Column(Text, nullable=True)


class LoginSession(Base):
    __tablename__ = "sessions"
    token_hash = Column(String, primary_key=True)
    user_id = Column(Integer, nullable=False, index=True)
    expires_at = Column(DateTime, nullable=False)


class Setting(Base):
    __tablename__ = "app_settings"
    key = Column(String, primary_key=True)
    value = Column(Text, nullable=True)


# ---------------------------------------------------------------- passwords

def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), PBKDF2_ROUNDS).hex()
    return f"pbkdf2_sha256${PBKDF2_ROUNDS}${salt}${digest}"


def check_password(password: str, stored: str) -> bool:
    try:
        _, rounds, salt, digest = stored.split("$")
        test = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), int(rounds)).hex()
        return hmac.compare_digest(test, digest)
    except (ValueError, AttributeError):
        return False


def new_feed_key() -> str:
    return secrets.token_urlsafe(24)


# ---------------------------------------------------------------- settings

# Settings changeable in the browser. Each falls back to the .env value, then a default.
SETTING_DEFAULTS = {
    "public_url": lambda c: c.public_url,
    "feed_title": lambda c: c.feed_title,
    "feed_description": lambda c: c.feed_description or DEFAULT_FEED_DESCRIPTION,
    "smtp_server": lambda c: c.smtp_server,
    "smtp_port": lambda c: str(c.smtp_port),
    "smtp_username": lambda c: c.smtp_username,
    "smtp_password": lambda c: c.smtp_password,
    "from_email": lambda c: c.from_email,
    "covers_online": lambda c: "on",
    "google_books_key": lambda c: "",
    "limit_places": lambda c: "10",
    "limit_books": lambda c: "20",
}

_cache: dict = {}
_cache_lock = threading.Lock()


def _load_settings() -> dict:
    with _cache_lock:
        if _cache:
            return _cache
        db = get_db()
        try:
            rows = {s.key: s.value for s in db.query(Setting).all()}
        finally:
            close_db(db)
        _cache.update(rows)
        _cache["__loaded__"] = "1"
        return _cache


def get_setting(key: str) -> str:
    stored = _load_settings().get(key)
    if stored is not None and stored != "":
        return stored
    default = SETTING_DEFAULTS.get(key)
    return default(get_config()) if default else ""


def set_settings(values: dict) -> None:
    db = get_db()
    try:
        for key, value in values.items():
            if key not in SETTING_DEFAULTS:
                continue
            row = db.get(Setting, key)
            if row is None:
                db.add(Setting(key=key, value=value))
            else:
                row.value = value
        db.commit()
    finally:
        close_db(db)
    with _cache_lock:
        _cache.clear()


def email_configured() -> bool:
    return all(get_setting(k) for k in ("smtp_server", "smtp_username", "smtp_password", "from_email"))


def covers_online() -> bool:
    return get_setting("covers_online") != "off"


# ---------------------------------------------------------------- users

def user_count() -> int:
    db = get_db()
    try:
        return db.query(User).count()
    finally:
        close_db(db)


def list_users() -> List[User]:
    db = get_db()
    try:
        return db.query(User).order_by(User.id).all()
    finally:
        close_db(db)


def get_user(user_id: int) -> Optional[User]:
    db = get_db()
    try:
        return db.get(User, user_id)
    finally:
        close_db(db)


def find_user(username: str) -> Optional[User]:
    db = get_db()
    try:
        return db.query(User).filter(User.username == username.strip().lower()).first()
    finally:
        close_db(db)


def user_by_feed_key(key: str) -> Optional[User]:
    if not key:
        return None
    db = get_db()
    try:
        return db.query(User).filter(User.feed_key == key).first()
    finally:
        close_db(db)


def create_user(username: str, password: str, is_admin: bool = False) -> User:
    username = username.strip().lower()
    db = get_db()
    try:
        user = User(username=username, password_hash=hash_password(password),
                    is_admin=is_admin, feed_key=new_feed_key())
        db.add(user)
        db.commit()
        db.refresh(user)
        return user
    finally:
        close_db(db)


def update_user(user_id: int, **fields) -> Optional[User]:
    db = get_db()
    try:
        user = db.get(User, user_id)
        if not user:
            return None
        if "password" in fields:
            user.password_hash = hash_password(fields.pop("password"))
            db.query(LoginSession).filter(LoginSession.user_id == user_id).delete()
        if fields.pop("reset_feed_key", False):
            user.feed_key = new_feed_key()
            user.feed_paused = False
            user.paused_reason = None
        for k, v in fields.items():
            setattr(user, k, v)
        db.commit()
        db.refresh(user)
        return user
    finally:
        close_db(db)


def delete_user(user_id: int) -> None:
    db = get_db()
    try:
        db.query(LoginSession).filter(LoginSession.user_id == user_id).delete()
        user = db.get(User, user_id)
        if user:
            db.delete(user)
        db.commit()
    finally:
        close_db(db)


def authenticate(username: str, password: str) -> Optional[User]:
    user = find_user(username or "")
    if user and check_password(password, user.password_hash):
        return user
    if user is None:
        check_password(password, hash_password("x"))  # same work either way
    return None


# ---------------------------------------------------------------- sessions

def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_session(user_id: int) -> str:
    token = secrets.token_urlsafe(32)
    db = get_db()
    try:
        db.query(LoginSession).filter(LoginSession.expires_at < _now()).delete()
        db.add(LoginSession(token_hash=_token_hash(token), user_id=user_id,
                            expires_at=_now() + timedelta(days=SESSION_DAYS)))
        db.commit()
    finally:
        close_db(db)
    return token


def user_for_session(token: Optional[str]) -> Optional[User]:
    if not token:
        return None
    db = get_db()
    try:
        s = db.get(LoginSession, _token_hash(token))
        if not s or s.expires_at < _now():
            return None
        return db.get(User, s.user_id)
    finally:
        close_db(db)


def end_session(token: Optional[str]) -> None:
    if not token:
        return
    db = get_db()
    try:
        db.query(LoginSession).filter(LoginSession.token_hash == _token_hash(token)).delete()
        db.commit()
    finally:
        close_db(db)


# ---------------------------------------------------------------- brute-force protection

class LoginLimiter:
    """Blocks an address for 15 minutes after 10 failed sign-ins."""

    def __init__(self, max_failures: int = 10, window: int = 900):
        self.max_failures = max_failures
        self.window = window
        self.failures: dict = {}
        self.lock = threading.Lock()

    def _recent(self, ip: str) -> list:
        cutoff = time.time() - self.window
        hits = [t for t in self.failures.get(ip, []) if t > cutoff]
        self.failures[ip] = hits
        return hits

    def blocked(self, ip: str) -> bool:
        with self.lock:
            return len(self._recent(ip)) >= self.max_failures

    def fail(self, ip: str) -> None:
        with self.lock:
            self._recent(ip).append(time.time())

    def clear(self, ip: str) -> None:
        with self.lock:
            self.failures.pop(ip, None)


limiter = LoginLimiter()
