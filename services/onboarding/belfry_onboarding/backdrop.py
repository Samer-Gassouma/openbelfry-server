"""The community's backdrop behind the chat (UI-87, docs/branding.md §2): Belfry's pencil drawing
(the default), none, or the community's own picture, video, SVG drawing or live page.

Set by the belfry's stewards (its admins) from the chat's Belfry settings › Branding. It is part
of the branding: the object ``belfry_backdrop`` in the kind-0 profile of the belfry's own key,
next to ``picture``, ``banner`` and the colours (branding.py), and it shows in belfry.json's
``branding.backdrop`` and in ``GET /api/branding``.

Files are uploaded by the app to the belfry's own Blossom first (the path every photo takes);
the steward then saves ``POST /api/backdrop`` naming each file by its sha256. The belfry fetches
each one from its Blossom and checks it by its first bytes, its size and, for an SVG or a live
page, its content, before it is ever announced.

Only what was uploaded is stored (``files``: "light.wide", "light.tall", "dark.wide",
"dark.tall"). The answer fills the missing forms from the uploaded ones (``auto``): the same mode's
other form first (cut to fit, keeping the bottom and the middle), then the other mode's (light
to dark with ``veil``, a fixed black veil). The apps draw what they are given.

A live page is one HTML file. The belfry keeps a copy and serves it at
``belfry.<domain>/api/v1/backdrop/page/<sha256>.html`` with a policy that forbids every network
request and makes its origin opaque (``sandbox allow-scripts``); the apps put it in a sandboxed
frame from the fetched text and feed it the open channels' activity by postMessage.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from . import imagedim, retries
from .core import Services

log = logging.getLogger(__name__)

PATH = "/api/backdrop"
PAGE_PATH = "/api/backdrop/page/{name}"
FIELD = "belfry_backdrop"  # in the belfry key's kind-0 profile
KINDS = ("drawing", "none", "picture", "video", "svg", "live")
OWN = ("picture", "video", "svg", "live")  # the community's own: never the pencil town
SLOTS = ("light.wide", "light.tall", "dark.wide", "dark.tall")
VEIL = 0.45  # the black veil over a light picture used in dark mode (0 = none, 1 = black)
SHA = re.compile(r"^[0-9a-f]{64}$")
NAME = re.compile(r"^[^/\\\x00-\x1f]{1,80}$")

MB = 1024 * 1024
LIMITS = {"picture": 5 * MB, "svg": 1 * MB, "video": 20 * MB, "page": 1 * MB}
PICTURES = ("image/jpeg", "image/png", "image/webp")

# An SVG is shown as a picture (an <img>, never inline): it may move (CSS / SMIL) but nothing in
# it reaches out or runs. The belfry refuses one with any of these rather than rewrite it.
SVG_REFUSED = [
    re.compile(p, re.I)
    for p in (
        r"<\s*script",
        r"<\s*foreignObject",
        r"<\s*(iframe|embed|object|audio|video|use\b[^>]*href\s*=\s*['\"](?!#))",
        r"\bon[a-z]+\s*=",
        r"javascript:",
        r"@import",
        r"url\(\s*['\"]?\s*(?!#|data:image/)",
        r"(?:xlink:)?href\s*=\s*['\"]\s*(?!#|data:image/)",
        r"<!ENTITY",
    )
]
# A live page navigates nowhere by itself: a refresh to elsewhere is refused (the chat's own
# policy refuses its frame going anywhere, docs/branding.md §2.5).
PAGE_REFUSED = [re.compile(r"http-equiv\s*=\s*['\"]?\s*refresh", re.I)]

# what the live page may use: what is in its own file, nothing from anywhere
PAGE_POLICY = (
    "default-src 'none'; script-src 'unsafe-inline' data: blob:; "
    "style-src 'unsafe-inline' data: blob:; img-src data: blob:; media-src data: blob:; "
    "font-src data:; connect-src 'none'; frame-src 'none'; child-src 'none'; "
    "worker-src 'none'; manifest-src 'none'; form-action 'none'; base-uri 'none'"
)


# ── reading ─────────────────────────────────────────────────────────────────────────────────
def _file_view(f: Any) -> dict[str, Any] | None:
    if not isinstance(f, dict) or not SHA.match(str(f.get("sha256") or "")):
        return None
    url = str(f.get("url") or "")
    if not url.startswith("https://"):
        return None
    out: dict[str, Any] = {
        "url": url,
        "sha256": f["sha256"],
        "type": str(f.get("type") or ""),
        "size": int(f.get("size") or 0),
    }
    if f.get("w") and f.get("h"):
        out["w"], out["h"] = int(f["w"]), int(f["h"])
    if f.get("name"):
        out["name"] = str(f["name"])[:80]
    return out


def _derive(files: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Every slot: the uploaded file (auto false), else one made from another (auto true)."""
    out: dict[str, dict[str, Any]] = {}
    for slot in SLOTS:
        mode, form = slot.split(".")
        other_mode = "light" if mode == "dark" else "dark"
        other_form = "tall" if form == "wide" else "wide"
        for src in (
            slot,
            f"{mode}.{other_form}",
            f"{other_mode}.{form}",
            f"{other_mode}.{other_form}",
        ):
            if src in files:
                veil = mode == "dark" and src.startswith("light.")
                out[slot] = {
                    **files[src],
                    "auto": src != slot,
                    **({"from": src} if src != slot else {}),
                    "veil": VEIL if veil else 0,
                }
                break
    return out


