"""Mail apps: members read and send their mail with IMAP and SMTP (docs/imap.md).

The belfry setting ``IMAP`` (default off) adds a Dovecot container (compose profile ``imap``)
and the submission listener (mailsubmit.py). While it is off nothing here does anything: no
store is made, the API answers ``409 imap_off``, mail-in delivers as before.

Each member who turns it on gets a mailbox in Dovecot, encrypted by Dovecot's mail_crypt
plugin. Its private key is locked by a random **mailbox secret** that this service keeps only
wrapped by each of the member's app passwords (scrypt → an X25519 key per password; the secret
is sealed to its public half). So the belfry can add mail (Dovecot encrypts with the public
key) but can open the mailbox only while one of the member's mail apps is logged in: Dovecot
asks ``/internal/imap/auth`` with the password, which unwraps the secret for that session.

Internal endpoints (hook token, the proxy never passes ``/internal/``):

- ``POST /internal/imap/auth`` and ``/internal/imap/userdb``: Dovecot's passdb and userdb
  (infra/imap/belfry.lua). Form fields in; ``ok`` / ``fail`` / ``unknown`` and ``key=value``
  lines out.
- ``POST /internal/imap/login`` and ``/internal/imap/send``: the submission listener.
"""

from __future__ import annotations

import base64
import email.policy
import hashlib
import hmac
import ipaddress
import json
import logging
import re
import secrets
import smtplib
import sqlite3
import threading
import time
import urllib.parse
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid
from pathlib import Path
from typing import Any

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from starlette.concurrency import run_in_threadpool

from .core import Services

log = logging.getLogger(__name__)

PATH = "/api/imap"  # belfry.<domain>/api/v1/imap
MAX_PASSWORDS = 10
NAME_MAX = 60
# app passwords: 4 groups of 5 from 31 characters (no 0 o 1 i l); the first group is its id
ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"
GROUP = 5
# scrypt: 32 MB, about a tenth of a second (tests make it cheaper)
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2**15, 8, 1
WRAP_INFO = b"belfry-imap-wrap-v1"
FAILS_PER_BOX, FAILS_PER_IP, FAIL_WINDOW = 10, 30, 600.0
SESSION_SECONDS = 3600
RETRY_AFTER = (30.0, 300.0)  # a failed copy to a mailbox: tried twice more, then dropped
FOLDER_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,60}@[a-z0-9][a-z0-9.-]{0,60}$")
# a folder travels as the LMTP recipient's detail (box+detail), "@" written "=": belfry.sieve
# files the copy into "<local>@<domain>". Nothing a sender writes ever names a folder.
DETAIL_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,60}=[a-z0-9][a-z0-9.-]{0,60}$")
FOLDER_HEADER = re.compile(rb"^x-belfry-folder[ \t]*:", re.IGNORECASE)
FOLDERS_SECONDS = 60.0  # the folders a status lists, per member
IMAP_PORT, SMTPS_PORT, SUBMISSION_PORT = 993, 465, 587

_lock = threading.Lock()
_fails: dict[str, list[float]] = {}
_window: dict[str, str] = {}  # mailbox → its secret, only while doveadm makes its keys
_folders: dict[str, tuple[float, list[str]]] = {}  # account → (when, folders)


def turned_on(settings: Any) -> bool:
    """IMAP alone: while it is off nothing of this file does anything."""
    return bool(getattr(settings, "imap", False))


def host(settings: Any) -> str:
    return (getattr(settings, "imap_host", "") or settings.nip05_domain or "").lower()


def document(settings: Any) -> dict[str, Any] | None:
    """belfry.json's ``imap``: only when the belfry has it on."""
    if not turned_on(settings) or not host(settings):
        return None
    return {
        "host": host(settings),
        "imap": IMAP_PORT,
        "smtp": SMTPS_PORT,
        "submission": SUBMISSION_PORT,
    }


