"""Remote apps, the signer-started way (remoteapps.py, docs/remote-apps.md "Bunker links"): a
member makes a ``bunker://`` link and pastes it into a Nostr app; the app says ``connect`` with
the link's secret on the belfry's bunker relay and becomes that link's one client. And the
member's switches per connection (decrypt, profile, follows). No network: fake relays, a fake
signer with real keys."""

# ruff: noqa: F811
from __future__ import annotations

import asyncio
import json
import time
import urllib.parse
from pathlib import Path

import pytest
from coincurve import PrivateKey
from fastapi.testclient import TestClient

from belfry_onboarding import core, discovery, followers, remoteapps
from belfry_onboarding.app import create_app
from belfry_onboarding.blossom import event_id, verify_signature
from belfry_onboarding.remoteapps import Hub, Own, allowed
from belfry_onboarding.settings import Settings

from .fakes import FakeRelay
from .test_guests import published, rsvc  # noqa: F401 — fixtures
from .test_remote_apps import (  # noqa: F401 — fixtures and helpers
    KS,
    OWN,
    R1,
    add_person,
    apps,
    connected,
    ev,
    net,
    opened,
    request,
    started,
    uri,
)
from .test_roles import call, pk, world  # noqa: F401 — fixtures

B = "wss://bunker.belfry.test"


def linked(w, member: PrivateKey, partner: int, secret: str = "one-time", **over) -> dict:
    """A bunker link in the register, as POST /remote-apps/bunker stores it."""
    now = int(time.time())
    row = {
        "id": f"link-{remoteapps.secret_hash(secret)[:8]}",
        "partner_id": partner,
        "pubkey": pk(member),
        "client": "",
        "relays": [B],
        "perms": None,
        "decrypt": False,
        "name": "Primal",
        "url": None,
        "image": None,
        "created": now,
        "used": None,
        "via": "bunker",
        "secret_hash": remoteapps.secret_hash(secret),
        "secret_until": now + 600,
        "profile": True,
        "follows": True,
        **over,
    }
    w.svc.odoo.remote_put(row)
    return row


def last(w, client: PrivateKey, member: PrivateKey, url: str = B) -> dict:
    """The newest answer on a relay, as the app it is for reads it."""
    return opened(client, pk(member), w.net[url].events[-1])


def sign_req(client, me, kind, content="", tags=(), **kw) -> dict:
    t = json.dumps({"kind": kind, "content": content, "tags": [list(x) for x in tags]})
    return request(client, me, "sign_event", [t], **kw)


# ── what an app may ask, with the member's switches ─────────────────────────────────────────
@pytest.mark.parametrize(
    ("perms", "profile", "follows", "event", "ok"),
    [
        # a new connection: the profile, the contact list and the lists, by default
        (None, True, True, ev(0), True),
        (None, True, True, ev(3), True),
        *[(None, True, True, ev(k), True) for k in sorted(remoteapps.FOLLOW_KINDS)],
        (["sign_event"], True, True, ev(0), True),
        # switched off: refused, whatever the app's perms name
        (None, False, True, ev(0), False),
        (["sign_event:0"], False, True, ev(0), False),
        (None, True, False, ev(3), False),
        (["sign_event:3"], True, False, ev(3), False),
        (None, True, False, ev(10002), False),
        (None, True, False, ev(10050), False),
        (None, True, False, ev(10000), False),
        (None, True, False, ev(30000, ["d", "friends"]), False),
        (None, True, False, ev(0), True),
        (None, False, False, ev(1), True),
        # the perms of the app's own code still bound it
        (["sign_event:1"], True, True, ev(0), False),
        (["sign_event:1"], True, True, ev(3), False),
        # a connection from before the switches: as it was
        (None, None, None, ev(0), False),
        (None, None, None, ev(3), False),
        (["sign_event:0"], None, None, ev(0), True),
        (None, None, None, ev(10002), True),
        (None, None, None, ev(10050), True),
        # the switches open nothing else
        (None, True, True, ev(27235, ["u", "https://belfry.belfry.test/api/v1/me"]), False),
        (None, True, True, ev(22242, ["relay", "wss://relay.belfry.test"]), False),
        (None, True, True, ev(22242, ["relay", "wss://bunker.belfry.test"]), False),
        (None, True, True, ev(24133), False),
        (None, True, True, ev(9000, ["h", "general"]), False),
        (None, True, True, ev(9021, ["h", "general"]), False),
        (None, True, True, ev(24242, ["server", "blossom.belfry.test"]), False),
        (None, True, True, ev(30078, ["d", "belfry:read"]), False),
        (None, True, True, ev(30078, ["d", "belfry:devices:x"]), False),
        (None, True, True, ev(30078, ["d", "primal:settings"]), True),
        (None, True, True, ev(1985, ["L", "belfry/pin"], ["l", "pinned", "belfry/pin"]), False),
        # the belfry's own kinds: apps approved, devices, encrypted conversations, typing
        *[(None, True, True, ev(k), False) for k in range(8550, 8580)],
        (["sign_event:8572"], True, True, ev(8572), False),
        (None, True, True, ev(28572), False),
        (None, True, True, ev(38576, ["d", "general"]), False),
        (None, None, None, ev(8571), False),
        (None, True, True, ev(8549), True),
        (None, True, True, ev(8580), True),
        # what a Nostr app is for
        (None, True, True, ev(1), True),
        (None, True, True, ev(7), True),
        (None, True, True, ev(13), True),  # the seal of a NIP-17 message
        (None, True, True, ev(30023), True),
    ],
)
def test_the_switches_of_a_connection(perms, profile, follows, event, ok):
    assert allowed(perms, True, "sign_event", event, OWN, profile=profile, follows=follows) is ok


