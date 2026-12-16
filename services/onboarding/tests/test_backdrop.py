"""The community's backdrop (backdrop.py, docs/branding.md §2) and the belfry's homepage in the
chat (belfryhome.py, §3)."""

# ruff: noqa: F811, E501
from __future__ import annotations

import hashlib
import json
import struct
import time

import pytest
from coincurve import PrivateKey
from fastapi.testclient import TestClient

from belfry_onboarding import apps, backdrop, belfryhome, branding, events, followers, webthreads
from belfry_onboarding.app import create_app

from .test_guests import admin_with_key, rsvc  # noqa: F401 — fixture
from .test_holder_invites import BASE, get, post

BELFRY = PrivateKey()
BELFRY_PK = BELFRY.public_key_xonly.format().hex()


def matches(e: dict, f: dict) -> bool:
    if "kinds" in f and e["kind"] not in f["kinds"]:
        return False
    if "authors" in f and e["pubkey"] not in f["authors"]:
        return False
    if "since" in f and e.get("created_at", 0) < f["since"]:
        return False
    for k, want in f.items():
        if k.startswith("#"):
            have = {t[1] for t in e.get("tags", []) if len(t) > 1 and t[0] == k[1:]}
            if not have & set(want):
                return False
    return True


class FakeRelay:
    url = "wss://relay.belfry.test"

    def __init__(self):
        self.events: list[dict] = []

    def query(self, filters, sign):
        return [e for e in self.events if any(matches(e, f) for f in filters)]

    def publish(self, event, sign):
        self.events.append(event)


def png(w: int, h: int, pad: int = 0) -> bytes:
    return b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\x0dIHDR" + struct.pack(">II", w, h) + b"\0" * pad


BLOBS: dict[str, bytes] = {}


def blob(body: bytes) -> dict:
    sha = hashlib.sha256(body).hexdigest()
    BLOBS[sha] = body
    return {"sha256": sha}


@pytest.fixture
def world(rsvc, monkeypatch, tmp_path):
    rsvc.settings.public_url = BASE
    rsvc.settings.belfry_nsec = BELFRY.secret.hex()
    rsvc.settings.community_name = "Riverside"
    rsvc.settings.nip05_domain = "belfry.test"
    rsvc.settings.blossom_public_url = "https://blossom.belfry.test"
    rsvc.settings.console_url = "https://belfry.belfry.test"
    rsvc.settings.register_path = str(tmp_path / "register.sqlite")
    relay = FakeRelay()
    relay.events.append(
        {"kind": 0, "pubkey": BELFRY_PK, "created_at": 10, "tags": [], "content": '{"name":"R"}'}
    )
    rsvc.relay = relay
    ada, bob = PrivateKey(), PrivateKey()
    monkeypatch.setattr(apps, "admin_pubkeys", lambda svc: {ada.public_key_xonly.format().hex()})

    def fetch(svc, sha, limit):
        from belfry_onboarding.holder_invites import ApiError

        if sha not in BLOBS:
            raise ApiError(409, "not_uploaded", "x")
        if len(BLOBS[sha]) > limit:
            raise ApiError(422, "too_large", "x")
        return BLOBS[sha]

    monkeypatch.setattr(backdrop, "_fetch", fetch)
    branding._cache.update(at=0.0, profile={}, created_at=0)
    belfryhome.forget()
    yield rsvc, relay, ada, bob
    branding._cache.update(at=0.0, profile={}, created_at=0)
    belfryhome.forget()


