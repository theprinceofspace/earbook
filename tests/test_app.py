import base64
import re
from xml.etree import ElementTree


def test_everything_points_to_setup_before_first_account(client):
    r = client.get("/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/setup"
    assert client.get("/api/library").status_code == 409


def test_setup_rejects_short_password(client):
    r = client.post("/api/setup", json={"username": "x", "password": "short"})
    assert r.status_code == 400


def test_setup_and_signed_in(admin):
    me = admin.get("/api/me").json()
    assert me["username"] == "admin" and me["is_admin"]
    assert re.search(r"/feed/[\w-]+\.xml$", me["feed_url"])
    assert admin.post("/api/setup", json={"username": "y", "password": "long-enough-1"}, follow_redirects=False).status_code in (303, 409)


def test_library_lists_books_with_folder_authors(admin):
    books = admin.get("/api/library").json()
    titles = {b["title"]: b for b in books}
    assert {"Piranesi", "Circe", "The Left Hand of Darkness"} <= set(titles)
    assert titles["Piranesi"]["author"] == "Susanna Clarke"


def test_personal_feed(admin):
    me = admin.get("/api/me").json()
    key = me["feed_url"].rsplit("/", 1)[1][:-4]
    anon = admin.__class__(admin.app)
    r = anon.get(f"/feed/{key}.xml")
    assert r.status_code == 200
    root = ElementTree.fromstring(r.content)
    ns = {"itunes": "http://www.itunes.com/dtds/podcast-1.0.dtd"}
    assert root.find("channel/title").text == "Test Shelf"
    items = root.findall("channel/item")
    assert len(items) == 4
    for item in items:
        enc = item.find("enclosure")
        assert enc.get("type") == "audio/mp4"
        assert f"key={key}" in enc.get("url")
        assert item.find("itunes:image", ns) is not None
    mistborn = [i for i in items if "Mistborn" in i.find("title").text][0]
    assert mistborn.find("title").text == "Mistborn 01 - The Final Empire"  # file name, as is
    assert mistborn.find("enclosure").get("url").split("?")[0].endswith(".m4b")


def test_audio_needs_key_and_supports_ranges(admin):
    me = admin.get("/api/me").json()
    key = me["feed_url"].rsplit("/", 1)[1][:-4]
    anon = admin.__class__(admin.app)
    book = [b for b in admin.get("/api/library").json() if b["type"] == "audiobook"][0]
    assert anon.get(f"/audio/{book['id']}/x.m4b").status_code == 401
    r = anon.get(f"/audio/{book['id']}/x.m4b?key={key}", headers={"Range": "bytes=0-99"})
    assert r.status_code == 206 and len(r.content) == 100
    assert anon.get(f"/feed/not-a-real-key.xml").status_code in (401, 404)


def test_cover_endpoint_returns_jpeg(admin):
    for b in admin.get("/api/library").json():
        r = admin.get(b["cover"])
        assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"


def test_people_and_permissions(admin):
    r = admin.post("/api/users", json={"username": "reader", "password": "reader-pass-1"})
    assert r.status_code == 200
    assert admin.post("/api/users", json={"username": "reader", "password": "reader-pass-1"}).status_code == 400
    other = admin.__class__(admin.app)
    assert other.post("/api/login", json={"username": "READER", "password": "reader-pass-1"}).status_code == 200
    assert other.get("/api/settings").status_code == 403
    assert other.post("/api/library/scan").status_code == 403
    assert other.get("/api/me").json()["feed_url"] != admin.get("/api/me").json()["feed_url"]


def test_last_admin_cannot_be_removed(admin):
    me_id = [u for u in admin.get("/api/users").json() if u["username"] == "admin"][0]["id"]
    assert admin.put(f"/api/users/{me_id}", json={"is_admin": False}).status_code == 400
    assert admin.delete(f"/api/users/{me_id}").status_code == 400


def test_reset_feed_link_turns_off_old_one(admin):
    old = admin.get("/api/me").json()["feed_url"]
    new = admin.post("/api/me/reset-feed").json()["feed_url"]
    assert old != new
    anon = admin.__class__(admin.app)
    assert anon.get("/feed/" + old.rsplit("/", 1)[1]).status_code in (401, 404)
    assert anon.get("/feed/" + new.rsplit("/", 1)[1]).status_code == 200


def test_public_address_setting(admin):
    assert admin.put("/api/settings", json={"public_url": "books.example.com"}).status_code == 400
    assert admin.put("/api/settings", json={"public_url": "https://books.example.com/"}).status_code == 200
    assert admin.get("/api/me").json()["feed_url"].startswith("https://books.example.com/feed/")
    admin.put("/api/settings", json={"public_url": ""})


def test_email_password_is_never_sent_back(admin):
    admin.put("/api/settings", json={"smtp_server": "smtp.example.com", "smtp_username": "a@example.com",
                                     "smtp_password": "app-pass", "from_email": "a@example.com"})
    s = admin.get("/api/settings").json()
    assert s["smtp_password_set"] is True and "app-pass" not in str(s)


def test_old_shared_password_still_works_for_podcast_apps(client):
    anon = client.__class__(client.app)
    auth = "Basic " + base64.b64encode(b"anyone:legacy-shared-pw").decode()
    assert anon.get("/podcast.xml", headers={"Authorization": auth}).status_code == 200


def test_login_lockout(client):
    anon = client.__class__(client.app)
    codes = [anon.post("/api/login", json={"username": "admin", "password": "nope-nope"}).status_code for _ in range(11)]
    assert codes[:10] == [401] * 10 and codes[10] == 429
    import accounts
    accounts.limiter.failures.clear()


def test_local_address_is_flagged(admin):
    from main import _local_only
    assert _local_only("http://10.0.4.97:5566/feed/x.xml")
    assert _local_only("http://192.168.1.5:5566/feed/x.xml")
    assert _local_only("http://trove:5566/feed/x.xml")
    assert _local_only("http://nas.local:5566/feed/x.xml")
    assert not _local_only("http://8.8.8.8:5566/feed/x.xml")
    assert not _local_only("https://books.example.com/feed/x.xml")
    assert admin.get("/api/me").json()["feed_local_only"] is True  # test client uses "testserver"


def test_feed_and_site_ask_not_to_be_indexed(admin):
    key = admin.get("/api/me").json()["feed_url"].rsplit("/", 1)[1]
    r = admin.__class__(admin.app).get("/feed/" + key)
    for tag in ("<itunes:block>yes", "<googleplay:block>yes", "<podcast:block>yes"):
        assert tag in r.text
    assert "noindex" in r.headers["x-robots-tag"]
    assert "Disallow: /" in admin.__class__(admin.app).get("/robots.txt").text
