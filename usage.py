"""Who used what, and when. Stays on this server.

Download history is kept for good (admins can see it). Routine feed checks are cleared after 30 days.

Used for the stats in Settings, and to stop a feed link that has been shared:
  - a link used to download from too many different places in a day is paused
  - each person can download a limited number of different books a day
"""

import ipaddress
import logging
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import Column, Integer, String, DateTime, Index, func, distinct, text

import accounts
from database import Base, get_db, close_db

logger = logging.getLogger(__name__)

KEEP_DAYS = 30
DEFAULT_PLACES = 10
DEFAULT_BOOKS = 20


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class UsageEvent(Base):
    __tablename__ = "usage_events"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, nullable=False)
    kind = Column(String, nullable=False)          # feed, audio, download, kindle
    book_kind = Column(String, nullable=True)      # audiobook, ebook
    book_id = Column(Integer, nullable=True)
    ip = Column(String, nullable=True)
    at = Column(DateTime, nullable=False, default=_now)
    __table_args__ = (Index("ix_usage_user_at", "user_id", "at"),)


DOWNLOAD_KINDS = ("audio", "download")

# Podcast apps fetch one book in many small pieces. Note each book once per hour per place.
_recent: dict = {}
_lock = threading.Lock()
_inserts = 0


def migrate() -> None:
    """Add the pause columns to the users table on installs made before they existed."""
    from database import engine
    with engine.begin() as conn:
        cols = {r[1] for r in conn.execute(text("PRAGMA table_info(users)"))}
        if "feed_paused" not in cols:
            conn.execute(text("ALTER TABLE users ADD COLUMN feed_paused BOOLEAN NOT NULL DEFAULT 0"))
        if "paused_reason" not in cols:
            conn.execute(text("ALTER TABLE users ADD COLUMN paused_reason TEXT"))
    cleanup()


def cleanup() -> None:
    db = get_db()
    try:
        db.query(UsageEvent).filter(UsageEvent.kind == "feed",
                                    UsageEvent.at < _now() - timedelta(days=KEEP_DAYS)).delete()
        db.commit()
    finally:
        close_db(db)


def place_limit() -> int:
    try:
        return max(0, int(accounts.get_setting("limit_places") or DEFAULT_PLACES))
    except ValueError:
        return DEFAULT_PLACES


def book_limit() -> int:
    try:
        return max(0, int(accounts.get_setting("limit_books") or DEFAULT_BOOKS))
    except ValueError:
        return DEFAULT_BOOKS


def record(user_id: int, kind: str, ip: str, book_kind: Optional[str] = None, book_id: Optional[int] = None) -> None:
    global _inserts
    key = (user_id, kind, book_kind, book_id, ip)
    t = time.time()
    with _lock:
        if t - _recent.get(key, 0) < 3600:
            return
        _recent[key] = t
        if len(_recent) > 20000:
            _recent.clear()
        _inserts += 1
        tidy = _inserts % 500 == 0
    db = get_db()
    try:
        db.add(UsageEvent(user_id=user_id, kind=kind, ip=ip, book_kind=book_kind, book_id=book_id))
        db.commit()
    finally:
        close_db(db)
    if tidy:
        cleanup()


def _since(hours: int) -> datetime:
    return _now() - timedelta(hours=hours)


def places_today(db, user_id: int, extra_ip: Optional[str] = None) -> int:
    ips = {r[0] for r in db.query(distinct(UsageEvent.ip)).filter(
        UsageEvent.user_id == user_id, UsageEvent.kind.in_(DOWNLOAD_KINDS), UsageEvent.at >= _since(24))}
    if extra_ip:
        ips.add(extra_ip)
    ips.discard(None)
    return len(ips)


def books_today(db, user_id: int) -> set:
    return {(r[0], r[1]) for r in db.query(UsageEvent.book_kind, UsageEvent.book_id).filter(
        UsageEvent.user_id == user_id, UsageEvent.kind.in_(DOWNLOAD_KINDS), UsageEvent.at >= _since(24)).distinct()}


