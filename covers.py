"""Book covers and descriptions.

Each book's cover is looked for once, in this order, then saved in data/covers:
  1. art embedded in the audio file or EPUB
  2. an image in the book's own folder (cover.jpg, folder.jpg, ...)
  3. Open Library, then Google Books, by title and author
Books with no cover anywhere get a generated title cover instead.

Books with no description get one from Google Books or Open Library.
Online lookups can be switched off in Settings.
"""

import hashlib
import html
import io
import json
import logging
import os
import queue
import re
import threading
import time
import zipfile
import posixpath
from typing import Optional
from xml.etree import ElementTree

import httpx
from PIL import Image, ImageDraw, ImageFont

import accounts
from config import get_config

logger = logging.getLogger(__name__)

MAX_SIDE = 800
FOLDER_NAMES = ("cover", "folder", "front", "poster", "artwork")
IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp")
BOOK_EXTS = (".m4b", ".m4a", ".mp3", ".mp4", ".aac", ".ogg", ".opus", ".flac", ".epub")


def _dir() -> str:
    d = os.path.join(get_config().data_path, "covers")
    os.makedirs(d, exist_ok=True)
    return d


def _paths(kind: str, book_id: int):
    base = os.path.join(_dir(), f"{kind}-{book_id}")
    return base + ".jpg", base + ".json"


def cached_cover(kind: str, book_id: int) -> Optional[str]:
    jpg, _ = _paths(kind, book_id)
    return jpg if os.path.exists(jpg) else None


def _marker(kind: str, book_id: int) -> dict:
    _, js = _paths(kind, book_id)
    try:
        with open(js) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _set_marker(kind: str, book_id: int, **values) -> None:
    _, js = _paths(kind, book_id)
    data = _marker(kind, book_id)
    data.update(values)
    with open(js, "w") as f:
        json.dump(data, f)


def save_image(kind: str, book_id: int, data: bytes, source: str) -> bool:
    """Shrink to a sensible size, save as JPEG. Returns False if it isn't a usable image."""
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except Exception:
        return False
    if min(img.size) < 80:
        return False
    if img.mode not in ("RGB", "L"):
        bg = Image.new("RGB", img.size, (20, 20, 20))
        img = img.convert("RGBA")
        bg.paste(img, mask=img.split()[-1])
        img = bg
    img.thumbnail((MAX_SIDE, MAX_SIDE), Image.LANCZOS)
    jpg, _ = _paths(kind, book_id)
    tmp = jpg + ".tmp"
    img.convert("RGB").save(tmp, "JPEG", quality=85)
    os.replace(tmp, jpg)
    _set_marker(kind, book_id, source=source)
    return True


def remove_cover(kind: str, book_id: int) -> None:
    for p in _paths(kind, book_id):
        try:
            os.remove(p)
        except OSError:
            pass


# ---------------------------------------------------------------- local sources

def _embedded_audio(path: str) -> Optional[bytes]:
    try:
        import mutagen
        f = mutagen.File(path)
    except Exception:
        return None
    if f is None:
        return None
    if getattr(f, "pictures", None):
        return f.pictures[0].data
    tags = f.tags
    if tags is None:
        return None
    if "covr" in tags and tags["covr"]:
        return bytes(tags["covr"][0])
    for key in getattr(tags, "keys", lambda: [])():
        if str(key).startswith("APIC"):
            return tags[key].data
    return None