def test_every_domain_of_the_belfry_is_its_own():
    s = Settings(
        NIP05_DOMAIN="new.example",
        ALSO_DOMAINS="old.example",
        REDIRECT_DOMAINS="other.example",
        PUBLIC_URL="https://pass.new.example",
        AUTHENTIK_TOKEN="x",
        KEYCAST_ADMIN_TOKEN="x",
        KEYCAST_SERVICE_TOKEN="x",
        HOOK_TOKEN="x",
        _env_file=None,
    )
    own = remoteapps.own_hosts(s)
    ask = lambda e: allowed(None, True, "sign_event", e, own, profile=True, follows=True)  # noqa: E731
    for d in ("new.example", "old.example", "other.example"):
        for host in (d, f"belfry.{d}", f"pass.{d}", f"chat.{d}", f"apps.{d}", f"anything.{d}"):
            assert not ask(ev(27235, ["u", f"https://{host}/api/v1/admins"])), host
        for host in (f"relay.{d}", f"groups-relay.{d}", f"bunker.{d}", f"git.{d}"):
            assert not ask(ev(22242, ["relay", f"wss://{host}"], ["challenge", "c"])), host
    for d in ("new.example", "old.example"):
        assert not ask(ev(24242, ["server", f"blossom.{d}"]))
    assert ask(ev(27235, ["u", "https://primal.net/api"]))
    assert ask(ev(22242, ["relay", "wss://relay.primal.net"], ["challenge", "c"]))
    assert remoteapps.bunker_relay(s) == "wss://bunker.new.example"
    s.bunker_relays = "wss://signer.new.example/, wss://second.example"
    assert remoteapps.bunker_relay(s) == "wss://signer.new.example"


