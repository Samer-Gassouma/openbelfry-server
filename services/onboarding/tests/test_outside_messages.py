"""Outside messages (outside.py, docs/outside-messages.md): any Nostr client writes to a member
with NIP-17 or NIP-04 and is answered; the belfry in between, format 3 on the members' side. No
network: fake outside relays, a fake signer holding real keys."""

# ruff: noqa: F811 — fixtures come from other test files
from __future__ import annotations

import asyncio
import json
import logging
import time
from pathlib import Path

import pytest
from coincurve import PrivateKey
from fastapi.testclient import TestClient

from belfry_onboarding import community, enc, linkpreview, mail, outside
from belfry_onboarding.app import create_app
from belfry_onboarding.blossom import event_id, verify_signature
from belfry_onboarding.nip46check import (
    conversation_key,
    nip44_decrypt,
    nip44_encrypt,
    sign_event,
)
from belfry_onboarding.sealed import sign
from belfry_onboarding.settings import Settings

from .fakes import nip04_decrypt, nip04_encrypt
from .test_guests import published, rsvc  # noqa: F401 — fixtures
from .test_roles import call, person, pk, world  # noqa: F401 — fixtures

BELFRY = PrivateKey(b"\x11" * 32)
DEV = PrivateKey(b"\x12" * 32)  # Bob's phone
CAROL = PrivateKey(b"\x13" * 32)  # somebody outside, on another Nostr client
DAN = PrivateKey(b"\x14" * 32)  # somebody else outside
R1, R2, R3 = "wss://relay.damus.io", "wss://nos.lol", "wss://relay.primal.net"
HERS = "wss://inbox.example.org"
TEXT = "the heron lands at seven"  # searched for in the store and the logs


# ── the fake world ──────────────────────────────────────────────────────────────────────────
class FakeNet:
    """What the hub gives the rest (fetch, publish), without sockets."""

    def __init__(self):
        self.events: list[dict] = []  # what the outside relays hold
        self.sent: list[tuple[str, dict]] = []
        self.refuse: set[str] = set()
        self.down: set[str] = set()
        self.asked: list[list[dict]] = []

    def fetch(self, filters, urls, timeout):
        self.asked.append(filters)
        return [
            e
            for e in self.events
            if any(
                e["kind"] in f.get("kinds", [e["kind"]])
                and e["pubkey"] in f.get("authors", [e["pubkey"]])
                for f in filters
            )
        ]

    def publish(self, urls, event, timeout):
        out = {}
        for u in urls:
            if u in self.down:
                out[u] = None
            elif u in self.refuse:
                out[u] = False
            else:
                self.sent.append((u, event))
                out[u] = True
        return out

    def of_kind(self, kind):
        return [(u, e) for u, e in self.sent if e["kind"] == kind]


def device_list(account: str, devices: list[str], n: int = 1):
    tags = [["p", account], ["n", str(n)], *[["device", d] for d in sorted(devices)]]
    at = int(time.time()) - 3600
    return sign(BELFRY.secret, {"kind": 8570, "created_at": at, "tags": tags, "content": ""})


@pytest.fixture
def o(world, keycast, monkeypatch):
    """A belfry on format 3 with its own register: an admin (Ada) and a member (Bob) whose keys
    the signer holds; Bob has one device."""
    rsvc, _p, _k, ada, ada_id, _s = world
    bob, bob_id = person(rsvc, "bob@belfry.test", "Bob")
    s = rsvc.settings
    s.outside_messages = True  # the belfry turned it on
    s.belfry_nsec = BELFRY.secret.hex()
    s.encrypted_format = 3
    rsvc.relay.require_auth = False  # copies are signed by keys used once
    own_key: set[int] = set()

    def member_token(svc, partner):
        if partner in own_key:
            return None
        if keycast.down:
            raise ConnectionError("signer down")
        rows = svc.odoo.search_read(
            "belfry.pass", [["partner_id", "=", partner]], ["keycast_pubkey"]
        )
        return (rows[0]["keycast_pubkey"], "ucan-token/" + rows[0]["keycast_pubkey"])

    monkeypatch.setattr(community, "member_token", member_token)
    for k in (ada, bob):
        keycast.keys[pk(k)] = k.secret
    outside.forget()
    enc.forget_keys()
    mail._cache.clear()
    mail._counts.clear()
    net = FakeNet()
    monkeypatch.setattr(outside, "NET", net)
    lst = device_list(pk(bob), [pk(DEV)])
    rsvc.relay.events.append(lst)

    class W:
        pass

    w = W()
    w.svc, w.keycast, w.net, w.ada, w.bob, w.lst = rsvc, keycast, net, ada, bob, lst
    w.ada_id, w.bob_id, w.own_key = ada_id, bob_id, own_key
    yield w
    outside.forget()
    enc.forget_keys()


@pytest.fixture(autouse=True)
def no_real_lookups(monkeypatch):
    """The fake DNS for every test here (a relay's name is looked up before it is used)."""
    monkeypatch.setattr(linkpreview, "resolve", lambda host: public(host))
    monkeypatch.setattr(linkpreview, "_own_ips", (float("-inf"), frozenset()))


def add_person(w, email, name, tier=None) -> PrivateKey:
    key, pid = person(w.svc, email, name)
    w.keycast.keys[pk(key)] = key.secret
    if tier:
        ids = [
            r["id"] for r in w.svc.odoo.search_read("belfry.pass", [["partner_id", "=", pid]], [])
        ]
        w.svc.odoo.write("belfry.pass", ids, {"tier": tier})
    outside.forget()
    return key


def dm_rumor(sender: PrivateKey, to: str, text: str = TEXT, **over) -> dict:
    r = {
        "kind": 14,
        "pubkey": pk(sender),
        "created_at": int(time.time()) - 5,
        "tags": [["p", to]],
        "content": text,
    }
    r.update(over)
    r["id"] = event_id(r)
    return r


def wrap_from(sender: PrivateKey, to: str, rumor: dict | None = None, **over) -> dict:
    """What another client publishes: NIP-17, built by mail.py's NIP-59 code (not outside.py's)."""
    return mail.gift_wrap(sender.secret, rumor or dm_rumor(sender, to, **over), to)


def nip04_from(sender: PrivateKey, to: str, text: str = TEXT) -> dict:
    return sign_event(
        sender.secret,
        {
            "kind": 4,
            "created_at": int(time.time()) - 5,
            "tags": [["p", to]],
            "content": nip04_encrypt(sender.secret, to, text),
        },
    )


def mine(w, kind):
    return [e for e in w.svc.relay.events if e["kind"] == kind]


def read_on_the_phone(w, member: PrivateKey, n: int = -1) -> dict:
    """The rumor Bob's phone reads in the n-th 8572, judged as the apps judge it."""
    me, belfry = pk(member), pk(BELFRY)
    msg = mine(w, 8572)[n]
    d = mail.tag(msg, "d")
    env = next(e for e in mine(w, 8571) if mail.tag(e, "d") == d)
    chains = {me: enc.chain_of(mine(w, 8570), belfry, me)}
    devices = lambda a: enc.SERVICE if a == belfry else chains.get(a)  # noqa: E731
    _, kr = enc.open_people_envelope(DEV.secret, env)
    assert kr["pubkey"] == belfry and enc.accept_key_rumor(kr, me, devices) == "ok"
    seal, rumor = enc.open_people_message(kr["content"], msg)
    assert enc.accept_people_message(msg, seal, rumor, enc.people_of(kr), enc.SERVICE) == "ok"
    assert seal["pubkey"] == belfry  # only the belfry's own copies name an outside sender
    return rumor


def report_of(w, member: PrivateKey, rid: str) -> dict:
    [e] = [e for e in mine(w, 7679) if ["r", rid] in e["tags"]]
    assert e["pubkey"] == pk(BELFRY) and not any(t[0] == "lb" for t in e["tags"])
    once = mail.tag(e, "ephemeral-pubkey")
    return json.loads(
        nip44_decrypt(conversation_key(member.secret, bytes.fromhex(once)), e["content"])
    )


def answer(w, member: PrivateKey, to: str, text: str = "see you there", mode=None, **over) -> dict:
    """What the member's app sends: a kind 14 with ``outside-to``, as a format 3 message to the
    belfry key (the way a 1301 goes out). Returns the copy for the belfry."""
    me, belfry = pk(member), pk(BELFRY)
    lst = enc.chain_of(mine(w, 8570), belfry, me)
    tags = [["p", belfry], ["outside-to", to], *([["outside", mode]] if mode else [])]
    rumor = {
        "kind": 14,
        "pubkey": me,
        "created_at": int(time.time()),
        "tags": tags,
        "content": text,
    }
    rumor.update(over)
    k, K = enc.new_key()
    people = sorted([(belfry, None), (me, enc.current(lst).id)], key=lambda p: p[0])
    kr = enc.key_rumor(pk(DEV), k, people, int(time.time()))
    w.svc.relay.events += enc.people_envelopes(
        DEV.secret, kr, [(belfry, [belfry]), (me, [pk(DEV)])]
    )
    msgs = enc.people_message(DEV.secret, rumor, K, [belfry, me], me)
    w.svc.relay.events += msgs
    out = next(x for x in msgs if ["p", belfry] in x["tags"])
    out["_rid"] = enc.with_id(rumor)["id"]
    return out


def send(w, msg) -> str:
    rid = msg.pop("_rid")
    mail.take_wrap(w.svc, msg)
    return rid


