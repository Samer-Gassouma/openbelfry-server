"""The members' pages: ``https://members.<domain>`` (MEMBERS_URL, docs/members-site.md, SRV-133…).

The owner, 2026-12-21: "Make sure there is a default members only website on members.domain
that requires you to connect as a member of the belfry, a member being defined as someone that
has ever been accepted / invited by someone else already a member of the belfry."

A host of its own, like the drop boxes' (drops.py). It answers three things and nothing else:

- its own sign-in (``/me/login``, the e-mail and 6-digit code page of passlogin.py), which makes
  a session of this host only (the claim ``host``: taken here, and nowhere else);
- to someone signed in who may enter (``may_enter``): the files an admin published, kept on
  the box (MEMBERS_SITE_DIR, ``current/``), or the default page while there are none;
- to someone signed in who may not: one fixed page.

Signed out, every path leads to the sign-in page; no content, and nothing of the address asked
for, is ever shown. The pages carry no API of the belfry, no pass, no console.

Publishing (``publish``): the whole content, or only some folders of it (``paths``), replaced
from a set of checked files; the version before is kept as one folder (``previous/``). By the
server's command (``belfry members-site publish DIR``) or by a belfry admin over the API
(``POST /api/members-site/publish``, a zip).

Off (no MEMBERS_URL, or a belfry that signs in with Authentik): no host, no belfry.json entry,
the API answers 404, and nothing here touches a request.
"""

from __future__ import annotations

import base64
import binascii
import io
import json
import logging
import mimetypes
import os
import re
import secrets
import shutil
import threading
import time
import urllib.parse
import zipfile
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from starlette.concurrency import run_in_threadpool
from starlette.responses import Response

from .core import Services, m2o_id

log = logging.getLogger(__name__)

HOST_CLAIM = "members"  # a session made on this host says so, and is no session anywhere else
ON_HOST = "belfry_members"  # the request's scope: this request came in on the members' host
API = "/api/members-site/publish"
SIGN_IN_NOTE = "This part of the website is for members."

_SIGN_IN = {  # the sign-in of this host (passlogin.py): its page and the steps the page posts
    "/me/login",
    "/me/login/send",
    "/me/login/verify",
    "/me/login/passkey/options",
    "/me/login/passkey/verify",
}
LOGOUT = "/me/logout"
_LOOK = ("/theme/", "/static/", "/brand/")  # the pages' stylesheets, scripts and logo

# One part of a path: letters, digits, ``.``, ``_`` and ``-``; never empty, never starting with a
# dot (so no ``.``, ``..``, ``.git``, ``.env``).
SEGMENT = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9._-]*")
MAX_PATH = 200
# After a sign-in here: a path of this host and nothing else (no query, no other host).
AFTER = re.compile(r"^/(?:[A-Za-z0-9_-][A-Za-z0-9._-]*/?)*$")

# What may be published, and how it is served. Text, Markdown, HTML, styles, scripts, images, PDF.
TYPES = {
    ".html": "text/html; charset=utf-8",
    ".htm": "text/html; charset=utf-8",
    ".md": "text/markdown; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".avif": "image/avif",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
    ".pdf": "application/pdf",
}
MAX_FILES = 2000
MAX_ZIP = 20 * 1024 * 1024  # the API's upload
MAX_TOTAL = 200 * 1024 * 1024  # the files of one version, unpacked (also the server's command)
MAX_FILE = 50 * 1024 * 1024
MAX_SCOPES = 10

# As strict as the console's (infra/proxy/Caddyfile), and stricter on scripts: a published page
# runs scripts from files of this host only, never inline ones.
CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; font-src 'self'; connect-src 'self'; form-action 'self'; "
    "base-uri 'self'; object-src 'none'; frame-ancestors 'none'"
)
HEADERS = {
    "Cache-Control": "private, no-store",
    "X-Robots-Tag": "noindex",
    "Content-Security-Policy": CSP,
    "Referrer-Policy": "no-referrer",
}


# ── the host ────────────────────────────────────────────────────────────────────────────────
def home(settings: Any) -> str:
    """``https://members.<domain>`` when the belfry has the members' pages, else "": no
    MEMBERS_URL (or one that is no http(s) address), or a belfry that signs in with Authentik
    (the sign-in page here is the belfry's own)."""
    url = (getattr(settings, "members_url", "") or "").strip().rstrip("/")
    own = (getattr(settings, "pass_signin", "") or "belfry").strip().lower() != "authentik"
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return ""
    if not own or parts.scheme not in ("https", "http") or not parts.netloc or "@" in parts.netloc:
        return ""
    return f"{parts.scheme}://{parts.netloc}"