def _embedded_epub(path: str) -> Optional[bytes]:
    try:
        with zipfile.ZipFile(path) as z:
            container = ElementTree.fromstring(z.read("META-INF/container.xml"))
            rootfile = next(e.get("full-path") for e in container.iter() if e.tag.endswith("rootfile"))
            opf = ElementTree.fromstring(z.read(rootfile))
            base = posixpath.dirname(rootfile)
            items = {}
            cover_id = None
            for e in opf.iter():
                tag = e.tag.split("}")[-1]
                if tag == "item":
                    items[e.get("id")] = e
                    if "cover-image" in (e.get("properties") or ""):
                        cover_id = e.get("id")
                elif tag == "meta" and e.get("name") == "cover" and not cover_id:
                    cover_id = e.get("content")
            href = None
            if cover_id and cover_id in items:
                href = items[cover_id].get("href")
            else:
                for item in items.values():
                    h = item.get("href") or ""
                    if (item.get("media-type") or "").startswith("image/") and "cover" in h.lower():
                        href = h
                        break
            if not href:
                return None
            return z.read(posixpath.normpath(posixpath.join(base, href)))
    except Exception:
        return None


def _folder_image(path: str, library_root: str) -> Optional[bytes]:
    folder = os.path.dirname(path)
    if os.path.realpath(folder) == os.path.realpath(library_root):
        return None
    try:
        names = os.listdir(folder)
    except OSError:
        return None
    # Only trust a folder image when the folder holds a single book.
    if sum(1 for n in names if n.lower().endswith(BOOK_EXTS)) > 1:
        return None
    images = [n for n in names if n.lower().endswith(IMAGE_EXTS) and not n.startswith(".")]
    ranked = sorted(images, key=lambda n: (os.path.splitext(n)[0].lower() not in FOLDER_NAMES, n))
    for name in ranked[:3]:
        try:
            with open(os.path.join(folder, name), "rb") as f:
                return f.read()
        except OSError:
            continue
    return None


def find_local(kind: str, book) -> bool:
    """Try the book's own files. Returns True if a cover was saved."""
    cfg = get_config()
    path = book.file_path
    if kind == "audiobook":
        data, src = _embedded_audio(path), "embedded"
        root = cfg.audiobook_path
    else:
        data, src = _embedded_epub(path), "embedded"
        root = cfg.ebook_path
    if data and save_image(kind, book.id, data, src):
        return True
    data = _folder_image(path, root)
    if data and save_image(kind, book.id, data, "folder"):
        return True
    _set_marker(kind, book.id, local_tried=True)
    return False


# ---------------------------------------------------------------- Open Library

def clean_title(title: str) -> str:
    t = title or ""
    for pat in (r"^.+?\s*-\s*\d+(\.\d+)?\s*-\s*(.+)$", r"^.+?\s*#\d+\s*-\s*(.+)$", r"^\d+\s*-\s*(.+)$"):
        m = re.match(pat, t)
        if m:
            t = m.groups()[-1]
            break
    t = re.sub(r"\.(epub|m4b|mp3|m4a)$", "", t, flags=re.I)
    t = re.sub(r"\s*[\(\[][^)\]]*(unabridged|abridged|audiobook|\d{4})[^)\]]*[\)\]]", "", t, flags=re.I)
    return re.sub(r"\s+", " ", t).strip()


def clean_author(author: str) -> str:
    a = re.sub(r"\s*\([^)]*\)", "", author or "")
    a = re.split(r"\s*(?:,|&|\band\b|;)\s*", a)[0]  # first author only
    return re.sub(r"\s+", " ", a).strip()


_last_request = 0.0


def find_online(kind: str, book, client: httpx.Client) -> Optional[bool]:
    """True if found, False if Open Library has none, None if it couldn't be reached."""
    global _last_request
    title = clean_title(book.title or os.path.splitext(os.path.basename(book.file_path))[0])
    author = clean_author(book.author or "")
    if not title or author.lower() in ("unknown", "unknown author"):
        author = ""
    if not title:
        return False
    params = {"title": title, "limit": 5, "fields": "cover_i,title,author_name"}
    if author:
        params["author"] = author
    try:
        wait = 1.0 - (time.time() - _last_request)
        if wait > 0:
            time.sleep(wait)
        _last_request = time.time()
        r = client.get("https://openlibrary.org/search.json", params=params)
        if r.status_code >= 500 or r.status_code == 429:
            return None
        docs = r.json().get("docs", []) if r.status_code == 200 else []
        for doc in docs:
            cover_id = doc.get("cover_i")
            if not cover_id:
                continue
            img = client.get(f"https://covers.openlibrary.org/b/id/{cover_id}-L.jpg", params={"default": "false"})
            if img.status_code == 200 and save_image(kind, book.id, img.content, "openlibrary"):
                return True
    except (httpx.HTTPError, ValueError) as e:
        logger.debug("Open Library lookup failed for %s: %s", title, e)
        return None
    return False