# ── the store ───────────────────────────────────────────────────────────────────────────────
class Store:
    """``boxes``: one per member who turned it on (``box`` = Dovecot's user name, random).
    ``passwords``: per app password its check value, its public key and, once known, the
    mailbox secret sealed to that key (``wrap``)."""

    def __init__(self, path: str):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        with self.lock:
            self._db.executescript(
                """
                CREATE TABLE IF NOT EXISTS boxes (
                    account TEXT PRIMARY KEY, box TEXT UNIQUE NOT NULL, created INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS passwords (
                    id TEXT PRIMARY KEY, account TEXT NOT NULL, name TEXT NOT NULL,
                    salt BLOB NOT NULL, check_ BLOB NOT NULL, pub BLOB NOT NULL, wrap BLOB,
                    created INTEGER NOT NULL, used INTEGER
                );
                CREATE INDEX IF NOT EXISTS passwords_account ON passwords (account);
                """
            )

    def box(self, account: str) -> str | None:
        with self.lock:
            row = self._db.execute("SELECT box FROM boxes WHERE account = ?", (account,)).fetchone()
        return row["box"] if row else None

    def account_of(self, box: str) -> str | None:
        with self.lock:
            row = self._db.execute("SELECT account FROM boxes WHERE box = ?", (box,)).fetchone()
        return row["account"] if row else None

    def boxes(self, accounts: set[str]) -> dict[str, str]:
        if not accounts:
            return {}
        with self.lock:
            rows = self._db.execute("SELECT account, box FROM boxes").fetchall()
        return {r["account"]: r["box"] for r in rows if r["account"] in accounts}

    def add_box(self, account: str, box: str) -> None:
        with self.lock:
            self._db.execute(
                "INSERT INTO boxes (account, box, created) VALUES (?, ?, ?)",
                (account, box, int(time.time())),
            )

    def drop_passwords(self, account: str) -> None:
        with self.lock:
            self._db.execute("DELETE FROM passwords WHERE account = ?", (account,))

    def drop(self, account: str) -> None:
        """Passwords first: without them the mailbox can never be opened again."""
        with self.lock:
            self._db.execute("DELETE FROM passwords WHERE account = ?", (account,))
            self._db.execute("DELETE FROM boxes WHERE account = ?", (account,))

    def passwords(self, account: str) -> list[sqlite3.Row]:
        with self.lock:
            return self._db.execute(
                "SELECT * FROM passwords WHERE account = ? ORDER BY created, id", (account,)
            ).fetchall()

    def password(self, pid: str) -> sqlite3.Row | None:
        with self.lock:
            return self._db.execute("SELECT * FROM passwords WHERE id = ?", (pid,)).fetchone()

    def add_password(self, row: dict[str, Any]) -> None:
        with self.lock:
            self._db.execute(
                "INSERT INTO passwords (id, account, name, salt, check_, pub, wrap, created) "
                "VALUES (:id, :account, :name, :salt, :check_, :pub, :wrap, :created)",
                row,
            )

    def set_wrap(self, pid: str, wrap: bytes) -> None:
        with self.lock:
            self._db.execute("UPDATE passwords SET wrap = ? WHERE id = ?", (wrap, pid))

    def used(self, pid: str) -> None:
        with self.lock:
            self._db.execute("UPDATE passwords SET used = ? WHERE id = ?", (int(time.time()), pid))

    def delete_password(self, pid: str) -> None:
        with self.lock:
            self._db.execute("DELETE FROM passwords WHERE id = ?", (pid,))


_stores: dict[str, Store] = {}


def store(svc: Any) -> Store:
    path = str(Path(svc.settings.register_path).with_name("imap.sqlite"))
    with _lock:
        if path not in _stores:
            _stores[path] = Store(path)
        return _stores[path]


# ── app passwords and the mailbox secret ────────────────────────────────────────────────────
def new_password() -> str:
    return "-".join("".join(secrets.choice(ALPHABET) for _ in range(GROUP)) for _ in range(4))


def normalize(password: str) -> str:
    return re.sub(r"[\s-]", "", (password or "").lower())


def derive(secret_part: str, salt: bytes) -> tuple[bytes, bytes]:
    """(check value, X25519 private key bytes) of a password's secret part."""
    k = hashlib.scrypt(
        secret_part.encode(),
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        maxmem=128 * 1024 * 1024,
        dklen=64,
    )
    return hashlib.sha256(b"belfry-imap-check" + k[:32]).digest(), k[32:]


def _raw_pub(priv: X25519PrivateKey | X25519PublicKey) -> bytes:
    pub = priv.public_key() if isinstance(priv, X25519PrivateKey) else priv
    return pub.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def _key(shared: bytes, eph: bytes, pub: bytes) -> bytes:
    return HKDF(hashes.SHA256(), 32, salt=eph + pub, info=WRAP_INFO).derive(shared)


def wrap(secret_: bytes, pub: bytes) -> bytes:
    """SECRET sealed to the X25519 key PUB: eph public (32) ‖ nonce (12) ‖ AES-GCM."""
    eph = X25519PrivateKey.generate()
    eph_pub = _raw_pub(eph)
    key = _key(eph.exchange(X25519PublicKey.from_public_bytes(pub)), eph_pub, pub)
    nonce = secrets.token_bytes(12)
    return eph_pub + nonce + AESGCM(key).encrypt(nonce, secret_, WRAP_INFO)


def unwrap(blob: bytes, priv_bytes: bytes) -> bytes:
    priv = X25519PrivateKey.from_private_bytes(priv_bytes)
    eph_pub, nonce, ct = blob[:32], blob[32:44], blob[44:]
    key = _key(priv.exchange(X25519PublicKey.from_public_bytes(eph_pub)), eph_pub, _raw_pub(priv))
    return AESGCM(key).decrypt(nonce, ct, WRAP_INFO)


