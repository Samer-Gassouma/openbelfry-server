"""Personas: agents the belfry runs as ghost members, for testing (ONB-98…ONB-100).

Owner, 2026-12-15: "a ghost agent that only stewards can opt in to see and interact with for
testing purposes". A persona is an agent's pass with ``persona: true``. The server leaves its
key out of every list, number, push and digest it makes, unless the caller is a belfry steward
who asked for them (``personas=1``); belfry.json ``personas`` lets the apps do the same.

Honest limit (ONB-100): a persona's messages are ordinary events: any Nostr client, and an app
build that doesn't know belfry.json ``personas``, shows them.
"""

from __future__ import annotations

import threading
import time
from typing import Any

from .core import Services

SHOW = "belfry.show_personas."  # register param per steward's contact: "1" = show
TTL = 30.0

_lock = threading.Lock()
_cache: dict[int, tuple[float, frozenset[str]]] = {}


def forget() -> None:
    with _lock:
        _cache.clear()


def keys(svc: Services) -> frozenset[str]:
    """The personas' keys (active passes of tier agent with ``persona``), cached briefly."""
    from .register import Register

    if not isinstance(svc.odoo, Register):
        return frozenset()
    now = time.monotonic()
    with _lock:
        held = _cache.get(id(svc.odoo))
        if held and now - held[0] < TTL:
            return held[1]
    rows = svc.odoo.search_read(
        "belfry.pass",
        [["tier", "=", "agent"], ["state", "=", "active"], ["keycast_pubkey", "!=", False]],
        ["keycast_pubkey", "persona"],
    )
    found = frozenset(str(r["keycast_pubkey"]) for r in rows if r.get("persona"))
    found |= ghosts(svc)  # the tests' ghost people are left out wherever a persona is
    with _lock:
        _cache[id(svc.odoo)] = (now, found)
    return found


def ghosts(svc: Services) -> frozenset[str]:
    """The keys of the belfry's tests' ghost people (SRV-111, selftests.ghost): hidden like
    personas, and shown to nobody, a steward who turned Show personas on included."""
    lister = getattr(svc.odoo, "ghosts", None)
    if lister is None:
        return frozenset()
    try:
        return frozenset(str(g["pubkey"]) for g in lister() if g.get("pubkey"))
    except Exception:  # noqa: BLE001 — not knowing hides nobody else
        return frozenset()


def hidden(svc: Services, show: bool = False) -> frozenset[str]:
    """The keys to leave out: every persona and ghost, or (SHOW: a steward who asked for the
    personas) the tests' ghosts alone."""
    return ghosts(svc) if show else keys(svc)


def is_persona(svc: Services, pubkey: str) -> bool:
    return bool(pubkey) and pubkey in keys(svc)


def shown_to(svc: Services, caller: str, asked: Any) -> bool:
    """Whether CALLER sees personas: only a belfry steward or admin who asked (``personas=1``
    in the query, ``"personas": true`` in a body)."""
    from . import apps

    if asked not in (True, 1, "1", "true"):
        return False
    try:
        return bool(caller) and caller in apps.admin_pubkeys(svc)
    except Exception:  # noqa: BLE001 — not knowing is not a yes
        return False


def hide(svc: Services, pubkeys: Any, show: bool = False) -> list[str]:
    """PUBKEYS without the personas (unless SHOW)."""
    out = hidden(svc, show)
    return [k for k in pubkeys if k not in out]


def steward_shows(svc: Services, partner: int) -> bool:
    """The console's "Show personas" switch of one steward (off by default)."""
    try:
        return svc.odoo.param(SHOW + str(int(partner)), "") == "1"
    except Exception:  # noqa: BLE001
        return False


def set_steward_shows(svc: Services, partner: int, show: bool) -> None:
    svc.odoo.set_param(SHOW + str(int(partner)), "1" if show else "")


__all__ = [
    "keys",
    "ghosts",
    "hidden",
    "is_persona",
    "shown_to",
    "hide",
    "steward_shows",
    "set_steward_shows",
]