def on_host(request: Request) -> bool:
    """This request came in on the members' host (``handle`` marked it)."""
    return bool(request.scope.get(ON_HOST))


def after(request: Request) -> str:
    """Where a sign-in on this host goes on to: the page asked for before it, kept in the
    sign-in's cookie; anything that is not a plain path of this host is the front page."""
    from . import passlogin

    to = request.cookies.get(passlogin.NEXT) or ""
    return to if _plain_path(to) else "/"


def _plain_path(path: str) -> bool:
    return (
        len(path) <= MAX_PATH
        and bool(AFTER.match(path))
        and "//" not in path
        and not path.startswith("/me/")
    )


# ── who gets in ─────────────────────────────────────────────────────────────────────────────
# A pass that ended without anybody taking the person out still says "was accepted once": it
# expired, or the register closed it for its own bookkeeping.
ENDED_QUIETLY = frozenset(
    {
        "became a member",  # guests.became_member: the guest passes of someone now a member
        "signed in with their own account",  # guests: the placeholder of a guest who had one
        "moved to the account of the same address",  # sales: two contacts of one person
        "their member left",  # agents.closed: an agent whose member's membership ended
    }
)
# A pass an admin, a steward or (for an agent) its member closed: the person was taken out.
REMOVED = frozenset(
    {
        "removed by an admin",  # console.remove_member
        "steward",  # the steward's page and POST /admin/passes/<id>/revoke
        "agent removed by a steward",  # belfryagents
        "removed by its member",  # agents: a member took their own agent out
    }
)
APPROVED = ("approved", "paid", "in")  # an application to an event a host said yes to
_PASS_FIELDS = (
    "partner_id",
    "state",
    "tier",
    "keycast_pubkey",
    "own_pubkey",
    "revoke_reason",
    "guest_inviter",
)
DEPTH = 6  # how far "invited by someone who was invited by…" is followed
CACHE_SECONDS = 30.0
_cache: dict[int, tuple[float, bool]] = {}
_cache_lock = threading.Lock()


def forget() -> None:
    """Nothing kept from before (tests; and after a change that must show at once)."""
    with _cache_lock:
        _cache.clear()


def is_admin(svc: Services, partner_id: int) -> bool:
    """PARTNER is one of the belfry's admins today."""
    from . import console, invite

    fields = ["email", "belfry_steward"] if invite.own(svc) else ["email"]
    try:
        row = svc.odoo.read_one("res.partner", int(partner_id), fields) or {}
    except Exception as exc:  # noqa: BLE001 — unreadable: not an admin here
        log.warning("members' pages: contact not readable: %s", type(exc).__name__)
        return False
    if row.get("belfry_steward"):
        return True
    email = (row.get("email") or "").strip().lower()
    return bool(email) and email in console.admin_emails(svc)