def make_password(
    account: str, name: str, secret_: bytes | None, taken: set[str]
) -> tuple[str, dict[str, Any]]:
    """A new app password and its row (the secret sealed to it when SECRET_ is given)."""
    while True:
        password = new_password()
        pid = password[:GROUP]
        if pid not in taken:
            break
    salt = secrets.token_bytes(16)
    check, priv = derive(normalize(password)[GROUP:], salt)
    pub = _raw_pub(X25519PrivateKey.from_private_bytes(priv))
    return password, {
        "id": pid,
        "account": account,
        "name": name,
        "salt": salt,
        "check_": check,
        "pub": pub,
        "wrap": wrap(secret_, pub) if secret_ is not None else None,
        "created": int(time.time()),
    }


class Refused(Exception):
    """A login that does not pass (wrong password, not a member, too many tries)."""


class Unknown(Exception):
    """Nobody by that name here has a mailbox."""


def _failed(key: str) -> None:
    with _lock:
        _fails.setdefault(key, []).append(time.monotonic())


def _too_many(key: str, limit: int) -> bool:
    now = time.monotonic()
    with _lock:
        held = [t for t in _fails.get(key, []) if now - t < FAIL_WINDOW]
        _fails[key] = held
        return len(held) >= limit


def account_for_login(svc: Services, user: str) -> str | None:
    """The member a mail app's login name (name, name@<any of the belfry's domains>) is."""
    from . import mail

    local, _, dom = (user or "").strip().lower().rpartition("@")
    if not local:
        local, dom = dom, ""
    if dom and dom not in mail.domains_in(svc):
        return None
    if not mail.LOCAL.match(local) or local in mail.RESERVED:
        return None
    return svc.keycast.pubkey_for_name(local)


def is_member(svc: Services, pubkey: str) -> bool:
    from . import whois

    return whois.kinds(svc).get(pubkey) == "member"


def check_login(
    svc: Services, user: str, password: str, ip: str = "", secret: bool = True
) -> tuple[str, str, str, bytes | None]:
    """(account, box, password id, mailbox secret or None) for a mail app's login."""
    return open_with(svc, account_for_login(svc, user), password, ip, secret)


def ip_key(ip: str) -> str:
    """The key wrong tries count under for an address: IPv4 as it is, IPv6 by its /64 (one
    machine usually holds a whole /64)."""
    try:
        addr = ipaddress.ip_address((ip or "").strip())
    except ValueError:
        return ""
    if isinstance(addr, ipaddress.IPv6Address):
        if addr.ipv4_mapped:
            return "ip:" + str(addr.ipv4_mapped)
        return "ip:" + str(ipaddress.ip_network(f"{addr}/64", strict=False))
    return "ip:" + str(addr)


def open_with(
    svc: Services, account: str | None, password: str, ip: str = "", secret: bool = True
) -> tuple[str, str, str, bytes | None]:
    """A login. Wrong tries count per address (IPv6 by /64) and, only when the password's id is
    one of this member's passwords, against the mailbox: a stranger typing made-up passwords
    can't lock a member out. The counters live in this process's memory."""
    st = store(svc)
    where = ip_key(ip)
    box = st.box(account) if account else None
    if not account or not box:
        if where:
            _failed(where)
        raise Unknown()
    if where and _too_many(where, FAILS_PER_IP):
        raise Refused("too many tries")
    if not is_member(svc, account):
        raise Refused("not a member")
    plain = normalize(password)
    row = st.password(plain[:GROUP]) if len(plain) == 4 * GROUP else None
    mine = row is not None and row["account"] == account
    if mine and _too_many("box:" + box, FAILS_PER_BOX):
        raise Refused("too many tries")
    ok = False
    priv = b""
    if mine:
        check, priv = derive(plain[GROUP:], bytes(row["salt"]))
        ok = hmac.compare_digest(check, bytes(row["check_"]))
    if not ok:
        if mine:
            _failed("box:" + box)
        if where:
            _failed(where)
        raise Refused("wrong password")
    if not secret:
        st.used(row["id"])
        return account, box, row["id"], None
    if row["wrap"] is None:
        # never made by this version: a password works from the moment it is made, or never
        raise Refused("this password never got the mailbox's key")
    value = unwrap(bytes(row["wrap"]), priv)
    st.used(row["id"])
    return account, box, row["id"], value


# ── Dovecot ─────────────────────────────────────────────────────────────────────────────────
def doveadm(svc: Services, command: str, params: dict[str, Any]) -> list[Any]:
    """One command through doveadm's HTTP API (internal network; the key is the hook token)."""
    url = svc.settings.imap_doveadm_url.rstrip("/") + "/doveadm/v1"
    secret_key = getattr(svc.settings, "imap_doveadm_key", "") or ""
    if not secret_key:
        raise RuntimeError("no doveadm key (secret imap_doveadm_key)")
    key = base64.b64encode(secret_key.encode()).decode()
    r = httpx.post(
        url,
        json=[[command, params, "b"]],
        headers={"Authorization": f"X-Dovecot-API {key}"},
        timeout=30.0,
    )
    r.raise_for_status()
    out = r.json()
    if not out or out[0][0] != "doveadmResponse":
        raise RuntimeError(f"doveadm {command}: {out!r}"[:300])
    return out[0][1]


