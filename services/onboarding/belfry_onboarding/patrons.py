"""Patrons: who bought passes to give away for an event (docs/sales.md §17, EV-72).

``GET /api/v1/patrons?event=<link or d>``, no signature: the buyers of paid passes to give away
(orders with ``extras``, gifts.py, docs/sales.md §16) of a public event, with how many passes
each gave and how many of them were used. A buyer's name shows only with their ``public_name``
consent; everyone else is counted under ``anonymous``. Never an address, an amount, an order or
a key.

- Only paid / active live orders (never a tester's), never one that was refunded (by hand, or a
  ticket refunded after admission), even when some of its links were used.
- A pass for any day, or for one of the sales setting ``day_tickets``, counts as ``day``; any
  other ticket as ``two_week``.
- One row per buyer: orders merged by account, else by address (lowercased; the key is never
  shown). One public order makes the merged row public.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from . import events, sales
from .core import Services

log = logging.getLogger(__name__)

CACHE_SECONDS = 60
PER_IP = sales.Limiter(120, 60)  # per address, a minute
PICTURE_MAX = 500
_lock = threading.Lock()
_cache: dict[str, tuple[float, Any]] = {}


def forget() -> None:
    with _lock:
        _cache.clear()


def _refunded(o: dict[str, Any]) -> bool:
    flags = o.get("flags") or []
    return bool(o.get("refunded")) or "refunded" in flags or "refunded_admitted" in flags


def _event_of(o: dict[str, Any], line: dict[str, Any]) -> str:
    """The event a line of passes to give away belongs to: its ticket's event, the order's for
    an "any day" pass."""
    t = str(line.get("ticket") or "")
    if t == "day":
        return str(o.get("event") or "")
    return str(line.get("d") or t).partition(":")[0]


def _orders(svc: Services, ds: set[str]) -> list[dict[str, Any]]:
    out = []
    for o in sales.store(svc).orders(("paid", "active")):
        if not o.get("extras") or sales.env_of(o) != "live" or _refunded(o):
            continue
        extra = [x for x in o.get("lines") or [] if not x.get("own")]
        if any(_event_of(o, x) in ds for x in extra):
            out.append({**o, "_extra": [x for x in extra if _event_of(o, x) in ds]})
    return out


def _pubkey(svc: Services, o: dict[str, Any]) -> str:
    from . import ticketsales

    if o.get("ticket_pubkey"):
        return str(o["ticket_pubkey"])
    partner = o.get("account") or o.get("partner_id")
    if not partner:
        return ""
    try:
        return ticketsales._pubkey_of(svc, int(partner))
    except Exception as exc:  # noqa: BLE001 — the register: the billing name then
        log.info("patrons: an account's key not read: %s", type(exc).__name__)
        return ""


def _profiles(svc: Services, pubkeys: list[str]) -> dict[str, dict[str, Any]]:
    """The newest kind 0 of each key, from the community relay."""
    out: dict[str, tuple[int, dict[str, Any]]] = {}
    if not pubkeys:
        return {}
    for e in events.community(svc, [{"kinds": [0], "authors": sorted(set(pubkeys))[:200]}]):
        try:
            c = json.loads(e.get("content") or "{}")
        except ValueError:
            continue
        if isinstance(c, dict) and e["created_at"] >= out.get(e["pubkey"], (0, {}))[0]:
            out[e["pubkey"]] = (e["created_at"], c)
    return {k: v[1] for k, v in out.items()}


def _picture(profile: dict[str, Any]) -> str | None:
    p = profile.get("picture")
    if isinstance(p, str) and p.startswith("https://") and len(p) <= PICTURE_MAX:
        return p
    return None


def _read(svc: Services, ev: events.Event) -> dict[str, Any]:
    from .webrequests import _family, _name

    family, _owns = _family(svc, ev)
    ds = {e.d for e in family}
    days = set(sales.settings(svc)["day_tickets"])
    st = sales.store(svc)
    rows: dict[str, dict[str, Any]] = {}
    for o in _orders(svc, ds):
        partner = o.get("account") or o.get("partner_id")
        who = f"p:{partner}" if partner else "e:" + str(o.get("email") or "").lower()
        r = rows.setdefault(
            who,
            {
                "public": False,
                "orders": [],
                "two_week": 0,
                "day": 0,
                "given": 0,
                "passes": 0,
            },
        )
        r["public"] = r["public"] or bool(o.get("public_name"))
        r["orders"].append(o)
        for x in o["_extra"]:
            n = int(x.get("count") or 0)
            day = x.get("ticket") == "day" or x.get("d") in days or x.get("ticket") in days
            r["day" if day else "two_week"] += n
            r["passes"] += n
        # an order's passes are of one event (gifts.parse): every used link of it counts
        r["given"] += sum(1 for c in st.invites_of(o["id"]) if c.get("used_at"))
    # names: the profile's (an account), else the name given at checkout; an organisation's name
    # when it was billed to one
    keys = {}
    for who, r in rows.items():
        if r["public"]:
            for o in r["orders"]:
                pk = _pubkey(svc, o)
                if pk:
                    keys[who] = pk
                    break
    try:
        profiles = _profiles(svc, list(keys.values()))
    except Exception as exc:  # noqa: BLE001 — the relay: the names given at checkout
        log.info("patrons: profiles not read: %s", type(exc).__name__)
        profiles = {}
    public, anon = [], {"patrons": 0, "passes": 0}
    for who, r in rows.items():
        name, picture = "", None
        if r["public"]:
            orgs = [
                o["billing"].get("name")
                for o in r["orders"]
                if (o.get("billing") or {}).get("kind") == "organisation"
                and o["billing"].get("name")
            ]
            prof = profiles.get(keys.get(who, ""), {})
            raw = (
                orgs[0]
                if orgs
                else (prof.get("display_name") or prof.get("name") or r["orders"][-1].get("name"))
            )
            name = _name(raw) if isinstance(raw, str) else ""
            picture = None if orgs else _picture(prof)
        if not r["public"] or not name or name == _name(""):
            anon["patrons"] += 1
            anon["passes"] += r["passes"]
            continue
        row = {"name": name, "two_week": r["two_week"], "day": r["day"], "given": r["given"]}
        if picture:
            row["picture"] = picture
        public.append(row)
    public.sort(key=lambda x: (-(x["two_week"] + x["day"]), x["name"].lower()))
    passes = sum(r["passes"] for r in rows.values())
    given = sum(r["given"] for r in rows.values())
    return {
        "patrons": public,
        "anonymous": anon,
        "totals": {
            "patrons": len(rows),
            "passes": passes,
            "given": given,
            "left": max(0, passes - given),
        },
    }


def listing(svc: Services, link: str) -> dict[str, Any]:
    from . import retries
    from .holder_invites import ApiError

    if not sales.own(svc):
        raise ApiError(409, "unsupported", "Selling needs the belfry's own register.")
    link = str(link or "").strip()
    if not link or len(link) > 200:
        raise ApiError(404, "unknown_event", "No such event.")
    try:
        ev, _moved = events.resolve(svc, link)
    except Exception as exc:  # noqa: BLE001 — the relay
        log.warning("patrons: the event could not be read: %s", type(exc).__name__)
        retries.check(exc)  # 503 relay
        raise ApiError(503, "unavailable", "The event can't be read just now.") from exc
    # only a public event has public patrons: any other answers as an event that does not exist
    if ev is None or ev.visibility != "public":
        raise ApiError(404, "unknown_event", "No such event.")
    key = f"{svc.settings.register_path}:{ev.d}"
    now = time.monotonic()
    with _lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < CACHE_SECONDS:
            return hit[1]
    value = _read(svc, ev)
    with _lock:
        if len(_cache) > 200:
            _cache.clear()
        _cache[key] = (time.monotonic(), value)
    return value


def register(app: FastAPI) -> None:
    from .holder_invites import ApiError

    @app.get("/api/patrons")
    async def api_patrons(request: Request) -> JSONResponse:
        s = request.app.state.services
        if not PER_IP.allow(sales.ip_tag(s, sales.client_ip(request))):
            raise ApiError(429, "too_many", "Too many requests from here. Try again in a minute.")
        from .webrequests import _run

        out = await _run(listing, s, request.query_params.get("event") or "")
        return JSONResponse(out, headers={"Cache-Control": f"public, max-age={CACHE_SECONDS}"})


__all__ = ["listing", "register", "forget"]
