import os
from types import SimpleNamespace as NS
from conftest import LIB_A, LIB_E
import covers


def book(i, path, title="T", author="A"):
    return NS(id=i, file_path=path, title=title, author=author, description=None)


def test_folder_image_used_for_single_book_folder():
    b = book(9001, os.path.join(LIB_A, "Susanna Clarke", "Piranesi", "Piranesi.m4b"))
    assert covers.find_local("audiobook", b)
    assert covers._marker("audiobook", 9001)["source"] == "folder"


def test_folder_image_ignored_when_folder_has_several_books():
    b = book(9002, os.path.join(LIB_A, "Madeline Miller", "Circe.m4b"))
    assert not covers.find_local("audiobook", b)
    assert covers.cached_cover("audiobook", 9002) is None


def test_epub_cover():
    b = book(9003, os.path.join(LIB_E, "The Left Hand of Darkness.epub"))
    assert covers.find_local("ebook", b)
    assert covers._marker("ebook", 9003)["source"] == "embedded"


def test_generated_cover_is_a_jpeg():
    b = book(9004, os.path.join(LIB_E, "A Wizard of Earthsea.epub"), "A Wizard of Earthsea", "Ursula K. Le Guin")
    path = covers.generated_jpeg("ebook", b)
    with open(path, "rb") as f:
        assert f.read(3) == b"\xff\xd8\xff"


def test_title_cleanup_for_lookups():
    assert covers.clean_title("Dune Chronicles - 01 - Dune (Unabridged)") == "Dune"
    assert covers.clean_title("Mistborn #1 - The Final Empire") == "The Final Empire"
    assert covers.clean_author("Frank Herbert, Brian Herbert") == "Frank Herbert"


def test_google_daily_limit_pauses_google_and_retries_later(monkeypatch):
    import httpx, time
    calls = {"google": 0}

    def handler(req):
        if "googleapis" in str(req.url):
            calls["google"] += 1
            return httpx.Response(429)
        if "search.json" in str(req.url):
            return httpx.Response(200, json={"docs": []})
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(covers, "_last_request", 0.0)
    monkeypatch.setattr(time, "sleep", lambda s: None)
    b = book(9100, "/x/Love by the Book.m4b", "Love by the Book", "Jessica George")
    assert covers.find_description(b, client) is None        # try again later, don't give up
    assert covers.google_paused()
    assert covers.find_cover_google("audiobook", b, client) is None
    assert covers.find_description(b, client) is None
    assert calls["google"] == 1                              # no more Google calls while resting
    monkeypatch.setattr(covers, "_google_paused_until", 0.0)


def test_lookup_uses_main_title():
    b = book(9101, "/x/a.m4b", "Reality is Not What it Seems - The Journey to Quantum Gravity", "Carlo Rovelli")
    assert covers._query_terms(b)[0] == "Reality is Not What it Seems"
