"""Drop box links (drops.py): upload anonymously, add a name, link to a member."""

from __future__ import annotations

import re
import time

import pytest
from fastapi.testclient import TestClient

from belfry_onboarding import community, drops, followers
from belfry_onboarding.app import create_app

TOKEN = "T" * 22
AUTHOR = "a" * 64
API = "f" * 64


class Relay:
    def __init__(self):
        self.events: list[dict] = []
        self.n = 0

    def add(self, **e):
        self.n += 1
        e.setdefault("id", f"{self.n:064x}")
        e.setdefault("created_at", int(time.time()))
        e.setdefault("content", "")
        self.events.append(e)
        return e

    def sign_as(self, pubkey):
        return lambda t: {
            **t,
            "pubkey": pubkey,
            "id": f"{(self.n + 1000 + len(self.events)):064x}",
            "sig": "s",
        }

    def publish(self, event, sign):
        self.events.append(event)

    def query(self, filters, sign):
        f = filters[0]
        out = []
        for e in self.events:
            if "kinds" in f and e["kind"] not in f["kinds"]:
                continue
            if "ids" in f and e["id"] not in f["ids"]:
                continue
            if "authors" in f and e["pubkey"] not in f["authors"]:
                continue
            ok = True
            for k, vals in f.items():
                if k.startswith("#"):
                    have = {t[1] for t in e["tags"] if t[0] == k[1:] and len(t) > 1}
                    ok = ok and bool(have & set(vals))
            if ok:
                out.append(e)
        return out


@pytest.fixture
def relay(monkeypatch):
    r = Relay()
    monkeypatch.setattr(followers, "_relay", lambda svc: (r, r.sign_as(API)))
    monkeypatch.setattr(followers, "channel_label", lambda svc, c: "#garden")
    monkeypatch.setattr(
        drops,
        "upload",
        lambda svc, files: [
            ["imeta", f"url https://blossom.test/{i}.jpg", "m image/jpeg"]
            for i, _ in enumerate(files)
        ],
    )
    drops._seen.clear()
    return r


def link(relay, login=False, exp=None):
    tags = [
        ["d", f"drop:{TOKEN}"],
        ["h", "garden"],
        ["expiration", str(exp or int(time.time()) + 3600)],
    ]
    if login:
        tags.append(["login"])
    return relay.add(kind=30078, pubkey=AUTHOR, tags=tags)


@pytest.fixture
def web(services, monkeypatch):
    from belfry_onboarding import theme

    services.settings.theme = "belfry"
    services.settings.osv_apps, services.settings.pass_signin = False, "belfry"
    services.settings.community_name = ""
    services.settings.nip05_domain = "belfry.test"
    monkeypatch.setattr(theme, "CURRENT", theme.load(services.settings))
    services.settings.site_url = "https://belfry.test"
    services.settings.public_url = "https://pass.belfry.test"
    services.settings.pass_page_secret = "p" * 32
    with TestClient(create_app(services), base_url="https://pass.belfry.test") as c:
        yield c


def hidden(page, name):
    return re.search(rf'name="{name}" value="([^"]+)"', page).group(1)


def test_unknown_expired_or_ended_links_do_not_work(web, relay):
    assert "does not work" in web.get(f"/drop/{TOKEN}").text
    link(relay, exp=int(time.time()) - 5)
    drops._seen.clear()
    assert "does not work" in web.get(f"/drop/{TOKEN}").text
    relay.events.clear()
    e = link(relay)
    relay.add(kind=5, pubkey=AUTHOR, tags=[["e", e["id"]]])
    drops._seen.clear()
    assert "does not work" in web.get(f"/drop/{TOKEN}").text
    assert web.get(f"/drop/{TOKEN}/qr.svg").status_code == 404