def test_one_picture_makes_the_other_three_and_stewards_only(world):
    svc, relay, ada, bob = world
    wide = blob(png(1600, 1000))
    with TestClient(create_app(svc)) as c:
        assert c.get("/api/backdrop").json() == {"kind": "drawing"}
        body = {"kind": "picture", "light": {"wide": wide}}
        assert post(c, bob, "/api/backdrop", body).status_code == 403
        r = post(c, ada, "/api/backdrop", {**body, "client_id": "abcdefgh-1"})
        assert r.status_code == 200, r.text
        got = r.json()["backdrop"]
        lw = got["light"]["wide"]
        assert lw["auto"] is False and lw["type"] == "image/png" and lw["w"] == 1600
        assert lw["url"] == f"https://blossom.belfry.test/{wide['sha256']}.png"
        assert got["light"]["tall"]["auto"] is True and got["light"]["tall"]["from"] == "light.wide"
        assert got["light"]["tall"]["veil"] == 0
        assert got["dark"]["wide"]["veil"] == backdrop.VEIL and got["dark"]["wide"]["auto"]
        # a repeat of the same call is answered, not done twice
        n = len(relay.events)
        time.sleep(1.1)  # another NIP-98 event: the same one is refused as a replay
        again = post(c, ada, "/api/backdrop", {**body, "client_id": "abcdefgh-1"})
        assert again.headers.get("X-Belfry-Replayed") == "1" and len(relay.events) == n
        # in the profile: only what was uploaded; older builds read background "none"
        k0 = max((e for e in relay.events if e["kind"] == 0), key=lambda e: e["created_at"])
        prof = json.loads(k0["content"])
        assert set(prof["belfry_backdrop"]["files"]) == {"light.wide"}
        assert prof["belfry_background"] == "none" and prof["name"] == "R"
        doc = c.get("/.well-known/belfry.json").json()
        assert doc["branding"]["backdrop"]["kind"] == "picture"
        assert doc["branding"]["background"] == "none"
        # a dark tall of its own replaces only that form
        tall = blob(png(1000, 1600, 1))
        r = post(c, ada, "/api/backdrop", {**body, "dark": {"tall": tall}})
        got = r.json()["backdrop"]
        assert got["dark"]["tall"]["sha256"] == tall["sha256"] and not got["dark"]["tall"]["auto"]
        assert got["dark"]["wide"]["from"] == "dark.tall" and got["dark"]["wide"]["veil"] == 0
        # back to the drawing through the older switch
        assert post(c, ada, "/api/branding", {"background": "drawing"}).status_code == 200
        assert c.get("/api/backdrop").json()["kind"] == "drawing"


def test_files_are_checked(world):
    svc, relay, ada, _ = world
    with TestClient(create_app(svc)) as c:

        def code(body):
            r = post(c, ada, "/api/backdrop", body)
            return r.status_code, r.json().get("error")

        assert code({"kind": "stars"}) == (400, "invalid")
        assert code({"kind": "picture"}) == (422, "missing")
        assert code({"kind": "picture", "light": {"wide": {"sha256": "0" * 64}}}) == (
            409,
            "not_uploaded",
        )
        gif = blob(b"GIF89a" + b"\0" * 20)
        assert code({"kind": "picture", "light": {"wide": gif}}) == (422, "wrong_type")
        big = blob(png(10, 10, backdrop.LIMITS["picture"]))
        assert code({"kind": "picture", "light": {"wide": big}}) == (422, "too_large")
        # a video needs its still
        mp4 = blob(b"\0\0\0\x18ftypisom" + b"\0" * 40)
        assert code({"kind": "video", "light": {"wide": mp4}}) == (422, "missing")
        r = post(
            c,
            ada,
            "/api/backdrop",
            {"kind": "video", "light": {"wide": mp4}, "fallback": blob(png(9, 9))},
        )
        assert r.status_code == 200 and r.json()["backdrop"]["light"]["wide"]["type"] == "video/mp4"
        # SVG: a plain drawing only
        bad = [
            "<svg><script>alert(1)</script></svg>",
            '<svg onload="x()"></svg>',
            '<svg><image href="https://x.test/a.png"/></svg>',
            "<svg><foreignObject></foreignObject></svg>",
            "<svg><style>@import url(https://x.test/a.css)</style></svg>",
        ]
        for text in bad:
            assert code({"kind": "svg", "light": {"wide": blob(text.encode())}}) == (
                422,
                "unsafe_svg",
            ), text
        ok = '<?xml version="1.0"?><svg xmlns="http://www.w3.org/2000/svg"><circle r="4" fill="url(#g)"/><animate/></svg>'
        r = post(c, ada, "/api/backdrop", {"kind": "svg", "light": {"wide": blob(ok.encode())}})
        assert r.status_code == 200, r.text
        assert r.json()["backdrop"]["dark"]["tall"]["type"] == "image/svg+xml"