# ── making a link ───────────────────────────────────────────────────────────────────────────
def test_a_member_makes_a_bunker_link(apps, caplog):
    w = apps
    me = pk(w.bob)
    gus = add_person(w, "gus@example.org", "Gus", tier="guest")
    bot = add_person(w, "bot@example.org", "Bot", tier="agent")
    cy = add_person(w, "cy@example.org", "Cy")
    w.own_key.add(
        core.m2o_id(
            w.svc.odoo.search_read(
                "belfry.pass", [["keycast_pubkey", "=", pk(cy)]], ["partner_id"]
            )[0]["partner_id"]
        )
    )
    caplog.set_level("DEBUG")
    with TestClient(create_app(w.svc)) as c:
        for key, status, error in (
            (gus, 403, "guest"),
            (bot, 403, "agent"),
            (PrivateKey(), 403, "no_pass"),
            (cy, 409, "own_key"),
        ):
            for path in ("/remote-apps/bunker", "/remote-apps/x/permissions"):
                r = call(c, key, path, {})
                if error == "own_key" and path.endswith("permissions"):
                    assert r.status_code == 404  # they have no connection to change
                    continue
                assert (r.status_code, r.json()["error"]) == (status, error), (path, error)
        for bad in ({"name": "x" * 41}, {"name": 7}, {"name": "two\nlines"}, {"decrypt": "yes"}):
            r = call(c, w.bob, "/remote-apps/bunker", bad)
            assert (r.status_code, r.json()["error"]) == (422, "invalid"), bad
        assert w.svc.odoo.remote_list() == []

        r = call(c, w.bob, "/remote-apps/bunker", {"name": "Primal"})
        assert r.status_code == 201 and r.headers["cache-control"] == "no-store", r.text
        got = r.json()
        assert set(got) == {"id", "url", "expires_at", "app"}
        u = urllib.parse.urlsplit(got["url"])
        q = urllib.parse.parse_qs(u.query)
        assert u.scheme == "bunker" and u.netloc == me  # the remote signer is the member's key
        assert q["relay"] == [B] and len(q["secret"]) == 1 and len(q["secret"][0]) >= 32
        assert got["url"] == f"bunker://{me}?relay={B}&secret={q['secret'][0]}"
        secret = q["secret"][0]
        assert abs(got["expires_at"] - (int(time.time()) + 600)) < 5
        app = got["app"]
        assert (app["id"], app["name"], app["state"], app["via"]) == (
            got["id"],
            "Primal",
            "pending",
            "bunker",
        )
        # the owner's defaults: private messages off, profile and follows on
        assert (app["decrypt"], app["profile"], app["follows"]) == (False, True, True)
        assert (app["used"], app["expires"]) == (None, got["expires_at"])
        # only the secret's hash is kept
        [row] = w.svc.odoo.remote_list()
        assert row["client"] == "" and row["relays"] == [B] and row["via"] == "bunker"
        assert row["secret_hash"] == remoteapps.secret_hash(secret)
        assert secret not in json.dumps(row)
        # listening for the member on the bunker relay before the link is handed out
        assert w.net[B].filters[-1]["#p"] == [me] and w.net[B].filters[-1]["kinds"] == [24133]
        # the list shows it, without the link
        r = call(c, w.bob, "/remote-apps", method="GET")
        assert r.json() == {"apps": [app]} and secret not in r.text and me not in r.text
        assert call(c, w.ada, "/remote-apps", method="GET").json() == {"apps": []}
        # a second one, with private messages on and no name
        r2 = call(c, w.bob, "/remote-apps/bunker", {"decrypt": True}).json()
        assert r2["app"]["decrypt"] is True and r2["app"]["name"] is None
        assert r2["url"] != got["url"]
        # one that is not used can be taken back; someone else's is not found
        r = call(c, w.ada, f"/remote-apps/{got['id']}/disconnect")
        assert r.status_code == 404
        assert call(c, w.bob, f"/remote-apps/{r2['id']}/disconnect").json() == {"ok": True}
        ids = [a["id"] for a in call(c, w.bob, "/remote-apps", method="GET").json()["apps"]]
        assert ids == [got["id"]]
        # ten minutes: then it is gone from the list
        w.svc.odoo._db.execute(
            "UPDATE remote_apps SET secret_until = ? WHERE id = ?",
            (int(time.time()) - 1, got["id"]),
        )
        assert call(c, w.bob, "/remote-apps", method="GET").json() == {"apps": []}
        r = call(c, w.bob, f"/remote-apps/{got['id']}/permissions", {"decrypt": True})
        assert r.status_code == 404
        # belfry.json says the belfry makes such links
        w.svc.settings.register_mode = "belfry"  # as on a belfry with its own register
        assert discovery.document(w.svc.settings)["remote_apps"] == {"bunker": True}
    # the secret: in no log line, and nowhere in the register's files
    assert secret not in caplog.text and q["secret"][0] not in caplog.text
    folder = Path(w.svc.odoo.path).parent
    for f in folder.iterdir():
        if f.is_file():
            assert secret.encode() not in f.read_bytes(), f.name