def make_keys(svc: Services, box: str, value: str) -> None:
    """The mailbox's key pair, its private key locked by VALUE. The userdb gives VALUE to
    Dovecot only during this call."""
    with _lock:
        _window[box] = value
    try:
        doveadm(svc, "mailboxCryptokeyGenerate", {"user": box, "userKeyOnly": True})
    finally:
        with _lock:
            _window.pop(box, None)


def wipe(svc: Services, box: str) -> None:
    """Delete every folder of BOX (best effort: the mailbox is unreadable already)."""
    try:
        names = [m.get("mailbox") for m in doveadm(svc, "mailboxList", {"user": box})]
        for name in names:
            if not name:
                continue
            doveadm(svc, "expunge", {"user": box, "query": ["mailbox", name, "all"]})
            if name != "INBOX":
                doveadm(svc, "mailboxDelete", {"user": box, "mailbox": [name]})
    except Exception as exc:  # noqa: BLE001
        log.warning("imap: the folders of a mailbox were not deleted: %r", exc)


def strip_folder_header(raw: bytes) -> bytes:
    """RAW without any X-Belfry-Folder header, in any case, with or without spaces before its
    colon. No folder is ever chosen by a header any more (the LMTP recipient's detail is); this
    only keeps a sender's own such header out of the mailboxes."""
    for sep in (b"\r\n\r\n", b"\n\n"):
        at = raw.find(sep)
        if at >= 0:
            cut = at + len(sep) // 2  # the last header line keeps its line end
            break
    else:
        cut = len(raw)
    head, body = raw[:cut], raw[cut:]
    out: list[bytes] = []
    skipping = False
    for line in re.split(rb"(?<=\n)", head):
        if not line:
            continue
        if line[:1] in (b" ", b"\t") and skipping:
            continue
        skipping = bool(FOLDER_HEADER.match(line))
        if not skipping:
            out.append(line)
    return b"".join(out) + body


def detail_of(folder: str) -> str:
    """A group folder as an LMTP recipient's detail ("" for none that may be one)."""
    detail = folder.replace("@", "=", 1) if FOLDER_RE.match(folder or "") else ""
    return detail if DETAIL_RE.match(detail) else ""


def recipient(box: str, folder: str = "") -> str:
    """The LMTP recipient: the mailbox, with the folder as its detail for a group's copy."""
    detail = detail_of(folder) if folder else ""
    return f"{box}+{detail}" if detail else box


def lmtp(svc: Services, box: str, data: bytes) -> None:
    """BOX: a mailbox name, or ``box+detail`` (recipient())."""
    hostname, _, port = svc.settings.imap_lmtp.rpartition(":")
    with smtplib.LMTP(hostname or "dovecot", int(port or 24), timeout=30) as conn:
        conn.sendmail("", [box], data)


def _permanent(exc: Exception) -> bool:
    """A 5xx answer (over quota, an unknown mailbox): trying again changes nothing."""
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        return all(code >= 500 for code, _ in exc.recipients.values())
    code = getattr(exc, "smtp_code", 0)
    return isinstance(code, int) and code >= 500


def _deliver(svc: Services, box: str, data: bytes, what: str, tries: int = 0) -> None:
    try:
        lmtp(svc, box, data)
    except Exception as exc:  # noqa: BLE001
        if tries < len(RETRY_AFTER) and not _permanent(exc):
            t = threading.Timer(RETRY_AFTER[tries], _deliver, (svc, box, data, what, tries + 1))
            t.daemon = True
            t.start()
            return
        log.warning("imap: a copy to a mailbox (%s) was dropped: %r", what, exc)


# ── delivery: called by mail.deliver after it delivered ─────────────────────────────────────
def folder_of(svc: Services, channel: str) -> str:
    from . import mail, mailforward

    name = f"{mailforward.alias(svc, channel)}@{mail.domain(svc)}".lower()
    return name if FOLDER_RE.match(name) else ""


def group_boxes(svc: Services, channel: str) -> dict[str, str]:
    """account → mailbox of the members of a closed group whose mailbox is on. Not for open
    channels, events or private groups."""
    from . import checkin, mail, whois

    if checkin.is_event_group(channel):
        return {}
    st_ = checkin.group_state(svc, channel)
    if not st_.closed or mail.private_group(svc, channel):
        return {}
    kinds = whois.kinds(svc)
    people = {p for p in (st_.members | st_.own) if kinds.get(p) == "member"}
    return store(svc).boxes(people)


def copies(
    svc: Services, members: list[str], channels: list[str], raw: bytes, auth: dict[str, Any]
) -> list[tuple[str, bytes, str]]:
    """(LMTP recipient, message, what) for every copy this mail makes. A group's copy goes to
    ``box+<folder with = for @>``: the folder is the belfry's own name for the group."""
    clean = strip_folder_header(raw)
    out: list[tuple[str, bytes, str]] = []
    st = store(svc)
    for pubkey in dict.fromkeys(members):
        box = st.box(pubkey)
        if box:
            out.append((box, clean, "inbox"))
    if auth.get("aligned"):  # unverified senders: no folder copy in v1 (CH-96)
        for channel in dict.fromkeys(channels):
            folder = folder_of(svc, channel)
            if not detail_of(folder):
                continue
            for box in group_boxes(svc, channel).values():
                out.append((recipient(box, folder), clean, "group"))
    return out