def may_enter(svc: Services, partner_id: int | None) -> bool:
    """Whether this person reads the members' pages.

    The rule (the owner, 2026-12-21): a member is "someone that has ever been accepted /
    invited by someone else already a member of the belfry". Read from the register:

    IN
    - an admin of the belfry (``res.partner.belfry_steward``, or the stewards list): the first
      admin was accepted by nobody, and is where every chain of invitations starts;
    - anyone who holds or has held a pass of a member tier (any ``belfry.pass.tier`` but
      ``guest``): a member (invited by a member's link, added by an admin, an application an
      admin accepted, a printed card that brings people in as members, a membership sold by the
      belfry), an admin, a member's own agent (tier ``agent``);
    - a guest somebody who may enter invited: a guest pass whose ``guest_inviter`` is the key
      of a person who may enter themselves (a channel's guest link, "add to this channel", a
      meeting's guest held by a member, an agent invited as a guest, a printed card's guests
      when the person who started the card may enter);
    - a guest a host accepted: an application to an event recorded at the belfry (the
      ``applications`` table of events.sqlite) for one of the person's keys, in state approved,
      paid or in, with the host who decided (``decided_by``) someone who may enter.

    A pass counts while it is ``active``, and still once it is ``expired`` or was closed by the
    register's own bookkeeping (ENDED_QUIETLY): "ever" accepted. A ``pending`` pass (nobody
    accepted yet, or the address is not confirmed) never counts.

    OUT
    - accounts nobody accepted: someone who wrote on a public page of the website or opened a
      request (``web_guest``: a guest pass with no inviter), the reader of a printed card's
      topic, an applicant to the belfry not yet accepted (no pass at all), an applicant to an
      event not yet accepted (a pending pass);
    - a ticket taken or bought without a host's decision (a guest pass of an event with no
      inviter and no approved application), a pass given away by a buyer's link;
    - someone taken out: once any of their passes was closed by an admin, a steward or, for an
      agent, its member (REMOVED), what they held before no longer counts. Only a pass that is
      active today (they were let in again) brings them back;
    - a pass closed for money (refund, chargeback, credit note) or for any reason this module
      does not know: it does not count.

    Could not be decided from the register, so read strictly (OUT):
    - a host's yes to an old-style join request (a 9021 on the groups relay, answered by a
      9000): it leaves no record at the belfry, and looks the same as a free ticket taken by
      oneself;
    - being let into a channel or a group by its steward (a 9000 on the relay): no pass is made
      for it; the person already has whatever standing their own passes give;
    - being removed from one channel or group (a 9001 on the relay): the register does not
      know, so it changes nothing here;
    - a person whose passes had all ended before an admin "removed" them in the console: that
      removal closes active passes only and leaves no mark, so they still count as accepted
      once.

    The answer is kept for CACHE_SECONDS per person."""
    if not partner_id:
        return False
    pid = int(partner_id)
    now = time.monotonic()
    with _cache_lock:
        hit = _cache.get(pid)
        if hit and now - hit[0] < CACHE_SECONDS:
            return hit[1]
    try:
        allowed = _enters(svc, pid, set(), DEPTH)
    except Exception as exc:  # noqa: BLE001 — the register can't be read: nobody is let in
        log.warning("members' pages: the register could not be read: %s", type(exc).__name__)
        return False
    with _cache_lock:
        if len(_cache) > 5000:
            _cache.clear()
        _cache[pid] = (now, allowed)
    return allowed


def _passes(svc: Services, domain: list[list[Any]]) -> list[dict[str, Any]]:
    from . import core

    return svc.odoo.search_read("belfry.pass", domain, core.pass_fields(svc, *_PASS_FIELDS))


def _counts(p: dict[str, Any]) -> bool:
    """This pass says "accepted", today or once (see may_enter)."""
    state = p.get("state")
    if state in ("active", "expired"):
        return True
    return state == "revoked" and (p.get("revoke_reason") or "") in ENDED_QUIETLY


def _enters(svc: Services, pid: int, seen: set[int], depth: int) -> bool:
    if pid in seen or depth < 0:
        return False  # a circle of invitations lets nobody in by itself
    seen = seen | {pid}
    if is_admin(svc, pid):
        return True
    rows = [
        p for p in _passes(svc, [["partner_id", "=", pid]]) if m2o_id(p.get("partner_id")) == pid
    ]
    accepted: list[dict[str, Any]] = []
    asked: dict[str, bool] = {}

    def invited(key: str) -> bool:
        if key not in asked:
            asked[key] = _key_enters(svc, key, seen, depth - 1)
        return asked[key]

    keys = {k for p in rows for k in (p.get("keycast_pubkey"), p.get("own_pubkey")) if k}
    hosted = _approved_by(svc, keys)
    for p in rows:
        if not _counts(p):
            continue
        if (p.get("tier") or "member") != "guest":
            accepted.append(p)
        elif (p.get("guest_inviter") and invited(str(p["guest_inviter"]))) or any(
            invited(h) for h in hosted
        ):
            accepted.append(p)
    if any(p.get("state") == "active" for p in accepted):
        return True
    if any(p.get("state") == "revoked" and (p.get("revoke_reason") or "") in REMOVED for p in rows):
        return False
    return bool(accepted)


def _key_enters(svc: Services, pubkey: str, seen: set[int], depth: int) -> bool:
    """The person who holds (or held) PUBKEY may enter."""
    if not re.fullmatch(r"[0-9a-f]{64}", pubkey or "") or depth < 0:
        return False
    partners = {
        m2o_id(p.get("partner_id"))
        for field in ("keycast_pubkey", "own_pubkey")
        for p in _passes(svc, [[field, "=", pubkey]])
    }
    return any(_enters(svc, int(p), seen, depth) for p in partners if p)