# ── settings ────────────────────────────────────────────────────────────────────────────────
def test_the_settings_are_read_as_environment_text(monkeypatch):
    monkeypatch.setenv("HOOK_TOKEN", "x")
    monkeypatch.setenv("BELFRY_NSEC", BELFRY.secret.hex())
    monkeypatch.setenv("ENCRYPTED_FORMAT", "3")
    s = Settings(_env_file=None)
    assert s.outside_messages is False  # the default: off, a belfry turns it on
    assert outside.document(s) is None
    monkeypatch.setenv("OUTSIDE_MESSAGES", "1")
    s = Settings(_env_file=None)
    assert outside.relays(s) == [R1, R2, R3]
    assert outside.document(s) == {"messages": True, "relays": [R1, R2, R3]}
    monkeypatch.setenv("OUTSIDE_MESSAGES", "0")
    monkeypatch.setenv(
        "OUTSIDE_RELAYS",
        "wss://a.example.org, wss://b.example.net/in ws://plain.example.org "
        "wss://10.0.0.1 wss://relay wss://a.example.org https://c.example.org",
    )
    s = Settings(_env_file=None)
    assert s.outside_messages is False and outside.document(s) is None
    # only wss:// names on the public internet, each once
    assert outside.relays(s) == ["wss://a.example.org", "wss://b.example.net/in"]
    monkeypatch.setenv("OUTSIDE_MESSAGES", "1")
    assert Settings(_env_file=None).outside_messages is True
    monkeypatch.setenv("OUTSIDE_MESSAGES", "")
    assert Settings(_env_file=None).outside_messages is False
    monkeypatch.setenv("OUTSIDE_MESSAGES", "1")
    # format 1: nothing to deliver with, so not offered
    monkeypatch.setenv("ENCRYPTED_FORMAT", "1")
    assert outside.document(Settings(_env_file=None)) is None


def test_belfry_json_says_so(o):
    from belfry_onboarding import discovery

    assert discovery.document(o.svc.settings)["outside"] == {
        "messages": True,
        "relays": [R1, R2, R3],
    }
    o.svc.settings.outside_messages = False
    assert "outside" not in discovery.document(o.svc.settings)


def test_a_limiter_forgets_idle_keys_and_peeks_without_counting():
    lim = outside.Limiter(2, 60)
    for i in range(2000):
        assert lim.allow(f"key-{i}", now=float(i))  # one new key a second
    assert len(lim._seen) < 700  # the idle ones are gone; it cannot grow without bound
    # a key in use keeps its count through the tidying
    busy = outside.Limiter(2, 60)
    assert busy.allow("me", now=0.0) and busy.allow("me", now=1.0)
    for i in range(600):
        busy.allow(f"other-{i}", now=2.0)
    assert not busy.allow("me", now=30.0)
    assert busy.allow("me", now=62.0)  # the window moved on, as before
    # full(): what allow() would say, counting nothing, creating nothing
    peek = outside.Limiter(1, 60)
    assert not peek.full("a", now=0.0) and "a" not in peek._seen
    assert peek.allow("a", now=0.0) and peek.full("a", now=10.0)
    assert not peek.full("a", now=61.0) and not peek.allow("a", now=10.0)


# ── being found ─────────────────────────────────────────────────────────────────────────────
def test_who_is_reachable(o):
    gus = add_person(o, "gus@example.org", "Gus", tier="guest")
    bot = add_person(o, "bot@example.org", "Bot", tier="agent")
    eve = add_person(o, "eve@example.org", "Eve")
    eve_id = next(p for k, p in outside.members(o.svc).items() if k == pk(eve))
    o.svc.odoo.write("res.partner", [eve_id], {"belfry_key_custody": "self"})
    outside.forget()
    got = outside.reachable(o.svc)
    assert set(got) == {pk(o.ada), pk(o.bob)}  # no guest, no agent, nobody with their own key
    assert pk(gus) not in got and pk(bot) not in got
    outside.set_on(o.svc, o.bob_id, False)
    assert set(outside.reachable(o.svc)) == {pk(o.ada)}
    o.svc.settings.outside_messages = False
    assert outside.reachable(o.svc, fresh=True) == {}


def test_nostr_json_names_the_relays_of_a_reachable_member(o, monkeypatch):
    names = {"bob": pk(o.bob), "gus": "c" * 64}
    monkeypatch.setattr(o.svc.keycast, "pubkey_for_name", lambda n: names.get(n))

    def ask(name):
        return json.loads(asyncio.run(mail.member_name(o.svc, name)).body)

    assert ask("bob") == {"names": {"bob": pk(o.bob)}, "relays": {pk(o.bob): [R1, R2, R3]}}
    assert ask("gus") == {"names": {"gus": "c" * 64}}  # not a member: a name, no relays
    outside.set_on(o.svc, o.bob_id, False)
    assert ask("bob") == {"names": {"bob": pk(o.bob)}}


def test_profile_and_lists_are_published_once_and_again_on_a_change(o):
    bob = pk(o.bob)
    profile = sign_event(
        o.bob.secret,
        {"kind": 0, "created_at": 100, "tags": [], "content": json.dumps({"name": "Bob"})},
    )
    o.svc.relay.events.append(profile)
    outside.set_on(o.svc, o.ada_id, False)
    got = outside.publish_round(o.svc)
    assert got == {"signed": 2, "published": 9, "failed": 0}
    assert {u for u, e in o.net.of_kind(0)} == {R1, R2, R3}
    assert all(e == profile for _, e in o.net.of_kind(0))  # as it is, the member's own
    [inbox] = {json.dumps(e) for _, e in o.net.of_kind(10050)}
    inbox = json.loads(inbox)
    assert inbox["pubkey"] == bob and event_id(inbox) == inbox["id"] and verify_signature(inbox)
    assert inbox["tags"] == [["relay", R1], ["relay", R2], ["relay", R3]]
    [(_, nip65)] = o.net.of_kind(10002)[:1]
    assert nip65["pubkey"] == bob and nip65["tags"] == [["r", R1], ["r", R2], ["r", R3]]
    # nothing new: nothing signed, nothing sent
    n = len(o.net.sent)
    assert outside.publish_round(o.svc) == {"signed": 0, "published": 0, "failed": 0}
    assert len(o.net.sent) == n
    # the profile changed: only it goes again
    newer = sign_event(
        o.bob.secret,
        {"kind": 0, "created_at": 200, "tags": [], "content": json.dumps({"name": "Bobby"})},
    )
    o.svc.relay.events.append(newer)
    assert outside.publish_round(o.svc) == {"signed": 0, "published": 3, "failed": 0}
    assert [e for _, e in o.net.sent[n:]] == [newer] * 3


def test_a_relay_that_was_down_gets_it_at_the_next_round(o):
    outside.set_on(o.svc, o.ada_id, False)
    o.net.down.add(R2)
    assert outside.publish_round(o.svc) == {"signed": 2, "published": 4, "failed": 2}
    o.net.down.clear()
    assert outside.publish_round(o.svc) == {"signed": 0, "published": 2, "failed": 0}
    assert {u for u, _ in o.net.sent[-2:]} == {R2}
    # the same signed events as the other relays have
    assert {e["id"] for _, e in o.net.sent[-2:]} == {e["id"] for _, e in o.net.sent[:4]}


def test_switching_off_or_leaving_publishes_empty_lists(o):
    outside.set_on(o.svc, o.ada_id, False)
    profile = sign_event(o.bob.secret, {"kind": 0, "created_at": 100, "tags": [], "content": "{}"})
    o.svc.relay.events.append(profile)
    outside.publish_round(o.svc)
    n = len(o.net.sent)
    outside.set_on(o.svc, o.bob_id, False)
    assert outside.publish_round(o.svc) == {"signed": 2, "published": 6, "failed": 0}
    later = o.net.sent[n:]
    assert {e["kind"] for _, e in later} == {10050, 10002}  # the profile is left where it is
    assert all(e["tags"] == [] and e["pubkey"] == pk(o.bob) for _, e in later)
    assert all(verify_signature(e) for _, e in later)
    assert outside.publish_round(o.svc) == {"signed": 0, "published": 0, "failed": 0}
    # on again: the lists come back
    outside.set_on(o.svc, o.bob_id, True)
    assert outside.publish_round(o.svc)["signed"] == 2
    assert o.net.sent[-1][1]["tags"] != []
    # the membership ends: empty again
    ids = [
        r["id"] for r in o.svc.odoo.search_read("belfry.pass", [["partner_id", "=", o.bob_id]], [])
    ]
    o.svc.odoo.write("belfry.pass", ids, {"state": "revoked"})
    assert outside.publish_round(o.svc)["signed"] == 2
    assert o.net.sent[-1][1]["tags"] == []


# ── in ──────────────────────────────────────────────────────────────────────────────────────
def test_a_nip17_message_reaches_the_members_devices_in_format_3(o):
    bob = pk(o.bob)
    original = dm_rumor(CAROL, bob)
    wrap = wrap_from(CAROL, bob, original)
    assert outside.take_in(o.svc, wrap) == "delivered"
    assert mine(o, 1059) == []  # nothing in the old format on the community relay
    [msg] = mine(o, 8572)
    assert ["p", bob] in msg["tags"] and msg["pubkey"] != pk(BELFRY)
    rumor = read_on_the_phone(o, o.bob)
    assert rumor["kind"] == 14 and rumor["pubkey"] == pk(BELFRY)
    assert rumor["content"] == TEXT and rumor["created_at"] == original["created_at"]
    assert rumor["tags"] == [
        ["p", bob],
        ["outside", "nip17"],
        ["outside-from", pk(CAROL)],
        ["outside-id", original["id"]],
    ]
    # the same wrap again (another relay, a restart): once
    assert outside.take_in(o.svc, wrap) == "seen"
    # the same message in another wrap: once
    assert outside.take_in(o.svc, wrap_from(CAROL, bob, original)) == "dropped:twice"
    assert len(mine(o, 8572)) == 1