def after_delivery(
    svc: Services, members: list[str], channels: list[str], raw: bytes, auth: dict[str, Any]
) -> threading.Thread | None:
    """mail.deliver delivered RAW to MEMBERS and posted it in CHANNELS: copies to the
    mailboxes, behind the SMTP answer. Off: nothing at all."""
    if not turned_on(svc.settings) or not (members or channels):
        return None

    def run() -> None:
        try:
            for box, data, what in copies(svc, members, channels, raw, auth):
                _deliver(svc, box, data, what)
        except Exception as exc:  # noqa: BLE001
            log.warning("imap: copies of a mail not made: %r", exc)

    t = threading.Thread(target=run, name="imap-copies", daemon=True)
    t.start()
    return t


# ── the API ─────────────────────────────────────────────────────────────────────────────────
def _name(data: dict[str, Any]) -> str:
    name = " ".join(str(data.get("name") or "").split())
    if not 1 <= len(name) <= NAME_MAX:
        from .holder_invites import ApiError

        raise ApiError(422, "invalid", f"A name: 1 to {NAME_MAX} characters.")
    return name


def server(svc: Services, account: str) -> dict[str, Any]:
    username = address_of(svc, account)
    return {
        "host": host(svc.settings),
        "imap": {"port": IMAP_PORT, "security": "tls"},
        "smtp": [
            {"port": SMTPS_PORT, "security": "tls"},
            {"port": SUBMISSION_PORT, "security": "starttls"},
        ],
        "username": username,
    }


def address_of(svc: Services, account: str) -> str:
    """The member's address, ``<username>@<domain>`` (their login name in a mail app)."""
    from . import discovery, roles

    try:
        return discovery.member_nip05(svc, roles._partner_of(svc, account), "", account) or ""
    except Exception as exc:  # noqa: BLE001
        log.info("imap: no address for a member: %r", exc)
        return ""


def folders(svc: Services, account: str) -> list[str]:
    """The group folders ACCOUNT gets: closed groups they are in (best effort). Kept a minute
    per member: each group's state is a relay read."""
    from . import mail

    now = time.monotonic()
    with _lock:
        held = _folders.get(account)
    if held and now - held[0] < FOLDERS_SECONDS:
        return list(held[1])
    out = []
    try:
        for channel, _ in mail._top_channels(svc):
            folder = folder_of(svc, channel)
            if folder and account in group_boxes(svc, channel):
                out.append(folder)
    except Exception as exc:  # noqa: BLE001
        log.info("imap: folders not listed: %r", exc)
        return out  # not kept: the next status tries again
    with _lock:
        _folders[account] = (now, out)
    return list(out)


def status(svc: Services, account: str) -> dict[str, Any]:
    st = store(svc)
    box = st.box(account)
    out: dict[str, Any] = {"available": True, "on": bool(box), "server": server(svc, account)}
    out["username"] = out["server"]["username"]
    out["address"] = out["username"]
    out["passwords"] = [
        {
            "id": r["id"],
            "name": r["name"],
            "created": r["created"],
            "last_used": r["used"],
            "ready": r["wrap"] is not None,
        }
        for r in st.passwords(account)
    ]
    out["folders"] = folders(svc, account) if box else []
    return out


def notice(svc: Services, account: str, box: str, name: str, first: bool) -> threading.Thread:
    """A mail in the member's own INBOX whenever a mail-app password is made: whoever can sign
    as the member (a chat session, the signer) could make one, and this tells the member."""
    from . import mail

    dom = mail.domain(svc) or host(svc.settings) or "localhost"
    to = address_of(svc, account) or f"{box}@{dom}"
    when = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime())
    msg = EmailMessage()
    msg["From"] = formataddr(("Belfry", f"postmaster@{dom}"))
    msg["To"] = to
    msg["Subject"] = "Mail apps were turned on" if first else "A new mail-app password was made"
    msg["Date"] = formatdate(localtime=False)
    msg["Message-ID"] = make_msgid(domain=dom)
    opening = (
        f'Mail apps were turned on for your address, with a first password named "{name}"'
        if first
        else f'A new mail-app password named "{name}" was made for your address'
    )
    msg.set_content(
        f"{opening} ({when}).\n\n"
        "If this was you, there is nothing to do.\n\n"
        "If it wasn't, someone can act in your name: in your Belfry app, delete that password "
        "(or turn mail apps off, which deletes this mailbox), then sign out of the devices you "
        "don't recognise.\n"
    )
    data = msg.as_bytes(policy=email.policy.SMTP)  # CRLF line ends, as LMTP wants
    t = threading.Thread(
        target=_deliver, args=(svc, box, data, "notice"), name="imap-notice", daemon=True
    )
    t.start()
    return t