def test_links_count_as_apps_and_the_relay_must_listen(apps, monkeypatch):
    w = apps
    with TestClient(create_app(w.svc)) as c:
        for i in range(4):
            assert call(c, w.bob, "/remote-apps", {"uri": uri(client=KS[i])}).status_code == 201
        for _ in range(6):
            assert call(c, w.bob, "/remote-apps/bunker", {}).status_code == 201
        r = call(c, w.bob, "/remote-apps/bunker", {})
        assert (r.status_code, r.json()["error"]) == (409, "limit")  # ten apps, links included
        first = call(c, w.bob, "/remote-apps", method="GET").json()["apps"][0]["id"]
        call(c, w.bob, f"/remote-apps/{first}/disconnect")
        r = call(c, w.bob, "/remote-apps/bunker", {})
        assert (r.status_code, r.json()["error"]) == (429, "too_many")  # ten an hour, apps too
        remoteapps.CONNECTS.reset()
        assert call(c, w.bob, "/remote-apps/bunker", {}).status_code == 201
        r = call(c, w.bob, "/remote-apps", {"uri": uri(client=KS[5])})
        assert (r.status_code, r.json()["error"]) == (409, "limit")
        # the bunker relay is the belfry's own: it takes none of the thirty places
        monkeypatch.setattr(remoteapps, "MAX_RELAYS", 2)
        assert call(c, w.ada, "/remote-apps/bunker", {}).status_code == 201
        assert call(c, w.ada, "/remote-apps", {"uri": uri(client=KS[6])}).status_code == 201
        # the bunker relay down: no link that could not be used
        for r in w.svc.odoo.remote_list():
            w.svc.odoo.remote_revoke(app_id=r["id"])
        w.svc.odoo._db.execute("UPDATE remote_apps SET created = 0")
        remoteapps.CONNECTS.reset()
        monkeypatch.setattr(remoteapps, "LINK_READY_SECONDS", 0.3)
        hub = c.app.state.remote_apps
        c.portal.call(hub.refresh)
        assert B not in hub.links
        w.net[B].down = True
        r = call(c, w.bob, "/remote-apps/bunker", {})
        assert (r.status_code, r.json()["error"]) == (503, "relay")
        assert call(c, w.bob, "/remote-apps", method="GET").json() == {"apps": []}


