"""Parts of the console a belfry adds when it wants them: Sales, Printed cards and Airtable
(airtable.py: each host connects their own base).

A new belfry shows neither in its menu. An admin adds (or removes) one on the console's Apps page;
the choice is the register parameter ``belfry.features``. A belfry that already used one before
this choice existed (it has products or orders, or printed cards) keeps it until an admin removes
it. Removing only takes the page out of the menu: nothing is deleted, and what was sold or
printed keeps working."""

from __future__ import annotations

import json
import logging
import threading
import time
from typing import Any

log = logging.getLogger(__name__)
PARAM = "belfry.features"
FEATURES: dict[str, dict[str, str]] = {
    "sales": {
        "title": "Sales",
        "path": "/sales",
        "about": "Sell passes and event tickets, with codes, requests and invoices.",
    },
    "cards": {
        "title": "Printed cards",
        "path": "/cards",
        "about": "Cards with a QR code to print: scanning one starts or joins a group or a topic.",
    },
    "airtable": {
        "title": "Airtable",
        "path": "/plugins/airtable",
        "about": "Airtable: hosts keep an Airtable base in step with their events.",
    },
}
TTL = 15.0
_lock = threading.Lock()
_cache: dict[str, Any] = {"at": 0.0, "on": None}


def _in_use(svc: Any, name: str) -> bool:
    if name == "airtable":
        return False  # never on by itself: an admin adds it
    try:
        if name == "cards":
            return bool(svc.odoo.card_list())
        from . import sales

        return bool(sales.products(svc)) or bool(sales.store(svc).orders(limit=1))
    except Exception:  # noqa: BLE001 — no such store on this belfry: not in use
        return False


def _stored(svc: Any) -> dict[str, bool]:
    try:
        data = json.loads(svc.odoo.param(PARAM, "{}") or "{}")
    except Exception:  # noqa: BLE001 — unreadable: as if nothing was chosen
        data = {}
    return {k: bool(v) for k, v in data.items() if k in FEATURES} if isinstance(data, dict) else {}


def enabled(svc: Any, fresh: bool = False) -> set[str]:
    """The features in this belfry's menu: an admin's choice, else whether it is in use."""
    with _lock:
        if not fresh and _cache["on"] is not None and time.monotonic() - _cache["at"] < TTL:
            return set(_cache["on"])
    chosen = _stored(svc)
    on = {k for k in FEATURES if (chosen[k] if k in chosen else _in_use(svc, k))}
    with _lock:
        _cache.update(at=time.monotonic(), on=set(on))
    return on


def cached() -> set[str]:
    """What the last ``enabled`` found (the menu reads this; a page's viewer refreshes it)."""
    with _lock:
        return set(_cache["on"] or ())


def set_enabled(svc: Any, name: str, on: bool) -> None:
    if name not in FEATURES:
        raise ValueError("unknown")
    chosen = _stored(svc)
    chosen[name] = bool(on)
    svc.odoo.set_param(PARAM, json.dumps(chosen, sort_keys=True))
    log.info("features: %s %s", name, "added" if on else "removed")
    enabled(svc, fresh=True)


def forget() -> None:
    with _lock:
        _cache.update(at=0.0, on=None)


__all__ = ["FEATURES", "enabled", "cached", "set_enabled", "forget"]