def _approved_by(svc: Services, keys: set[str]) -> set[str]:
    """The hosts who said yes to an application to an event by one of KEYS (events.sqlite)."""
    from . import invite

    if not keys or not invite.own(svc):
        return set()
    try:
        from . import events

        marks = ",".join("?" for _ in keys)
        rows = events.store(svc).rows(
            f"SELECT state, decided_by FROM applications WHERE pubkey IN ({marks})",  # noqa: S608
            tuple(sorted(keys)),
        )
    except Exception as exc:  # noqa: BLE001 — no events here: nobody was accepted by a host
        log.warning("members' pages: applications not readable: %s", type(exc).__name__)
        return set()
    return {str(r["decided_by"]) for r in rows if r["state"] in APPROVED and r["decided_by"]}


def signin_member(svc: Services, email: str) -> dict[str, Any] | None:
    """Who may start a sign-in on this host with EMAIL: whoever signs in anywhere else (an
    active pass, an admin), and someone whose passes have all ended but who may enter: the same
    shape as apps.member_by_email. The key is the contact's (``belfry_npub``): the code step
    answers with it. Someone who may not enter and holds no active pass gets no code."""
    from . import apps, nostr

    member = apps.signin_member(svc, email)
    if member is not None:
        return member
    email = (email or "").strip().lower()
    if "@" not in email:
        return None
    for p in svc.odoo.search_read(
        "res.partner", [["email", "=ilike", email]], ["name", "email", "belfry_npub"], limit=5
    ):
        if (p.get("email") or "").strip().lower() != email:  # =ilike's wildcards
            continue
        try:
            pubkey = nostr.to_hex_pubkey(p.get("belfry_npub") or "")
        except ValueError:
            continue
        if pubkey and may_enter(svc, p["id"]):
            return {
                "partner": p["id"],
                "pubkey": pubkey,
                "name": p.get("name") or email.split("@")[0],
                "email": email,
            }
    return None


# ── the content ─────────────────────────────────────────────────────────────────────────────
class PublishError(Exception):
    """A version that is not published: a fixed code and words for whoever sent it."""

    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def folder(settings: Any) -> Path | None:
    """Where the members' pages are kept (MEMBERS_SITE_DIR), or None when nowhere."""
    raw = (getattr(settings, "members_site_dir", "") or "").strip()
    return Path(raw) if raw else None


def _current(settings: Any) -> Path | None:
    base = folder(settings)
    return base / "current" if base else None


def clean_path(name: str) -> str:
    """A file's path in the site (``/handbook/index.md``) from the name it came with, or raises
    PublishError ``invalid_path``: every part of SEGMENT, a known kind of file, not too long."""
    raw = str(name or "")
    if raw.startswith("./"):
        raw = raw[2:]
    bad = PublishError(
        422,
        "invalid_path",
        "A file's path is made of letters, digits, '.', '_' and '-', with no part starting "
        "with a dot, and ends in a kind of file the members' pages take.",
    )
    if not raw or raw.startswith("/") or "\\" in raw or "\x00" in raw or len(raw) > MAX_PATH:
        raise bad
    parts = raw.split("/")
    if not all(SEGMENT.fullmatch(p) for p in parts):
        raise bad
    if os.path.splitext(parts[-1])[1].lower() not in TYPES:
        raise PublishError(
            422,
            "invalid_type",
            "The members' pages take text, Markdown, HTML, CSS, JavaScript, images and PDF.",
        )
    if parts[0] == "me":  # this host's own sign-in lives there
        raise PublishError(422, "invalid_path", "The folder /me is the sign-in's own.")
    return "/" + "/".join(parts)


def clean_scope(values: Any) -> list[str] | None:
    """``paths`` of a publish: folders (``/handbook/``) or single files (``/rules.md``) that are
    replaced; None for the whole site. Raises PublishError ``invalid_paths``."""
    from . import website

    try:
        scope = website.parse_paths(values)
    except website.PathsError as exc:
        raise PublishError(
            422,
            "invalid_paths",
            "paths: up to 10 folders ending with / (like /handbook/) or single files "
            "(like /rules.md).",
        ) from exc
    return scope