class Refused(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def check_download(user: accounts.User, ip: str, book_kind: str, book_id: int) -> None:
    """Raise Refused if this download should be stopped; pause the link if it looks shared."""
    if user.feed_paused:
        raise Refused(403, "This feed link is paused. Make a new one in Earbook's Settings.")
    db = get_db()
    try:
        places_cap = place_limit()
        if places_cap and places_today(db, user.id, ip) > places_cap:
            reason = f"Used from more than {places_cap} places in a day"
            accounts.update_user(user.id, feed_paused=True, paused_reason=reason)
            logger.warning("Paused %s's feed link: %s", user.username, reason.lower())
            raise Refused(403, "This feed link was paused because it was used from too many places. "
                               "Make a new one in Earbook's Settings.")
        books_cap = book_limit()
        if books_cap:
            today = books_today(db, user.id)
            if (book_kind, book_id) not in today and len(today) >= books_cap:
                raise Refused(429, f"Daily limit reached ({books_cap} books a day). Try again tomorrow.")
    finally:
        close_db(db)


def _private(ip: str) -> bool:
    try:
        a = ipaddress.ip_address(ip)
        return a.is_private or a.is_loopback
    except ValueError:
        return False


def user_stats() -> dict:
    """Counts for the People list, by user id."""
    db = get_db()
    try:
        week = _since(24 * 7)
        out = {}
        for u in accounts.list_users():
            q = db.query(UsageEvent).filter(UsageEvent.user_id == u.id)
            last = q.with_entities(func.max(UsageEvent.at)).scalar()
            dl = q.filter(UsageEvent.kind.in_(DOWNLOAD_KINDS), UsageEvent.at >= week)
            places = dl.with_entities(func.count(distinct(UsageEvent.ip))).scalar() or 0
            books = dl.with_entities(UsageEvent.book_kind, UsageEvent.book_id).distinct().count()
            out[u.id] = {
                "last_active": last.isoformat() + "Z" if last else None,
                "places_7d": places,
                "books_7d": books,
                "paused": bool(u.feed_paused),
                "paused_reason": u.paused_reason,
            }
        return out
    finally:
        close_db(db)


def sees_real_addresses() -> Optional[bool]:
    """False if every recent download came from a private address while Earbook has a public
    address set: a sign the reverse proxy isn't passing visitors' addresses along."""
    if not accounts.get_setting("public_url"):
        return None
    db = get_db()
    try:
        ips = [r[0] for r in db.query(distinct(UsageEvent.ip)).filter(
            UsageEvent.kind.in_(DOWNLOAD_KINDS + ("feed",)), UsageEvent.at >= _since(24 * 7)).limit(50)]
    finally:
        close_db(db)
    ips = [i for i in ips if i]
    if len(ips) < 1:
        return None
    return not all(_private(i) for i in ips) or len(set(ips)) > 1


def recent_for(user_id: int, limit: int = 30) -> list:
    """Downloads, newest first, one row per book: first and last time, and how many times."""
    from database import get_database
    db = get_db()
    try:
        rows = db.query(UsageEvent.book_kind, UsageEvent.book_id, func.max(UsageEvent.at),
                        func.min(UsageEvent.at), func.count(UsageEvent.id)).filter(
            UsageEvent.user_id == user_id, UsageEvent.kind.in_(DOWNLOAD_KINDS + ("kindle",)),
            UsageEvent.book_id.isnot(None)).group_by(UsageEvent.book_kind, UsageEvent.book_id) \
            .order_by(func.max(UsageEvent.at).desc()).limit(limit).all()
    finally:
        close_db(db)
    lib = get_database()
    out = []
    for kind, book_id, at, first, times in rows:
        b = lib.get_audiobook_by_id(book_id) if kind == "audiobook" else lib.get_ebook_by_id(book_id)
        out.append({"type": kind, "id": book_id, "title": b.title if b else "(no longer in the library)",
                    "author": b.author if b else "", "cover": f"/cover/{kind}/{book_id}.jpg" if b else "",
                    "at": at.isoformat() + "Z", "first": first.isoformat() + "Z", "times": times})
    return out