def test_what_a_message_answers_and_its_subject_travel_on(o):
    bob = pk(o.bob)
    r = dm_rumor(
        CAROL,
        bob,
        tags=[["p", bob], ["e", "e" * 64, "wss://x.example.org", "reply"], ["subject", "Boats"]],
    )
    assert outside.take_in(o.svc, wrap_from(CAROL, bob, r)) == "delivered"
    got = read_on_the_phone(o, o.bob)
    assert ["e", "e" * 64, "wss://x.example.org", "reply"] in got["tags"]
    assert ["subject", "Boats"] in got["tags"]


def test_a_nip04_message_too(o):
    bob = pk(o.bob)
    event = nip04_from(CAROL, bob)
    assert outside.take_in(o.svc, event) == "delivered"
    rumor = read_on_the_phone(o, o.bob)
    assert rumor["content"] == TEXT and rumor["created_at"] == event["created_at"]
    assert ["outside", "nip04"] in rumor["tags"] and ["outside-from", pk(CAROL)] in rumor["tags"]
    assert ["outside-id", event["id"]] in rumor["tags"]
    assert outside.take_in(o.svc, event) == "seen"


def test_what_is_not_a_message_for_one_member_is_dropped(o):
    bob = pk(o.bob)
    # a seal whose signature is wrong
    now = int(time.time())
    inner = dm_rumor(CAROL, bob)
    seal = sign_event(
        CAROL.secret,
        {
            "kind": 13,
            "created_at": now,
            "tags": [],
            "content": nip44_encrypt(
                conversation_key(CAROL.secret, bytes.fromhex(bob)), json.dumps(inner)
            ),
        },
    )

    def wrapped(seal_):
        once = PrivateKey()
        return sign_event(
            once.secret,
            {
                "kind": 1059,
                "created_at": now,
                "tags": [["p", bob]],
                "content": nip44_encrypt(
                    conversation_key(once.secret, bytes.fromhex(bob)), json.dumps(seal_)
                ),
            },
        )

    bad = {**seal, "sig": seal["sig"][:-2] + ("00" if seal["sig"][-2:] != "00" else "01")}
    assert outside.take_in(o.svc, wrapped(bad)) == "dropped:bad_seal"
    # Dan seals a rumor that says it is Carol's (NIP-17: the seal's signer is the author)
    forged = mail.gift_wrap(DAN.secret, dm_rumor(CAROL, bob), bob)
    assert outside.take_in(o.svc, forged) == "dropped:impersonation"
    # a chat of several people
    group = dm_rumor(CAROL, bob, tags=[["p", bob], ["p", pk(DAN)]])
    assert outside.take_in(o.svc, wrap_from(CAROL, bob, group)) == "dropped:group"
    # a file message, a reaction: not in this version
    assert outside.take_in(o.svc, wrap_from(CAROL, bob, kind=15)) == "dropped:file"
    assert outside.take_in(o.svc, wrap_from(CAROL, bob, kind=7)) == "dropped:kind"
    # not for this key at all (the signer cannot open it)
    other = wrap_from(CAROL, pk(DAN))
    other = {**other, "tags": [["p", bob]]}
    other["id"] = event_id(other)
    assert outside.take_in(o.svc, other) == "ignored"  # the wrap's signature no longer holds
    stranger = PrivateKey()
    notmine = sign_event(
        stranger.secret,
        {
            "kind": 1059,
            "created_at": now,
            "tags": [["p", bob]],
            "content": wrap_from(CAROL, pk(DAN))["content"],
        },
    )
    assert outside.take_in(o.svc, notmine) == "dropped:unreadable"
    # a kind 4 that does not open
    junk = sign_event(
        CAROL.secret,
        {"kind": 4, "created_at": now, "tags": [["p", bob]], "content": "AAAA?iv=AAAA"},
    )
    assert outside.take_in(o.svc, junk) == "dropped:unreadable"
    # for a guest, for nobody here, with two p tags: not even opened
    gus = add_person(o, "gus@example.org", "Gus", tier="guest")
    n = len(o.keycast.rpc)
    assert outside.take_in(o.svc, wrap_from(CAROL, pk(gus))) == "ignored"
    assert outside.take_in(o.svc, wrap_from(CAROL, pk(DAN))) == "ignored"
    assert len(o.keycast.rpc) == n
    assert mine(o, 8572) == []


def test_too_big_is_dropped(o):
    bob = pk(o.bob)
    assert outside.take_in(o.svc, wrap_from(CAROL, bob, text="x" * 39_990)) == "dropped:too_big"
    huge = sign_event(
        CAROL.secret,
        {"kind": 4, "created_at": int(time.time()), "tags": [["p", bob]], "content": "x" * 200_001},
    )
    assert outside.take_in(o.svc, huge) == "dropped:too_big"
    assert mine(o, 8572) == []


def test_thirty_an_hour_from_one_sender_and_the_rest_wait(o, monkeypatch):
    """Over a limit: never marked seen, kept encrypted, delivered at a later pass."""
    bob = pk(o.bob)
    st = outside.store(o.svc)
    monkeypatch.setattr(outside, "IN_PER_SENDER", outside.Limiter(3, 3600))
    wraps = [wrap_from(CAROL, bob, text=f"n{i}") for i in range(5)]
    states = [outside.take_in(o.svc, w) for w in wraps]
    assert states == ["delivered"] * 3 + ["waiting"] * 2
    assert [st.is_seen(w["id"]) for w in wraps] == [True] * 3 + [False] * 2
    assert [json.loads(r[2]) for r in st.held()] == wraps[3:]  # as they came, nothing else
    # a later pass while Carol is still over her count: they are not even opened again
    n = len(o.keycast.rpc)
    assert outside.retry_held(o.svc) == {"delivered": 0, "held": 2, "gone": 0}
    assert len(o.keycast.rpc) == n
    # somebody else still gets through, until the member's own ceiling
    monkeypatch.setattr(outside, "IN_PER_MEMBER", outside.Limiter(1, 3600))
    assert outside.take_in(o.svc, wrap_from(DAN, bob, text="a")) == "delivered"
    assert outside.take_in(o.svc, wrap_from(DAN, bob, text="b")) == "waiting"
    assert outside.counts()["in:waiting"] >= 3
    # the hour is over: every one of them arrives, once
    monkeypatch.setattr(outside, "IN_PER_SENDER", outside.Limiter(30, 3600))
    monkeypatch.setattr(outside, "IN_PER_MEMBER", outside.Limiter(200, 3600))
    st._run("UPDATE held SET due = 0")
    assert outside.retry_held(o.svc) == {"delivered": 3, "held": 0, "gone": 0}
    assert st.held() == []
    texts = sorted(read_on_the_phone(o, o.bob, i)["content"] for i in range(len(mine(o, 8572))))
    assert texts == ["a", "b", "n0", "n1", "n2", "n3", "n4"]


def test_the_opens_of_a_member_and_of_the_whole_belfry_have_a_ceiling(o, monkeypatch, caplog):
    bob, ada = pk(o.bob), pk(o.ada)
    st = outside.store(o.svc)
    caplog.set_level(logging.INFO)
    # one member's key: junk is opened up to the count, then waits unopened
    monkeypatch.setattr(outside, "OPENS_PER_MEMBER", outside.Limiter(2, 3600))
    junk = [
        sign_event(
            PrivateKey().secret,
            {"kind": 4, "created_at": int(time.time()), "tags": [["p", bob]], "content": "A?iv=A"},
        )
        for _ in range(4)
    ]
    n = len(o.keycast.rpc)
    assert [outside.take_in(o.svc, j) for j in junk] == ["dropped:unreadable"] * 2 + ["waiting"] * 2
    assert len(o.keycast.rpc) == n + 2
    assert not st.is_seen(junk[3]["id"])
    # the whole belfry: after the ceiling nothing is opened for a few minutes, said once
    monkeypatch.setattr(outside, "OPENS_PER_MEMBER", outside.Limiter(600, 3600))
    monkeypatch.setattr(outside, "OPENS_ALL", outside.Limiter(1, 3600))
    o.svc.relay.events.append(device_list(ada, [pk(DEV)]))
    assert outside.take_in(o.svc, wrap_from(CAROL, ada, text="one")) == "delivered"
    n = len(o.keycast.rpc)
    late = [wrap_from(CAROL, ada, text=f"late {i}") for i in range(3)]
    assert [outside.take_in(o.svc, w) for w in late] == ["waiting"] * 3
    assert len(o.keycast.rpc) == n
    said = [r for r in caplog.records if "opening paused" in r.message]
    assert len(said) == 1 and str(outside.OPENS_PER_HOUR) in said[0].getMessage()
    # the pause over, the ceiling lifted: the ones that waited arrive
    outside._paused[0] = 0.0
    monkeypatch.setattr(outside, "OPENS_ALL", outside.Limiter(6000, 3600))
    st._run("UPDATE held SET due = 0")
    assert outside.retry_held(o.svc)["delivered"] == 3