def files_from_zip(data: bytes) -> dict[str, bytes]:
    """The checked files of a zip (path → content). PublishError for one that is too big, has
    too many files, or holds a path or a kind of file that is not taken. Folders' own entries
    are skipped; nothing is ever written from here."""
    if len(data) > MAX_ZIP:
        raise PublishError(413, "too_large", "The zip is at most 20 MB.")
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, ValueError, EOFError) as exc:
        raise PublishError(422, "invalid_zip", "That is not a zip file.") from exc
    with archive:
        infos = [i for i in archive.infolist() if not i.is_dir()]
        if len(infos) > MAX_FILES:
            raise PublishError(413, "too_many", f"At most {MAX_FILES} files.")
        if not infos:
            raise PublishError(422, "empty", "The zip holds no file.")
        files: dict[str, bytes] = {}
        total = 0
        for info in infos:
            # a link in a zip (Unix mode S_IFLNK) is not a file of the site
            if (info.external_attr >> 16) & 0o170000 == 0o120000:
                raise PublishError(422, "invalid_path", "Links are not taken, only files.")
            path = clean_path(info.filename)
            total += info.file_size
            if info.file_size > MAX_FILE or total > MAX_TOTAL:
                raise PublishError(413, "too_large", "The files are too big once unpacked.")
            try:
                with archive.open(info) as f:
                    content = f.read(MAX_FILE + 1)
            except (zipfile.BadZipFile, RuntimeError, NotImplementedError, EOFError) as exc:
                raise PublishError(422, "invalid_zip", "A file of the zip can't be read.") from exc
            if len(content) > MAX_FILE:  # what the entry said about its size was not true
                raise PublishError(413, "too_large", "The files are too big once unpacked.")
            if path in files:
                raise PublishError(422, "invalid_path", "Two files of the zip have one path.")
            files[path] = content
    return files


def files_from_tar(data: bytes) -> dict[str, bytes]:
    """The checked files of a tar archive (the server's command pipes a folder in): as
    ``files_from_zip``, with dotfiles and whatever is no regular file left out silently, as the
    homepage's command does."""
    import tarfile

    files: dict[str, bytes] = {}
    total = 0
    try:
        with tarfile.open(fileobj=io.BytesIO(data)) as tar:
            for member in tar.getmembers():
                if not member.isfile():
                    continue
                parts = [p for p in member.name.split("/") if p not in ("", ".")]
                if not parts or any(p.startswith(".") for p in parts):
                    continue
                path = clean_path("/".join(parts))
                total += member.size
                if member.size > MAX_FILE or total > MAX_TOTAL:
                    raise PublishError(413, "too_large", "The files are too big.")
                f = tar.extractfile(member)
                if f is not None:
                    files[path] = f.read()
    except tarfile.TarError as exc:
        raise PublishError(422, "invalid_zip", "That is not an archive.") from exc
    if len(files) > MAX_FILES:
        raise PublishError(413, "too_many", f"At most {MAX_FILES} files.")
    if not files:
        raise PublishError(422, "empty", "No file to publish.")
    return files


def _in_scope(path: str, scope: list[str] | None) -> bool:
    from . import website

    return website.in_scope(path, scope)


def _tree(root: Path) -> dict[str, Path]:
    """Every file under ROOT by its path in the site."""
    out: dict[str, Path] = {}
    if not root.is_dir():
        return out
    for here, dirs, names in os.walk(root, followlinks=False):
        dirs[:] = [d for d in dirs if SEGMENT.fullmatch(d)]
        for n in names:
            full = Path(here) / n
            if SEGMENT.fullmatch(n) and full.is_file() and not full.is_symlink():
                out["/" + full.relative_to(root).as_posix()] = full
    return out


_publish_lock = threading.Lock()