_member_locks: dict[str, threading.Lock] = {}


def _member_lock(account: str) -> threading.Lock:
    with _lock:
        return _member_locks.setdefault(account, threading.Lock())


def api(svc: Services, caller: str, data: dict[str, Any]) -> dict[str, Any]:
    from . import whois
    from .holder_invites import ApiError

    if not turned_on(svc.settings):
        raise ApiError(409, "imap_off", "This belfry has mail apps turned off.")
    kind = whois.kinds(svc).get(caller)
    if kind == "guest":
        raise ApiError(403, "guest", "Mail apps are for members.")
    if kind == "agent":
        raise ApiError(403, "agent", "Mail apps are for members, not agents.")
    if kind != "member":
        raise ApiError(403, "not_member", "Mail apps are for members.")
    action = str(data.get("action") or "status")
    st = store(svc)
    # one change at a time per member; never the store's own lock, which Dovecot's userdb
    # lookup needs while doveadm makes the keys
    with _member_lock(caller):
        box = st.box(caller)
        if action == "status":
            return status(svc, caller)
        if action == "on":
            if box:
                raise ApiError(409, "already_on", "Mail apps are on already.")
            name = _name(data)
            box = "m" + secrets.token_hex(8)
            value = secrets.token_bytes(32)
            st.add_box(caller, box)  # Dovecot's userdb asks for it while making the keys
            try:
                make_keys(svc, box, value.hex())
            except Exception as exc:  # noqa: BLE001
                st.drop(caller)
                log.warning("imap: a mailbox's keys were not made: %r", exc)
                raise ApiError(
                    503, "imap_unavailable", "The mailbox service is not answering."
                ) from exc
            password, row = make_password(caller, name, value, set())
            st.add_password(row)
            notice(svc, caller, box, name, first=True)
            log.info("imap: a member turned mail apps on")
            return {
                "on": True,
                "password": password,
                "id": row["id"],
                "name": name,
                "server": server(svc, caller),
            }
        if not box:
            raise ApiError(409, "not_on", "Mail apps are off for you.")
        if action == "off":
            # the passwords first: from here the mailbox can never be opened again; the box
            # stays known until its folders are deleted (doveadm asks the userdb for it)
            st.drop_passwords(caller)
            wipe(svc, box)
            st.drop(caller)
            log.info("imap: a member turned mail apps off; their mailbox is deleted")
            return {"on": False, "deleted": True}
        rows = st.passwords(caller)
        if action == "create":
            name = _name(data)
            if len(rows) >= MAX_PASSWORDS:
                raise ApiError(409, "too_many", f"At most {MAX_PASSWORDS} passwords.")
            # a new password works from the start or not at all: it needs a working one typed
            # in here. Never "waiting" to be filled at a later login (whoever can sign as the
            # member could otherwise make one and read the mailbox at the member's next login).
            unlock = str(data.get("unlock") or "")
            if not unlock:
                raise ApiError(
                    422,
                    "unlock_needed",
                    "Type one of your working mail-app passwords to make another.",
                )
            if _too_many("unlock:" + caller, FAILS_PER_BOX):
                raise ApiError(401, "wrong_unlock", "That password does not work.")
            try:
                _, _, _, value = open_with(svc, caller, unlock)
            except (Refused, Unknown) as exc:
                _failed("unlock:" + caller)
                raise ApiError(401, "wrong_unlock", "That password does not work.") from exc
            taken = {r["id"] for r in rows}
            password, row = make_password(caller, name, value, taken)
            while st.password(row["id"]) is not None:  # ids are unique across members
                password, row = make_password(caller, name, value, taken | {row["id"]})
            st.add_password(row)
            notice(svc, caller, box, name, first=False)
            return {"password": password, "id": row["id"], "name": name, "ready": True}
        if action == "delete":
            pid = str(data.get("id") or "")
            row = next((r for r in rows if r["id"] == pid), None)
            if row is None:
                raise ApiError(404, "unknown_password", "No such password.")
            ready = [r for r in rows if r["wrap"] is not None]
            if row["wrap"] is not None and len(ready) == 1:
                raise ApiError(
                    409,
                    "last_password",
                    "This is your last working password: turn mail apps off instead.",
                )
            st.delete_password(pid)
            return {"deleted": pid}
    raise ApiError(422, "invalid", "Unknown action.")


# ── sending (mailsubmit.py) ─────────────────────────────────────────────────────────────────
def session_token(svc: Services, account: str, pid: str) -> str:
    until = int(time.time()) + SESSION_SECONDS
    body = f"{account}.{pid}.{until}"
    sig = hmac.new(svc.settings.hook_token.encode(), b"imap-session:" + body.encode(), "sha256")
    return f"{body}.{sig.hexdigest()}"