def test_a_live_page_is_served_with_no_way_out(world):
    svc, relay, ada, _ = world
    page = (
        b"<!doctype html><html><head><title>v</title></head><body><script>1</script></body></html>"
    )
    still = blob(png(1600, 1000))
    with TestClient(create_app(svc)) as c:
        r = post(
            c, ada, "/api/backdrop", {"kind": "live", "page": {**blob(page), "name": "v.html"}}
        )
        assert r.status_code == 422 and r.json()["error"] == "missing"  # the picture for phones
        refresh = b'<meta http-equiv="refresh" content="0;url=https://x.test">'
        r = post(
            c, ada, "/api/backdrop", {"kind": "live", "page": blob(refresh), "fallback": still}
        )
        assert r.json()["error"] == "unsafe_page"
        r = post(
            c,
            ada,
            "/api/backdrop",
            {"kind": "live", "page": {**blob(page), "name": "v.html"}, "fallback": still},
        )
        assert r.status_code == 200, r.text
        got = r.json()["backdrop"]
        sha = hashlib.sha256(page).hexdigest()
        assert got["page"]["url"] == f"https://belfry.belfry.test/api/v1/backdrop/page/{sha}.html"
        assert got["page"]["name"] == "v.html"
        # phones and reduced motion: the picture, in every form
        assert got["dark"]["tall"]["sha256"] == still["sha256"]
        served = c.get(f"/api/backdrop/page/{sha}.html")
        assert served.status_code == 200
        csp = served.headers["content-security-policy"]
        assert csp.startswith("sandbox allow-scripts;") and "connect-src 'none'" in csp
        assert "frame-ancestors https://chat.belfry.test" in csp
        assert "allow-same-origin" not in csp
        assert b'<head><meta http-equiv="Content-Security-Policy"' in served.content
        assert c.get("/api/backdrop/page/" + "0" * 64 + ".html").status_code == 404
        assert c.get("/api/backdrop/page/nothex.html").status_code == 404


# ── the homepage ────────────────────────────────────────────────────────────────────────────
def _ev(kind, pubkey, tags, content="", at=None, i=[0]):  # noqa: B006 — a counter
    i[0] += 1
    return {
        "id": f"{i[0]:064x}",
        "kind": kind,
        "pubkey": pubkey,
        "created_at": at or int(time.time()) - 100,
        "tags": tags,
        "content": content,
    }