def publish(
    settings: Any, files: dict[str, bytes], scope: list[str] | None = None
) -> dict[str, Any]:
    """FILES (checked: files_from_zip / files_from_tar) become the members' pages. With SCOPE
    only those folders and files change: there, the new files replace what was (a file that is
    no longer sent goes away); everything else stays. The version before is kept as
    ``previous/``, the one before that is dropped. Returns {files, added, changed, removed,
    paths}. PublishError ``no_storage`` when the belfry has no folder for them."""
    base = folder(settings)
    if base is None:
        raise PublishError(409, "no_storage", "This belfry has no folder for members' pages.")
    for path in files:  # checked again where they are written: never trust the caller alone
        if clean_path(path.lstrip("/")) != path:
            raise PublishError(422, "invalid_path", "A file's path is not valid.")
    new = {p: c for p, c in files.items() if _in_scope(p, scope)}
    with _publish_lock:
        try:
            base.mkdir(parents=True, exist_ok=True)
            current = base / "current"
            live = _tree(current)
            kept = (
                {} if scope is None else {p: f for p, f in live.items() if not _in_scope(p, scope)}
            )
            if len(kept) + len(new) > MAX_FILES:
                raise PublishError(413, "too_many", f"At most {MAX_FILES} files.")
            old = {p: f for p, f in live.items() if _in_scope(p, scope)}
            added = sorted(set(new) - set(old))
            removed = sorted(set(old) - set(new))
            changed = sorted(p for p in new if p in old and old[p].read_bytes() != new[p])
            for stale in base.glob(".new-*"):  # a publish that was cut short
                shutil.rmtree(stale, ignore_errors=True)
            fresh = base / f".new-{secrets.token_hex(6)}"
            fresh.mkdir()
            for path, src in kept.items():
                dest = fresh / path.lstrip("/")
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, dest)
            for path, content in new.items():
                dest = fresh / path.lstrip("/")
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(content)
            previous = base / "previous"
            if current.exists():
                shutil.rmtree(previous, ignore_errors=True)
                current.rename(previous)
            fresh.rename(current)
            (base / "published.json").write_text(
                json.dumps({"at": int(time.time()), "files": len(kept) + len(new)})
            )
        except OSError as exc:
            log.error("members' pages: not written: %s", type(exc).__name__)
            raise PublishError(500, "not_written", "The files could not be written.") from exc
    return {
        "files": len(kept) + len(new),
        "added": len(added),
        "changed": len(changed),
        "removed": len(removed),
        "paths": scope or [],
    }


def status(settings: Any) -> dict[str, Any]:
    """What the host serves: for ``belfry members-site status``."""
    base = folder(settings)
    current = _current(settings)
    files = _tree(current) if current else {}
    at = None
    if base is not None:
        try:
            at = int(json.loads((base / "published.json").read_text()).get("at") or 0) or None
        except (OSError, ValueError, AttributeError):
            at = None
    return {
        "url": home(settings),
        "folder": str(base) if base else "",
        "files": len(files),
        "published_at": at,
        "previous": bool(base and (base / "previous").is_dir()),
    }


def find(settings: Any, path: str) -> tuple[str, Path | str | None]:
    """What PATH of the host is: ("file", its Path) served as it is, ("markdown", its Path)
    rendered in the belfry's page, ("folder", the path with its /) to go to, ("empty", None)
    the front page of a site with nothing published, or ("none", None)."""
    root = _current(settings)
    parts = [p for p in path.split("/") if p]
    if len(path) > MAX_PATH or "\\" in path or not all(SEGMENT.fullmatch(p) for p in parts):
        return "none", None
    has_files = bool(root) and root.is_dir() and any(root.iterdir())
    if not has_files:
        return ("empty", None) if not parts else ("none", None)
    assert root is not None
    top = root.resolve()
    target = root.joinpath(*parts)

    def inside(p: Path) -> bool:
        try:
            return p.is_file() and not p.is_symlink() and p.resolve().is_relative_to(top)
        except OSError:
            return False

    if not parts or path.endswith("/"):
        for index, kind in (("index.html", "file"), ("index.md", "markdown")):
            if inside(target / index):
                return kind, target / index
        return "none", None
    if inside(target):
        ext = target.suffix.lower()
        if ext not in TYPES:
            return "none", None
        return ("markdown" if ext == ".md" else "file"), target
    if target.is_dir() and not target.is_symlink():
        return "folder", path + "/"
    md = target.with_name(target.name + ".md")
    if inside(md):
        return "markdown", md
    return "none", None


# ── the pages ───────────────────────────────────────────────────────────────────────────────
def _name() -> str:
    from . import theme

    return theme.current().name


_SIGN_OUT = (
    '<form method="post" action="/me/logout" style="margin-top:28px">'
    '<button class="quiet" type="submit" style="background:none;border:0;padding:0;'
    'color:inherit;opacity:.7;text-decoration:underline;cursor:pointer;font:inherit">'
    "Sign out</button></form>"
)


def _page(title: str, body: str, status: int = 200) -> HTMLResponse:
    from . import pages, theme

    return HTMLResponse(
        theme.frame(title, f'<div class="card prose">{body}</div>{pages.PAGE_STYLE}{_SIGN_OUT}'),
        status_code=status,
        headers=HEADERS,
    )