def view(profile: dict[str, Any]) -> dict[str, Any]:
    """The backdrop as the apps get it (belfry.json ``branding.backdrop``)."""
    raw = profile.get(FIELD)
    if not isinstance(raw, dict) or raw.get("kind") not in KINDS:
        # a belfry set before backdrops: the drawing, or none (branding's ``background``)
        kind = "none" if profile.get("belfry_background") == "none" else "drawing"
        return {"kind": kind}
    kind = raw["kind"]
    out: dict[str, Any] = {"kind": kind}
    if raw.get("by"):
        out["by"] = str(raw["by"])
    if raw.get("at"):
        out["at"] = int(raw["at"])
    if kind not in OWN:
        return out
    files = {
        s: v
        for s, v in ((s, _file_view((raw.get("files") or {}).get(s))) for s in SLOTS)
        if v is not None
    }
    fallback = _file_view(raw.get("fallback"))
    page = _file_view(raw.get("page"))
    if kind == "live":
        if page is None or fallback is None:
            return {"kind": "drawing"}  # broken: never a half live page
        out["page"] = page
    elif not files:
        return {"kind": "drawing"}
    if kind == "video" and fallback is None:
        return {"kind": "drawing"}
    derived = _derive(files) if files else {}
    if kind == "live":  # phones and reduced motion show the picture: it fills every form
        derived = _derive({"light.wide": fallback})  # type: ignore[dict-item]
    out["light"] = {"wide": derived["light.wide"], "tall": derived["light.tall"]}
    out["dark"] = {"wide": derived["dark.wide"], "tall": derived["dark.tall"]}
    if fallback is not None:
        out["fallback"] = fallback
    out["veil"] = VEIL
    return out


def background(backdrop: dict[str, Any]) -> str:
    """What builds from before backdrops read (``branding.background``): "drawing" only for the
    drawing; anything else is "none", so they never draw the pencil town over a community's
    own backdrop."""
    return "drawing" if backdrop.get("kind") == "drawing" else "none"


# ── checking a file ─────────────────────────────────────────────────────────────────────────
def _fetch(svc: Services, sha: str, limit: int) -> bytes:
    from .holder_invites import ApiError

    base = (getattr(svc.settings, "homepage_blossom_url", "") or "http://blossom:3000").rstrip("/")
    try:
        with httpx.Client(timeout=30.0) as http, http.stream("GET", f"{base}/{sha}") as r:
            if r.status_code == 404:
                raise ApiError(409, "not_uploaded", "That file is not on this belfry's Blossom.")
            if r.status_code != 200:
                raise ApiError(503, "blossom", "The belfry's file storage isn't answering.")
            body = bytearray()
            for chunk in r.iter_bytes():
                body += chunk
                if len(body) > limit:
                    raise ApiError(422, "too_large", "That file is larger than allowed.")
    except httpx.HTTPError as exc:
        log.warning("backdrop: Blossom not read: %s", type(exc).__name__)
        raise ApiError(503, "blossom", "The belfry's file storage isn't answering.") from exc
    if hashlib.sha256(body).hexdigest() != sha:
        raise ApiError(409, "not_uploaded", "That file is not on this belfry's Blossom.")
    return bytes(body)


def video_type(body: bytes) -> str:
    if body[4:8] == b"ftyp" and imagedim.kind(body) == "":
        return "video/mp4"
    if body[:4] == b"\x1a\x45\xdf\xa3":
        return "video/webm"
    return ""