# ── an app uses it ──────────────────────────────────────────────────────────────────────────
def test_the_right_secret_once_makes_the_app_the_links_client(apps, monkeypatch, caplog):
    w = apps
    app_key, thief, other = PrivateKey(), PrivateKey(), PrivateKey()
    me = pk(w.bob)
    row = linked(w, w.bob, w.bob_id, "the-one-time-secret")
    groups = FakeRelay()
    monkeypatch.setattr(followers, "_relay", lambda svc: (groups, lambda t: t))
    caplog.set_level("DEBUG")

    async def run():
        hub = await started(w)
        try:
            assert set(hub.links) == {B} and w.net[B].filters[-1]["#p"] == [me]
            base = len(w.svc.relay.events)
            # on another relay, or to a member who made no link: not even read
            before = len(w.keycast.rpc)
            assert await hub.handle(R1, request(app_key, me, "connect", [me, "x"])) is None
            req = request(app_key, pk(w.ada), "connect", [pk(w.ada), "the-one-time-secret"])
            assert await hub.handle(B, req) is None
            assert w.keycast.rpc[before:] == []
            # anything but a connect with the secret: "invalid secret", no more
            assert await hub.handle(B, request(app_key, me, "get_public_key", rid="g")) == "refused"
            assert last(w, app_key, w.bob) == {"id": "g", "error": "invalid secret"}
            t = json.dumps({"kind": 1, "content": "hi", "tags": []})
            assert await hub.handle(B, request(app_key, me, "sign_event", [t])) == "refused"
            assert not [e for e in w.keycast.signed if e["kind"] == 1]
            # connect, with the link's secret: ack, and the app is the link's client
            params = [me, "the-one-time-secret", "sign_event:1"]  # the perms it names: not kept
            req = request(app_key, me, "connect", params, rid="c")
            assert await hub.handle(B, req) == "ok"
            assert last(w, app_key, w.bob) == {"id": "c", "result": "ack"}
            got = w.svc.odoo.remote_get(row["id"])
            assert got["client"] == pk(app_key) and got["secret_hash"] is None
            assert got["secret_until"] is None and got["perms"] is None and not got["revoked"]
            assert abs(got["used"] - time.time()) < 5
            shown = remoteapps.public(got)
            assert (shown["state"], shown["name"]) == ("connected", "Primal")
            assert shown["expires"] == got["used"] + 30 * 86400
            # the secret again, from another key: refused; the app itself is told ack again
            req = request(thief, me, "connect", [me, "the-one-time-secret"], rid="t")
            assert await hub.handle(B, req) == "refused"
            assert last(w, thief, w.bob) == {"id": "t", "error": "invalid secret"}
            assert w.svc.odoo.remote_get(row["id"])["client"] == pk(app_key)
            assert await hub.handle(B, request(thief, me, "get_public_key")) == "refused"
            req = request(app_key, me, "connect", [me, "anything"], rid="again")
            assert await hub.handle(B, req) == "ok"
            assert last(w, app_key, w.bob) == {"id": "again", "result": "ack"}

            async def ask(method, params=(), **kw):
                state = await hub.handle(B, request(app_key, me, method, params, **kw))
                return state, last(w, app_key, w.bob)

            # from here on a remote app like any other
            assert await ask("get_public_key", rid="k") == ("ok", {"id": "k", "result": me})
            assert (await ask("ping"))[1]["result"] == "pong"
            assert (await ask("get_relays"))[1]["result"] == "{}"
            assert (await ask("switch_relays"))[1]["result"] == "null"
            assert await hub.handle(B, sign_req(app_key, me, 1, "hello from Primal")) == "ok"
            note = json.loads(last(w, app_key, w.bob)["result"])
            assert note["pubkey"] == me and note["content"] == "hello from Primal"
            assert event_id(note) == note["id"] and verify_signature(note)
            assert len(w.svc.relay.events) == base and groups.events == []  # a note: the app's
            # the profile: signed, and the same event is the member's profile here too
            profile = json.dumps({"name": "Bob", "picture": "https://example.org/bob.png"})
            assert await hub.handle(B, sign_req(app_key, me, 0, profile)) == "ok"
            signed = json.loads(last(w, app_key, w.bob)["result"])
            assert signed["kind"] == 0 and signed["content"] == profile
            assert verify_signature(signed)
            for _ in range(200):
                if len(w.svc.relay.events) > base and groups.events:
                    break
                await asyncio.sleep(0.01)
            assert w.svc.relay.events[base:] == [signed] and groups.events == [signed]
            # the contact list and the lists
            for kind in (3, 10002, 10050, 10000):
                assert await hub.handle(B, sign_req(app_key, me, kind)) == "ok", kind
            assert len(w.svc.relay.events) == base + 1, "only the profile is copied"
            # never: the belfry's API, relays, groups, its own kinds
            for kind, tags in (
                (27235, [["u", "https://belfry.belfry.test/api/v1/admins"]]),
                (22242, [["relay", B], ["challenge", "c"]]),
                (9000, [["h", "general"], ["p", me]]),
                (24133, []),
                (8572, [["p", me]]),
                (30078, [["d", "belfry:pins"]]),
            ):
                state = await hub.handle(B, sign_req(app_key, me, kind, tags=tags, rid="no"))
                assert state == "refused", kind
                assert last(w, app_key, w.bob) == {"id": "no", "error": "Not allowed"}
            # private messages: off until the member says so
            from belfry_onboarding.nip46check import conversation_key, nip44_encrypt

            from .fakes import nip04_encrypt

            conv = conversation_key(other.secret, bytes.fromhex(me))
            new = [pk(other), nip44_encrypt(conv, "psst")]
            old = [pk(other), nip04_encrypt(other.secret, me, "from 2021")]
            assert (await ask("nip44_decrypt", new))[0] == "refused"
            assert (await ask("nip04_decrypt", old))[0] == "refused"
            assert (await ask("nip44_encrypt", [pk(other), "x"]))[0] == "ok"
            w.svc.odoo.remote_flags(row["id"], {"decrypt": True})
            assert await ask("nip44_decrypt", new, rid="d1") == (
                "ok",
                {"id": "d1", "result": "psst"},
            )
            assert (await ask("nip04_decrypt", old))[1]["result"] == "from 2021"
            # the switches, at once
            w.svc.odoo.remote_flags(row["id"], {"profile": False, "follows": False})
            for kind in (0, 3, 10002, 10050):
                assert await hub.handle(B, sign_req(app_key, me, kind, "{}")) == "refused", kind
            assert await hub.handle(B, sign_req(app_key, me, 1)) == "ok"
            assert len(w.svc.relay.events) == base + 1
            # an old-style (NIP-04) request is answered the same way
            req = request(app_key, me, "get_public_key", scheme="nip04", rid="o")
            assert await hub.handle(B, req) == "ok"
            assert "?iv=" in w.net[B].events[-1]["content"]
            # removed: ignored at once, and the key stays this account's
            w.svc.odoo.remote_revoke(app_id=row["id"])
            n = len(w.net[B].events)
            assert await hub.handle(B, request(app_key, me, "ping")) == "refused"
            assert last(w, app_key, w.bob)["error"] == "invalid secret"
            assert len(w.net[B].events) == n + 1
        finally:
            await hub.stop()

    asyncio.run(run())
    assert "the-one-time-secret" not in caplog.text and pk(app_key) not in caplog.text