def test_anonymous_upload_then_a_name_then_a_member(web, relay, services, monkeypatch):
    link(relay)
    page = web.get(f"/drop/{TOKEN}").text
    assert "Upload as a guest" in page and 'type="email"' in page and 'type="file"' not in page
    assert 'href="https://chat.belfry.test/#/c/garden"' in page
    page = web.get(f"/drop/{TOKEN}", params={"as": "guest"}).text
    assert "Send files to" in page and 'type="file"' in page
    assert web.get(f"/drop/{TOKEN}/qr.svg").headers["content-type"].startswith("image/svg")
    r = web.post(
        f"/drop/{TOKEN}",
        files=[("files", ("a.jpg", b"x", "image/jpeg")), ("files", ("b.jpg", b"y", "image/jpeg"))],
    )
    assert "2 files sent to" in r.text and "Add my name" in r.text and "Open #garden" in r.text
    [msg] = [e for e in relay.events if e["kind"] == 9]
    assert msg["pubkey"] == API and msg["content"].startswith("📥 Dropped anonymously")
    assert ["h", "garden"] in msg["tags"] and sum(t[0] == "imeta" for t in msg["tags"]) == 2
    u, k = hidden(r.text, "u"), hidden(r.text, "k")
    # a forged proof changes nothing
    web.post(f"/drop/{TOKEN}/name", data={"u": u, "k": "0" * 32, "name": "Mallory"})
    assert not any("Mallory" in e["content"] for e in relay.events)
    r = web.post(f"/drop/{TOKEN}/name", data={"u": u, "k": k, "name": "Ana <b>"})
    assert "Thanks, Ana &lt;b&gt;" in r.text
    named = [e for e in relay.events if e["kind"] == 9][-1]
    assert named["content"].startswith("📥 From Ana <b>")
    assert any(e["kind"] == 9005 and ["e", u] in e["tags"] for e in relay.events)
    # sign in, then link it: posted again, signed by the member
    u2, k2 = named["id"], drops.proof(services, named["id"])
    monkeypatch.setattr(drops, "member_name", lambda svc, p: "Ana")
    monkeypatch.setattr(community, "member_partner", lambda svc, cookie: 7 if cookie else None)
    monkeypatch.setattr(
        community, "member_signer", lambda svc, p: ("b" * 64, relay.sign_as("b" * 64))
    )
    r = web.get(f"/drop/{TOKEN}/signin", params={"u": u2, "k": k2}, follow_redirects=False)
    assert r.headers["location"] == "/me/login" and "/drop/" in r.cookies.get(
        "belfry_pass_next", ""
    )
    web.cookies.set("belfry_pass", "session")
    assert "Yes, post it as me" in web.get(f"/drop/{TOKEN}/link", params={"u": u2, "k": k2}).text
    r = web.post(f"/drop/{TOKEN}/link", data={"u": u2, "k": k2})
    assert "Posted as Ana" in r.text
    mine = [e for e in relay.events if e["kind"] == 9][-1]
    assert mine["pubkey"] == "b" * 64 and sum(t[0] == "imeta" for t in mine["tags"]) == 2


def test_sign_in_required(web, relay, monkeypatch):
    link(relay, login=True)
    page = web.get(f"/drop/{TOKEN}").text
    assert "Sign in to upload" in page and 'type="file"' not in page
    r = web.post(
        f"/drop/{TOKEN}", files=[("files", ("a.jpg", b"x", "image/jpeg"))], follow_redirects=False
    )
    assert r.status_code == 303 and not [e for e in relay.events if e["kind"] == 9]
    monkeypatch.setattr(drops, "member_name", lambda svc, p: "Ana")
    monkeypatch.setattr(community, "member_partner", lambda svc, cookie: 7)
    monkeypatch.setattr(
        community, "member_signer", lambda svc, p: ("b" * 64, relay.sign_as("b" * 64))
    )
    assert "Signed in as Ana" in web.get(f"/drop/{TOKEN}").text
    r = web.post(f"/drop/{TOKEN}", files=[("files", ("a.jpg", b"x", "image/jpeg"))])
    assert "Posted as Ana" in r.text
    assert [e["pubkey"] for e in relay.events if e["kind"] == 9] == ["b" * 64]


def test_too_many_files(web, relay):
    link(relay)
    files = [("files", (f"{i}.jpg", b"x", "image/jpeg")) for i in range(drops.MAX_FILES + 1)]
    r = web.post(f"/drop/{TOKEN}", files=files)
    assert f"At most {drops.MAX_FILES} files" in r.text