def svg_ok(text: str) -> bool:
    head = text.lstrip("﻿ \t\r\n")[:2000].lower()
    if not (head.startswith("<svg") or (head.startswith("<?xml") and "<svg" in head)):
        if not head.startswith("<!--") or "<svg" not in head:
            return False
    return not any(p.search(text) for p in SVG_REFUSED)


def page_ok(text: str) -> bool:
    return "<" in text and not any(p.search(text) for p in PAGE_REFUSED)


def _public(svc: Services, sha: str, ctype: str) -> str:
    base = (getattr(svc.settings, "blossom_public_url", "") or "").rstrip("/")
    if not base:
        base = f"https://blossom.{svc.settings.nip05_domain}"
    ext = {
        "image/jpeg": ".jpg",
        "image/png": ".png",
        "image/webp": ".webp",
        "image/svg+xml": ".svg",
        "video/mp4": ".mp4",
        "video/webm": ".webm",
        "text/html": ".html",
    }.get(ctype, "")
    return f"{base}/{sha}{ext}"


def check(svc: Services, what: str, ref: Any) -> dict[str, Any]:
    """REF ({"sha256", "name"?}) checked as a WHAT (picture | svg | video | page): the stored
    file, or ApiError."""
    from .holder_invites import ApiError

    if not isinstance(ref, dict) or not SHA.match(str(ref.get("sha256") or "").lower()):
        raise ApiError(400, "invalid", 'A file is {"sha256": "<64 hex>"}.')
    sha = str(ref["sha256"]).lower()
    body = _fetch(svc, sha, LIMITS[what])
    out: dict[str, Any] = {"sha256": sha, "size": len(body)}
    if what == "picture":
        ctype = imagedim.kind(body)
        if ctype not in PICTURES:
            raise ApiError(422, "wrong_type", "A picture is a JPEG, PNG or WebP.")
        dim = imagedim.size(body)
        if dim:
            out["w"], out["h"] = dim
    elif what == "video":
        ctype = video_type(body)
        if not ctype:
            raise ApiError(422, "wrong_type", "A video is an MP4 or a WebM.")
    else:
        try:
            text = body.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ApiError(422, "wrong_type", "That file is not text.") from exc
        if what == "svg":
            ctype = "image/svg+xml"
            if not svg_ok(text):
                raise ApiError(
                    422,
                    "unsafe_svg",
                    "That SVG has scripts, links or outside files: only a plain drawing.",
                )
        else:
            ctype = "text/html"
            if not page_ok(text):
                raise ApiError(422, "unsafe_page", "That page can't be used as a live backdrop.")
            name = str(ref.get("name") or "page.html").strip()
            out["name"] = name if NAME.match(name) else "page.html"
            _keep_page(svc, sha, body)
    out["type"] = ctype
    out["url"] = page_url(svc, sha) if what == "page" else _public(svc, sha, ctype)
    return out


# ── the live page ───────────────────────────────────────────────────────────────────────────
def _pages(svc: Services) -> Path:
    return Path(svc.settings.register_path).with_name("backdrop")


def _keep_page(svc: Services, sha: str, body: bytes) -> None:
    folder = _pages(svc)
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / f".{sha}.tmp"
    tmp.write_bytes(body)
    tmp.replace(folder / f"{sha}.html")


def page_url(svc: Services, sha: str) -> str:
    console = (getattr(svc.settings, "console_url", "") or "").rstrip("/")
    if not console:
        console = f"https://belfry.{svc.settings.nip05_domain}"
    return f"{console}/api/v1/backdrop/page/{sha}.html"


def _with_policy(body: bytes) -> bytes:
    """The page with its policy as a <meta> too: a frame made from the fetched text (srcdoc)
    gets no headers, only what its own text says."""
    meta = f'<meta http-equiv="Content-Security-Policy" content="{PAGE_POLICY}">'.encode()
    m = re.search(rb"<head[^>]*>", body, re.I)
    if m:
        return body[: m.end()] + meta + body[m.end() :]
    m = re.search(rb"<!doctype[^>]*>", body, re.I)
    if m:
        return body[: m.end()] + b"<head>" + meta + b"</head>" + body[m.end() :]
    return b"<head>" + meta + b"</head>" + body


def frame_ancestors(svc: Services) -> str:
    from .discovery import _also

    names = [svc.settings.nip05_domain, *_also(svc.settings)]
    return " ".join(f"https://chat.{n}" for n in names if n)