def test_wrong_secrets_silence_the_key_that_tried_them_never_the_link(apps):
    w = apps
    me = pk(w.bob)
    row = linked(w, w.bob, w.bob_id, "right")
    guess = PrivateKey()

    async def run():
        hub = await started(w)
        try:
            # requests that are no connect with a secret count for nothing, from anybody
            for i in range(8):
                other = PrivateKey()
                assert await hub.handle(B, request(other, me, "ping", rid=f"p{i}")) == "refused"
                assert await hub.handle(B, request(other, me, "connect", [me])) == "refused"
            assert hub.wrong == {} and hub.ignored == {}
            for i in range(4):
                req = request(guess, me, "connect", [me, f"wrong-{i}"], rid=f"w{i}")
                assert await hub.handle(B, req) == "refused"
                assert last(w, guess, w.bob) == {"id": f"w{i}", "error": "invalid secret"}
            assert await hub.handle(B, request(guess, me, "connect", [me, "wrong-4"])) == "refused"
            # the fifth: that key is not read any more, not even its signature
            asked = len(w.keycast.rpc)
            assert await hub.handle(B, request(guess, me, "connect", [me, "right"])) is None
            assert len(w.keycast.rpc) == asked
            # the link is as it was: the member's own app connects with it
            got = w.svc.odoo.remote_get(row["id"])
            assert got["bad"] == 0 and not got["revoked"] and got["secret_hash"]
            good = PrivateKey()
            req = request(good, me, "connect", [me, "right"], rid="mine")
            assert await hub.handle(B, req) == "ok"
            assert last(w, good, w.bob) == {"id": "mine", "result": "ack"}
            assert w.svc.odoo.remote_get(row["id"])["client"] == pk(good)
            # an hour later the key is read again
            hub.ignored[pk(guess)] = hub.clock() - 1
            assert await hub.handle(B, request(guess, me, "ping")) == "refused"
        finally:
            await hub.stop()

    asyncio.run(run())


def test_a_strangers_flood_does_not_take_the_real_apps_place(apps):
    w = apps
    me = pk(w.bob)
    row = linked(w, w.bob, w.bob_id, "right")
    stranger = PrivateKey()

    async def run():
        hub = await started(w)
        try:
            states = [
                await hub.handle(B, request(stranger, me, "ping", rid=f"f{i}")) for i in range(30)
            ]
            assert states[:10] == ["refused"] * 10 and set(states[10:]) == {"dropped"}
            asked = len(w.keycast.rpc)
            assert await hub.handle(B, request(stranger, me, "ping")) == "dropped"
            assert len(w.keycast.rpc) == asked  # nothing asked of the signer for it
            good = PrivateKey()
            assert await hub.handle(B, request(good, me, "connect", [me, "right"])) == "ok"
            assert w.svc.odoo.remote_get(row["id"])["client"] == pk(good)
        finally:
            await hub.stop()

    asyncio.run(run())


def test_a_link_lasts_ten_minutes_and_a_key_is_one_accounts(apps, monkeypatch):
    w = apps
    me = pk(w.bob)
    late = linked(w, w.bob, w.bob_id, "too-late", secret_until=int(time.time()) - 1)
    row = linked(w, w.bob, w.bob_id, "in-time")
    ada_app = PrivateKey()
    connected(w, w.ada, w.ada_id, ada_app)  # this key is Ada's app
    mine = PrivateKey()
    older = connected(w, w.bob, w.bob_id, mine)  # and this one an app Bob connected before

    async def run():
        hub = await started(w)
        try:
            a = PrivateKey()
            assert await hub.handle(B, request(a, me, "connect", [me, "too-late"])) == "refused"
            assert last(w, a, w.bob)["error"] == "invalid secret"
            assert w.svc.odoo.remote_get(late["id"])["client"] == ""
            # a client key that is another account's: refused, the link stays for another app
            req = request(ada_app, me, "connect", [me, "in-time"])
            assert await hub.handle(B, req) == "refused"
            assert last(w, ada_app, w.bob)["error"] == "invalid secret"
            got = w.svc.odoo.remote_get(row["id"])
            assert got["client"] == "" and not got["revoked"]
            # the member's own app again, by a link: its older connection is replaced
            req = request(mine, me, "connect", [me.upper(), "in-time"], scheme="nip04", rid="m")
            assert await hub.handle(B, req) == "ok"
            assert "?iv=" in w.net[B].events[-1]["content"]
            assert last(w, mine, w.bob) == {"id": "m", "result": "ack"}
            assert w.svc.odoo.remote_get(older["id"]) is None
            assert w.svc.odoo.remote_get(row["id"])["client"] == pk(mine)
            assert await hub.handle(B, request(mine, me, "ping")) == "ok"
            assert await hub.handle(R1, request(mine, me, "ping")) is None  # not its relay now
            # the backstop: every unknown key together, per member a minute, then dropped unread
            monkeypatch.setattr(remoteapps, "CLAIMS_PER_MEMBER", 4)
            asked = len(w.keycast.rpc)
            req = request(PrivateKey(), me, "connect", [me, "x"])
            assert await hub.handle(B, req) == "refused"  # the fourth this minute
            assert len(w.keycast.rpc) > asked
            asked = len(w.keycast.rpc)
            for _ in range(3):
                req = request(PrivateKey(), me, "connect", [me, "x"])
                assert await hub.handle(B, req) == "dropped"
            assert len(w.keycast.rpc) == asked
            assert await hub.handle(B, request(mine, me, "ping")) == "ok"  # its own count
            # the signer down: nothing crashes, nothing is bound
            w.keycast.down = True
            hub.rates.clear()
            assert await hub.handle(B, request(PrivateKey(), me, "connect", [me, "x"])) == "error"
        finally:
            await hub.stop()
        # an hour after the last link nobody unknown is read any more, and unused links go
        w.svc.odoo._db.execute("UPDATE remote_apps SET created = ?", (int(time.time()) - 3700,))
        w.svc.odoo._db.execute(
            "UPDATE remote_apps SET secret_until = ? WHERE id = ?",
            (int(time.time()) - 3700, late["id"]),
        )
        w.keycast.down = False
        hub = await started(w)
        try:
            assert hub.linked == {} and w.svc.odoo.remote_get(late["id"]) is None
            asked = len(w.keycast.rpc)
            assert await hub.handle(B, request(PrivateKey(), me, "connect", [me, "x"])) is None
            assert len(w.keycast.rpc) == asked
            assert await hub.handle(B, request(mine, me, "ping", rid="still")) == "ok"
        finally:
            await hub.stop()

    asyncio.run(run())