def session_account(svc: Services, token: str) -> str | None:
    parts = (token or "").split(".")
    if len(parts) != 4:
        return None
    account, pid, until, sig = parts
    body = f"{account}.{pid}.{until}"
    want = hmac.new(svc.settings.hook_token.encode(), b"imap-session:" + body.encode(), "sha256")
    if not hmac.compare_digest(want.hexdigest(), sig) or not until.isdigit():
        return None
    if int(until) < time.time():
        return None
    row = store(svc).password(pid)
    if row is None or row["account"] != account or not is_member(svc, account):
        return None
    return account


def send(
    svc: Services, account: str, envelope_from: str, rcpts: list[str], raw: bytes
) -> tuple[int, str]:
    """A mail from a member's mail app: checked like the apps' mail (mail.submit), and for a
    group the sent card in its chat."""
    from . import mail

    try:
        rcpts, code, answer, sent = mail.submit(svc, account, envelope_from, rcpts, raw)
    except mail.MailError as exc:
        return exc.code, exc.message
    log.info("imap: out from a mail app to %d recipients: %s", len(rcpts), code)
    if sent and 200 <= code < 300:
        channel, msg = sent
        root = None
        try:
            root = mail.thread_of(svc, channel, mail.message_refs(msg))
        except Exception:  # noqa: BLE001
            root = None
        try:
            mail.sent_card(
                svc, channel, account, msg, rcpts, (root or {}).get("id", ""), via="mail-client"
            )
        except Exception as exc:  # noqa: BLE001 — the mail is gone; the card is a courtesy
            log.warning("imap: sent card in %s failed: %r", channel, exc)
    return code, answer


# ── the internal endpoints ──────────────────────────────────────────────────────────────────
def lines(state: str, fields: dict[str, str] | None = None) -> PlainTextResponse:
    body = state + "\n" + "".join(f"{k}={v}\n" for k, v in (fields or {}).items())
    return PlainTextResponse(body, headers={"Cache-Control": "no-store"})


def auth_answer(svc: Services, form: dict[str, str]) -> tuple[str, dict[str, str]]:
    if not turned_on(svc.settings):
        return "unknown", {}
    try:
        _, box, _, value = check_login(
            svc, form.get("user", ""), form.get("password", ""), form.get("ip", "")
        )
    except Unknown:
        return "unknown", {}
    except Refused as exc:
        log.info("imap: a login refused (%s)", exc)
        return "fail", {}
    return "ok", {"user": box, "userdb_mail_crypt_private_password": (value or b"").hex()}


def userdb_answer(svc: Services, form: dict[str, str]) -> tuple[str, dict[str, str]]:
    if not turned_on(svc.settings):
        return "unknown", {}
    box = form.get("user", "")
    if not re.fullmatch(r"m[0-9a-f]{16}", box) or store(svc).account_of(box) is None:
        return "unknown", {}
    out = {
        "home": f"/srv/mail/{box}",
        # the quota plugin's limit for this mailbox (IMAP_QUOTA): mail over it is refused
        "quota_rule": f"*:storage={svc.settings.imap_quota}",
    }
    with _lock:
        value = _window.get(box)
    if value:
        out["mail_crypt_private_password"] = value
    return "ok", out


def register(app: FastAPI) -> None:
    from .holder_invites import ApiError, authenticate

    def allowed(request: Request) -> bool:
        expected = request.app.state.services.settings.hook_token
        got = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
        return bool(expected and got) and hmac.compare_digest(got, expected)

    async def form(request: Request) -> dict[str, str]:
        body = (await request.body()).decode("utf-8", "replace")
        return dict(urllib.parse.parse_qsl(body, keep_blank_values=True))

    @app.post("/internal/imap/auth")
    async def imap_auth(request: Request):
        if not allowed(request):
            return JSONResponse({"error": "invalid token"}, status_code=401)
        state, fields = await run_in_threadpool(
            auth_answer, request.app.state.services, await form(request)
        )
        return lines(state, fields)

    @app.post("/internal/imap/userdb")
    async def imap_userdb(request: Request):
        if not allowed(request):
            return JSONResponse({"error": "invalid token"}, status_code=401)
        state, fields = await run_in_threadpool(
            userdb_answer, request.app.state.services, await form(request)
        )
        return lines(state, fields)

    @app.post("/internal/imap/login")
    async def imap_login(request: Request):
        if not allowed(request):
            return JSONResponse({"error": "invalid token"}, status_code=401)
        s = request.app.state.services
        data = await request.json()
        if not turned_on(s.settings) or not isinstance(data, dict):
            return JSONResponse({"ok": False})
        try:
            account, _, pid, _ = await run_in_threadpool(
                check_login,
                s,
                str(data.get("user", ""))[:320],
                str(data.get("password", ""))[:200],
                str(data.get("ip", ""))[:64],
                False,
            )
        except (Unknown, Refused):
            return JSONResponse({"ok": False})
        return JSONResponse({"ok": True, "session": session_token(s, account, pid)})

    @app.post("/internal/imap/send")
    async def imap_send(request: Request):
        if not allowed(request):
            return JSONResponse({"error": "invalid token"}, status_code=401)
        s = request.app.state.services
        if not turned_on(s.settings):
            return JSONResponse({"code": 554, "message": "5.7.1 Mail apps are off here."})
        account = session_account(s, request.headers.get("x-session", ""))
        if account is None:
            return JSONResponse({"code": 530, "message": "5.7.0 Log in again."})
        raw = await request.body()
        if len(raw) > s.settings.mail_max_bytes:
            return JSONResponse({"code": 552, "message": "5.3.4 This mail is too big."})
        rcpts = [r for r in request.headers.get("x-rcpt", "").split(",") if r]
        code, message = await run_in_threadpool(
            send, s, account, request.headers.get("x-mail-from", ""), rcpts, raw
        )
        return JSONResponse({"code": code, "message": message})

    @app.post(PATH)
    async def imap_api(request: Request) -> JSONResponse:
        s = request.app.state.services
        body = await request.body()
        caller = authenticate(
            s, request.app.state.api_seen, request.headers.get("authorization"), "POST", PATH, body
        )
        try:
            data: Any = json.loads(body or b"{}")
        except ValueError:
            data = None
        if not isinstance(data, dict):
            raise ApiError(400, "invalid_json", "Send a JSON object.")
        out = await run_in_threadpool(api, s, caller, data)
        return JSONResponse(out, headers={"Cache-Control": "no-store"})