def test_the_homepage_by_audience(world, monkeypatch):
    svc, relay, ada, bob = world
    groups = FakeRelay()
    monkeypatch.setattr(followers, "_relay", lambda s: (groups, None))
    monkeypatch.setattr(webthreads, "sites", lambda s, fresh=False: {})
    monkeypatch.setattr(events, "public_events", lambda s: [])
    key, partner = admin_with_key(svc)  # a member (the admin list is ada only)
    mk = key.public_key_xonly.format().hex()
    ada_pk = ada.public_key_xonly.format().hex()
    relay.events.append(
        _ev(0, mk, [], json.dumps({"name": "Mia", "picture": "https://x.test/m.png"}))
    )
    groups.events += [
        _ev(39000, "g", [["d", "general"], ["name", "general"]]),
        _ev(39000, "g", [["d", "garden"], ["name", "garden"]]),
        _ev(39000, "g", [["d", "pod-kitchen"], ["name", "Kitchen"], ["closed"]]),
        _ev(39000, "g", [["d", "pod-secret"], ["name", "Secret"], ["private"], ["closed"]]),
        _ev(39001, "g", [["d", "general"], ["p", mk]]),
        _ev(39001, "g", [["d", "garden"], ["p", mk]]),
        _ev(9, mk, [["h", "general"], ["t", "announcement"]], "Soup on Sunday"),
        _ev(9, mk, [["h", "garden"], ["t", "announcement"]], "Seed swap"),
        _ev(9, ada_pk, [["h", "garden"], ["t", "announcement"]], "not an admin of garden"),
        _ev(9, mk, [["h", "garden"]], "hello"),
        _ev(1111, mk, [["h", "garden"]], "reply"),
        _ev(9, mk, [["h", "pod-kitchen"]], "closed: not counted"),
    ]
    with TestClient(create_app(svc)) as c:
        v = c.get("/api/belfry-home").json()
        assert v["audience"] == "visitor" and v["name"] == "R"
        assert v["stats"]["members"] == 1 and "groups" not in v["stats"]
        assert [u["text"] for u in v["updates"]] == ["Soup on Sunday"]  # general only
        assert v["updates"][0]["author"] == {"name": "Mia", "picture": "https://x.test/m.png"}
        assert "most_active" not in v and "console" not in v["links"]

        m = get(c, key, "/api/belfry-home").json()
        assert m["audience"] == "member"
        assert {u["text"] for u in m["updates"]} == {"Soup on Sunday", "Seed swap"}
        assert m["updates"][0]["author"]["pubkey"] == mk
        assert m["stats"]["groups"] == 1 and m["stats"]["channels"] == 2  # the private one hidden
        assert m["stats"]["active_month"] == 1
        assert m["most_active"] == [
            {"name": "Mia", "picture": "https://x.test/m.png", "pubkey": mk, "messages": 4}
        ]
        assert m["me"] == {"most_active": True}

        # the member switches it off: out of the list, still counted as active
        r = post(c, key, "/api/privacy", {"most_active": False})
        assert r.status_code == 200 and r.json() == {"most_active": False}
        assert get(c, key, "/api/privacy").json() == {"most_active": False}
        time.sleep(1.1)  # a new NIP-98 event for the same call
        m = get(c, key, "/api/belfry-home").json()
        assert m["most_active"] == [] and m["stats"]["active_month"] == 1
        assert post(c, key, "/api/privacy", {"most_active": "no"}).status_code == 400
        assert post(c, bob, "/api/privacy", {"most_active": True}).status_code == 403

        s = get(c, ada, "/api/belfry-home").json()
        assert "audience" in s, s
        assert s["audience"] == "steward" and s["links"]["console"] == "https://belfry.belfry.test/"


def test_following_from_the_chat(world, monkeypatch):
    svc, *_ = world
    calls = []

    def fake_odoo(s, method, *args):
        calls.append(method)
        return {"state": "send", "token": "t" * 20, "id": 1} if method.endswith("request") else True

    monkeypatch.setattr(followers, "odoo", fake_odoo)
    with TestClient(create_app(svc)) as c:
        r = c.post("/api/follow", json={"email": "nope"})
        assert r.status_code == 422 and r.json()["error"] == "invalid_email"
        r = c.post(
            "/api/follow",
            json={"email": "a@x.test"},
            headers={"Origin": "https://chat.belfry.test"},
        )
        assert r.status_code == 202 and r.json() == {"ok": True, "state": "sent"}
        assert r.headers.get("access-control-allow-origin") == "https://chat.belfry.test"
        mine = [m for m in calls if m in ("belfry_follow_request", "belfry_follow_mail")]
        assert mine == ["belfry_follow_request", "belfry_follow_mail"]
        for _ in range(belfryhome.FOLLOW_PER_HOUR):
            r = c.post("/api/follow", json={"email": "a@x.test"})
        assert r.status_code == 429