def serve_page(svc: Services, sha: str) -> Response:
    path = _pages(svc) / f"{sha}.html"
    if not path.is_file():
        try:  # a restored belfry: the copy is on its Blossom still
            body = _fetch(svc, sha, LIMITS["page"])
            if not page_ok(body.decode("utf-8")):
                return Response(status_code=404)
            _keep_page(svc, sha, body)
        except Exception:  # noqa: BLE001 — not ours, or storage down
            return Response(status_code=404)
    body = path.read_bytes()
    policy = f"sandbox allow-scripts; {PAGE_POLICY}; frame-ancestors {frame_ancestors(svc)}"
    return Response(
        _with_policy(body),
        media_type="text/html; charset=utf-8",
        headers={
            "Content-Security-Policy": policy,
            "Cache-Control": "public, max-age=31536000, immutable",
            "X-Content-Type-Options": "nosniff",
            "Access-Control-Allow-Origin": "*",
            "Cross-Origin-Resource-Policy": "cross-origin",
            "Referrer-Policy": "no-referrer",
        },
    )


# ── saving ──────────────────────────────────────────────────────────────────────────────────
def build(svc: Services, data: dict[str, Any], caller: str) -> dict[str, Any]:
    """The stored object for DATA (the API's body), every file checked."""
    from .holder_invites import ApiError

    kind = data.get("kind")
    if kind not in KINDS:
        raise ApiError(400, "invalid", "kind: " + " | ".join(KINDS) + ".")
    stored: dict[str, Any] = {"kind": kind, "by": caller, "at": int(time.time())}
    if kind not in OWN:
        return stored
    files: dict[str, Any] = {}
    if kind != "live":
        what = "picture" if kind == "picture" else kind
        for mode in ("light", "dark"):
            forms = data.get(mode) or {}
            if not isinstance(forms, dict):
                raise ApiError(400, "invalid", f'{mode}: {{"wide": file | null, "tall": …}}.')
            for form in ("wide", "tall"):
                ref = forms.get(form)
                if ref is not None:
                    files[f"{mode}.{form}"] = check(svc, what, ref)
        if not files:
            raise ApiError(422, "missing", "Add at least one file.")
        stored["files"] = files
    if kind in ("video", "live"):
        if data.get("fallback") is None:
            raise ApiError(
                422,
                "missing",
                "Add the picture shown on phones, with less motion and when it can't play.",
            )
        stored["fallback"] = check(svc, "picture", data["fallback"])
    if kind == "live":
        if data.get("page") is None:
            raise ApiError(422, "missing", "Add the page.")
        stored["page"] = check(svc, "page", data["page"])
    return stored


def save(svc: Services, caller: str, data: dict[str, Any]) -> dict[str, Any]:
    from . import apps, branding
    from .holder_invites import ApiError

    if caller not in apps.admin_pubkeys(svc):
        raise ApiError(403, "not_admin", "Only the belfry's stewards change its backdrop.")
    stored = build(svc, data, caller)
    out = branding.save_object(
        svc,
        caller,
        {FIELD: stored, "belfry_background": background({"kind": stored["kind"]})},
    )
    log.info("backdrop: %s set %s", caller[:12], stored["kind"])
    return out["backdrop"]


def register(app: FastAPI) -> None:
    from .holder_invites import ApiError, authenticate

    @app.get(PATH)
    async def get_backdrop(request: Request) -> JSONResponse:
        from . import branding

        s = request.app.state.services
        got = await run_in_threadpool(branding.current, s)
        return JSONResponse(got["backdrop"], headers={"Cache-Control": "no-cache"})

    @app.post(PATH)
    @retries.repeatable
    async def set_backdrop(request: Request) -> JSONResponse:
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
            raise ApiError(400, "invalid_json", 'Send {"kind": …, "light": …, "dark": …}.')
        await retries.begin(request, caller, data)
        out = await run_in_threadpool(save, s, caller, data)
        return JSONResponse({"ok": True, "backdrop": out}, headers={"Cache-Control": "no-store"})

    @app.get(PAGE_PATH)
    async def backdrop_page(name: str, request: Request) -> Response:
        sha = name.removesuffix(".html")
        if not SHA.match(sha) or not name.endswith(".html"):
            return Response(status_code=404)
        return await run_in_threadpool(serve_page, request.app.state.services, sha)