def default_page(svc: Services, admin: bool) -> HTMLResponse:
    import html

    name = html.escape(_name())
    how = ""
    if admin:
        from . import pages

        skill = f"{pages.skills_base(svc.settings)}/skills/members-site.md"
        how = (
            "<h2>How to publish</h2>"
            "<p>You are an admin of this belfry. Put the pages in a folder (Markdown or HTML, "
            "with an <code>index.md</code> or <code>index.html</code>), then on the server:</p>"
            "<p><code>belfry members-site publish FOLDER</code></p>"
            "<p>Or ask your agent to do it: "
            f'<a href="{html.escape(skill)}">the skill for members\' pages</a>.</p>'
        )
    return _page(
        "Members' pages",
        f"<h1>Members' pages</h1><p><strong>{name}</strong></p>"
        "<p>This is the members-only part of the website: only members who are signed in "
        "can read it. Nothing has been published here yet.</p>" + how,
    )


def not_member_page(svc: Services) -> HTMLResponse:
    import html

    domain = svc.settings.nip05_domain
    return _page(
        "For members",
        f"<h1>For members</h1><p>This part is for members of {html.escape(_name())}.</p>"
        f'<p><a class="btn" href="https://chat.{html.escape(domain)}/apply">Ask to join</a></p>',
        403,
    )


def not_found_page() -> HTMLResponse:
    return _page(
        "Not found",
        "<h1>Not found</h1><p>There is no such page here.</p>"
        '<p><a href="/">Members\' pages</a></p>',
        404,
    )


def _markdown(file: Path) -> HTMLResponse:
    from . import pages

    title, body = pages.render(file.read_text(encoding="utf-8", errors="replace"))
    return _page(title or "Members' pages", body)


def _file(file: Path) -> Response:
    kind = TYPES.get(file.suffix.lower()) or mimetypes.guess_type(file.name)[0]
    return Response(
        file.read_bytes(), media_type=kind or "application/octet-stream", headers=HEADERS
    )


def _session(request: Request) -> dict[str, Any] | None:
    """The session of this host on this request: one made here (HOST_CLAIM), else None."""
    from .mypass import SESSION_COOKIE, _verify

    claims = _verify(request.app.state.services, request.cookies.get(SESSION_COOKIE), "session")
    return claims if claims and claims.get("host") == HOST_CLAIM else None


def _serve(svc: Services, partner: int, path: str) -> Response:
    if not may_enter(svc, partner):
        return not_member_page(svc)
    kind, what = find(svc.settings, path)
    if kind == "file":
        return _file(what)  # type: ignore[arg-type]
    if kind == "markdown":
        return _markdown(what)  # type: ignore[arg-type]
    if kind == "folder":
        return RedirectResponse(str(what), status_code=302, headers=HEADERS)
    if kind == "empty":
        return default_page(svc, is_admin(svc, partner))
    return not_found_page()


async def handle(request: Request) -> Response | None:
    """The first thing every request meets (app.py). On the members' host: the answer, or None
    for what the routes serve there (the sign-in and the look). On every other host: None, after
    a session of this host was taken off the request (it is one here only), as a session of
    another host is taken off here."""
    from . import drops, passlogin
    from .mypass import SESSION_COOKIE, _secure, _verify

    services: Services = request.app.state.services
    base = home(services.settings)
    here = bool(base) and (
        request.headers.get("host", "").lower() == urllib.parse.urlsplit(base).netloc.lower()
    )
    raw = request.cookies.get(SESSION_COOKIE)
    if raw:
        claims = _verify(services, raw, "session")
        made_here = bool(claims) and claims.get("host") == HOST_CLAIM
        if made_here != here:
            drops._without_cookie(request.scope, SESSION_COOKIE)
            raw = None
    if not here:
        return None
    request.scope[ON_HOST] = True
    path = request.scope["path"]
    if path.startswith(_LOOK) or path in _SIGN_IN:
        return None
    if path == LOGOUT and request.method == "POST":
        origin = request.headers.get("origin")
        if origin and origin != base:
            return PlainTextResponse("Wrong origin.", status_code=403, headers=HEADERS)
        out = RedirectResponse("/", status_code=303, headers=HEADERS)
        out.delete_cookie(SESSION_COOKIE, path="/")
        return out
    if request.method not in ("GET", "HEAD"):
        return PlainTextResponse("Not found", status_code=404, headers=HEADERS)
    sess = _session(request) if raw else None
    if sess is None:
        # signed out: the sign-in page, whatever was asked for; the path is kept for after it
        # (only a plain path of this host; never shown)
        out = RedirectResponse("/me/login", status_code=303, headers=HEADERS)
        if _plain_path(path) and path != "/":
            out.set_cookie(
                passlogin.NEXT,
                path,
                max_age=passlogin.SECONDS,
                httponly=True,
                secure=_secure(services),
                samesite="lax",
                path="/me",
            )
        else:
            out.delete_cookie(passlogin.NEXT, path="/me")
        return out
    if path.startswith("/me/") or path == "/me":
        return not_found_page()
    return await run_in_threadpool(_serve, services, int(sess["partner"]), path)