def test_what_is_held_has_a_size_and_a_number(o, monkeypatch):
    bob, ada = pk(o.bob), pk(o.ada)
    st = outside.store(o.svc)
    o.keycast.down = True  # everything is held
    # one event bigger than what is kept: dropped, counted, and not remembered either
    big = sign_event(
        CAROL.secret,
        {"kind": 4, "created_at": int(time.time()), "tags": [["p", bob]], "content": "x" * 70_000},
    )
    assert outside.take_in(o.svc, big) == "dropped:held_too_big"
    assert st.held() == [] and not st.is_seen(big["id"])
    assert outside.counts()["in:dropped:held_too_big"] == 1
    # per member
    monkeypatch.setattr(outside, "HELD_PER_MEMBER", (2, 2 * 1024 * 1024))
    assert [outside.take_in(o.svc, nip04_from(CAROL, bob, f"m{i}")) for i in range(3)] == [
        "held",
        "held",
        "dropped:held_full",
    ]
    assert outside.take_in(o.svc, nip04_from(CAROL, ada)) == "held"  # Ada has her own room
    monkeypatch.setattr(outside, "HELD_PER_MEMBER", (200, 900))  # bytes
    assert outside.take_in(o.svc, nip04_from(CAROL, ada, "second")) == "dropped:held_full"
    # in all
    monkeypatch.setattr(outside, "HELD_PER_MEMBER", (200, 2 * 1024 * 1024))
    monkeypatch.setattr(outside, "HELD_TOTAL", (3, 50 * 1024 * 1024))
    last = nip04_from(DAN, ada)
    assert outside.take_in(o.svc, last) == "dropped:held_full"
    assert len(st.held()) == 3 and not st.is_seen(last["id"])
    # a relay shows it again once there is room: taken then
    monkeypatch.setattr(outside, "HELD_TOTAL", (5000, 50 * 1024 * 1024))
    assert outside.take_in(o.svc, last) == "held"
    # a limit reached with no room left: dropped, counted, never remembered
    o.keycast.down = False
    monkeypatch.setattr(outside, "HELD_TOTAL", (0, 0))
    monkeypatch.setattr(outside, "OPENS_PER_MEMBER", outside.Limiter(0, 3600))
    over = nip04_from(DAN, bob, "over")
    assert outside.take_in(o.svc, over) == "dropped:rate"
    assert not st.is_seen(over["id"]) and outside.counts()["in:dropped:rate"] == 1


def test_held_events_take_turns_and_junk_is_not_remembered_for_long(o, monkeypatch):
    bob = pk(o.bob)
    st = outside.store(o.svc)
    o.svc.relay.events.remove(o.lst)  # nothing can be delivered
    wraps = [wrap_from(CAROL, bob, text=f"t{i}") for i in range(5)]
    assert [outside.take_in(o.svc, w) for w in wraps] == ["held"] * 5
    st._run("UPDATE held SET at = at - 100, due = due - 100")
    monkeypatch.setattr(outside, "HELD_PASS", 2)
    tried: list[str] = []
    real = outside.take_in

    def spy(svc, event, again=False, who=""):
        tried.append(event["id"])
        return real(svc, event, again, who)

    monkeypatch.setattr(outside, "take_in", spy)
    for _ in range(3):
        outside.retry_held(o.svc)
    # three passes of two: every one had its turn before any had a second
    assert sorted(tried[:5]) == sorted(w["id"] for w in wraps) and len(set(tried[:5])) == 5
    # after a few tries one is tried less often
    monkeypatch.setattr(outside, "HELD_PASS", 500)
    for _ in range(4):
        outside.retry_held(o.svc)
    tried.clear()
    outside.retry_held(o.svc)
    assert tried == []  # none is due this pass
    assert len(st.held()) == 5
    # what was dropped for good is remembered three days, a delivered message thirty
    o.svc.relay.events.append(o.lst)
    monkeypatch.setattr(outside, "take_in", real)
    junk = sign_event(
        CAROL.secret,
        {"kind": 4, "created_at": int(time.time()), "tags": [["p", bob]], "content": "A?iv=A"},
    )
    good = wrap_from(DAN, bob, text="kept")
    assert outside.take_in(o.svc, junk) == "dropped:unreadable"
    assert outside.take_in(o.svc, good) == "delivered"
    st.trim(int(time.time()) + 4 * 86400)
    assert not st.is_seen(junk["id"]) and st.is_seen(good["id"])


def test_an_account_of_this_belfry_is_not_an_outside_sender(o):
    """A member, a guest or an agent writing through a public relay: dropped and counted."""
    bob = pk(o.bob)
    gus = add_person(o, "gus@example.org", "Gus", tier="guest")
    bot = add_person(o, "bot@example.org", "Bot", tier="agent")
    for who in (o.ada, gus, bot):
        assert outside.take_in(o.svc, wrap_from(who, bob)) == "dropped:inside"
        assert outside.take_in(o.svc, nip04_from(who, bob)) == "dropped:inside"
    assert outside.take_in(o.svc, wrap_from(BELFRY, bob)) == "dropped:inside"
    assert outside.counts()["in:dropped:inside"] == 7
    assert mine(o, 8572) == [] and outside.store(o.svc).held() == []
    # the register not answering: held, not delivered as if they were outside
    real = o.svc.odoo.search_read
    o.svc.odoo.search_read = lambda *a, **k: (_ for _ in ()).throw(ConnectionError("down"))
    try:
        outside.forget()
        people = {bob: o.bob_id}
        outside._reachable[id(o.svc.odoo)] = (time.monotonic(), people)
        assert outside.take_in(o.svc, wrap_from(CAROL, bob)) == "held"
    finally:
        o.svc.odoo.search_read = real
    assert mine(o, 8572) == []


def test_two_wraps_of_one_message_at_once_deliver_it_once(o, monkeypatch):
    import threading

    bob = pk(o.bob)
    rumor = dm_rumor(CAROL, bob)
    one, two = wrap_from(CAROL, bob, rumor), wrap_from(CAROL, bob, rumor)
    assert one["id"] != two["id"]
    inside, go = threading.Event(), threading.Event()
    real = enc.send_people

    def slow(*a, **k):
        inside.set()
        assert go.wait(5)
        return real(*a, **k)

    monkeypatch.setattr(enc, "send_people", slow)
    states: dict[str, str] = {}
    first = threading.Thread(target=lambda: states.update(one=outside.take_in(o.svc, one)))
    first.start()
    assert inside.wait(5)  # the first is being delivered
    states["two"] = outside.take_in(o.svc, two)
    go.set()
    first.join(5)
    assert states == {"one": "delivered", "two": "held"} and len(mine(o, 8572)) == 1
    monkeypatch.setattr(enc, "send_people", real)
    assert outside.retry_held(o.svc) == {"delivered": 0, "held": 0, "gone": 0}  # "twice"
    assert outside.store(o.svc).held() == [] and len(mine(o, 8572)) == 1


def test_held_while_there_is_no_device_list_then_delivered(o):
    bob = pk(o.bob)
    o.svc.relay.events.remove(o.lst)
    wrap = wrap_from(CAROL, bob)
    assert outside.take_in(o.svc, wrap) == "held"
    assert mine(o, 8572) == [] and mine(o, 1059) == []  # never the old way, never in clear
    [(eid, member, raw, _at)] = outside.store(o.svc).held()
    assert eid == wrap["id"] and member == bob and json.loads(raw) == wrap  # as it came
    assert outside.take_in(o.svc, wrap) == "seen"  # the relay shows it again: still one
    assert outside.retry_held(o.svc) == {"delivered": 0, "held": 1, "gone": 0}
    o.svc.relay.events.append(o.lst)
    assert outside.retry_held(o.svc) == {"delivered": 1, "held": 0, "gone": 0}
    assert read_on_the_phone(o, o.bob)["content"] == TEXT
    assert outside.store(o.svc).held() == []
    assert outside.retry_held(o.svc) == {"delivered": 0, "held": 0, "gone": 0}
    assert len(mine(o, 8572)) == 1


def test_held_while_the_signer_or_the_relay_is_down(o):
    bob = pk(o.bob)
    o.keycast.down = True
    w1 = nip04_from(CAROL, bob)
    assert outside.take_in(o.svc, w1) == "held"
    o.keycast.down = False
    o.svc.relay.fail = True
    w2 = wrap_from(DAN, bob, text="second")
    assert outside.take_in(o.svc, w2) == "held"
    o.svc.relay.fail = False
    assert outside.retry_held(o.svc)["delivered"] == 2
    assert {read_on_the_phone(o, o.bob, i)["content"] for i in (0, 1)} == {TEXT, "second"}


def test_a_held_message_is_given_up_after_a_week(o):
    o.svc.relay.events.remove(o.lst)
    assert outside.take_in(o.svc, wrap_from(CAROL, pk(o.bob))) == "held"
    st = outside.store(o.svc)
    st._run("UPDATE held SET at = at - ?", (8 * 86400,))
    assert outside.retry_held(o.svc) == {"delivered": 0, "held": 0, "gone": 1}
    assert st.held() == []


def test_nothing_for_a_member_who_switched_it_off(o):
    outside.set_on(o.svc, o.bob_id, False)
    n = len(o.keycast.rpc)
    assert outside.take_in(o.svc, wrap_from(CAROL, pk(o.bob))) == "ignored"
    assert len(o.keycast.rpc) == n and mine(o, 8572) == []