class GoogleUnavailable(Exception):
    """Google Books is resting (daily limit reached). Try the book again later."""


_google_paused_until = 0.0
GOOGLE_PAUSE = 6 * 3600


def google_paused() -> bool:
    return time.time() < _google_paused_until


def _google(client: httpx.Client, title: str, author: str) -> list:
    global _last_request, _google_paused_until
    if google_paused():
        raise GoogleUnavailable()
    q = f'intitle:"{title}"' + (f' inauthor:"{author}"' if author else "")
    wait = 1.0 - (time.time() - _last_request)
    if wait > 0:
        time.sleep(wait)
    _last_request = time.time()
    params = {"q": q, "maxResults": 5, "printType": "books"}
    key = accounts.get_setting("google_books_key")
    if key:
        params["key"] = key
    r = client.get("https://www.googleapis.com/books/v1/volumes", params=params)
    if r.status_code in (403, 429):
        _google_paused_until = time.time() + GOOGLE_PAUSE
        logger.warning("Google Books has reached its daily limit. Using Open Library only for the next %d hours.",
                       GOOGLE_PAUSE // 3600)
        raise GoogleUnavailable()
    if r.status_code >= 500:
        raise httpx.HTTPError(f"Google Books {r.status_code}")
    return [i.get("volumeInfo", {}) for i in r.json().get("items", [])] if r.status_code == 200 else []


def _title_matches(found: str, wanted: str) -> bool:
    norm = lambda t: re.sub(r"[^a-z0-9 ]", "", (t or "").lower()).strip()
    f, w = norm(found), norm(wanted)
    return bool(f and w) and (f.startswith(w) or w.startswith(f))


def _query_terms(book):
    title = clean_title(book.title or os.path.splitext(os.path.basename(book.file_path))[0])
    # "Main Title - The Subtitle": search by the main title, which catalogs match far more often
    main = re.split(r"\s+-\s+|:\s+", title)[0].strip()
    if len(main) >= 3:
        title = main
    author = clean_author(book.author or "")
    if author.lower() in ("unknown", "unknown author"):
        author = ""
    return title, author


def find_cover_google(kind: str, book, client: httpx.Client) -> Optional[bool]:
    title, author = _query_terms(book)
    if not title:
        return False
    try:
        for info in _google(client, title, author):
            if not _title_matches(info.get("title", ""), title):
                continue
            links = info.get("imageLinks") or {}
            url = links.get("extraLarge") or links.get("large") or links.get("medium") or links.get("thumbnail")
            if not url:
                continue
            url = url.replace("http://", "https://").replace("&edge=curl", "").replace("zoom=1", "zoom=2")
            img = client.get(url)
            if img.status_code == 200 and save_image(kind, book.id, img.content, "googlebooks"):
                return True
    except GoogleUnavailable:
        return None
    except (httpx.HTTPError, ValueError) as e:
        logger.debug("Google Books cover lookup failed for %s: %s", title, e)
        return None
    return False


def _strip_html(text: str) -> str:
    text = re.sub(r"<\s*(br|/p)\s*/?>", "\n", text or "", flags=re.I)
    text = re.sub(r"<[^>]+>", "", text)
    return re.sub(r"\n{3,}", "\n\n", html.unescape(text)).strip()


def find_description(book, client: httpx.Client) -> Optional[str]:
    """A description from Open Library, then Google Books. "" if neither has one,
    None if it should be tried again later (offline, or Google is resting)."""
    global _last_request
    title, author = _query_terms(book)
    if not title:
        return ""
    try:
        params = {"title": title, "limit": 3, "fields": "key,title"}
        if author:
            params["author"] = author
        wait = 1.0 - (time.time() - _last_request)
        if wait > 0:
            time.sleep(wait)
        _last_request = time.time()
        r = client.get("https://openlibrary.org/search.json", params=params)
        for doc in (r.json().get("docs", []) if r.status_code == 200 else [])[:2]:
            if not _title_matches(doc.get("title", ""), title) or not doc.get("key"):
                continue
            w = client.get(f"https://openlibrary.org{doc['key']}.json")
            if w.status_code != 200:
                continue
            d = w.json().get("description")
            d = d.get("value") if isinstance(d, dict) else d
            if d and len(d) > 80:
                d = re.split(r"\n-{3,}|\n\*\*\*|\(\[source\]", d)[0]  # drop Open Library footers
                return _strip_html(d)
    except (httpx.HTTPError, ValueError) as e:
        logger.debug("Open Library description lookup failed for %s: %s", title, e)
        return None
    try:
        for info in _google(client, title, author):
            if _title_matches(info.get("title", ""), title) and len(info.get("description") or "") > 80:
                return _strip_html(info["description"])
        return ""
    except GoogleUnavailable:
        return None
    except (httpx.HTTPError, ValueError) as e:
        logger.debug("Google Books description lookup failed for %s: %s", title, e)
        return None


def save_description(kind: str, book_id: int, text: str) -> None:
    from database import get_db, close_db, Audiobook, Ebook
    db = get_db()
    try:
        model = Audiobook if kind == "audiobook" else Ebook
        row = db.get(model, book_id)
        if row and not (row.description or "").strip():
            row.description = text
            db.commit()
    finally:
        close_db(db)

# ---------------------------------------------------------------- generated tile

PALETTE = ["#8a3b2a", "#2f5a4c", "#8a6418", "#4a3d78", "#2c4f75", "#6b2f4f", "#3d5c2a", "#5a4a3a", "#2a5f66", "#7a3d1e"]


FONT_DIRS = ("/usr/share/fonts/truetype/dejavu",)


def _font(name: str, size: int):
    for d in FONT_DIRS:
        try:
            return ImageFont.truetype(os.path.join(d, name), size)
        except OSError:
            continue
    return ImageFont.load_default(size)


def _wrap(draw, text, font, width):
    lines, line = [], ""
    for w in text.split():
        test = f"{line} {w}".strip()
        if draw.textlength(test, font=font) <= width or not line:
            line = test
        else:
            lines.append(line)
            line = w
    if line:
        lines.append(line)
    return lines


def generated_jpeg(kind: str, book) -> str:
    """A title cover as a JPEG (podcast apps need JPEG or PNG). Cached until the title changes."""
    title = clean_title(book.title or "Untitled") or "Untitled"
    author = book.author or ""
    sig = hashlib.md5(f"{title}|{author}".encode()).hexdigest()[:10]
    path = os.path.join(_dir(), f"{kind}-{book.id}.gen-{sig}.jpg")
    if os.path.exists(path):
        return path
    for old in os.listdir(_dir()):
        if old.startswith(f"{kind}-{book.id}.gen-"):
            try:
                os.remove(os.path.join(_dir(), old))
            except OSError:
                pass
    S = 1400
    color = PALETTE[int(hashlib.md5(title.encode()).hexdigest(), 16) % len(PALETTE)]
    img = Image.new("RGB", (S, S), color)
    d = ImageDraw.Draw(img)
    d.rectangle((0, 0, 34, S), fill=tuple(int(c * 0.78) for c in img.getpixel((60, 60))))
    for size in (150, 128, 110, 94, 80):
        f = _font("DejaVuSerif-Bold.ttf", size)
        lines = _wrap(d, title, f, S - 230)
        if len(lines) <= 5:
            break
    lines = lines[:6]
    lh = int(size * 1.18)
    y = int(S * 0.45 - len(lines) * lh / 2)
    for line in lines:
        d.text((112, y), line, font=f, fill="#ffffff")
        y += lh
    af = _font("DejaVuSans.ttf", 62)
    a = author if d.textlength(author, font=af) < S - 230 else author[:30] + "…"
    d.text((112, S - 170), a, font=af, fill=(255, 255, 255, 210))
    img = img.resize((800, 800), Image.LANCZOS)
    img.save(path, "JPEG", quality=88)
    return path


def feed_cover_version(kind: str, book_id: int) -> str:
    """Changes when a real cover arrives, so podcast apps fetch the new one."""
    real = cached_cover(kind, book_id)
    return str(int(os.path.getmtime(real))) if real else "g"


# ---------------------------------------------------------------- background worker

class CoverWorker:
    """Finds covers in the background, so pages never wait on the internet."""

    def __init__(self):
        self.q: "queue.Queue" = queue.Queue()
        self.queued: set = set()
        self.lock = threading.Lock()
        self.thread: Optional[threading.Thread] = None
        self.done = 0

    def start(self):
        if self.thread is None:
            self.thread = threading.Thread(target=self._run, daemon=True, name="covers")
            self.thread.start()
            threading.Thread(target=self._retry_later, daemon=True, name="covers-retry").start()

    def _retry_later(self):
        """Every 6 hours, look again for books that couldn't be looked up (offline, or a catalog resting)."""
        while True:
            time.sleep(GOOGLE_PAUSE + 60)
            try:
                if accounts.covers_online():
                    self.queue_missing()
            except Exception as e:
                logger.debug("Retry pass failed: %s", e)

    def enqueue(self, kind: str, book_id: int):
        with self.lock:
            if (kind, book_id) in self.queued:
                return
            self.queued.add((kind, book_id))
        self.q.put((kind, book_id))

    def pending(self) -> int:
        return self.q.qsize()

    def queue_missing(self, retry_online: bool = False) -> int:
        from database import get_database
        db = get_database()
        online = accounts.covers_online()
        n = 0
        for kind, books in (("audiobook", db.get_all_audiobooks()), ("ebook", db.get_all_ebooks())):
            for b in books:
                m = _marker(kind, b.id)
                need_cover = not cached_cover(kind, b.id) and (
                    not m.get("local_tried") or (online and (retry_online or not m.get("online_tried"))))
                need_desc = online and not (b.description or "").strip() and (retry_online or not m.get("desc_tried"))
                if need_cover or need_desc:
                    if retry_online and online:
                        _set_marker(kind, b.id, online_tried=False, desc_tried=False)
                    self.enqueue(kind, b.id)
                    n += 1
        return n

    def _run(self):
        from database import get_database
        client = httpx.Client(timeout=15, headers={"User-Agent": "Earbook (self-hosted audiobook library)"},
                              follow_redirects=True)
        while True:
            kind, book_id = self.q.get()
            with self.lock:
                self.queued.discard((kind, book_id))
            try:
                db = get_database()
                book = db.get_audiobook_by_id(book_id) if kind == "audiobook" else db.get_ebook_by_id(book_id)
                if not book:
                    continue
                online = accounts.covers_online()
                if not cached_cover(kind, book_id) and not find_local(kind, book) and online:
                    found = find_online(kind, book, client)
                    if not found:
                        g = find_cover_google(kind, book, client)
                        # Only give up on this book once both catalogs have actually answered
                        found = True if g else (None if (found is None or g is None) else False)
                    if found is not None:
                        _set_marker(kind, book_id, online_tried=True)
                if online and not (book.description or "").strip() and not _marker(kind, book_id).get("desc_tried"):
                    text = find_description(book, client)
                    if text:
                        save_description(kind, book_id, text)
                    if text is not None:
                        _set_marker(kind, book_id, desc_tried=True)
            except Exception as e:
                logger.warning("Cover lookup failed for %s %s: %s", kind, book_id, e)
            finally:
                self.done += 1


worker = CoverWorker()
