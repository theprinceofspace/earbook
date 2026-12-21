"""Book covers.

Each book's cover is looked for once, in this order, then saved in data/covers:
  1. art embedded in the audio file or EPUB
  2. an image in the book's own folder (cover.jpg, folder.jpg, ...)
  3. Open Library, by title and author (can be switched off in Settings)
Books with no cover anywhere get a generated title tile instead.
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
from PIL import Image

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


# ---------------------------------------------------------------- generated tile

PALETTE = ["#8a3b2a", "#2f5a4c", "#8a6418", "#4a3d78", "#2c4f75", "#6b2f4f", "#3d5c2a", "#5a4a3a", "#2a5f66", "#7a3d1e"]


def generated_svg(title: str, author: str) -> str:
    title = clean_title(title or "Untitled") or "Untitled"
    author = author or ""
    color = PALETTE[int(hashlib.md5(title.encode()).hexdigest(), 16) % len(PALETTE)]
    words, lines, line = title.split(), [], ""
    for w in words:
        if len(line) + len(w) + 1 > 11 and line:
            lines.append(line)
            line = w
        else:
            line = f"{line} {w}".strip()
    if line:
        lines.append(line)
    lines = lines[:5]
    size = 64 if len(lines) <= 2 else (52 if len(lines) <= 3 else 44)
    y0 = 270 - (len(lines) - 1) * size * 0.55
    text = "".join(
        f'<text x="48" y="{y0 + i * size * 1.15:.0f}" font-size="{size}" font-weight="600">{html.escape(l)}</text>'
        for i, l in enumerate(lines))
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 600 600">'
            f'<rect width="600" height="600" fill="{color}"/>'
            f'<rect x="0" y="0" width="14" height="600" fill="#000" opacity=".18"/>'
            f'<g font-family="Georgia, \'Times New Roman\', serif" fill="#fff">{text}</g>'
            f'<text x="48" y="535" font-family="system-ui, sans-serif" font-size="30" fill="#fff" opacity=".8">'
            f'{html.escape(author[:32])}</text></svg>')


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
        n = 0
        for kind, books in (("audiobook", db.get_all_audiobooks()), ("ebook", db.get_all_ebooks())):
            for b in books:
                if cached_cover(kind, b.id):
                    continue
                m = _marker(kind, b.id)
                if retry_online or not m.get("local_tried") or (accounts.covers_online() and not m.get("online_tried")):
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
                if not book or cached_cover(kind, book_id):
                    continue
                if find_local(kind, book):
                    continue
                if accounts.covers_online():
                    if find_online(kind, book, client) is not None:
                        _set_marker(kind, book_id, online_tried=True)
            except Exception as e:
                logger.warning("Cover lookup failed for %s %s: %s", kind, book_id, e)
            finally:
                self.done += 1


worker = CoverWorker()