# ── out ─────────────────────────────────────────────────────────────────────────────────────
def test_an_answer_leaves_as_a_standard_gift_wrap_on_their_inbox_relays(o):
    bob, carol = pk(o.bob), pk(CAROL)
    o.net.events.append(
        sign_event(
            CAROL.secret,
            {
                "kind": 10050,
                "created_at": 50,
                "tags": [["relay", HERS + "/"], ["relay", "wss://10.1.2.3"], ["relay", "ws://x.y"]],
                "content": "",
            },
        )
    )
    rid = send(o, answer(o, o.bob, carol))
    [(url, wrap)] = o.net.of_kind(1059)
    assert url == HERS  # their kind 10050, the private and the plain addresses left out
    assert wrap["tags"] == [["p", carol]] and wrap["pubkey"] not in (bob, pk(BELFRY))
    assert event_id(wrap) == wrap["id"] and verify_signature(wrap)
    now = time.time()
    assert now - 2 * 86400 - 5 <= wrap["created_at"] <= now  # dated at random (NIP-59)
    # Carol's client opens it (an independent reader: mail.unwrap)
    seal = json.loads(
        nip44_decrypt(
            conversation_key(CAROL.secret, bytes.fromhex(wrap["pubkey"])), wrap["content"]
        )
    )
    assert seal["kind"] == 13 and seal["pubkey"] == bob and seal["tags"] == []
    assert event_id(seal) == seal["id"] and verify_signature(seal)  # signed as Bob, by the signer
    sender, rumor = mail.unwrap(CAROL.secret, wrap)
    assert sender == bob and rumor["pubkey"] == bob and rumor["kind"] == 14
    assert rumor["tags"] == [["p", carol]] and rumor["content"] == "see you there"
    assert rumor["id"] == event_id(rumor) and "sig" not in rumor
    # no copy for Bob himself out there: his devices have theirs in format 3
    assert len(o.net.sent) == 1
    # the report his devices read: two ticks
    rep = report_of(o, o.bob, rid)
    assert rep["status"] == "delivered" and rep["code"] == "sent" and rep["relays"] == 1
    assert rep["outside"] == "nip17"


def test_without_a_10050_their_read_relays_then_ours(o):
    carol = pk(CAROL)
    send(o, answer(o, o.bob, carol))
    assert {u for u, _ in o.net.of_kind(1059)} == {R1, R2, R3}  # no list of theirs: ours
    outside.forget()
    o.net.sent.clear()
    o.net.events.append(
        sign_event(
            DAN.secret,
            {
                "kind": 10002,
                "created_at": 50,
                "tags": [
                    ["r", "wss://read.example.org", "read"],
                    ["r", "wss://write.example.org", "write"],
                    ["r", "wss://both.example.org"],
                ],
                "content": "",
            },
        )
    )
    send(o, answer(o, o.bob, pk(DAN), text="hello Dan"))
    assert {u for u, _ in o.net.of_kind(1059)} == {
        "wss://read.example.org",
        "wss://both.example.org",
    }


def test_the_same_answer_is_sent_once(o):
    msg = answer(o, o.bob, pk(CAROL))
    rid = msg["_rid"]
    send(o, dict(msg))
    mail.take_wrap(o.svc, {k: v for k, v in msg.items() if k != "_rid"})  # after a restart
    assert len(o.net.of_kind(1059)) == 3 and len([e for e in mine(o, 7679)]) == 1
    assert report_of(o, o.bob, rid)["code"] == "sent"


def test_an_answer_is_recorded_before_it_leaves_and_never_built_twice(o, monkeypatch):
    later = []
    monkeypatch.setattr(mail, "_later", lambda s, fn: later.append(s))
    st = outside.store(o.svc)
    carol = pk(CAROL)
    # the record exists, "sending", at the moment the event is handed to the relays
    states = []
    real = o.net.publish

    def publish(urls, event, timeout):
        states.append(st.out_get(rid_now[0])["state"])
        return real(urls, event, timeout)

    monkeypatch.setattr(o.net, "publish", publish)
    msg = answer(o, o.bob, carol, text="one")
    rid_now = [msg["_rid"]]
    rid = send(o, dict(msg))
    assert states == ["sending"]
    got = st.out_get(rid)
    assert (got["state"], got["code"], got["accepted"], got["event"]) == ("sent", "sent", 3, None)
    # no relay reached: tried again with the SAME event, not a new wrap
    o.net.down |= {R1, R2, R3}
    seen_events = []
    monkeypatch.setattr(
        o.net, "publish", lambda u, e, t: (seen_events.append(e["id"]), real(u, e, t))[1]
    )
    msg2 = answer(o, o.bob, carol, text="two")
    rid2 = msg2.pop("_rid")
    signed = len(o.keycast.signed)
    mail.take_wrap(o.svc, msg2)
    assert len(later) == 1 and st.out_get(rid2)["state"] == "again"
    built = len(o.keycast.signed) - signed
    o.net.down.clear()
    signed = len(o.keycast.signed)
    mail.take_wrap(o.svc, msg2)
    assert len(seen_events) == 2 and seen_events[0] == seen_events[1]
    assert built >= 1 and len(o.keycast.signed) == signed  # nothing sealed a second time
    assert report_of(o, o.bob, rid2)["code"] == "sent" and st.out_get(rid2)["event"] is None
    # the service stopped between the record and the relays: reported failed, never resent
    msg3 = answer(o, o.bob, carol, text="three")
    rid3 = msg3.pop("_rid")

    def crash(urls, event, timeout):
        raise SystemExit("the service stops here")

    monkeypatch.setattr(o.net, "publish", crash)
    with pytest.raises(SystemExit):
        mail.handle_encrypted(o.svc, msg3)
    assert st.out_get(rid3)["state"] == "sending"
    monkeypatch.setattr(o.net, "publish", real)
    n = len(o.net.sent)
    assert outside.handle_out(o.svc, enc.open_for(o.svc, BELFRY.secret, msg3)) == "timeout"
    rep = report_of(o, o.bob, rid3)
    assert (rep["status"], rep["code"]) == ("failed", "timeout") and len(o.net.sent) == n
    assert st.out_get(rid3)["state"] == "failed"
    # sent, but the report was lost: the same report again, nothing sent again
    msg4 = answer(o, o.bob, carol, text="four")
    rid4 = msg4.pop("_rid")
    reports = []
    real_report = outside._out_report
    monkeypatch.setattr(
        outside, "_out_report", lambda *a: (_ for _ in ()).throw(ConnectionError("relay"))
    )
    with pytest.raises(ConnectionError):
        outside.handle_out(o.svc, enc.open_for(o.svc, BELFRY.secret, msg4))
    assert st.out_get(rid4)["state"] == "sent" and reports == []
    monkeypatch.setattr(outside, "_out_report", real_report)
    n = len(o.net.sent)
    assert outside.handle_out(o.svc, enc.open_for(o.svc, BELFRY.secret, msg4)) == "sent"
    assert len(o.net.sent) == n and report_of(o, o.bob, rid4)["relays"] == 3
    # the same answer handled twice at once: the second waits its turn
    with outside._lock:
        outside._sending.add("f" * 64)
    with pytest.raises(mail.Later):
        outside.handle_out(o.svc, {"id": "f" * 64, "pubkey": pk(o.bob), "kind": 14, "tags": []})


def test_off_means_nothing_at_all(o, tmp_path, monkeypatch):
    """OUTSIDE_MESSAGES off: no report, no store, no status row, no switch kept."""
    from belfry_onboarding import dbcheck

    carol = pk(CAROL)
    o.svc.settings.outside_messages = False
    o.svc.settings.mail_in = False
    outside.forget()
    # a kind 14 with outside-to is nothing special: no report says "off"
    send(o, answer(o, o.bob, carol))
    assert mine(o, 7679) == [] and o.net.sent == []
    assert outside.handle_out(o.svc, {"id": "a" * 64, "pubkey": pk(o.bob)}) == ""
    assert outside.take_in(o.svc, wrap_from(CAROL, pk(o.bob))) == "ignored"
    assert outside.status_rows(o.svc) == []
    # the store is not even made
    o.svc.settings.register_path = str(tmp_path / "fresh" / "register.sqlite")
    monkeypatch.setattr(outside, "_stores", {})
    dbcheck.open_early(o.svc)
    assert outside.take_in(o.svc, wrap_from(CAROL, pk(o.bob))) == "ignored"
    assert not (tmp_path / "fresh" / "outside.sqlite").exists()
    # the switch: read says off, a change is refused and not stored
    with TestClient(create_app(o.svc)) as c:
        r = call(c, o.bob, "/outside-messages", {})
        assert r.status_code == 200
        assert r.json() == {"on": False, "available": False, "relays": [], "address": ""}
        r = call(c, o.bob, "/outside-messages", {"on": False})
        assert r.status_code == 409 and r.json()["error"] == "off"
        assert o.svc.odoo.param(outside._param(o.bob_id), "unset") == "unset"
    assert not (tmp_path / "fresh" / "outside.sqlite").exists()
    o.svc.settings.outside_messages = True
    dbcheck.open_early(o.svc)
    assert (tmp_path / "fresh" / "outside.sqlite").exists()


def test_a_failure_at_start_never_stops_the_service(o, monkeypatch):
    o.svc.settings.relay_url = "ws://relay:8080"

    def broken(svc):
        raise RuntimeError("the settings cannot be read")

    monkeypatch.setattr(outside, "enabled", broken)

    class App:
        class state:
            services = o.svc

    async def run():
        async with outside.running(App):
            return outside._hub

    assert asyncio.run(run()) is None


def test_nip04_is_answered_never_started(o):
    bob, carol = pk(o.bob), pk(CAROL)
    rid = send(o, answer(o, o.bob, carol, mode="nip04"))
    assert report_of(o, o.bob, rid)["code"] == "nip04"
    assert o.net.sent == []
    # Carol wrote with NIP-04 first: now the answer goes as a kind 4
    assert outside.take_in(o.svc, nip04_from(CAROL, bob)) == "delivered"
    rid = send(o, answer(o, o.bob, carol, text="by the old way", mode="nip04"))
    sent = o.net.of_kind(4)
    assert {u for u, _ in sent} == {R1, R2, R3}
    event = sent[0][1]
    assert event["pubkey"] == bob and event["tags"] == [["p", carol]]
    assert event_id(event) == event["id"] and verify_signature(event)
    assert nip04_decrypt(CAROL.secret, bob, event["content"]) == "by the old way"
    rep = report_of(o, o.bob, rid)
    assert rep["code"] == "sent" and rep["outside"] == "nip04" and rep["relays"] == 3