# ── the console: belfry.<domain>/mail-apps, admins turn it on or off for the belfry ──────────
CONSOLE_PATH = "/console/mail-apps"


def console_html(svc: Services, who: dict[str, Any] | None) -> str:
    from html import escape as e

    if who is None:
        return (
            '<h1>Mail apps</h1><p class="muted">Only admins change this.</p>'
            f'<a class="btn" href="/login?to={e(urllib.parse.quote("/mail-apps"))}">Sign in</a>'
        )
    if not who.get("admin"):
        return '<h1>Mail apps</h1><p class="bad">Only admins change this.</p>'
    on = turned_on(svc.settings)
    what = (
        "<p>Members can read and send their mail with an ordinary mail app (IMAP and SMTP). "
        "Each member turns it on for themselves; their mailbox is encrypted and opens only with "
        "their own app passwords.</p>"
        "<p>The server needs ports 993, 465 and 587 open in its firewall.</p>"
    )
    state = (
        "<p><strong>On.</strong> Turning it off removes the mail service; members' mailboxes "
        "stay, encrypted, until it is turned on again.</p>"
        if on
        else "<p><strong>Off.</strong></p>"
    )
    label = "Turn mail apps off" if on else "Turn mail apps on"
    return (
        f"<h1>Mail apps</h1>{what}{state}"
        f'<form method="post" action="/mail-apps"><input type="hidden" name="csrf" '
        f'value="{e(who["csrf"])}"><input type="hidden" name="on" value="{"0" if on else "1"}">'
        f'<button class="btn" type="submit">{label}</button></form>'
    )


def register_console(app: FastAPI) -> None:
    from fastapi import Form
    from fastapi.responses import HTMLResponse

    from . import console, flash, mypass, setup

    async def viewer(request: Request) -> dict[str, Any] | None:
        services = request.app.state.services
        sess = console.read_session(services, request.cookies.get(console.COOKIE))
        return await run_in_threadpool(console.viewer, services, sess) if sess else None

    @app.get(CONSOLE_PATH, response_class=HTMLResponse)
    async def mail_apps_page(request: Request):
        services = request.app.state.services
        who = await viewer(request)
        msg, err = flash.peek(request, services)
        from html import escape as e

        note = (f'<p class="ok">{e(msg)}</p>' if msg else "") + (
            f'<p class="bad">{e(err)}</p>' if err else ""
        )
        return HTMLResponse(
            console.frame("Mail apps", "/mail-apps", who, note + console_html(services, who)),
            headers={"Cache-Control": "no-store"},
        )

    @app.post(CONSOLE_PATH)
    async def mail_apps_set(request: Request, csrf: str = Form(""), on: str = Form("")):
        services = request.app.state.services
        who = await viewer(request)
        origin = request.headers.get("origin")
        if (
            who is None
            or not who.get("admin")
            or on not in ("0", "1")
            or not secrets.compare_digest(csrf or "", who.get("csrf") or "x")
            or (origin and origin != mypass._origin(console.console_url(services.settings)))
        ):
            return flash.redirect(services, "/mail-apps", err="Only admins change this.")
        try:
            await run_in_threadpool(
                setup.write_pending,
                services.settings,
                {"BELFRY_IMAP": on},
                who.get("name") or who.get("email") or "an admin",
            )
        except (ValueError, OSError) as exc:
            log.warning("imap: the setting was not written: %s", exc)
            return flash.redirect(
                services, "/mail-apps", err="This belfry can't change this from here yet."
            )
        return flash.redirect(
            services,
            "/mail-apps",
            msg="Saved. The server applies it in a few minutes.",
        )


__all__ = ["register", "register_console", "api", "after_delivery", "document", "turned_on", "send"]