def test_sign_in_with_an_e_mail_code_from_the_drop_page(web, relay, services, monkeypatch):
    from belfry_onboarding import apps, connect, mypass

    link(relay)
    sent = {}

    def send(svc, f, email):
        if "@" not in email:
            raise connect.ConnectError(404, "No member of belfry.test has this address.")
        f["pending"] = {"email": email, "partner": 7, "pubkey": "b" * 64}
        sent["session"] = f["session"]
        return {"to": email}

    monkeypatch.setattr(connect, "send_code", send)
    monkeypatch.setattr(
        connect, "verify_code", lambda svc, f, code: f["pending"] if code == "123456" else None
    )
    # the sign-in asks once more, as it ends, whether the address may sign in today
    monkeypatch.setattr(
        apps, "signin_member", lambda svc, email: {"email": email, "partner": 7, "pubkey": "b" * 64}
    )
    r = web.post(f"/drop/{TOKEN}/signin", data={"email": "nope"})
    assert "No member of belfry.test" in r.text
    r = web.post(f"/drop/{TOKEN}/signin", data={"email": "ana@x.org"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/me/login"
    page = web.get("/me/login").text
    assert 'data-start="code"' in page and "ana@x.org" in page and "Open Source Village" not in page
    fid = re.search(r'data-flow="([^"]+)"', page).group(1)
    csrf = re.search(r'data-csrf="([^"]+)"', page).group(1)
    assert (
        web.post("/me/login/verify", json={"flow": fid, "csrf": "x", "code": "1"}).status_code
        == 410
    )
    r = web.post("/me/login/verify", json={"flow": fid, "csrf": csrf, "code": "123456"})
    assert r.json() == {"next": "in", "to": f"/drop/{TOKEN}"}
    assert r.cookies.get(mypass.SESSION_COOKIE)


def test_the_upload_proof_has_no_fixed_key(services):
    """Without a pass secret the proof's key was the word "drop": anyone could make the proof of
    any message and have the drop box post it again and delete it."""
    import hashlib
    import hmac

    services.settings.pass_page_secret = ""
    eid = "e" * 64
    forged = hmac.new(b"drop", f"drop:{eid}".encode(), hashlib.sha256).hexdigest()[:32]
    assert not drops.owns(services, eid, forged)
    assert drops.owns(services, eid, drops.proof(services, eid))


def _svc(name):
    from types import SimpleNamespace as NS

    key = NS(public_key_xonly=NS(format=lambda: bytes.fromhex(API)))
    return NS(settings=NS(community_name=name), groups=NS(key=key))


def test_server_profile_is_the_belfry_not_drop_box(relay, monkeypatch):
    import json

    monkeypatch.setattr(followers, "domain", lambda svc: "belfry.test")
    relay.add(kind=0, pubkey=API, tags=[], content=json.dumps({"name": "Drop box"}), created_at=1)
    drops.ensure_profile(_svc("Belfry"))
    mine = [e for e in relay.events if e["kind"] == 0 and e["pubkey"] == API]
    assert json.loads(mine[-1]["content"])["name"] == "Belfry"
    n = len(relay.events)
    drops.ensure_profile(_svc("Belfry"))  # already right: nothing new
    assert len(relay.events) == n
    drops.ensure_profile(_svc(""))  # no community name: the domain
    assert json.loads(relay.events[-1]["content"])["name"] == "belfry.test"


# ── dropbox.<domain>: the drop boxes' own host (docs/dropbox.md) ────────────────────────────
BOX = "https://dropbox.belfry.test"
PASS = "https://pass.belfry.test"
APEX = "https://belfry.test"


@pytest.fixture
def hosts(services, monkeypatch):
    """One belfry with the host on; ``hosts(origin)`` is a browser on that origin."""
    from contextlib import ExitStack

    from belfry_onboarding import theme

    s = services.settings
    s.theme, s.osv_apps, s.pass_signin = "belfry", False, "belfry"
    s.community_name, s.nip05_domain = "", "belfry.test"
    monkeypatch.setattr(theme, "CURRENT", theme.load(s))
    s.site_url, s.public_url, s.console_url = APEX, PASS, "https://belfry.belfry.test"
    s.dropbox_url = BOX
    s.pass_page_secret = "p" * 32
    app = create_app(services)
    with ExitStack() as stack:

        def at(origin):
            return stack.enter_context(
                TestClient(app, base_url=origin, follow_redirects=False, cookies={})
            )

        yield at


def test_the_setting_comes_as_text_and_only_for_a_belfry_with_its_own_sign_in(monkeypatch):
    from belfry_onboarding.settings import Settings

    monkeypatch.setenv("DROPBOX_URL", "https://dropbox.belfry.test/")
    monkeypatch.setenv("PASS_SIGNIN", "belfry")
    monkeypatch.setenv("HOOK_TOKEN", "x")
    s = Settings(_env_file=None)
    assert s.dropbox_url == "https://dropbox.belfry.test/" and drops.home(s) == BOX
    monkeypatch.setenv("PASS_SIGNIN", "authentik")  # Authentik's sign-in comes back to pass.
    assert drops.home(Settings(_env_file=None)) == ""
    monkeypatch.setenv("PASS_SIGNIN", "belfry")
    for off in ("", "dropbox.belfry.test", "ftp://dropbox.belfry.test"):
        monkeypatch.setenv("DROPBOX_URL", off)
        assert drops.home(Settings(_env_file=None)) == ""
    monkeypatch.delenv("DROPBOX_URL")
    assert drops.home(Settings(_env_file=None)) == ""  # no setting: the pages stay where they were


def test_a_drop_box_lives_on_its_own_host(hosts, relay):
    link(relay)
    box = hosts(BOX)
    page = box.get(f"/{TOKEN}")
    assert page.status_code == 200 and "Upload as a guest" in page.text
    assert f'action="/{TOKEN}/signin"' in page.text and f'href="/{TOKEN}?as=guest"' in page.text
    assert "/drop/" not in page.text
    assert box.get(f"/{TOKEN}/").status_code == 200
    page = box.get(f"/{TOKEN}", params={"as": "guest"}).text
    assert f'<form method="post" action="/{TOKEN}" enctype' in page
    assert box.get(f"/{TOKEN}/qr.svg").headers["content-type"].startswith("image/svg")
    r = box.post(
        f"/{TOKEN}", files=[("files", ("a.jpg", b"x", "image/jpeg"))], headers={"Origin": BOX}
    )
    assert "1 file sent to" in r.text and f'action="/{TOKEN}/name"' in r.text
    assert f'href="/{TOKEN}?as=guest">Send more' in r.text
    assert 'href="https://chat.belfry.test/#/c/garden"' in r.text  # Open <channel>: the chat
    u, k = hidden(r.text, "u"), hidden(r.text, "k")
    r = box.post(f"/{TOKEN}/name", data={"u": u, "k": k, "name": "Ana"}, headers={"Origin": BOX})
    assert "Thanks, Ana" in r.text
    # another site's form is not taken: back to the page, nothing posted
    before = len(relay.events)
    r = box.post(
        f"/{TOKEN}", files=[("files", ("a.jpg", b"x", "image/jpeg"))], headers={"Origin": PASS}
    )
    assert r.status_code == 303 and r.headers["location"] == f"/{TOKEN}"
    assert len(relay.events) == before
    # the link people share, and its QR code
    assert drops.link_url(box.app.state.services, TOKEN) == f"{BOX}/{TOKEN}"


def test_the_older_links_redirect_there_for_good(hosts, relay):
    link(relay)
    for origin in (PASS, APEX):
        old = hosts(origin)
        r = old.get(f"/drop/{TOKEN}")
        assert r.status_code == 302 and r.headers["location"] == f"{BOX}/{TOKEN}"
        r = old.get(f"/drop/{TOKEN}", params={"as": "guest"})
        assert r.headers["location"] == f"{BOX}/{TOKEN}?as=guest"
        assert old.get(f"/drop/{TOKEN}/qr.svg").headers["location"] == f"{BOX}/{TOKEN}/qr.svg"
        assert old.head(f"/drop/{TOKEN}").headers["location"] == f"{BOX}/{TOKEN}"
        # an unknown link too: the host says it does not work
        assert old.get("/drop/" + "x" * 22).headers["location"] == f"{BOX}/" + "x" * 22
    # a page that was open on pass.<domain> when the belfry updated still posts there
    r = hosts(PASS).post(
        f"/drop/{TOKEN}", files=[("files", ("a.jpg", b"x", "image/jpeg"))], headers={"Origin": PASS}
    )
    assert r.status_code == 200 and "1 file sent to" in r.text
    assert f'action="/drop/{TOKEN}/name"' in r.text
    # on the host itself the older path is the same page, at its one address
    box = hosts(BOX)
    assert box.get(f"/drop/{TOKEN}").headers["location"] == f"/{TOKEN}"
    assert box.get(f"/drop/{TOKEN}/link", params={"u": "1"}).headers["location"] == (
        f"/{TOKEN}/link?u=1"
    )


def test_the_host_answers_nothing_else(hosts, relay):
    link(relay)
    box = hosts(BOX)
    for path in (
        "/me",
        "/me/console",
        "/me/console?to=/",
        "/me/callback",
        "/me/qr",
        "/api/me",
        "/api/v1/me",
        "/.well-known/belfry.json",
        "/console",
        "/status/1",
        "/apply",
        "/health",
        "/blossom/auth",
        "/changelog",
        "/steward",
        "/drop",
        "/" + "x" * 8,
        f"/{TOKEN}/other",
        f"/{TOKEN}/link/more",
    ):
        assert box.get(path).status_code == 404, path
    assert box.post("/me/invites").status_code == 404
    assert box.post("/api/session", json={}).status_code == 404
    assert box.post("/hooks/stripe", content=b"{}").status_code == 404
    r = box.get("/")
    assert r.status_code == 302 and r.headers["location"] == APEX + "/"
    assert box.get("/me/login").status_code == 200
    assert box.get("/theme/belfry/theme.css").status_code == 200
    assert box.get("/static/busy.js").status_code == 200


def _code_sign_in(monkeypatch):
    from belfry_onboarding import apps, connect

    def send(svc, f, email):
        f["pending"] = {"email": email, "partner": 7, "pubkey": "b" * 64}
        return {"to": email}

    monkeypatch.setattr(connect, "send_code", send)
    monkeypatch.setattr(
        connect, "verify_code", lambda svc, f, code: f["pending"] if code == "123456" else None
    )
    # the sign-in asks once more, as it ends, whether the address may sign in today
    monkeypatch.setattr(
        apps, "signin_member", lambda svc, email: {"email": email, "partner": 7, "pubkey": "b" * 64}
    )


def test_signing_in_on_the_host_makes_a_session_of_that_host_only(
    hosts, relay, services, monkeypatch
):
    from belfry_onboarding import mypass

    link(relay)
    _code_sign_in(monkeypatch)
    seen = []
    monkeypatch.setattr(drops, "member_name", lambda svc, p: "Ana")
    monkeypatch.setattr(
        community,
        "member_partner",
        lambda svc, cookie, guests=True: (seen.append(cookie), 7 if cookie else None)[1],
    )
    box = hosts(BOX)
    r = box.post(f"/{TOKEN}/signin", data={"email": "ana@x.org"}, headers={"Origin": BOX})
    assert r.status_code == 303 and r.headers["location"] == "/me/login"
    page = box.get("/me/login").text
    assert 'data-start="code"' in page and 'data-base="/me/login"' in page
    fid = re.search(r'data-flow="([^"]+)"', page).group(1)
    csrf = re.search(r'data-csrf="([^"]+)"', page).group(1)
    body = {"flow": fid, "csrf": csrf, "code": "123456"}
    # the sign-in's steps are this host's own: not another origin's
    assert box.post("/me/login/verify", json=body, headers={"Origin": PASS}).status_code == 403
    r = box.post("/me/login/verify", json=body, headers={"Origin": BOX})
    assert r.json() == {"next": "in", "to": f"/{TOKEN}"}
    cookie = r.cookies.get(mypass.SESSION_COOKIE)
    claims = mypass._verify(services, cookie, "session")
    assert claims["partner"] == 7 and claims["host"] == drops.HOST_CLAIM
    assert "Signed in as Ana" in box.get(f"/{TOKEN}").text and seen[-1] == cookie
    # …and it is no session anywhere else: pass.<domain> and the console's hand-over see none
    other = hosts(PASS)
    other.cookies.set(mypass.SESSION_COOKIE, cookie)
    seen.clear()
    r = other.post(f"/drop/{TOKEN}/link", data={"u": "1", "k": "2"}, headers={"Origin": PASS})
    assert seen == [None]
    r = other.get("/me/console", params={"to": "/members"})
    assert r.status_code == 302
    assert r.headers["location"] == "https://belfry.belfry.test/login?to=%2Fmembers"
    assert other.get("/me").headers["location"] == "/me/login"
    # a session of pass.<domain> (no host in it, as all of them so far) stays one there, and is
    # none on the drop boxes' host
    older = mypass._sign(services, {"kind": "session", "partner": 7}, 3600)
    assert mypass._verify(services, older, "session").get("host") is None
    seen.clear()
    other.cookies.set(mypass.SESSION_COOKIE, older)
    other.post(f"/drop/{TOKEN}/link", data={"u": "1", "k": "2"}, headers={"Origin": PASS})
    assert seen == [older]
    r = other.get("/me/console", params={"to": "/"})
    assert r.headers["location"].startswith("https://belfry.belfry.test/session?t=")
    stranger = hosts(BOX)
    stranger.cookies.set(mypass.SESSION_COOKIE, older)
    stranger.cookies.set("other", "kept")
    seen.clear()
    assert "Upload as a guest" in stranger.get(f"/{TOKEN}").text and seen == [None]
    # with nothing to go back to, a sign-in on the host ends on its front page
    lone = hosts(BOX)
    page = lone.get("/me/login").text
    fid = re.search(r'data-flow="([^"]+)"', page).group(1)
    csrf = re.search(r'data-csrf="([^"]+)"', page).group(1)
    lone.post("/me/login/send", json={"flow": fid, "csrf": csrf, "email": "ana@x.org"})
    lone.cookies.set("belfry_pass_next", "/me/console?to=/", path="/me")
    r = lone.post("/me/login/verify", json={"flow": fid, "csrf": csrf, "code": "123456"})
    assert r.json() == {"next": "in", "to": "/"}


def test_linking_an_upload_after_signing_in_on_the_host(hosts, relay, services, monkeypatch):
    link(relay)
    _code_sign_in(monkeypatch)
    box = hosts(BOX)
    r = box.post(f"/{TOKEN}", files=[("files", ("a.jpg", b"x", "image/jpeg"))])
    u, k = hidden(r.text, "u"), hidden(r.text, "k")
    r = box.post(f"/{TOKEN}/signin", data={"email": "ana@x.org", "u": u, "k": k})
    assert r.headers["location"] == "/me/login"
    page = box.get("/me/login").text
    fid = re.search(r'data-flow="([^"]+)"', page).group(1)
    csrf = re.search(r'data-csrf="([^"]+)"', page).group(1)
    r = box.post("/me/login/verify", json={"flow": fid, "csrf": csrf, "code": "123456"})
    assert r.json()["to"] == f"/{TOKEN}/link?u={u}&k={k}"
    monkeypatch.setattr(drops, "member_name", lambda svc, p: "Ana")
    monkeypatch.setattr(community, "member_partner", lambda svc, cookie, guests=True: 7)
    page = box.get(r.json()["to"]).text
    assert "Yes, post it as me" in page and f'action="/{TOKEN}/link"' in page


def test_a_belfry_on_authentik_keeps_its_drop_boxes_where_they_were(hosts, relay, services):
    link(relay)
    services.settings.pass_signin = "authentik"
    old = hosts(PASS)
    page = old.get(f"/drop/{TOKEN}")
    assert page.status_code == 200 and f'href="/drop/{TOKEN}/signin"' in page.text
    assert drops.link_url(services, TOKEN) == f"{APEX}/drop/{TOKEN}"
    assert "dropbox" not in old.get("/.well-known/belfry.json").json()
    # the host is no host of this belfry: the proxy still knows the name, and it answers
    # nothing there (never one more door to the service's other routes)
    for path in ("/.well-known/belfry.json", "/docs", "/me/login", f"/{TOKEN}", "/"):
        assert hosts(BOX).get(path).status_code == 404, path


def test_the_host_is_announced_and_is_one_of_the_belfrys_own(hosts, services):
    from belfry_onboarding import passkeys, remoteapps

    doc = hosts(PASS).get("/.well-known/belfry.json").json()
    assert doc["dropbox"] == BOX and doc["pass"] == PASS
    assert BOX in passkeys.origins(services)
    assert "dropbox.belfry.test" in remoteapps.own_hosts(services.settings).api
    services.settings.dropbox_url = ""
    assert "dropbox" not in hosts(PASS).get("/.well-known/belfry.json").json()
    assert BOX not in passkeys.origins(services)