def test_refusals(o, monkeypatch):
    carol = pk(CAROL)

    def code(msg):
        return report_of(o, o.bob, send(o, msg))["code"]

    # to somebody of this belfry (a member, a guest): the usual way
    gus = add_person(o, "gus@example.org", "Gus", tier="guest")
    assert code(answer(o, o.bob, pk(o.ada), text="a")) == "inside"
    assert code(answer(o, o.bob, pk(gus), text="b")) == "inside"
    assert code(answer(o, o.bob, "zz", text="c")) == "invalid"
    assert code(answer(o, o.bob, carol, text="d", mode="telepathy")) == "invalid"
    # more than sixty an hour
    monkeypatch.setattr(outside, "OUT_PER_MEMBER", outside.Limiter(1, 3600))
    assert code(answer(o, o.bob, carol, text="e")) == "sent"
    assert code(answer(o, o.bob, carol, text="f")) == "rate"
    monkeypatch.setattr(outside, "OUT_PER_MEMBER", outside.Limiter(60, 3600))
    # every relay says no
    o.net.refuse |= {R1, R2, R3}
    rep = report_of(o, o.bob, send(o, answer(o, o.bob, carol, text="g")))
    assert rep["status"] == "failed" and rep["code"] == "refused" and rep["relays"] == 0
    o.net.refuse.clear()
    # switched off
    outside.set_on(o.svc, o.bob_id, False)
    assert code(answer(o, o.bob, carol, text="h")) == "off"
    outside.set_on(o.svc, o.bob_id, True)
    # the belfry's relays all taken away (the switch still on): told "off"
    kept = o.svc.settings.outside_relays
    o.svc.settings.outside_relays = "wss://10.0.0.1"
    assert code(answer(o, o.bob, carol, text="i")) == "off"
    o.svc.settings.outside_relays = kept
    # no longer a member (a guest now)
    ids = [
        r["id"] for r in o.svc.odoo.search_read("belfry.pass", [["partner_id", "=", o.bob_id]], [])
    ]
    o.svc.odoo.write("belfry.pass", ids, {"tier": "guest"})
    outside.forget()
    assert code(answer(o, o.bob, carol, text="j")) == "not_member"
    assert len(o.net.of_kind(1059)) == 3  # only "e" ever left


def test_no_relay_reached_is_tried_again_then_reported(o, monkeypatch):
    later = []
    monkeypatch.setattr(mail, "_later", lambda s, fn: later.append(s))
    o.net.down |= {R1, R2, R3}
    msg = answer(o, o.bob, pk(CAROL))
    rid = msg.pop("_rid")
    mail.take_wrap(o.svc, msg)
    assert later == [mail.RETRY_AFTER[0]] and mine(o, 7679) == []
    # an old one: no more waiting
    old = answer(o, o.bob, pk(CAROL), text="old", created_at=int(time.time()) - 21 * 3600)
    assert report_of(o, o.bob, send(o, old))["code"] == "timeout"
    # the signer down: again later, nothing reported
    o.net.down.clear()
    o.keycast.down = True
    outside.forget()
    msg2 = answer(o, o.bob, pk(CAROL), text="later")
    rid2 = msg2.pop("_rid")
    mail.take_wrap(o.svc, msg2)
    assert len(later) == 2 and o.net.sent == []
    o.keycast.down = False
    mail.take_wrap(o.svc, msg2)
    assert report_of(o, o.bob, rid2)["code"] == "sent"
    assert not [e for e in mine(o, 7679) if ["r", rid] in e["tags"]]


def test_a_seal_by_a_key_that_is_not_the_members_device_is_not_sent(o):
    """The checks of a format 3 message to the belfry key are mail's (enc.open_for)."""
    me, belfry = pk(o.bob), pk(BELFRY)
    lst = enc.chain_of(mine(o, 8570), belfry, me)
    thief = PrivateKey()
    rumor = {
        "kind": 14,
        "pubkey": me,
        "created_at": int(time.time()),
        "tags": [["p", belfry], ["outside-to", pk(CAROL)]],
        "content": "not Bob",
    }
    k, K = enc.new_key()
    people = sorted([(belfry, None), (me, enc.current(lst).id)], key=lambda p: p[0])
    kr = enc.key_rumor(pk(thief), k, people, int(time.time()))
    o.svc.relay.events += enc.people_envelopes(thief.secret, kr, [(belfry, [belfry])])
    [msg] = enc.people_message(thief.secret, rumor, K, [belfry], me)
    with pytest.raises(ValueError):
        mail.handle_encrypted(o.svc, msg)
    assert o.net.sent == [] and mine(o, 7679) == []


def test_mail_still_goes_out_the_same_way(o, monkeypatch):
    """A kind 1301 to the belfry key is mail's, as before."""
    sent = []
    monkeypatch.setattr(o.svc.keycast, "pubkey_for_name", lambda n: pk(o.bob))
    monkeypatch.setattr(mail, "active_pubkey", lambda svc, p: True)
    monkeypatch.setattr(mail, "smtp_send", lambda svc, f, r, d: sent.append(r) or (250, "OK"))
    raw = "From: Bob <bob@belfry.test>\r\nTo: x@example.org\r\nSubject: Hi\r\n\r\nHello\r\n"
    msg = answer(
        o,
        o.bob,
        pk(CAROL),
        text=raw,
        kind=1301,
        tags=[
            ["email-id", "m1"],
            ["mail-from", "bob@belfry.test"],
            ["rcpt-to", "x@example.org"],
            ["p", pk(BELFRY)],
        ],
    )
    msg.pop("_rid")
    mail.take_wrap(o.svc, msg)
    assert sent == [["x@example.org"]] and o.net.sent == []


# ── interop ─────────────────────────────────────────────────────────────────────────────────
def test_nip44_is_the_standard_one():
    """The encryption the wraps use, against NIP-44's own vectors."""
    path = Path(__file__).parent / "data" / "nip44.vectors.json"
    valid = json.loads(path.read_text())["v2"]["valid"]
    for v in valid["get_conversation_key"][:20]:
        got = conversation_key(bytes.fromhex(v["sec1"]), bytes.fromhex(v["pub2"]))
        assert got.hex() == v["conversation_key"]
    for v in valid["encrypt_decrypt"]:
        conv = bytes.fromhex(v["conversation_key"])
        assert nip44_encrypt(conv, v["plaintext"], bytes.fromhex(v["nonce"])) == v["payload"]
        assert nip44_decrypt(conv, v["payload"]) == v["plaintext"]


def test_what_this_wraps_this_reads(o):
    """Bob answers Ada's key as if she were outside: the wrap outside.py builds for her is one
    outside.py opens (through the signer, on both sides)."""
    bob, ada = pk(o.bob), pk(o.ada)
    rumor = enc.with_id(
        {"kind": 14, "pubkey": bob, "created_at": 1700000000, "tags": [["p", ada]], "content": TEXT}
    )
    wrap = outside.outside_wrap(o.svc, o.bob_id, bob, ada, rumor)
    sender, mode, inner = outside._open(o.svc, ada, o.ada_id, wrap)
    assert (sender, mode) == (bob, "nip17")
    assert inner["content"] == TEXT and inner["id"] == rumor["id"]
    # from an account of this belfry it is not an outside message (people here are written
    # to the usual way)
    assert outside.take_in(o.svc, wrap) == "dropped:inside"


# ── the other person ────────────────────────────────────────────────────────────────────────
def public(host: str) -> list[str]:
    """The fake DNS: the belfry at one public address, everybody else at another."""
    return ["93.184.216.40"] if host.endswith("belfry.test") else ["93.184.216.34"]


def carols_profile(**more) -> dict:
    meta = {"name": "carol", "display_name": "Carol <b>C.</b>", "about": "Sails. " * 80, **more}
    return sign_event(
        CAROL.secret, {"kind": 0, "created_at": 10, "tags": [], "content": json.dumps(meta)}
    )


def test_an_outside_profile_through_the_belfry(o, monkeypatch):
    carol = pk(CAROL)
    monkeypatch.setattr(linkpreview, "resolve", public)
    asked = []

    def get(url, host, ip, accept, max_bytes, deadline=None):
        asked.append(url)
        if host == "example.org":
            return 200, {}, json.dumps({"names": {"carol": carol}}).encode()
        return 200, {}, json.dumps({"names": {"carol": "d" * 64}}).encode()

    monkeypatch.setattr(linkpreview, "_get", get)
    o.net.events.append(
        carols_profile(picture="https://pics.example.org/c.jpg", nip05="Carol@example.org")
    )
    got = outside.profile(o.svc, carol)
    assert got["pubkey"] == carol and got["name"] == "Carol C."
    assert len(got["about"]) <= 300
    assert got["nip05"] == "carol@example.org"  # their domain confirmed it, asked from here
    # the picture: an address of the belfry's own, never the outside one
    assert got["picture"].startswith("https://belfry.belfry.test/api/v1/link-preview/image/")
    assert "pics.example.org" not in json.dumps(got)
    n = len(o.net.asked)
    assert outside.profile(o.svc, carol) == got and len(o.net.asked) == n  # kept a day
    # a name their domain does not confirm is not shown; a picture at a private name neither
    outside.forget()
    o.net.events[:] = [
        carols_profile(picture="https://printer.local/x.png", nip05="carol@liar.example.net")
    ]
    got = outside.profile(o.svc, carol)
    assert "nip05" not in got and "picture" not in got
    outside.forget()
    o.net.events.clear()
    assert outside.profile(o.svc, carol) is None


