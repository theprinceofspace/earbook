"""Test setup: a small throwaway library and data folder, created before the app loads."""

import io
import os
import struct
import sys
import tempfile
import zipfile

import pytest
from PIL import Image

ROOT = tempfile.mkdtemp(prefix="earbook-test-")
LIB_A, LIB_E, DATA = (os.path.join(ROOT, n) for n in ("audiobooks", "ebooks", "data"))
for d in (LIB_A, LIB_E, DATA):
    os.makedirs(d)

os.environ.update({
    "AUDIOBOOK_PATH": LIB_A, "EBOOK_PATH": LIB_E, "DATA_PATH": DATA,
    "STATIC_PATH": os.path.join(os.path.dirname(__file__), "..", "static"),
    "EARBOOK_PASSWORD": "legacy-shared-pw", "LOG_LEVEL": "WARNING",
})
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))


def box(kind: bytes, payload: bytes) -> bytes:
    return struct.pack(">I4s", 8 + len(payload), kind) + payload


def mp4(moov_first: bool = True) -> bytes:
    """A tiny file with MP4 structure (enough for type detection, not for playback)."""
    ftyp = box(b"ftyp", b"M4B \x00\x00\x02\x00isomM4B ")
    moov = box(b"moov", b"\x00" * 32)
    mdat = box(b"mdat", b"\x00" * 4000)
    return ftyp + (moov + mdat if moov_first else mdat + moov)


def jpeg(color=(200, 60, 40), size=(400, 400)) -> bytes:
    b = io.BytesIO()
    Image.new("RGB", size, color).save(b, "JPEG")
    return b.getvalue()


def epub(path: str, title: str, author: str, cover: bytes = None):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/epub+zip")
        z.writestr("META-INF/container.xml", '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>')
        item = '<item id="c" href="img/cover.jpg" media-type="image/jpeg" properties="cover-image"/>' if cover else ""
        z.writestr("OEBPS/content.opf", f'<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>{title}</dc:title><dc:creator>{author}</dc:creator></metadata><manifest>{item}</manifest><spine/></package>')
        if cover:
            z.writestr("OEBPS/img/cover.jpg", cover)


def write(path: str, data: bytes):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


# The library
write(os.path.join(LIB_A, "Susanna Clarke", "Piranesi", "Piranesi.m4b"), mp4())
write(os.path.join(LIB_A, "Susanna Clarke", "Piranesi", "cover.jpg"), jpeg())
write(os.path.join(LIB_A, "Madeline Miller", "Circe.m4b"), mp4())
write(os.path.join(LIB_A, "Madeline Miller", "The Song of Achilles.m4b"), mp4(moov_first=False))
write(os.path.join(LIB_A, "Madeline Miller", "folder.jpg"), jpeg((10, 90, 200)))
write(os.path.join(LIB_A, "Brandon Sanderson", "Mistborn", "Mistborn 01 - The Final Empire.mp3"), mp4())
epub(os.path.join(LIB_E, "The Left Hand of Darkness.epub"), "The Left Hand of Darkness", "Ursula K. Le Guin", jpeg((40, 160, 90)))
epub(os.path.join(LIB_E, "A Wizard of Earthsea.epub"), "A Wizard of Earthsea", "Ursula K. Le Guin")


@pytest.fixture(scope="session")
def client():
    import accounts
    accounts.covers_online = lambda: False  # never reach the internet in tests
    from fastapi.testclient import TestClient
    from main import app
    from media_scanner import get_media_scanner
    with TestClient(app) as c:
        get_media_scanner().update_database()
        yield c


@pytest.fixture(scope="session")
def admin(client):
    r = client.post("/api/setup", json={"username": "Admin", "password": "admin-pass-1", "feed_title": "Test Shelf"})
    assert r.status_code == 200, r.text
    return client
