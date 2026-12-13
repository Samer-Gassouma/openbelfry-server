"""Outside messages (docs/outside-messages.md): any Nostr client writes to a member at their
NIP-05 address, with NIP-17 (kind 14 in a gift wrap) or NIP-04 (kind 4), and gets answers.

The belfry is a proxy, as it is for e-mail (mail.py):

- **Being found.** For every reachable member (an active member whose key the signer holds, the
  switch on) the belfry publishes on ``OUTSIDE_RELAYS`` their kind 0 as it is on the community
  relay, a kind 10050 (NIP-17: where their direct messages go) and a kind 10002 (NIP-65), the two
  lists signed as the member through the signer. nostr.json names the same relays.
- **In.** One connection per outside relay listens for kind 1059 and kind 4 addressed to those
  members. A message is opened once with the member's identity key (the signer: NIP-44 or
  NIP-04), and at once encrypted again in format 3 for the member's devices, the belfry as the
  sender (enc.send_people, exactly as mail in). No clear text is kept: a message that cannot be
  delivered now (no device list yet, the signer or the relay not answering) is held as the
  encrypted event it came as, and opened again later.
- **Out.** A member's app sends its answer as a format 3 message to the belfry key (the way mail
  goes out: mail.handle_encrypted hands it here). The belfry seals it as the member through the
  signer and publishes a standard gift wrap on the other person's relays (their 10050), or a
  kind 4 when the conversation is a NIP-04 one, then tells the member's devices what happened
  with a kind 7679 report (the one mail uses).

Nothing changes between members. Receipts, typing and reactions are not sent outside.

The private key never leaves the signer: every operation with a member's key is a call to it.
Logs carry counts and the first 8 hex characters of a key, never a message's text.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import random
import re
import secrets
import sqlite3
import threading
import time
import urllib.parse
from collections import OrderedDict
from pathlib import Path
from typing import Any

from coincurve import PrivateKey
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from . import enc
from .core import Services, m2o_id
from .events import Limiter
from .holder_invites import ApiError, authenticate
from .nip46check import conversation_key, nip44_encrypt, sign_event
from .sealed import is_key, valid_event

log = logging.getLogger(__name__)

PATH = "/api/outside-messages"
PROFILE_PATH = "/api/outside-profile"
LOOKUP_PATH = "/api/outside-lookup"

PROFILE, NIP04, SEAL, DM, FILE, WRAP = 0, 4, 13, 14, 15, 1059
RELAY_LIST, INBOX_RELAYS, REPORT = 10002, 10050, 7679
NIP17, NIP04_MODE = "nip17", "nip04"

MAX_RELAYS = 8  # of OUTSIDE_RELAYS
MAX_THEIR_RELAYS = 4  # of another person's list a message is sent to
MAX_WRAP = 200_000  # characters of an incoming event's content
IN_PER_SENDER = Limiter(30, 3600)  # per outside key and member
IN_PER_MEMBER = Limiter(200, 3600)  # delivered to one member
OPENS_PER_MEMBER = Limiter(600, 3600)  # events opened with one member's key, junk included
OPENS_PER_HOUR = 6000  # events opened for the whole belfry, then opening pauses
OPENS_ALL = Limiter(OPENS_PER_HOUR, 3600)
PAUSE_SECONDS = 300.0
OUT_PER_MEMBER = Limiter(60, 3600)
CALLS = Limiter(30, 60)  # lookups and profiles per caller
WINDOW = 2 * 86400  # gift wraps are back-dated up to two days (NIP-59)
NIP04_WINDOW = 600
HOLD_FOR = 7 * 86400
HELD_RAW = 64 * 1024  # bytes of one held event; a bigger one is not kept
HELD_PER_MEMBER = (200, 2 * 1024 * 1024)  # rows, bytes
HELD_TOTAL = (5000, 50 * 1024 * 1024)
HELD_PASS = 500  # held events opened again in one pass, the longest waiting first
HELD_QUICK = 3  # tries before a held event is tried less often
HELD_SLOWEST = 1800
SEEN_DAYS = 30  # a delivered message is remembered this long
JUNK_DAYS = 3  # what was dropped for good: as long as a relay could show it again
OUT_DAYS = 30
NIP05_SECONDS = 5.0  # the whole lookup of a name at its domain
NIP05_BYTES = 64 * 1024
OUT_GIVE_UP = 20 * 3600  # an answer no relay could be reached for is reported failed after this
CHUNK = 200  # keys per filter
REFRESH_SECONDS = 60.0
HELD_SECONDS = 120.0
ROUND_SECONDS = 600.0
FIRST_ROUND_SECONDS = 20.0
FETCH_SECONDS = 4.0
PUBLISH_SECONDS = 8.0
REACHABLE_SECONDS = 30.0
TOKEN_SECONDS = 300.0
THEIR_RELAYS_SECONDS = 3600.0
PROFILE_SECONDS = 86400.0
PROFILE_MISS_SECONDS = 3600.0
OFF = "off"
NO_STORE = {"Cache-Control": "no-store"}

CONNECT: Any = None  # tests: a network of fake relays; None = remoteapps.CONNECT (guarded)
NET: Any = None  # the running hub, as plain calls (Bridge); tests put a fake here

_lock = threading.Lock()
_reachable: dict[int, tuple[float, dict[str, int]]] = {}
_tokens: dict[tuple[int, int], tuple[str, str, float]] = {}
_their: OrderedDict[tuple[str, int], tuple[float, list[str]]] = OrderedDict()
_profiles: OrderedDict[str, tuple[float, dict[str, Any] | None]] = OrderedDict()
_flight: set[str] = set()
_rumors: set[str] = set()  # messages being delivered now (by the id of the rumor)
_sending: set[str] = set()  # answers being sent outside now (by the id of the member's rumor)
_paused: list[float] = [0.0]  # opening is paused until this (time.monotonic)
_counts: dict[str, int] = {}
_hub: Hub | None = None


class Drop(Exception):
    """Not a message this belfry delivers (the reason is a fixed word, for the counts)."""


class Hold(Exception):
    """Something this needs did not answer (the signer, the relay, a device list): the encrypted
    event is kept and opened again later."""


def forget() -> None:
    """Tests: nothing remembered from one to the next."""
    with _lock:
        _reachable.clear()
        _tokens.clear()
        _their.clear()
        _profiles.clear()
        _flight.clear()
        _rumors.clear()
        _sending.clear()
        _paused[0] = 0.0
        _counts.clear()
    for limiter in (
        IN_PER_SENDER,
        IN_PER_MEMBER,
        OPENS_PER_MEMBER,
        OPENS_ALL,
        OUT_PER_MEMBER,
        CALLS,
    ):
        limiter._seen.clear()


def _count(what: str) -> None:
    with _lock:
        _counts[what] = _counts.get(what, 0) + 1


def counts() -> dict[str, int]:
    with _lock:
        return dict(_counts)


# ── settings ────────────────────────────────────────────────────────────────────────────────
def relays(settings: Any) -> list[str]:
    """OUTSIDE_RELAYS as kept: ``wss://`` addresses on the public internet, none the belfry's
    own, at most MAX_RELAYS. What is not one is left out."""
    from .remoteapps import UriError, _relay, own_hosts

    own = own_hosts(settings)
    out: list[str] = []
    for raw in re.split(r"[\s,]+", str(getattr(settings, "outside_relays", "") or "")):
        if not raw:
            continue
        try:
            url = _relay(raw)
        except UriError:
            continue
        host = urllib.parse.urlsplit(url).hostname or ""
        if own.under(host) or host in own.relays or url in out:
            continue
        out.append(url)
    return out[:MAX_RELAYS]


def turned_on(settings: Any) -> bool:
    """OUTSIDE_MESSAGES alone: while it is off nothing of this file does anything."""
    return bool(getattr(settings, "outside_messages", False))


def configured(settings: Any) -> bool:
    """What the settings alone say: on, with relays, format 3 and a belfry key."""
    from .homepage import belfry_pubkey

    return bool(
        getattr(settings, "outside_messages", False)
        and getattr(settings, "encrypted_format", 1) == 3
        and belfry_pubkey(settings)
        and relays(settings)
    )


def enabled(svc: Any) -> bool:
    return bool(configured(svc.settings) and svc.relay is not None and _own_register(svc))


def _own_register(svc: Any) -> bool:
    return hasattr(svc.odoo, "params_under") and hasattr(svc.odoo, "set_param")


def document(settings: Any) -> dict[str, Any] | None:
    """belfry.json ``outside``."""
    if not configured(settings):
        return None
    return {"messages": True, "relays": relays(settings)}


# ── the store ───────────────────────────────────────────────────────────────────────────────
class Store:
    """outside.sqlite, next to the register. ``seen``: the ids of events taken (and of the
    messages inside them). ``held``: encrypted events not delivered yet, as they came.
    ``lists``: what was signed for a member (their kind 0, 10050, 10002: public events) and
    ``sent``: which relay has which. ``pairs``: that a NIP-04 conversation exists (a hash).
    ``marks``: the time each relay was last heard. ``out``: each answer sent outside, by the id
    of the member's rumor, written before anything leaves (the encrypted event as it was sent,
    until it is done). No clear text of any message, ever."""

    def __init__(self, path: str):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._lock = threading.Lock()
        with self._lock:
            self._db.executescript(
                """
                CREATE TABLE IF NOT EXISTS seen (id TEXT PRIMARY KEY, at INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS held (
                    id TEXT PRIMARY KEY, member TEXT NOT NULL, raw TEXT NOT NULL,
                    at INTEGER NOT NULL, tries INTEGER NOT NULL DEFAULT 0,
                    size INTEGER NOT NULL DEFAULT 0, due INTEGER NOT NULL DEFAULT 0,
                    who TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS out (
                    rid TEXT PRIMARY KEY, state TEXT NOT NULL, code TEXT NOT NULL DEFAULT '',
                    mode TEXT NOT NULL DEFAULT '', accepted INTEGER NOT NULL DEFAULT 0,
                    event TEXT NOT NULL DEFAULT '', relays TEXT NOT NULL DEFAULT '',
                    at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS lists (
                    pubkey TEXT NOT NULL, kind INTEGER NOT NULL, hash TEXT NOT NULL,
                    event TEXT NOT NULL, partner INTEGER NOT NULL, at INTEGER NOT NULL,
                    PRIMARY KEY (pubkey, kind)
                );
                CREATE TABLE IF NOT EXISTS sent (
                    pubkey TEXT NOT NULL, kind INTEGER NOT NULL, relay TEXT NOT NULL,
                    hash TEXT NOT NULL, at INTEGER NOT NULL,
                    PRIMARY KEY (pubkey, kind, relay)
                );
                CREATE TABLE IF NOT EXISTS pairs (h TEXT PRIMARY KEY, at INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS marks (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                """
            )
            have = {r[1] for r in self._db.execute("PRAGMA table_info(held)")}
            for name, kind in (("size", "INTEGER"), ("due", "INTEGER"), ("who", "TEXT")):
                if name not in have:  # a store from before the limits
                    default = "''" if kind == "TEXT" else "0"
                    self._db.execute(
                        f"ALTER TABLE held ADD COLUMN {name} {kind} NOT NULL DEFAULT {default}"
                    )
            self._db.execute("UPDATE held SET size = length(raw) WHERE size = 0")
            self._db.execute("CREATE INDEX IF NOT EXISTS held_member ON held (member)")

    def _all(self, sql: str, args: tuple = ()) -> list[tuple]:
        with self._lock:
            return self._db.execute(sql, args).fetchall()

    def _run(self, sql: str, args: tuple = ()) -> int:
        with self._lock:
            return self._db.execute(sql, args).rowcount

    def is_seen(self, key: str) -> bool:
        return bool(self._all("SELECT 1 FROM seen WHERE id = ?", (key,)))

    def mark_seen(self, key: str, now: int, days: int = SEEN_DAYS) -> bool:
        """True when KEY was not seen before. Remembered for DAYS (``trim``)."""
        at = now - (SEEN_DAYS - min(days, SEEN_DAYS)) * 86400
        return bool(self._run("INSERT OR IGNORE INTO seen (id, at) VALUES (?, ?)", (key, at)))

    def trim(self, now: int) -> None:
        self._run("DELETE FROM seen WHERE at < ?", (now - SEEN_DAYS * 86400,))
        self._run("DELETE FROM pairs WHERE at < ?", (now - 365 * 86400,))
        self._run("DELETE FROM out WHERE at < ?", (now - OUT_DAYS * 86400,))

    def hold(self, key: str, member: str, raw: str, now: int, who: str = "") -> str:
        """Keep an event that could not be delivered now: ``held``; or not, when it is bigger
        than HELD_RAW (``too_big``) or there is no room left for this member or at all
        (``full``). One that is held already counts a try, and waits longer after HELD_QUICK."""
        size = len(raw.encode())
        with self._lock:
            row = self._db.execute("SELECT tries FROM held WHERE id = ?", (key,)).fetchone()
            if row is not None:
                tries = int(row[0]) + 1
                wait = min(HELD_SLOWEST, max(0, tries - HELD_QUICK + 1) * int(HELD_SECONDS))
                self._db.execute(
                    "UPDATE held SET tries = ?, due = ?, who = CASE WHEN ? = '' THEN who ELSE ? "
                    "END WHERE id = ?",
                    (tries, now + wait, who, who, key),
                )
                return "held"
            if size > HELD_RAW:
                return "too_big"
            n, total = self._db.execute(
                "SELECT COUNT(*), COALESCE(SUM(size), 0) FROM held WHERE member = ?", (member,)
            ).fetchone()
            if n >= HELD_PER_MEMBER[0] or total + size > HELD_PER_MEMBER[1]:
                return "full"
            n, total = self._db.execute(
                "SELECT COUNT(*), COALESCE(SUM(size), 0) FROM held"
            ).fetchone()
            if n >= HELD_TOTAL[0] or total + size > HELD_TOTAL[1]:
                return "full"
            self._db.execute(
                "INSERT INTO held (id, member, raw, at, tries, size, due, who) "
                "VALUES (?, ?, ?, ?, 0, ?, ?, ?)",
                (key, member, raw, now, size, now, who),
            )
            return "held"

    def unhold(self, key: str) -> None:
        self._run("DELETE FROM held WHERE id = ?", (key,))

    def held(self) -> list[tuple[str, str, str, int]]:
        return self._all("SELECT id, member, raw, at FROM held ORDER BY at")  # type: ignore[return-value]

    def held_due(self, now: int, limit: int = HELD_PASS) -> list[tuple[str, str, str, int, str]]:
        """The held events whose turn it is, the one that waited longest for a try first (each
        try moves ``due`` on, so every one gets its turn, not always the oldest)."""
        return self._all(  # type: ignore[return-value]
            "SELECT id, member, raw, at, who FROM held WHERE due <= ? ORDER BY due, at LIMIT ?",
            (now, int(limit)),
        )

    def held_expired(self, before: int) -> int:
        return self._run("DELETE FROM held WHERE at < ?", (before,))

    # answers sent outside
    def out_get(self, rid: str) -> dict[str, Any] | None:
        rows = self._all(
            "SELECT state, code, mode, accepted, event, relays FROM out WHERE rid = ?", (rid,)
        )
        if not rows:
            return None
        state, code, mode, accepted, event, urls = rows[0]
        return {
            "state": state,
            "code": code,
            "mode": mode,
            "accepted": int(accepted),
            "event": json.loads(event) if event else None,
            "relays": json.loads(urls) if urls else [],
        }

    def out_begin(
        self, rid: str, mode: str, event: dict[str, Any], urls: list[str], now: int
    ) -> None:
        """Written before anything is published: from here on the answer is never built again."""
        self._run(
            "INSERT OR REPLACE INTO out (rid, state, code, mode, accepted, event, relays, at) "
            "VALUES (?, 'sending', '', ?, 0, ?, ?, ?)",
            (rid, mode, json.dumps(event, separators=(",", ":")), json.dumps(urls), now),
        )

    def out_state(self, rid: str, state: str) -> None:
        self._run("UPDATE out SET state = ? WHERE rid = ?", (state, rid))

    def out_done(self, rid: str, state: str, code: str, mode: str, accepted: int, now: int) -> None:
        self._run(
            "INSERT INTO out (rid, state, code, mode, accepted, at) VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(rid) DO UPDATE SET state = excluded.state, code = excluded.code, "
            "mode = excluded.mode, accepted = excluded.accepted, event = '', relays = ''",
            (rid, state, code, mode, int(accepted), now),
        )

    def list_of(self, pubkey: str, kind: int) -> tuple[str, dict[str, Any], int] | None:
        rows = self._all(
            "SELECT hash, event, partner FROM lists WHERE pubkey = ? AND kind = ?", (pubkey, kind)
        )
        return (rows[0][0], json.loads(rows[0][1]), int(rows[0][2])) if rows else None

    def put_list(
        self, pubkey: str, kind: int, digest: str, event: dict[str, Any], partner: int, now: int
    ) -> None:
        self._run(
            "INSERT OR REPLACE INTO lists (pubkey, kind, hash, event, partner, at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (pubkey, kind, digest, json.dumps(event, separators=(",", ":")), int(partner), now),
        )

    def lists(self) -> list[tuple[str, int, str, dict[str, Any], int]]:
        rows = self._all("SELECT pubkey, kind, hash, event, partner FROM lists")
        return [(p, int(k), h, json.loads(e), int(n)) for p, k, h, e, n in rows]

    def sent_to(self, pubkey: str, kind: int) -> dict[str, str]:
        rows = self._all(
            "SELECT relay, hash FROM sent WHERE pubkey = ? AND kind = ?", (pubkey, kind)
        )
        return {r: h for r, h in rows}

    def mark_sent(self, pubkey: str, kind: int, relay: str, digest: str, now: int) -> None:
        self._run(
            "INSERT OR REPLACE INTO sent (pubkey, kind, relay, hash, at) VALUES (?, ?, ?, ?, ?)",
            (pubkey, kind, relay, digest, now),
        )

    def pair(self, h: str, now: int) -> None:
        self._run("INSERT OR REPLACE INTO pairs (h, at) VALUES (?, ?)", (h, now))

    def has_pair(self, h: str) -> bool:
        return bool(self._all("SELECT 1 FROM pairs WHERE h = ?", (h,)))

    def mark(self, key: str, default: str = "") -> str:
        rows = self._all("SELECT value FROM marks WHERE key = ?", (key,))
        return rows[0][0] if rows else default

    def set_mark(self, key: str, value: str) -> None:
        self._run("INSERT OR REPLACE INTO marks (key, value) VALUES (?, ?)", (key, value))


_stores: dict[str, Store] = {}
_stores_lock = threading.Lock()


def store(svc: Any) -> Store:
    """The one connection of this process to outside.sqlite (opened at start by dbcheck)."""
    path = str(Path(svc.settings.register_path).with_name("outside.sqlite"))
    with _stores_lock:
        if path not in _stores:
            _stores[path] = Store(path)
        return _stores[path]


def _pair(member: str, other: str) -> str:
    return hashlib.sha256(f"belfry:outside:nip04:{member}:{other}".encode()).hexdigest()


def _from(member: str, sender: str) -> str:
    """Who wrote to whom, as the counts and the held rows keep it: a hash, never the two keys."""
    return hashlib.sha256(f"belfry:outside:from:{member}:{sender}".encode()).hexdigest()


# ── who is reachable ────────────────────────────────────────────────────────────────────────
def _param(partner: int) -> str:
    return f"belfry.outside.{int(partner)}"


def is_on(svc: Any, partner: int) -> bool:
    """The person's own switch (Me › Privacy); on unless they turned it off."""
    return svc.odoo.param(_param(partner), "1") != "0"


def set_on(svc: Any, partner: int, on: bool) -> None:
    svc.odoo.set_param(_param(partner), "1" if on else "0")
    with _lock:
        _reachable.clear()


def members(svc: Any) -> dict[str, int]:
    """Key → contact of every member who could be reachable, whatever their switch: an active
    pass that is not a guest's or an agent's, the key held by the signer (not their own)."""
    rows = svc.odoo.search_read(
        "belfry.pass",
        [["state", "=", "active"], ["keycast_pubkey", "!=", False]],
        ["keycast_pubkey", "tier", "partner_id"],
    )
    found: dict[str, int] = {}
    for r in rows:
        key, partner = r.get("keycast_pubkey"), m2o_id(r.get("partner_id"))
        if is_key(key) and partner and r.get("tier") not in ("guest", "agent"):
            found.setdefault(str(key), int(partner))
    if not found:
        return {}
    own_key = {
        int(p["id"])
        for p in svc.odoo.read("res.partner", sorted(set(found.values())), ["belfry_key_custody"])
        if p.get("belfry_key_custody") == "self"
    }
    services = enc.service_keys(svc)
    return {k: p for k, p in found.items() if p not in own_key and k not in services}


def reachable(svc: Any, fresh: bool = False) -> dict[str, int]:
    """Key → contact of the members outside messages reach now. Read again every
    REACHABLE_SECONDS; nobody when the feature is off here."""
    if not enabled(svc):
        return {}
    now = time.monotonic()
    with _lock:
        got = _reachable.get(id(svc.odoo))
    if got and not fresh and now - got[0] < REACHABLE_SECONDS:
        return got[1]
    found = {k: p for k, p in members(svc).items() if is_on(svc, p)}
    with _lock:
        _reachable[id(svc.odoo)] = (now, found)
    return found


def name_relays(svc: Any, pubkey: str) -> list[str]:
    """nostr.json ``relays`` for PUBKEY: the outside relays when the member is reachable."""
    try:
        return relays(svc.settings) if pubkey in reachable(svc) else []
    except Exception as exc:  # noqa: BLE001 — the name answers without relays
        log.info("outside: reachable not read: %s", type(exc).__name__)
        return []


def _token(svc: Any, partner: int, pubkey: str) -> str:
    """The signer's token to act as the member. Drop ``own_key`` when the signer does not hold
    this key; Hold when it does not answer."""
    from . import community

    key = (id(svc.odoo), int(partner))
    with _lock:
        got = _tokens.get(key)
    if got and got[0] == pubkey and time.monotonic() - got[2] < TOKEN_SECONDS:
        return got[1]
    try:
        found = community.member_token(svc, partner)
    except Exception as exc:  # noqa: BLE001
        raise Hold(f"signer: {type(exc).__name__}") from exc
    if found is None or found[0] != pubkey:
        raise Drop("own_key")
    with _lock:
        if len(_tokens) > 5000:
            _tokens.clear()
        _tokens[key] = (found[0], found[1], time.monotonic())
    return found[1]


def _forget_token(svc: Any, partner: int) -> None:
    with _lock:
        _tokens.pop((id(svc.odoo), int(partner)), None)


def _signer(svc: Any, partner: int, pubkey: str, method: str, *args: Any) -> Any:
    """One call of the signer as the member. RuntimeError: the signer refused (a text that does
    not open); Hold: it did not answer."""
    token = _token(svc, partner, pubkey)
    try:
        return getattr(svc.keycast, method)(token, *args)
    except RuntimeError:
        raise
    except Exception as exc:  # noqa: BLE001 — named by its type only
        _forget_token(svc, partner)
        raise Hold(f"signer {method}: {type(exc).__name__}") from exc


# ── in: an event from an outside relay ──────────────────────────────────────────────────────
def _tags(event: dict[str, Any], name: str) -> list[str]:
    return [t[1] for t in event.get("tags", []) if len(t) > 1 and t[0] == name]


def _carried(tags: list[Any]) -> list[list[str]]:
    """The tags of the original that travel on: what it answers, and a subject."""
    out: list[list[str]] = []
    for t in tags:
        if not (isinstance(t, list) and len(t) > 1 and all(isinstance(v, str) for v in t)):
            continue
        if t[0] in ("e", "q") and is_key(t[1]) and len(out) < 8:
            out.append([t[0], t[1], *[v[:200] for v in t[2:4]]])
        elif t[0] == "subject" and len(out) < 8:
            out.append(["subject", t[1][:300]])
    return out


def _open(
    svc: Any, member: str, partner: int, event: dict[str, Any]
) -> tuple[str, str, dict[str, Any]]:
    """(the sender's key, nip17 | nip04, the message as a rumor's fields) of EVENT, opened with
    MEMBER's key in the signer. Drop: not a direct message for this member alone."""
    if event["kind"] == NIP04:
        sender = event["pubkey"]
        try:
            text = _signer(svc, partner, member, "nip04_decrypt", sender, event["content"])
        except RuntimeError as exc:
            raise Drop("unreadable") from exc
        inner = {
            "id": event["id"],
            "created_at": event["created_at"],
            "content": text,
            "tags": event["tags"],
        }
        return sender, NIP04_MODE, inner
    try:
        seal = json.loads(
            _signer(svc, partner, member, "nip44_decrypt", event["pubkey"], event["content"])
        )
    except (RuntimeError, ValueError) as exc:
        raise Drop("unreadable") from exc
    if not valid_event(seal) or seal["kind"] != SEAL:
        raise Drop("bad_seal")
    try:
        rumor = json.loads(
            _signer(svc, partner, member, "nip44_decrypt", seal["pubkey"], seal["content"])
        )
    except (RuntimeError, ValueError) as exc:
        raise Drop("unreadable") from exc
    try:
        rumor = enc.with_id(rumor)  # the id is always computed, never taken as given
    except ValueError as exc:
        raise Drop("bad_rumor") from exc
    if rumor["pubkey"] != seal["pubkey"]:
        raise Drop("impersonation")  # NIP-17: the seal's signer is the author
    if rumor["kind"] != DM:
        raise Drop("file" if rumor["kind"] == FILE else "kind")
    if set(_tags(rumor, "p")) != {member}:
        raise Drop("group")  # a chat of several people, or a copy of somebody's own message
    return rumor["pubkey"], NIP17, rumor


def delivered_rumor(
    belfry: str, member: str, sender: str, mode: str, inner: dict[str, Any], now: int
) -> dict[str, Any]:
    """What the member's devices get (docs/outside-messages.md §3): a kind 14 from the belfry
    key, the outside person named in ``outside-from``."""
    return {
        "kind": DM,
        "pubkey": belfry,
        # never later than the copy that carries it (docs/encrypted.md §21)
        "created_at": max(0, min(int(inner["created_at"]), now)),
        "tags": [
            ["p", member],
            ["outside", mode],
            ["outside-from", sender],
            ["outside-id", inner["id"]],
            *_carried(inner.get("tags") or []),
        ],
        "content": inner["content"],
    }


def take_in(svc: Any, event: Any, again: bool = False, who: str = "") -> str:
    """One kind 1059 or kind 4 from an outside relay. What became of it: ``delivered``,
    ``held`` (kept encrypted: something did not answer), ``waiting`` (kept encrypted: a limit;
    opened at a later pass), ``seen``, ``ignored`` (not for a reachable member), or
    ``dropped:<why>``. AGAIN: a held event at its next try (WHO: its sender's count, when a
    try before learned it)."""
    if not valid_event(event) or event["kind"] not in (WRAP, NIP04):
        return "ignored"
    if not turned_on(svc.settings):
        return "ignored"
    eid = event["id"]
    with _lock:
        if eid in _flight:
            return "seen"
        _flight.add(eid)
    try:
        state = _take_in(svc, event, again, who)
    finally:
        with _lock:
            _flight.discard(eid)
    _count("in:" + state)
    return state


def _opening_paused() -> bool:
    """The whole belfry's ceiling of opens an hour: once it is reached nothing is opened for
    PAUSE_SECONDS (said once, with the count). Counts this open when it may go on."""
    now = time.monotonic()
    with _lock:
        if now < _paused[0]:
            return True
    if OPENS_ALL.allow("all"):
        return False
    with _lock:
        if now < _paused[0]:
            return True
        _paused[0] = now + PAUSE_SECONDS
    log.warning(
        "outside: %d events opened within the hour: opening paused for %d minutes",
        OPENS_PER_HOUR,
        int(PAUSE_SECONDS // 60),
    )
    return True


def _take_in(svc: Any, event: dict[str, Any], again: bool, who: str = "") -> str:
    st, eid, now = store(svc), event["id"], int(time.time())
    if not again and st.is_seen(eid):
        return "seen"
    ps = _tags(event, "p")
    people = reachable(svc)
    if len(ps) != 1 or ps[0] not in people:
        if again:
            st.unhold(eid)  # no longer a member, or switched off: nothing is kept for them
        return "ignored"
    member, partner = ps[0], people[ps[0]]

    def dropped(why: str) -> str:
        """For good. Remembered only as long as a relay could show it again (JUNK_DAYS): what
        was delivered is remembered by its message (``r:``) for SEEN_DAYS."""
        st.mark_seen(eid, now, JUNK_DAYS)
        st.unhold(eid)
        return "dropped:" + why

    def kept(sender_count: str = "") -> str:
        return st.hold(eid, member, json.dumps(event, separators=(",", ":")), now, sender_count)

    def held(exc: Exception) -> str:
        got = kept()
        if got != "held":
            # no room, or too big to keep: not remembered either, so a relay that shows it
            # again (at the next connection) gets it another chance
            st.unhold(eid)
            return "dropped:held_" + got
        st.mark_seen(eid, now)
        log.info("outside: a message for %s… held (%s)", member[:8], exc)
        return "held"

    def waiting(sender_count: str = "") -> str:
        """A limit was reached: never marked seen, kept (while there is room) for a later
        pass. No room: dropped and counted; a relay may show it again."""
        if kept(sender_count) != "held":
            return "dropped:rate"
        return "waiting"

    if not isinstance(event["content"], str) or len(event["content"]) > MAX_WRAP:
        return dropped("too_big")
    if who and IN_PER_SENDER.full(who):
        return waiting()  # its sender is still over their count: not opened for nothing
    if OPENS_PER_MEMBER.full(member) or _opening_paused():
        return waiting()
    OPENS_PER_MEMBER.allow(member)
    try:
        sender, mode, inner = _open(svc, member, partner, event)
    except Drop as exc:
        return dropped(str(exc))
    except Hold as exc:
        return held(exc)
    if sender == member:
        return dropped("own")
    try:
        from . import whois

        known = sender in whois.kinds(svc) or sender in enc.service_keys(svc)
    except Exception as exc:  # noqa: BLE001 — the register: again later
        return held(Hold(type(exc).__name__))
    if known:
        # an account of this belfry (a member, a guest, an agent) writing through a public
        # relay: people here are written to the usual way, and guests have no direct messages
        return dropped("inside")
    rumor_id = inner["id"]
    if not is_key(rumor_id):
        return dropped("twice")
    with _lock:
        busy = rumor_id in _rumors
        if not busy:
            _rumors.add(rumor_id)
    if busy:
        # the same message in another wrap, being delivered this moment: this copy waits and
        # finds it delivered (dropped as "twice") or delivers it at its own turn
        del inner
        return held(Hold("the same message is being delivered"))
    try:
        if st.is_seen("r:" + rumor_id):
            return dropped("twice")  # the same message in another wrap, or from another relay
        secret = enc.belfry_secret(svc)
        if secret is None:
            return held(Hold("no belfry key"))
        rumor = delivered_rumor(enc.pubkey_of(secret), member, sender, mode, inner, now)
        del inner
        if len(enc.rumor_json(enc.with_id(rumor)).encode()) > enc.MAX_RUMOR:
            return dropped("too_big")
        count = _from(member, sender)
        if IN_PER_SENDER.full(count) or IN_PER_MEMBER.full(member):
            return waiting(count)
        try:
            sent = enc.send_people(svc, secret, rumor, [member])
        except enc.Held as exc:
            return held(exc)
        except Exception as exc:  # noqa: BLE001 — the community relay: again later
            return held(Hold(type(exc).__name__))
        finally:
            del rumor
        IN_PER_SENDER.allow(count)
        IN_PER_MEMBER.allow(member)
        st.mark_seen(eid, now)
        st.mark_seen("r:" + rumor_id, now)
        if mode == NIP04_MODE:
            st.pair(_pair(member, sender), now)
        st.unhold(eid)
    finally:
        with _lock:
            _rumors.discard(rumor_id)
    from . import push

    for m in sent.messages:
        push.announce(svc, m)
    log.info("outside: a %s message for %s… from %s… delivered", mode, member[:8], sender[:8])
    return "delivered"


def retry_held(svc: Any) -> dict[str, int]:
    """The held events whose turn it is, opened again (HELD_PASS a pass, the one that waited
    longest for a try first); one held longer than HOLD_FOR is given up (counted)."""
    st, now, out = store(svc), int(time.time()), {"delivered": 0, "held": 0, "gone": 0}
    out["gone"] = st.held_expired(now - HOLD_FOR)
    for eid, _member, raw, _at, who in st.held_due(now):
        try:
            state = take_in(svc, json.loads(raw), again=True, who=who)
        except Exception as exc:  # noqa: BLE001 — the next one still counts
            log.warning("outside: a held message failed: %s", type(exc).__name__)
            with contextlib.suppress(Exception):
                st.hold(eid, _member, raw, now)  # its turn comes again later
            continue
        if state == "waiting":
            state = "held"
        if state in out:
            out[state] += 1
    if out["gone"]:
        log.warning("outside: %d held message(s) given up after 7 days", out["gone"])
    st.trim(now)
    return out


# ── being found: kind 0, 10050 and 10002 on the outside relays ──────────────────────────────
def _lists_hash(urls: list[str]) -> str:
    return hashlib.sha256(("on:" + " ".join(urls)).encode()).hexdigest()


def _list_events(urls: list[str], pubkey: str, now: int) -> dict[int, dict[str, Any]]:
    return {
        INBOX_RELAYS: {
            "pubkey": pubkey,
            "kind": INBOX_RELAYS,
            "created_at": now,
            "tags": [["relay", u] for u in urls],
            "content": "",
        },
        RELAY_LIST: {
            "pubkey": pubkey,
            "kind": RELAY_LIST,
            "created_at": now,
            "tags": [["r", u] for u in urls],
            "content": "",
        },
    }


def _signed_as(svc: Any, partner: int, pubkey: str, event: dict[str, Any]) -> dict[str, Any]:
    try:
        done = _signer(svc, partner, pubkey, "sign_event", event)
    except RuntimeError as exc:
        raise Hold("the signer refused to sign") from exc
    if not valid_event(done) or done["pubkey"] != pubkey or done["kind"] != event["kind"]:
        raise Hold("the signer signed something else")
    return done


def _profiles_of(svc: Any, keys: list[str]) -> dict[str, dict[str, Any]]:
    """The newest kind 0 of each of KEYS on the community relay, as signed by its author."""
    from . import community

    out: dict[str, dict[str, Any]] = {}
    for i in range(0, len(keys), CHUNK):
        for e in community.query(svc, [{"kinds": [PROFILE], "authors": keys[i : i + CHUNK]}]):
            if not valid_event(e) or e["kind"] != PROFILE:
                continue
            if e["pubkey"] not in out or e["created_at"] > out[e["pubkey"]]["created_at"]:
                out[e["pubkey"]] = e
    return out


def publish_round(svc: Any, net: Any = None) -> dict[str, int]:
    """Bring the outside relays up to date: each reachable member's profile and relay lists,
    and empty lists for whoever is no longer reachable. What a relay has is remembered
    (``sent``), so nothing is sent twice; what a relay did not take is tried at the next round."""
    net = net or NET
    out = {"signed": 0, "published": 0, "failed": 0}
    if net is None or not _own_register(svc):
        return out
    st, now = store(svc), int(time.time())
    urls = relays(svc.settings)
    people = reachable(svc, fresh=True)
    wanted = _lists_hash(urls)
    try:
        profiles = _profiles_of(svc, sorted(people)) if people else {}
    except Exception as exc:  # noqa: BLE001 — the lists still go
        log.info("outside: profiles not read: %s", type(exc).__name__)
        profiles = {}
    for pubkey, partner in people.items():
        p = profiles.get(pubkey)
        if p is not None and (st.list_of(pubkey, PROFILE) or ("",))[0] != p["id"]:
            st.put_list(pubkey, PROFILE, p["id"], p, partner, now)
        for kind, event in _list_events(urls, pubkey, now).items():
            if (st.list_of(pubkey, kind) or ("",))[0] == wanted:
                continue
            try:
                st.put_list(
                    pubkey, kind, wanted, _signed_as(svc, partner, pubkey, event), partner, now
                )
                out["signed"] += 1
            except (Hold, Drop) as exc:
                log.info("outside: lists of %s… not signed (%s)", pubkey[:8], exc)
    # switched off, or no longer a member: empty lists (the profile stays where it is)
    for pubkey, kind, digest, _event, partner in st.lists():
        if pubkey in people or kind == PROFILE or digest == OFF:
            continue
        empty = {"pubkey": pubkey, "kind": kind, "created_at": now, "tags": [], "content": ""}
        try:
            st.put_list(pubkey, kind, OFF, _signed_as(svc, partner, pubkey, empty), partner, now)
            out["signed"] += 1
        except (Hold, Drop) as exc:
            log.info("outside: empty lists of %s… not signed (%s)", pubkey[:8], exc)
    everywhere = set(urls)
    for pubkey, kind, digest, event, _partner in st.lists():
        if pubkey not in people and (kind == PROFILE or digest != OFF):
            continue  # a profile is never sent for somebody who is not reachable
        has = st.sent_to(pubkey, kind)
        # an empty list goes to every relay that ever got the full one, these relays or older
        targets = everywhere | set(has) if digest == OFF else everywhere
        missing = sorted(u for u in targets if has.get(u) != digest)
        if not missing:
            continue
        try:
            took = net.publish(missing, event, PUBLISH_SECONDS)
        except Exception as exc:  # noqa: BLE001
            log.info("outside: publishing failed: %s", type(exc).__name__)
            took = {}
        for u in missing:
            if took.get(u) is True:
                st.mark_sent(pubkey, kind, u, digest, now)
                out["published"] += 1
            else:
                out["failed"] += 1
    return out


# ── the other person's relays and profile ───────────────────────────────────────────────────
def _points_here(svc: Any, host: str) -> bool:
    """HOST is a name of somebody else's that answers at one of the belfry's own public
    addresses (or at none that is public): never a relay of an outside person."""
    from . import linkpreview

    try:
        found = linkpreview.resolve(host)
    except OSError:
        return False  # no such name: the connection (which checks again) simply fails
    mine = linkpreview.own_ips(svc)
    return any(a in mine or not linkpreview._public_ip(a) for a in found)


def _clean_relays(svc: Any, raw: list[str]) -> list[str]:
    """Another person's relays as the belfry uses them: public ``wss://`` names, none of the
    belfry's own hosts under any of its domains, none that answers at the belfry's own
    addresses; at most MAX_THEIR_RELAYS."""
    from .remoteapps import UriError, _relay, own_hosts

    own = own_hosts(svc.settings)
    mine = own.api | own.relays | own.blossom
    out: list[str] = []
    for r in raw[:20]:
        if len(out) >= MAX_THEIR_RELAYS:
            break
        if not isinstance(r, str):
            continue
        try:
            url = _relay(r)
        except UriError:
            continue
        host = urllib.parse.urlsplit(url).hostname or ""
        if own.under(host) or host in mine or url in out or _points_here(svc, host):
            continue
        out.append(url)
    return out


def _newest(events: list[dict[str, Any]], pubkey: str, kind: int) -> dict[str, Any] | None:
    mine = [e for e in events if valid_event(e) and e["pubkey"] == pubkey and e["kind"] == kind]
    return max(mine, key=lambda e: e["created_at"]) if mine else None


def their_relays(svc: Any, pubkey: str, mode: str, net: Any) -> list[str]:
    """Where a message for the outside key PUBKEY goes. NIP-17: their kind 10050; without one,
    the relays they read on (10002); without those, ours. NIP-04: the relays they read on, else
    ours. Kept for an hour."""
    key = (pubkey, 17 if mode == NIP17 else 4)
    with _lock:
        got = _their.get(key)
    if got and time.monotonic() - got[0] < THEIR_RELAYS_SECONDS:
        return got[1]
    ours = relays(svc.settings)
    events = net.fetch(
        [{"kinds": [INBOX_RELAYS, RELAY_LIST], "authors": [pubkey]}], None, FETCH_SECONDS
    )
    found: list[str] = []
    inbox = _newest(events, pubkey, INBOX_RELAYS)
    if mode == NIP17 and inbox is not None:
        found = _clean_relays(svc, _tags(inbox, "relay"))
    if not found:
        nip65 = _newest(events, pubkey, RELAY_LIST)
        if nip65 is not None:
            reads = [
                t[1]
                for t in nip65["tags"]
                if len(t) > 1 and t[0] == "r" and (len(t) < 3 or t[2] in ("", "read"))
            ]
            found = _clean_relays(svc, reads)
    found = found or ours
    with _lock:
        _their[key] = (time.monotonic(), found)
        while len(_their) > 2000:
            _their.popitem(last=False)
    return found


def _nip05(svc: Any, name: str, domain: str) -> tuple[str, list[str]] | None:
    """(the key, its relays) that ``name@domain`` names, asked of that domain from here (the
    name looked up first, only a public address, no redirect followed: NIP-05); None when it
    names nobody. Raises linkpreview.Refused for an address the belfry does not ask, and
    TimeoutError when the answer is not whole within NIP05_SECONDS."""
    from . import linkpreview

    url = f"https://{domain}/.well-known/nostr.json?name={urllib.parse.quote(name)}"
    deadline = time.monotonic() + NIP05_SECONDS  # the whole exchange, however the bytes come
    url, host = linkpreview.check_url(svc, url)
    ip = linkpreview.address_of(svc, host)
    status, _headers, body = linkpreview._get(
        url, host, ip, "application/json", NIP05_BYTES, deadline=deadline
    )
    if status != 200:
        return None
    if len(body) > NIP05_BYTES:
        return None  # more than a name's answer is: not read
    try:
        doc = json.loads(body)
        names = {str(k).lower(): v for k, v in (doc.get("names") or {}).items()}
        pubkey = names.get(name.lower())
        listed = (doc.get("relays") or {}).get(pubkey) or []
    except (ValueError, AttributeError, TypeError):
        return None
    if not is_key(pubkey):
        return None
    return pubkey, [r for r in listed if isinstance(r, str)][:10] if isinstance(
        listed, list
    ) else []


NAME = re.compile(r"^[a-z0-9._-]{1,64}$")
DOMAIN = re.compile(r"^(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")


def _split_address(text: str) -> tuple[str, str] | None:
    """(name, domain) of ``name@domain`` or of a bare ``domain`` (its ``_`` name)."""
    text = text.strip().lower()
    name, at, domain = text.rpartition("@")
    if not at:
        name = "_"
    if not NAME.match(name) or not DOMAIN.match(domain):
        return None
    return name, domain


def profile(svc: Any, pubkey: str, net: Any = None) -> dict[str, Any] | None:
    """What the apps show of an outside person: their kind 0 read on the outside relays, the
    picture through the belfry (never fetched by a device), the NIP-05 name only when their
    domain confirms it. None: no profile found. Kept a day (an hour for none)."""
    from . import linkpreview

    net = net or NET
    with _lock:
        got = _profiles.get(pubkey)
    if got and time.monotonic() - got[0] < (PROFILE_SECONDS if got[1] else PROFILE_MISS_SECONDS):
        return got[1]
    if net is None:
        raise Hold("not listening")
    event = _newest(
        net.fetch([{"kinds": [PROFILE], "authors": [pubkey]}], None, FETCH_SECONDS),
        pubkey,
        PROFILE,
    )
    out: dict[str, Any] | None = None
    if event is not None:
        try:
            meta = json.loads(event["content"])
        except ValueError:
            meta = None
        if isinstance(meta, dict):
            out = {
                "pubkey": pubkey,
                "name": linkpreview.clean(meta.get("display_name"), 100)
                or linkpreview.clean(meta.get("name"), 100)
                or "",
                "about": linkpreview.clean(meta.get("about"), 300) or "",
            }
            picture = meta.get("picture")
            try:
                clean, _host = linkpreview.check_url(svc, picture)
                digest = linkpreview.image_hash(svc, clean)
                linkpreview._note_image(svc, digest, clean)
                out["picture"] = f"{linkpreview.api_base(svc)}/link-preview/image/{digest}"
            except linkpreview.Refused:
                pass
            claimed = meta.get("nip05")
            parts = _split_address(claimed) if isinstance(claimed, str) else None
            if parts:
                try:
                    found = _nip05(svc, *parts)
                except Exception:  # noqa: BLE001 — not confirmed: not shown
                    found = None
                if found and found[0] == pubkey:
                    out["nip05"] = parts[1] if parts[0] == "_" else f"{parts[0]}@{parts[1]}"
    with _lock:
        _profiles[pubkey] = (time.monotonic(), out)
        while len(_profiles) > 2000:
            _profiles.popitem(last=False)
    return out


def lookup(svc: Any, address: Any, net: Any = None) -> dict[str, Any]:
    """Who ``name@domain``, a bare ``domain``, an ``npub1…`` or a hex key is: ``{pubkey, name,
    nip05, relays, inside}``. ApiError 422 ``invalid``, 404 ``unknown``, 503."""
    from . import linkpreview, whois
    from .nostr import bech32_decode

    if not isinstance(address, str) or not address.strip() or len(address) > 320:
        raise ApiError(422, "invalid", "address: name@domain, a domain, or a public key.")
    text = address.strip().lower()
    confirmed, hinted = None, []
    if is_key(text):
        pubkey = text
    elif text.startswith("npub1"):
        try:
            hrp, raw = bech32_decode(text)
        except ValueError as exc:
            raise ApiError(422, "invalid", "That is not a public key.") from exc
        if hrp != "npub" or len(raw) != 32:
            raise ApiError(422, "invalid", "That is not a public key.")
        pubkey = raw.hex()
    else:
        parts = _split_address(text)
        if parts is None:
            raise ApiError(422, "invalid", "address: name@domain, a domain, or a public key.")
        try:
            found = _nip05(svc, *parts)
        except linkpreview.Refused as exc:
            raise ApiError(422, "invalid", "That address cannot be asked from here.") from exc
        except Exception as exc:  # noqa: BLE001 — their server did not answer
            raise ApiError(
                503, "unreachable", "That address could not be checked just now. Try again."
            ) from exc
        if found is None:
            raise ApiError(404, "unknown", "Nobody is called that there.")
        pubkey, hinted = found
        confirmed = parts[1] if parts[0] == "_" else f"{parts[0]}@{parts[1]}"
    inside = pubkey in whois.kinds(svc) or pubkey in enc.service_keys(svc)
    out: dict[str, Any] = {
        "pubkey": pubkey,
        "name": "",
        "nip05": confirmed,
        "relays": _clean_relays(svc, hinted),
        "inside": inside,
    }
    if inside:
        return out
    try:
        found_profile = profile(svc, pubkey, net)
    except Exception:  # noqa: BLE001 — the key is known; its profile is a courtesy
        found_profile = None
    if found_profile:
        out["name"] = found_profile["name"]
        for k in ("picture", "about"):
            if found_profile.get(k):
                out[k] = found_profile[k]
        out["nip05"] = confirmed or found_profile.get("nip05")
    return out


# ── out: a member's answer ──────────────────────────────────────────────────────────────────
def is_out(rumor: dict[str, Any]) -> bool:
    """A member's message for somebody outside (mail.handle_encrypted asks before anything
    else): a kind 14 with ``outside-to``."""
    return rumor.get("kind") == DM and bool(_tags(rumor, "outside-to"))


def outside_wrap(svc: Any, partner: int, member: str, to: str, rumor: dict[str, Any]) -> dict:
    """RUMOR (a kind 14 of MEMBER's) as NIP-17 asks: sealed by the member through the signer
    (kind 13, NIP-44 to TO), in a gift wrap from a key used once (kind 1059), both dated at
    random within the last two days (NIP-59)."""
    now = int(time.time())
    seal = _signed_as(
        svc,
        partner,
        member,
        {
            "pubkey": member,
            "kind": SEAL,
            "created_at": now - secrets.randbelow(WINDOW),
            "tags": [],
            "content": _signer(
                svc,
                partner,
                member,
                "nip44_encrypt",
                to,
                json.dumps(rumor, separators=(",", ":"), ensure_ascii=False),
            ),
        },
    )
    once = PrivateKey()
    try:
        return sign_event(
            once.secret,
            {
                "kind": WRAP,
                "created_at": now - secrets.randbelow(WINDOW),
                "tags": [["p", to]],
                "content": nip44_encrypt(
                    conversation_key(once.secret, bytes.fromhex(to)),
                    json.dumps(seal, separators=(",", ":"), ensure_ascii=False),
                ),
            },
        )
    finally:
        del once


def _out_report(svc: Any, member: str, rid: str, mode: str, code: str, accepted: int) -> None:
    """The kind 7679 the member's devices read (mail's report, docs/mail.md): ``r`` = the id of
    the rumor they sent, encrypted to their account key."""
    from . import mail

    now = int(time.time())
    ok = code == "sent"
    body = {
        "status": "delivered" if ok else "failed",
        "outside": mode,
        "code": code,
        "relays": accepted,
        "attempted_at": now,
        ("delivered_at" if ok else "failed_at"): now,
    }
    event = mail._report(
        REPORT, body, mail._belfry(svc).secret, member, "", rid, now, None, None, b""
    )
    mail._publish(svc, event)
    _count("out:" + code)
    log.info("outside: out from %s…: %s (%d relays)", member[:8], code, accepted)


def handle_out(svc: Any, rumor: dict[str, Any], net: Any = None) -> str:
    """A member's kind 14 for somebody outside, opened and accepted by mail.handle_encrypted
    (its seal signed by a device on the author's list). Sent as NIP-17, or NIP-04 when asked and
    that conversation exists; the fixed code that was reported, or "" when nothing was (seen
    before, too old, the feature off here). Raises mail.Later when something did not answer:
    tried again.

    Never sent twice: the event that leaves is written in the store (``out``) before it is
    published, and a later try publishes that same event again (a relay that has it says so),
    never a new one. A record still ``sending`` when a new try begins means the service
    stopped in the middle: whether it left is not known, so the member is told ``timeout`` and
    nothing is sent again."""
    from . import mail

    if not turned_on(svc.settings):
        return ""  # nothing of this exists here: no report either
    rid = rumor["id"]
    with _lock:
        if rid in _sending:
            raise mail.Later("this answer is being sent")
        _sending.add(rid)
    try:
        return _handle_out(svc, rumor, net or NET)
    finally:
        with _lock:
            _sending.discard(rid)


def _handle_out(svc: Any, rumor: dict[str, Any], net: Any) -> str:
    from . import mail, whois

    member, rid = rumor["pubkey"], rumor["id"]
    now = int(time.time())
    if rumor.get("created_at", 0) < now - 3 * 86400:
        return ""
    try:
        if mail.reported(svc, rid):
            return ""  # sent before a restart
    except Exception as exc:  # noqa: BLE001
        raise mail.Later(f"reports not read: {type(exc).__name__}") from exc
    mode = (_tags(rumor, "outside") or [NIP17])[0]
    to = (_tags(rumor, "outside-to") or [""])[0]
    shown = mode if mode in (NIP17, NIP04_MODE) else NIP17

    def refuse(code: str) -> str:
        _out_report(svc, member, rid, shown, code, 0)
        return code

    if not enabled(svc):
        return refuse("off")
    st = store(svc)
    before = st.out_get(rid)
    if before is not None and before["state"] in ("sent", "failed"):
        # done before, the report did not get out: the same report again, nothing sent
        _out_report(svc, member, rid, before["mode"] or shown, before["code"], before["accepted"])
        return before["code"]
    if before is not None and before["state"] == "sending":
        # the service stopped between the record and the relays' answers
        st.out_done(rid, "failed", "timeout", shown, 0, now)
        log.warning("outside: an answer of %s… was cut short: reported, not sent again", member[:8])
        return refuse("timeout")
    try:
        everyone = whois.kinds(svc)
        people = members(svc)
    except Exception as exc:  # noqa: BLE001
        raise mail.Later(f"the register did not answer: {type(exc).__name__}") from exc
    old = now - int(rumor["created_at"]) > OUT_GIVE_UP

    def finish(code: str, accepted: int = 0) -> str:
        """After the record: the outcome is written first, then told."""
        st.out_done(rid, "sent" if code == "sent" else "failed", code, shown, accepted, now)
        _out_report(svc, member, rid, shown, code, accepted)
        return code

    def later(why: str, recorded: bool = False) -> str:
        """Something did not answer: again later (mail.take_wrap's retries), until the message
        is too old to still be wanted; then the member is told."""
        if old:
            return finish("timeout") if recorded else refuse("timeout")
        if recorded:
            st.out_state(rid, "again")  # the same event, at the next try
        raise mail.Later(why)

    if before is not None and before["state"] == "again" and before["event"]:
        event, targets = before["event"], before["relays"]
        if net is None:
            return later("not listening on the outside relays yet", recorded=True)
        st.out_state(rid, "sending")
    else:
        if member not in people:
            return refuse("not_member")
        partner = people[member]
        if not is_on(svc, partner):
            return refuse("off")
        if mode not in (NIP17, NIP04_MODE) or not is_key(to) or to == member:
            return refuse("invalid")
        if to in everyone or to in enc.service_keys(svc):
            return refuse("inside")  # people of this belfry are written to the usual way
        if len(rumor.get("content", "").encode()) > enc.MAX_RUMOR:
            return refuse("too_big")
        if mode == NIP04_MODE and not st.has_pair(_pair(member, to)):
            return refuse("nip04")  # NIP-04 is answered, never started
        if net is None:
            return later("not listening on the outside relays yet")
        if not OUT_PER_MEMBER.allow(member):
            return refuse("rate")
        tags = [["p", to], *_carried(rumor["tags"])]
        at = min(int(rumor["created_at"]), now)
        try:
            if mode == NIP17:
                plain = enc.with_id(
                    {
                        "kind": DM,
                        "pubkey": member,
                        "created_at": at,
                        "tags": tags,
                        "content": rumor["content"],
                    }
                )
                event = outside_wrap(svc, partner, member, to, plain)
                del plain
            else:
                event = _signed_as(
                    svc,
                    partner,
                    member,
                    {
                        "pubkey": member,
                        "kind": NIP04,
                        "created_at": at,
                        "tags": tags,
                        "content": _signer(
                            svc, partner, member, "nip04_encrypt", to, rumor["content"]
                        ),
                    },
                )
            targets = their_relays(svc, to, mode, net)
        except Drop:
            return refuse("not_member")  # a key the signer does not hold
        except RuntimeError as exc:  # the signer refused: nothing a retry changes
            log.warning("outside: the signer refused an outgoing message: %s", type(exc).__name__)
            return refuse("refused")
        except Hold as exc:
            return later(str(exc))
        except Exception as exc:  # noqa: BLE001 — the outside relays did not answer
            return later(f"relays not read: {type(exc).__name__}")
        if not targets:
            return refuse("no_relays")
        # from here on this answer exists once: what leaves is this event, now or at a later try
        st.out_begin(rid, mode, event, targets, now)
    try:
        took = net.publish(targets, event, PUBLISH_SECONDS)
    except Exception as exc:  # noqa: BLE001
        return later(f"not published: {type(exc).__name__}", recorded=True)
    accepted = sum(1 for v in took.values() if v is True)
    if accepted:
        return finish("sent", accepted)
    if any(v is False for v in took.values()):
        return finish("refused")  # a relay answered and said no
    return later("no outside relay could be reached", recorded=True)


# ── the outside relays: one connection each ─────────────────────────────────────────────────
class Link:
    def __init__(self, url: str):
        self.url = url
        self.ws: Any = None
        self.ready = asyncio.Event()
        self.task: asyncio.Task[None] | None = None
        self.subs = 0  # subscriptions open for members' messages
        self.live = False  # the relay answered the subscription (EOSE)
        self.waiting: dict[str, asyncio.Future[bool]] = {}
        self.queries: dict[str, tuple[list[dict[str, Any]], asyncio.Future[bool]]] = {}
        self.logged = 0.0


class Hub:
    """Listens on the outside relays for the reachable members, and is the way out to any
    relay: ``fetch`` and ``publish``."""

    def __init__(
        self, svc: Services, connect: Any = None, clock: Any = time.time, sleep: Any = asyncio.sleep
    ):
        self.svc = svc
        self._connect = connect
        self.clock = clock
        self.sleep = sleep
        self.keys: tuple[str, ...] = ()
        self.links: dict[str, Link] = {}
        self.queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(1000)
        self.queued: OrderedDict[str, None] = OrderedDict()
        self.handled = 0  # events taken off the queue (tests wait on it)
        self.once = asyncio.Semaphore(8)  # connections to relays that are not ours, at a time

    def connect(self, url: str) -> Any:
        if self._connect is not None:
            return self._connect(url)
        if CONNECT is not None:
            return CONNECT(url)
        from . import remoteapps

        return remoteapps.CONNECT(url)

    def listening(self) -> tuple[int, int]:
        return sum(1 for link in self.links.values() if link.live), len(self.links)

    def _complain(self, link: Link, what: str) -> None:
        now = self.clock()
        if now - link.logged >= 3600:
            link.logged = now
            host = urllib.parse.urlsplit(link.url).hostname or "?"
            log.warning("outside: relay %s: %s", host, what)

    # who is listened for
    async def refresh(self) -> None:
        people = await run_in_threadpool(reachable, self.svc)
        keys = tuple(sorted(people))
        urls = relays(self.svc.settings) if enabled(self.svc) else []
        for url in [u for u in self.links if u not in urls]:
            link = self.links.pop(url)
            if link.task is not None:
                link.task.cancel()
        changed = keys != self.keys
        self.keys = keys
        st = store(self.svc)
        for url in urls:
            link = self.links.get(url)
            if link is None:
                link = self.links[url] = Link(url)
                link.task = asyncio.create_task(self._run(link))
            elif link.ws is not None and link.ready.is_set():
                if changed:
                    with contextlib.suppress(Exception):
                        await self._req(link)
                if link.live:  # heard a moment ago: where the next connection starts from
                    await run_in_threadpool(st.set_mark, "heard:" + url, str(int(self.clock())))

    def _filters(self, link: Link) -> list[list[dict[str, Any]]]:
        now = int(self.clock())
        try:
            heard = int(store(self.svc).mark("heard:" + link.url) or now)
        except ValueError:
            heard = now
        heard = min(heard, now)
        out = []
        for i in range(0, len(self.keys), CHUNK):
            chunk = list(self.keys[i : i + CHUNK])
            out.append(
                [
                    {"kinds": [WRAP], "#p": chunk, "since": heard - WINDOW - NIP04_WINDOW},
                    {"kinds": [NIP04], "#p": chunk, "since": heard - NIP04_WINDOW},
                ]
            )
        return out

    async def _req(self, link: Link) -> None:
        wanted = self._filters(link)
        for i, filters in enumerate(wanted):
            await link.ws.send(json.dumps(["REQ", f"belfry-out-{i}", *filters]))
        for i in range(len(wanted), link.subs):
            await link.ws.send(json.dumps(["CLOSE", f"belfry-out-{i}"]))
        link.subs = len(wanted)

    async def _run(self, link: Link) -> None:
        backoff = 1.0
        while True:
            try:
                async with self.connect(link.url) as ws:
                    link.ws, link.subs, link.live = ws, 0, False
                    await self._req(link)
                    link.ready.set()
                    while True:
                        msg = json.loads(await ws.recv())
                        if not isinstance(msg, list) or len(msg) < 2:
                            continue
                        sub = str(msg[1])
                        if msg[0] == "EVENT" and len(msg) > 2 and isinstance(msg[2], dict):
                            if sub.startswith("belfry-out-"):
                                self._enqueue(msg[2])
                            elif sub in link.queries and len(link.queries[sub][0]) < 200:
                                link.queries[sub][0].append(msg[2])
                        elif msg[0] == "EOSE":
                            if sub.startswith("belfry-out-"):
                                link.live = True
                                backoff = 1.0
                            elif sub in link.queries and not link.queries[sub][1].done():
                                link.queries[sub][1].set_result(True)
                        elif msg[0] == "OK" and len(msg) > 2:
                            fut = link.waiting.get(sub)
                            if fut is not None and not fut.done():
                                fut.set_result(bool(msg[2]))
                        elif msg[0] == "CLOSED":
                            if sub in link.queries:
                                if not link.queries[sub][1].done():
                                    link.queries[sub][1].set_result(False)
                            elif sub.startswith("belfry-out-"):
                                # a relay that wants AUTH before it serves direct messages is
                                # not one this version listens on
                                raise RuntimeError("subscription closed")
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — down, or refusing: again later
                self._complain(link, f"{type(exc).__name__}; trying again")
            finally:
                link.ws, link.live = None, False
                link.ready.clear()
                for fut in link.waiting.values():
                    if not fut.done():
                        fut.set_result(False)
                link.waiting.clear()
                for _events, fut in link.queries.values():
                    if not fut.done():
                        fut.set_result(False)
            await self.sleep(backoff * (0.8 + 0.4 * random.random()))
            backoff = min(backoff * 2, 300.0)

    def _enqueue(self, event: dict[str, Any]) -> None:
        eid = event.get("id")
        if not isinstance(eid, str) or eid in self.queued:
            return  # the same event from another relay
        self.queued[eid] = None
        while len(self.queued) > 5000:
            self.queued.popitem(last=False)
        with contextlib.suppress(asyncio.QueueFull):
            self.queue.put_nowait(event)

    # asking and telling any relay
    async def _ask_link(self, link: Link, filters: list[dict], timeout: float) -> list[dict]:
        sub = "belfry-q-" + secrets.token_hex(6)
        fut: asyncio.Future[bool] = asyncio.get_running_loop().create_future()
        events: list[dict[str, Any]] = []
        link.queries[sub] = (events, fut)
        try:
            await link.ws.send(json.dumps(["REQ", sub, *filters]))
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(fut, timeout)
            with contextlib.suppress(Exception):
                await link.ws.send(json.dumps(["CLOSE", sub]))
        finally:
            link.queries.pop(sub, None)
        return events

    async def _ask_once(self, url: str, filters: list[dict], timeout: float) -> list[dict]:
        events: list[dict[str, Any]] = []

        async def talk() -> None:
            async with self.connect(url) as ws:
                await ws.send(json.dumps(["REQ", "q", *filters]))
                while len(events) < 200:
                    msg = json.loads(await ws.recv())
                    if not isinstance(msg, list) or len(msg) < 2:
                        continue
                    if msg[0] == "EVENT" and len(msg) > 2 and isinstance(msg[2], dict):
                        events.append(msg[2])
                    elif msg[0] in ("EOSE", "CLOSED"):
                        return

        async with self.once:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(talk(), timeout)
        return events

    async def fetch(
        self,
        filters: list[dict[str, Any]],
        urls: list[str] | None = None,
        timeout: float = FETCH_SECONDS,
    ) -> list[dict[str, Any]]:
        """The events matching FILTERS on URLS (None: the outside relays), each one checked
        (id and signature), none twice. A relay that does not answer in time gives nothing."""
        jobs = []
        for url in list(self.links) if urls is None else urls:
            link = self.links.get(url)
            if link is not None and link.ws is not None and link.ready.is_set():
                jobs.append(self._ask_link(link, filters, timeout))
            elif urls is not None:
                jobs.append(self._ask_once(url, filters, timeout))
        found: dict[str, dict[str, Any]] = {}
        for got in await asyncio.gather(*jobs, return_exceptions=True):
            if isinstance(got, BaseException):
                continue
            for e in got:
                if valid_event(e):
                    found.setdefault(e["id"], e)
        return list(found.values())

    async def _tell_link(self, link: Link, event: dict[str, Any], timeout: float) -> bool | None:
        fut: asyncio.Future[bool] = asyncio.get_running_loop().create_future()
        link.waiting[event["id"]] = fut
        try:
            await link.ws.send(json.dumps(["EVENT", event]))
            return await asyncio.wait_for(fut, timeout)
        except (TimeoutError, Exception):  # noqa: BLE001
            return None
        finally:
            link.waiting.pop(event["id"], None)

    async def _tell_once(self, url: str, event: dict[str, Any], timeout: float) -> bool | None:
        async def talk() -> bool | None:
            async with self.connect(url) as ws:
                await ws.send(json.dumps(["EVENT", event]))
                while True:
                    msg = json.loads(await ws.recv())
                    if isinstance(msg, list) and len(msg) > 2 and msg[0] == "OK":
                        if msg[1] == event["id"]:
                            return bool(msg[2])

        async with self.once:
            try:
                return await asyncio.wait_for(talk(), timeout)
            except (TimeoutError, Exception):  # noqa: BLE001
                return None

    async def publish(
        self, urls: list[str], event: dict[str, Any], timeout: float = PUBLISH_SECONDS
    ) -> dict[str, bool | None]:
        """EVENT sent to each of URLS: True (the relay took it), False (it refused), None (not
        reached, or no answer in time)."""
        jobs = []
        for url in urls:
            link = self.links.get(url)
            if link is not None and link.ws is not None and link.ready.is_set():
                jobs.append(self._tell_link(link, event, timeout))
            else:
                jobs.append(self._tell_once(url, event, timeout))
        got = await asyncio.gather(*jobs, return_exceptions=True)
        return {
            u: (None if isinstance(g, BaseException) else g) for u, g in zip(urls, got, strict=True)
        }

    # the loops
    async def work(self) -> None:
        while True:
            event = await self.queue.get()
            try:
                await run_in_threadpool(take_in, self.svc, event)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — one message never stops the rest
                log.warning("outside: a message failed: %s", type(exc).__name__)
            finally:
                self.handled += 1

    async def _every(self, seconds: float, first: float, job: Any, what: str) -> None:
        await self.sleep(first)
        while True:
            try:
                await job()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — again at the next turn
                log.warning("outside: %s failed: %s", what, type(exc).__name__)
            await self.sleep(seconds)

    async def _round(self) -> None:
        got = await run_in_threadpool(publish_round, self.svc, Bridge(self))
        if got["signed"] or got["published"]:
            log.info("outside: lists and profiles: %s", got)

    async def _held(self) -> None:
        got = await run_in_threadpool(retry_held, self.svc)
        if got["delivered"]:
            log.info("outside: %d held message(s) delivered", got["delivered"])

    def tasks(self) -> list[Any]:
        return [
            self._every(REFRESH_SECONDS, 0.0, self.refresh, "the members"),
            self._every(ROUND_SECONDS, FIRST_ROUND_SECONDS, self._round, "lists and profiles"),
            self._every(HELD_SECONDS, HELD_SECONDS, self._held, "held messages"),
            self.work(),
            self.work(),
        ]

    async def stop(self) -> None:
        for link in self.links.values():
            if link.task is not None:
                link.task.cancel()
        for link in list(self.links.values()):
            if link.task is not None:
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await link.task
        self.links.clear()


class Bridge:
    """The hub for code that runs in a thread (a request's work, mail's retries): the same two
    calls, waited for. Never called on the hub's own loop."""

    def __init__(self, hub: Hub, loop: asyncio.AbstractEventLoop | None = None):
        self.hub = hub
        self.loop = loop or asyncio.get_running_loop()

    def _wait(self, coro: Any, timeout: float) -> Any:
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout + 5.0)

    def fetch(self, filters: list[dict[str, Any]], urls: list[str] | None, timeout: float) -> list:
        return self._wait(self.hub.fetch(filters, urls, timeout), timeout)

    def publish(self, urls: list[str], event: dict[str, Any], timeout: float) -> dict:
        return self._wait(self.hub.publish(urls, event, timeout), timeout)


def status_rows(svc: Any) -> list[dict[str, Any]]:
    """The console's status page: "Outside messages", listening on N relays, or off. No row
    on a belfry that has not turned the feature on."""
    if not turned_on(svc.settings):
        return []
    try:
        on = enabled(svc)
    except Exception:  # noqa: BLE001
        on = False
    hub = _hub
    if not on or hub is None or hub.svc is not svc:
        return [{"name": "Outside messages", "up": None, "ms": 0, "detail": "off"}]
    live, total = hub.listening()
    return [
        {
            "name": "Outside messages",
            "up": live > 0,
            "ms": 0,
            "detail": f"listening on {live} of {total} relays for {len(hub.keys)} members",
        }
    ]


@contextlib.asynccontextmanager
async def running(app: FastAPI):
    global _hub, NET
    svc = app.state.services
    hub: Hub | None = None
    tasks: list[asyncio.Task[None]] = []
    # only next to a real community relay (RELAY_URL): nothing is dialled where none runs
    try:
        wanted = bool(getattr(svc.settings, "relay_url", "")) and enabled(svc)
    except Exception as exc:  # noqa: BLE001 — never a reason for the service not to start
        log.warning("outside: not started: %s", type(exc).__name__)
        wanted = False
    if wanted:
        try:
            hub = Hub(svc)
            tasks = [asyncio.create_task(job) for job in hub.tasks()]
            _hub, NET = hub, Bridge(hub)
            log.info("outside: listening on %d relays", len(relays(svc.settings)))
        except Exception as exc:  # noqa: BLE001 — the service runs without outside messages
            log.warning("outside: not started: %s", type(exc).__name__)
            hub = None
    try:
        yield
    finally:
        if hub is not None and _hub is hub:
            _hub, NET = None, None
        for t in tasks:
            t.cancel()
        for t in tasks:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await t
        if hub is not None:
            await hub.stop()


# ── the routes ──────────────────────────────────────────────────────────────────────────────
def _member(svc: Any, caller: str) -> int:
    from . import remoteapps

    return remoteapps.member(svc, caller)


def switch(svc: Any, caller: str, body: Any) -> dict[str, Any]:
    """``{}`` reads, ``{"on": true | false}`` sets: ``{on, available, relays, address}``."""
    from . import community, usernames

    partner = _member(svc, caller)
    if not isinstance(body, dict) or ("on" in body and not isinstance(body["on"], bool)):
        raise ApiError(422, "invalid", 'Send {} or {"on": true | false}.')
    if not turned_on(svc.settings):
        # the belfry has it off: nothing is stored, nothing is read
        if "on" in body:
            raise ApiError(409, "off", "Outside messages are off here.")
        return {"on": False, "available": False, "relays": [], "address": ""}
    if not _own_register(svc):
        raise ApiError(409, "unsupported", "Outside messages need the belfry's own register.")
    if "on" in body:
        set_on(svc, partner, body["on"])
    available = enabled(svc) and caller in members(svc)
    on = is_on(svc, partner)
    address = ""
    try:
        found = community.member_token(svc, partner)
        name = usernames.current(svc, found[1]) if found and found[0] == caller else ""
        if name:
            address = f"{name}@{svc.settings.nip05_domain}"
    except Exception:  # noqa: BLE001 — the switch answers without the address
        address = ""
    return {
        "on": on,
        "available": available,
        "relays": relays(svc.settings) if available and on else [],
        "address": address,
    }


def register(app: FastAPI) -> None:
    def signed(request: Request, method: str, path: str, body: bytes) -> str:
        s = request.app.state.services
        auth = request.headers.get("authorization")
        if not auth:
            raise ApiError(401, "unauthorized", "Sign the request (NIP-98).")
        return authenticate(s, request.app.state.api_seen, auth, method, path, body)

    @app.post(PATH)
    async def outside_switch(request: Request) -> JSONResponse:
        s = request.app.state.services
        body = await request.body()
        caller = signed(request, "POST", PATH, body)
        try:
            data: Any = json.loads(body or b"{}")
        except ValueError:
            data = None
        out = await run_in_threadpool(switch, s, caller, data)
        if isinstance(data, dict) and "on" in data and _hub is not None:
            # the lists follow at once, not at the next round
            asyncio.get_running_loop().create_task(_after_switch(_hub))
        return JSONResponse(out, headers=NO_STORE)

    @app.get(PROFILE_PATH)
    async def outside_profile(request: Request) -> JSONResponse:
        s = request.app.state.services
        path = request.url.path + ("?" + request.url.query if request.url.query else "")
        caller = signed(request, "GET", path, b"")
        await run_in_threadpool(_member, s, caller)
        pubkey = request.query_params.get("pubkey") or ""
        if not is_key(pubkey):
            raise ApiError(422, "invalid", "pubkey: 64 hex characters.")
        if not CALLS.allow(caller):
            raise ApiError(429, "too_many", "Too many lookups for now. Try again in a minute.")
        if not enabled(s) or NET is None:
            raise ApiError(503, "off", "Outside messages are off here.")
        try:
            got = await run_in_threadpool(profile, s, pubkey)
        except Exception as exc:  # noqa: BLE001 — the outside relays did not answer
            raise ApiError(503, "relay", "The relays did not answer. Try again.") from exc
        if got is None:
            return JSONResponse(
                {"error": "unknown", "message": "No profile was found."},
                status_code=404,
                headers={"Cache-Control": "private, max-age=600"},
            )
        return JSONResponse(got, headers={"Cache-Control": "private, max-age=3600"})

    @app.post(LOOKUP_PATH)
    async def outside_lookup(request: Request) -> JSONResponse:
        s = request.app.state.services
        body = await request.body()
        caller = signed(request, "POST", LOOKUP_PATH, body)
        await run_in_threadpool(_member, s, caller)
        if not CALLS.allow(caller):
            raise ApiError(429, "too_many", "Too many lookups for now. Try again in a minute.")
        if not enabled(s):
            raise ApiError(503, "off", "Outside messages are off here.")
        try:
            data: Any = json.loads(body or b"{}")
        except ValueError:
            data = None
        address = data.get("address") if isinstance(data, dict) else None
        out = await run_in_threadpool(lookup, s, address)
        return JSONResponse(out, headers=NO_STORE)


async def _after_switch(hub: Hub) -> None:
    with contextlib.suppress(Exception):
        await hub.refresh()
        await hub._round()


__all__ = ["register", "running", "take_in", "handle_out", "publish_round", "reachable"]