def test_lookup_by_address_key_or_npub(o, monkeypatch):
    from belfry_onboarding.nostr import hex_to_npub

    carol = pk(CAROL)
    monkeypatch.setattr(linkpreview, "resolve", public)
    asked = []

    def get(url, host, ip, accept, max_bytes, deadline=None):
        asked.append(url)
        if "name=nobody" in url:
            return 200, {}, b'{"names": {}}'
        if "name=moved" in url:
            return 301, {"location": "https://evil.example.org/"}, b""
        return (
            200,
            {},
            json.dumps(
                {"names": {"carol": carol, "_": carol}, "relays": {carol: [HERS, "wss://10.0.0.9"]}}
            ).encode(),
        )

    monkeypatch.setattr(linkpreview, "_get", get)
    o.net.events.append(carols_profile())
    got = outside.lookup(o.svc, "Carol@Example.org")
    assert got == {
        "pubkey": carol,
        "name": "Carol C.",
        "nip05": "carol@example.org",
        "relays": [HERS],
        "inside": False,
        "about": got["about"],
    }
    assert asked[0] == "https://example.org/.well-known/nostr.json?name=carol"
    assert outside.lookup(o.svc, "example.org")["nip05"] == "example.org"  # the "_" name
    assert outside.lookup(o.svc, carol)["name"] == "Carol C."
    assert outside.lookup(o.svc, hex_to_npub(carol))["pubkey"] == carol
    assert outside.lookup(o.svc, pk(DAN)) == {
        "pubkey": pk(DAN),
        "name": "",
        "nip05": None,
        "relays": [],
        "inside": False,
    }
    assert outside.lookup(o.svc, pk(o.ada))["inside"] is True
    for bad, status, error in (
        ("nobody@example.org", 404, "unknown"),
        ("moved@example.org", 404, "unknown"),  # a redirect is never followed (NIP-05)
        ("npub1qqqq", 422, "invalid"),
        ("carol@", 422, "invalid"),
        ("carol@localhost", 422, "invalid"),
        ("carol@10.0.0.1", 422, "invalid"),
        ("", 422, "invalid"),
        (7, 422, "invalid"),
    ):
        with pytest.raises(outside.ApiError) as exc:
            outside.lookup(o.svc, bad)
        assert (exc.value.status, exc.value.error) == (status, error), bad


def test_a_name_lookup_has_a_deadline_and_a_size(o, monkeypatch):
    carol = pk(CAROL)
    # the reader of the body: a server that drips bytes for ever is cut at the deadline
    clock = iter(range(100))

    def drip():
        while True:
            yield b" "

    with pytest.raises(TimeoutError):
        linkpreview._read(drip(), 64 * 1024, 5.0, clock=lambda: float(next(clock)))
    assert linkpreview._read(iter([b"ab", b"cd"]), 64, None) == b"abcd"
    assert len(linkpreview._read(drip(), 100, None)) == 101  # and never much past the size
    # the lookup hands its deadline on, five seconds from now
    given = {}

    def get(url, host, ip, accept, max_bytes, deadline=None):
        given.update(deadline=deadline, max_bytes=max_bytes)
        return 200, {}, json.dumps({"names": {"carol": carol}}).encode()

    monkeypatch.setattr(linkpreview, "_get", get)
    assert outside.lookup(o.svc, "carol@example.org")["pubkey"] == carol
    assert 0 < given["deadline"] - time.monotonic() <= outside.NIP05_SECONDS
    assert given["max_bytes"] == 64 * 1024

    # too slow: "could not be checked", and the profile's name is simply not confirmed
    def slow(*a, **k):
        raise TimeoutError("too slow")

    monkeypatch.setattr(linkpreview, "_get", slow)
    with pytest.raises(outside.ApiError) as exc:
        outside.lookup(o.svc, "carol@slow.example.org")
    assert (exc.value.status, exc.value.error) == (503, "unreachable")
    # an answer bigger than a name's answer is not read
    monkeypatch.setattr(
        linkpreview,
        "_get",
        lambda *a, **k: (
            200,
            {},
            b'{"names": {"carol": "' + carol.encode() + b'"}}' + b" " * 70000,
        ),
    )
    with pytest.raises(outside.ApiError) as exc:
        outside.lookup(o.svc, "carol@big.example.org")
    assert exc.value.error == "unknown"


def test_an_outside_persons_relays_are_never_the_belfrys_own(o, monkeypatch):
    s = o.svc.settings
    monkeypatch.setattr(s, "also_domains", "old-belfry.example", raising=False)
    monkeypatch.setattr(s, "redirect_domains", "belfry-too.example", raising=False)

    def dns(host):
        if host == "sneaky.example.org":
            return ["93.184.216.40"]  # somebody else's name, the belfry's address
        if host == "both.example.org":
            return ["93.184.216.34", "93.184.216.40"]
        if host == "inside.example.org":
            return ["10.0.0.7"]
        return public(host)

    monkeypatch.setattr(linkpreview, "resolve", dns)
    raw = [
        "wss://relay.belfry.test",
        "wss://belfry.test",
        "wss://chat.belfry.test/x",
        "wss://relay.old-belfry.example",
        "wss://belfry-too.example",
        "wss://sneaky.example.org",
        "wss://both.example.org",
        "wss://inside.example.org",
        HERS,
        7,
    ]
    assert outside._clean_relays(o.svc, raw) == [HERS]
    # so an answer for somebody whose 10050 names only such relays goes to ours
    o.net.events.append(
        sign_event(
            CAROL.secret,
            {
                "kind": 10050,
                "created_at": 5,
                "tags": [
                    ["relay", "wss://sneaky.example.org"],
                    ["relay", "wss://relay.belfry.test"],
                ],
                "content": "",
            },
        )
    )
    send(o, answer(o, o.bob, pk(CAROL)))
    assert {u for u, _ in o.net.of_kind(1059)} == {R1, R2, R3}


def test_lookup_never_asks_a_private_address(o, monkeypatch):
    monkeypatch.setattr(linkpreview, "_get", lambda *a, **k: pytest.fail("must not be asked"))
    for addresses in (["10.0.0.5"], ["127.0.0.1"], ["93.184.216.34", "192.168.1.1"], ["::1"]):
        monkeypatch.setattr(linkpreview, "resolve", lambda host, a=addresses: a)
        with pytest.raises(outside.ApiError) as exc:
            outside.lookup(o.svc, "carol@rebind.example.org")
        assert (exc.value.status, exc.value.error) == (422, "invalid")
    # the belfry's own names neither
    monkeypatch.setattr(linkpreview, "resolve", public)
    with pytest.raises(outside.ApiError) as exc:
        outside.lookup(o.svc, "bob@belfry.test")
    assert exc.value.status == 422


# ── the routes ──────────────────────────────────────────────────────────────────────────────
def test_the_switch_and_the_lookups_over_http(o, monkeypatch):
    carol = pk(CAROL)
    gus = add_person(o, "gus@example.org", "Gus", tier="guest")
    from belfry_onboarding import usernames

    monkeypatch.setattr(usernames, "current", lambda svc, token: "bob")
    monkeypatch.setattr(linkpreview, "resolve", public)
    monkeypatch.setattr(
        linkpreview,
        "_get",
        lambda *a, **k: (200, {}, json.dumps({"names": {"carol": carol}}).encode()),
    )
    o.net.events.append(carols_profile())
    with TestClient(create_app(o.svc)) as c:
        r = call(c, o.bob, "/outside-messages", {})
        assert r.status_code == 200, r.text
        assert r.json() == {
            "on": True,
            "available": True,
            "relays": [R1, R2, R3],
            "address": "bob@belfry.test",
        }
        r = call(c, o.bob, "/outside-messages", {"on": False})
        assert r.json()["on"] is False and r.json()["relays"] == []
        assert pk(o.bob) not in outside.reachable(o.svc)
        assert call(c, o.bob, "/outside-messages", {}).json()["on"] is False
        assert call(c, o.bob, "/outside-messages", {"on": True}).json()["on"] is True
        assert call(c, o.bob, "/outside-messages", {"on": "yes"}).status_code == 422
        # guests and strangers: not theirs
        r = call(c, gus, "/outside-messages", {})
        assert r.status_code == 403 and r.json()["error"] == "guest"
        r = call(c, PrivateKey(), "/outside-lookup", {"address": "carol@example.org"})
        assert r.status_code == 403 and r.json()["error"] == "no_pass"
        assert c.post("/api/outside-lookup", json={}).status_code == 401
        # the lookup and the profile
        r = call(c, o.bob, "/outside-lookup", {"address": "carol@example.org"})
        assert r.status_code == 200 and r.json()["pubkey"] == carol
        r = call(c, o.bob, "/outside-lookup", {"address": "nobody home"})
        assert r.status_code == 422 and r.json()["error"] == "invalid"
        r = call(c, o.bob, f"/outside-profile?pubkey={carol}", method="GET")
        assert r.status_code == 200 and r.json()["name"] == "Carol C."
        r = call(c, o.bob, f"/outside-profile?pubkey={pk(DAN)}", method="GET")
        assert r.status_code == 404 and r.json()["error"] == "unknown"
        r = call(c, o.bob, "/outside-profile?pubkey=xyz", method="GET")
        assert r.status_code == 422
        # too many
        monkeypatch.setattr(outside, "CALLS", outside.Limiter(1, 60))
        assert call(c, o.bob, "/outside-lookup", {"address": carol}).status_code == 200
        r = call(c, o.bob, "/outside-lookup", {"address": carol})
        assert r.status_code == 429 and r.json()["error"] == "too_many"
        # off here
        o.svc.settings.outside_messages = False
        r = call(c, o.ada, "/outside-lookup", {"address": carol})
        assert r.status_code == 503 and r.json()["error"] == "off"
        assert call(c, o.ada, "/outside-messages", {}).json()["available"] is False