def test_a_connection_from_before_the_switches_stays_as_it_was(apps):
    w = apps
    me = pk(w.bob)
    old, asked = PrivateKey(), PrivateKey()
    connected(w, w.bob, w.bob_id, old)
    connected(w, w.bob, w.bob_id, asked, perms=["sign_event", "sign_event:0"])
    rows = {r["client"]: r for r in w.svc.odoo.remote_list()}
    assert rows[pk(old)]["profile"] is None and rows[pk(old)]["follows"] is None
    assert rows[pk(old)]["via"] == "nostrconnect"
    assert remoteapps.public(rows[pk(old)])["profile"] is False
    assert remoteapps.public(rows[pk(asked)])["profile"] is True
    assert remoteapps.public(rows[pk(asked)])["follows"] is False

    async def run():
        hub = await started(w)
        try:
            for kind, state in ((0, "refused"), (3, "refused"), (10002, "ok"), (1, "ok")):
                assert await hub.handle(R1, sign_req(old, me, kind, "{}")) == state, kind
            for kind, state in ((0, "ok"), (3, "refused")):
                assert await hub.handle(R1, sign_req(asked, me, kind, "{}")) == state, kind
            # a nostrconnect app still gets its secret back on connect
            req = request(old, me, "connect", [me, "sec"], rid="c")
            assert await hub.handle(R1, req) == "ok"
            assert last(w, old, w.bob, R1) == {"id": "c", "result": "sec"}
        finally:
            await hub.stop()

    asyncio.run(run())


def test_the_member_changes_what_an_app_may_do(apps):
    w = apps
    with TestClient(create_app(w.svc)) as c:
        made = call(c, w.bob, "/remote-apps", {"uri": uri(perms="sign_event:1")}).json()["app"]
        link = call(c, w.bob, "/remote-apps/bunker", {"name": "Amethyst"}).json()
        path = f"/remote-apps/{link['id']}/permissions"
        # someone else's, none, or not booleans
        r = call(c, w.ada, path, {"decrypt": True})
        assert (r.status_code, r.json()["error"]) == (404, "not_found")
        assert call(c, w.bob, "/remote-apps/nope/permissions", {}).status_code == 404
        for bad in ({"decrypt": 1}, {"profile": "no"}, {"follows": None}):
            r = call(c, w.bob, path, bad)
            assert (r.status_code, r.json()["error"]) == (422, "invalid"), bad
        # one switch at a time; the rest stays; a link not used yet takes them too
        r = call(c, w.bob, path, {"decrypt": True})
        assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
        app = r.json()["app"]
        assert (app["decrypt"], app["profile"], app["follows"]) == (True, True, True)
        assert (app["state"], app["name"]) == ("pending", "Amethyst")
        app = call(c, w.bob, path, {"profile": False, "follows": False}).json()["app"]
        assert (app["decrypt"], app["profile"], app["follows"]) == (True, False, False)
        app = call(c, w.bob, path, {"decrypt": False, "follows": True}).json()["app"]
        assert (app["decrypt"], app["profile"], app["follows"]) == (False, False, True)
        assert call(c, w.bob, path, {}).json()["app"] == app
        assert app in call(c, w.bob, "/remote-apps", method="GET").json()["apps"]
        # an app whose own code asked for no reading is not given it by the switch
        other = f"/remote-apps/{made['id']}/permissions"
        app = call(c, w.bob, other, {"decrypt": True, "profile": False}).json()["app"]
        assert (app["decrypt"], app["profile"], app["follows"]) == (False, False, True)
        # ended: nothing to change
        call(c, w.bob, f"/remote-apps/{link['id']}/disconnect")
        assert call(c, w.bob, path, {"decrypt": True}).status_code == 404