# ── publishing over the API ─────────────────────────────────────────────────────────────────
def register(app: FastAPI) -> None:
    from . import retries
    from .holder_invites import ApiError, authenticate

    @app.post(API)
    @retries.repeatable
    async def api_publish(request: Request) -> JSONResponse:
        """A belfry admin publishes the members' pages: ``{"zip": "<base64>", "paths"?: […],
        "client_id"?}`` (NIP-98). docs/members-site.md."""
        from . import apps

        s: Services = request.app.state.services
        if not home(s.settings) or on_host(request):
            raise ApiError(404, "not_found", "This belfry has no members' pages.")
        body = await request.body()
        caller = authenticate(
            s, request.app.state.api_seen, request.headers.get("authorization"), "POST", API, body
        )
        admins = await run_in_threadpool(apps.admin_pubkeys, s)
        if caller not in admins:
            raise ApiError(403, "not_admin", "Only the belfry's admins publish members' pages.")
        try:
            data: Any = json.loads(body or b"{}")
        except ValueError:
            data = None
        await retries.begin(request, caller, data)  # a repeat is answered (docs/retries.md)
        if not isinstance(data, dict) or not isinstance(data.get("zip"), str):
            raise ApiError(400, "invalid_json", 'Send {"zip": "<base64 of a zip file>"}.')
        if len(data["zip"]) > MAX_ZIP * 4 // 3 + 1024:
            raise ApiError(413, "too_large", "The zip is at most 20 MB.")
        try:
            raw = base64.b64decode(data["zip"], validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ApiError(422, "invalid_zip", "zip: the file in base64.") from exc

        def work() -> dict[str, Any]:
            scope = clean_scope(data.get("paths"))
            return publish(s.settings, files_from_zip(raw), scope)

        try:
            out = await run_in_threadpool(work)
        except PublishError as exc:
            raise ApiError(exc.status, exc.code, exc.message) from exc
        log.info("members' pages: published, %s files", out["files"])
        return JSONResponse(
            {"ok": True, **out, "url": home(s.settings)}, headers={"Cache-Control": "no-store"}
        )


def cli(settings: Any, command: str, data: bytes = b"") -> int:
    """``python -m belfry_onboarding members-site-publish | members-site-status`` (the
    server's ``belfry members-site …``): the folder comes as a tar archive on stdin."""
    import sys

    if command == "members-site-status":
        st = status(settings)
        print(f"Members' pages: {st['url'] or 'off (no MEMBERS_URL)'}")
        if st["folder"]:
            when = (
                time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(st["published_at"]))
                if st["published_at"]
                else "never"
            )
            print(f"Published: {st['files']} files, last {when}")
            print(f"Previous version kept: {'yes' if st['previous'] else 'no'}")
        else:
            print("No folder for them (MEMBERS_SITE_DIR)")
        return 0
    try:
        out = publish(settings, files_from_tar(data))
    except PublishError as exc:
        print(f"Not published: {exc.message}", file=sys.stderr)
        return 2
    print(
        f"Members' pages published: {out['files']} files ({out['added']} new, "
        f"{out['changed']} changed, {out['removed']} removed). "
        f"{home(settings) or 'The host is off (MEMBERS_URL is empty).'}"
    )
    return 0


__all__ = [
    "API",
    "HOST_CLAIM",
    "SIGN_IN_NOTE",
    "PublishError",
    "after",
    "clean_path",
    "cli",
    "files_from_tar",
    "files_from_zip",
    "find",
    "folder",
    "forget",
    "handle",
    "home",
    "is_admin",
    "may_enter",
    "on_host",
    "publish",
    "register",
    "signin_member",
    "status",
]