def test_the_status_row(o):
    assert outside.status_rows(o.svc) == [
        {"name": "Outside messages", "up": None, "ms": 0, "detail": "off"}
    ]
    o.svc.settings.outside_messages = False
    assert outside.status_rows(o.svc) == []  # a belfry that never turned it on: no row


# ── no clear text kept, none logged ─────────────────────────────────────────────────────────
def test_no_message_text_in_the_store_or_the_logs(o, caplog):
    caplog.set_level(logging.DEBUG)
    bob, carol = pk(o.bob), pk(CAROL)
    assert outside.take_in(o.svc, wrap_from(CAROL, bob)) == "delivered"
    assert outside.take_in(o.svc, nip04_from(CAROL, bob)) == "delivered"
    o.svc.relay.events.remove(o.lst)  # one that waits, kept as it came
    assert outside.take_in(o.svc, wrap_from(DAN, bob, text=TEXT + " again")) == "held"
    assert outside.take_in(o.svc, nip04_from(DAN, bob, TEXT + " and again")) == "held"
    o.svc.relay.events.append(o.lst)
    send(o, answer(o, o.bob, carol, text=TEXT + " indeed"))
    send(o, answer(o, o.bob, carol, text=TEXT + " indeed", mode="nip04", created_at=1))
    outside.publish_round(o.svc)
    st = outside.store(o.svc)
    st._all("PRAGMA wal_checkpoint(FULL)")
    folder = Path(o.svc.settings.register_path).parent
    files = [p for p in folder.iterdir() if p.name.startswith("outside.sqlite")]
    assert files
    for p in files:
        data = p.read_bytes()
        assert TEXT.encode() not in data and b"heron" not in data, p.name
    assert len(st.held()) == 2
    assert "heron" not in caplog.text
    for key in (bob, carol, pk(DAN)):
        assert key not in caplog.text  # a key is named by its first 8 characters only
    # and on the community relay: nothing readable either
    assert "heron" not in json.dumps(o.svc.relay.events)


# ── the hub: sockets to the outside relays ──────────────────────────────────────────────────
class Sock:
    def __init__(self, relay: Relay):
        self.relay = relay
        self.inbox: asyncio.Queue[str] = asyncio.Queue()
        self.subs: dict[str, list[dict]] = {}

    async def __aenter__(self):
        if self.relay.down:
            raise ConnectionError("down")
        self.relay.opened += 1
        self.relay.socks.append(self)
        return self

    async def __aexit__(self, *a):
        if self in self.relay.socks:
            self.relay.socks.remove(self)
        return False

    async def send(self, data: str) -> None:
        msg = json.loads(data)
        r = self.relay
        if msg[0] == "REQ":
            if r.wants_auth:
                self.inbox.put_nowait(json.dumps(["CLOSED", msg[1], "auth-required: who?"]))
                return
            self.subs[msg[1]] = msg[2:]
            r.reqs.append(msg)
            for e in r.events:
                if any(matches(f, e) for f in msg[2:]):
                    self.inbox.put_nowait(json.dumps(["EVENT", msg[1], e]))
            self.inbox.put_nowait(json.dumps(["EOSE", msg[1]]))
        elif msg[0] == "CLOSE":
            self.subs.pop(msg[1], None)
        elif msg[0] == "EVENT":
            if r.silent:
                return
            ok = not r.refuse
            if ok:
                r.events.append(msg[1])
            self.inbox.put_nowait(json.dumps(["OK", msg[1]["id"], ok, "" if ok else "blocked"]))

    async def recv(self) -> str:
        return await self.inbox.get()


def matches(f: dict, e: dict) -> bool:
    return (
        e["kind"] in f.get("kinds", [e["kind"]])
        and e["pubkey"] in f.get("authors", [e["pubkey"]])
        and e["created_at"] >= f.get("since", 0)
        and all(
            any(t[0] == name[1:] and t[1] in values for t in e["tags"])
            for name, values in f.items()
            if name.startswith("#")
        )
    )


class Relay:
    def __init__(self):
        self.down = self.refuse = self.silent = self.wants_auth = False
        self.opened = 0
        self.socks: list[Sock] = []
        self.reqs: list[list] = []
        self.events: list[dict] = []

    def inject(self, event: dict) -> None:
        self.events.append(event)
        for s in self.socks:
            for sub, filters in s.subs.items():
                if any(matches(f, event) for f in filters):
                    s.inbox.put_nowait(json.dumps(["EVENT", sub, event]))


class Wires:
    def __init__(self):
        self.relays: dict[str, Relay] = {}

    def __getitem__(self, url: str) -> Relay:
        return self.relays.setdefault(url, Relay())

    def __call__(self, url: str) -> Sock:
        return Sock(self[url])


async def until(cond, seconds: float = 3.0) -> None:
    end = time.monotonic() + seconds
    while not cond():
        assert time.monotonic() < end, "waited too long"
        await asyncio.sleep(0.01)


def test_the_hub_listens_delivers_once_and_publishes(o):
    bob, ada = pk(o.bob), pk(o.ada)
    wires = Wires()
    wires[R3].down = True

    async def scenario():
        hub = outside.Hub(o.svc, connect=wires, sleep=lambda s: asyncio.sleep(0.01))
        await hub.refresh()
        workers = [asyncio.create_task(hub.work())]
        try:
            await until(lambda: hub.listening()[0] == 2)
            assert hub.listening() == (2, 3)
            # one subscription per relay: gift wraps from two days back, kind 4 from ten minutes
            req = wires[R1].reqs[0]
            now = int(time.time())
            assert req[1] == "belfry-out-0" and req[2]["kinds"] == [1059] and req[3]["kinds"] == [4]
            assert req[2]["#p"] == sorted([ada, bob]) == req[3]["#p"]
            assert now - 2 * 86400 - 700 <= req[2]["since"] <= now - 2 * 86400
            assert now - 700 <= req[3]["since"] <= now - 500
            # the same wrap from two relays: delivered once
            wrap = wrap_from(CAROL, bob)
            wires[R1].inject(wrap)
            wires[R2].inject(wrap)
            await until(lambda: hub.handled >= 1)
            await asyncio.sleep(0.05)
            assert len(mine(o, 8572)) == 1 and hub.handled == 1
            # a member switches off: no longer asked for
            await asyncio.to_thread(outside.set_on, o.svc, o.bob_id, False)
            await hub.refresh()
            assert wires[R1].reqs[-1][2]["#p"] == [ada]
            # ask and tell: our relays over their sockets, any other over one made for it
            net = outside.Bridge(hub)
            wires[HERS].events.append(carols_profile())
            wires[R1].events.append(carols_profile())
            got = await asyncio.to_thread(
                net.fetch, [{"kinds": [0], "authors": [pk(CAROL)]}], None, 1.0
            )
            assert [e["pubkey"] for e in got] == [pk(CAROL)]
            got = await asyncio.to_thread(
                net.fetch, [{"kinds": [0], "authors": [pk(CAROL)]}], [HERS], 1.0
            )
            assert len(got) == 1 and wires[HERS].opened == 1
            # an event whose signature is wrong is not an answer
            forged = {**carols_profile(name="x"), "pubkey": pk(DAN)}
            wires[R1].events[:] = [forged]
            assert await hub.fetch([{"kinds": [0], "authors": [pk(DAN)]}], None, 1.0) == []
            event = wrap_from(o.bob, pk(CAROL))
            wires[R2].refuse = True
            took = await asyncio.to_thread(net.publish, [R1, R2, R3, HERS], event, 0.5)
            assert took == {R1: True, R2: False, R3: None, HERS: True}
            assert event in wires[HERS].events and event in wires[R1].events
            # the status page
            outside._hub = hub
            [row] = outside.status_rows(o.svc)
            assert row["up"] is True
            assert row["detail"] == "listening on 2 of 3 relays for 1 members"
        finally:
            outside._hub = None
            for t in workers:
                t.cancel()
            await hub.stop()

    asyncio.run(scenario())


def test_the_hub_starts_from_where_a_relay_was_last_heard(o):
    wires = Wires()
    st = outside.store(o.svc)
    st.set_mark("heard:" + R1, str(int(time.time()) - 5 * 3600))

    async def scenario():
        hub = outside.Hub(o.svc, connect=wires, sleep=lambda s: asyncio.sleep(0.01))
        await hub.refresh()
        try:
            await until(lambda: hub.listening()[0] == 3)
            now = int(time.time())
            # five hours of silence on R1: its kind 4 from then on; the others from now
            assert abs(wires[R1].reqs[0][3]["since"] - (now - 5 * 3600 - 600)) < 5
            assert abs(wires[R2].reqs[0][3]["since"] - (now - 600)) < 5
            await hub.refresh()  # heard a moment ago: remembered
            assert abs(int(st.mark("heard:" + R2)) - now) < 5
            # a relay that wants AUTH before it serves messages: not listened on, tried again
            wires[R3].wants_auth = True
            for s in list(wires[R3].socks):
                s.inbox.put_nowait("not json")
            await until(lambda: wires[R3].opened >= 3)
            assert hub.listening()[0] == 2
        finally:
            await hub.stop()

    asyncio.run(scenario())