def test_the_bunker_relay_is_reached_inside_and_keeps_its_name(apps, monkeypatch):
    w = apps
    seen = []
    monkeypatch.setattr(remoteapps, "CONNECT", remoteapps._default_connect)
    monkeypatch.setattr(remoteapps, "_inner_connect", lambda url: seen.append(url) or "inner")
    w.svc.settings.session_relay_url = "ws://keycast-relay:8080"
    hub = Hub(w.svc)
    assert hub.bunker == B
    assert hub.connect(B) == "inner" and seen == ["ws://keycast-relay:8080"]
    assert isinstance(hub.connect(R1), remoteapps._Guarded)  # an app's relay: looked up, guarded
    w.svc.settings.session_relay_url = ""
    assert isinstance(Hub(w.svc).connect(B), remoteapps._Guarded)
    # the belfry moved to another domain: a link's connection is on the bunker relay still
    row = {"via": "bunker", "relays": ["wss://bunker.older.example"]}
    assert hub._placed(row)["relays"] == [B]
    assert hub._placed({"via": "nostrconnect", "relays": [R1]})["relays"] == [R1]


def test_a_profile_is_copied_as_it_is_and_a_relay_down_is_no_error(apps, monkeypatch):
    w = apps
    groups = FakeRelay()
    monkeypatch.setattr(followers, "_relay", lambda svc: (groups, lambda t: t))
    from belfry_onboarding.nip46check import sign_event

    sign = lambda t: sign_event(w.bob.secret, t)  # noqa: E731
    event = sign({"kind": 0, "created_at": int(time.time()), "tags": [], "content": "{}"})
    base = len(w.svc.relay.events)
    assert remoteapps.mirror_profile(w.svc, event, sign) == 2
    assert w.svc.relay.events[base:] == [event] and groups.events == [event]
    assert w.svc.relay.events[-1] is event
    groups.fail = True
    assert remoteapps.mirror_profile(w.svc, event, sign) == 1
    monkeypatch.setattr(followers, "_relay", lambda svc: None)
    w.svc.relay.fail = True
    assert remoteapps.mirror_profile(w.svc, event, sign) == 0


def test_connections_from_before_the_links_are_read_as_they_were(tmp_path, settings):
    import sqlite3

    from belfry_onboarding.register import Register

    path = tmp_path / "old.sqlite"
    db = sqlite3.connect(path)
    db.execute(
        "CREATE TABLE remote_apps (id TEXT PRIMARY KEY, partner_id INTEGER NOT NULL,"
        " pubkey TEXT NOT NULL, client TEXT NOT NULL, relays TEXT NOT NULL, perms TEXT,"
        " decrypt INTEGER NOT NULL, name TEXT, url TEXT, image TEXT, created INTEGER NOT NULL,"
        " used INTEGER, revoked INTEGER NOT NULL DEFAULT 0)"
    )
    db.execute(
        "INSERT INTO remote_apps VALUES ('a', 7, ?, ?, ?, NULL, 1, 'Old', NULL, NULL, ?, NULL, 0)",
        ("11" * 32, "22" * 32, json.dumps([R1]), int(time.time())),
    )
    db.commit()
    db.close()
    for _ in range(2):  # the columns are added once
        reg = Register(path, settings)
        row = reg.remote_get("a")
        assert (row["via"], row["profile"], row["follows"]) == ("nostrconnect", None, None)
        assert (row["secret_hash"], row["bad"], row["decrypt"]) == (None, 0, True)
        assert remoteapps.live(row) and not remoteapps.unused(row)
        reg._db.close()


def test_own_names():
    assert Own().under("x") is False
