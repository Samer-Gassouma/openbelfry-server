"""Card payments for selling passes and tickets (sales.py) through Mollie, the community's own
Mollie account, over Mollie's Payments API v2 with its API key (no SDK). docs/sales.md §21.

- A payment is made from the order: its gross amount (a string with two decimals), one line of
  description, ``metadata.belfry_order`` (and the invoice number). No ``lines``: Mollie refuses a
  line whose VAT is not its own rounding of the line's total, and Belfry's VAT is the invoice's.
- Mollie keeps an open payment 15 minutes to an hour, so the buyer's ``card_url`` is the
  belfry's own link (``/pay/<order>/card?t=<page token>``): it sends the buyer to the open
  payment's checkout, or makes a new one when that one expired, ended or is for another amount.
- ``belfry.<domain>/hooks/mollie`` (and ``/hooks/mollie/test``): Mollie posts only ``id=tr_…``,
  unsigned. An id this belfry did not make is answered 200 with no call out; for one it made,
  the payment is read from Mollie with the environment's key and only that answer counts:
  ``paid`` → ``sales.mark_paid``, as Stripe's event does; a refund or a chargeback flags the
  order for the admins (nothing closes by itself).

The key is never logged, never in an answer; nothing of a hook's body is logged.
"""

from __future__ import annotations

import datetime as dt
import hmac
import logging
import re
import time
import urllib.parse
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse
from starlette.concurrency import run_in_threadpool

from .core import Services

log = logging.getLogger(__name__)

API = "https://api.mollie.com/v2"
HTTP = httpx.Client(timeout=20.0)
KEY = re.compile(r"^(test|live)_[A-Za-z0-9]{16,100}$")
PAYMENT_ID = re.compile(r"^tr_[A-Za-z0-9]{4,64}$")
DEFAULT_LIFE = 15 * 60  # when Mollie gives no expiresAt: the shortest life it documents
FRESH = 60  # a payment with less than this left is not sent to the buyer
LINK_PER_ORDER_HOUR = 10  # new payments the buyer's link may make per order and hour
LINK_PER_IP_HOUR = 30  # … and per IP and hour
HOOK_PER_IP_MINUTE = 120  # the hook's calls per IP and minute
ENDED = ("expired", "failed", "canceled")


# ── Mollie's API ────────────────────────────────────────────────────────────────────────────
def _call(
    svc: Services,
    method: str,
    path: str,
    env: str,
    body: dict[str, Any] | None = None,
    idem: str = "",
) -> dict[str, Any]:
    """One call with ENV's key. Mollie refusing (a 4xx but 408/409/429) → sales.Refused, with
    Mollie's status only; anything else that is not a 2xx raises (retried later)."""
    from . import sales

    headers = {"Authorization": f"Bearer {sales.secret(svc, 'mollie_key', env)}"}
    if idem:
        headers["Idempotency-Key"] = idem
    r = HTTP.request(method, API + path, json=body, headers=headers)
    if 400 <= r.status_code < 500 and r.status_code not in (408, 409, 429):
        raise sales.Refused(f"Mollie refused: {r.status_code}")
    r.raise_for_status()
    if not r.content:
        return {}
    got = r.json()
    return got if isinstance(got, dict) else {}


def check_key(key: str) -> str:
    """Whether Mollie takes KEY: ``ok``, ``refused`` (401/403) or ``down`` (anything else). A
    read that changes nothing (the methods the account offers)."""
    try:
        r = HTTP.get(API + "/methods", headers={"Authorization": f"Bearer {key}"})
    except httpx.HTTPError:
        return "down"
    if r.status_code == 200:
        return "ok"
    return "refused" if r.status_code in (401, 403) else "down"


def amount(minor: int) -> str:
    """Minor units as Mollie's amount value: "12.50"."""
    minor = int(minor)
    sign = "-" if minor < 0 else ""
    return f"{sign}{abs(minor) // 100}.{abs(minor) % 100:02d}"


def minor_of(value: Any) -> int | None:
    """Mollie's amount object → minor units (None when it is not one)."""
    if not isinstance(value, dict):
        return None
    try:
        return int((Decimal(str(value.get("value"))) * 100).to_integral_value())
    except (InvalidOperation, ValueError):
        return None


def checkout_ok(url: Any) -> bool:
    """A checkout address Mollie gave: https, on mollie.com."""
    if not isinstance(url, str) or len(url) > 2000:
        return False
    p = urllib.parse.urlsplit(url)
    host = (p.hostname or "").lower()
    return p.scheme == "https" and (host == "mollie.com" or host.endswith(".mollie.com"))


def _expires(got: dict[str, Any]) -> int:
    try:
        at = dt.datetime.fromisoformat(str(got.get("expiresAt") or "").replace("Z", "+00:00"))
        return int(at.timestamp())
    except ValueError:
        return int(time.time()) + DEFAULT_LIFE


def hook_url(svc: Services, env: str) -> str:
    from . import console

    return console.console_url(svc.settings) + (
        "/hooks/mollie" if env == "live" else "/hooks/mollie/test"
    )


def link(svc: Services, oid: str) -> str:
    """The buyer's card link of a Mollie order: the belfry's own, with the page token."""
    from . import sales, salespay

    return f"{sales.pay_url(svc, oid)}/card?t={salespay.page_token(svc, oid)}"


def description(o: dict[str, Any]) -> str:
    """One line for Mollie's checkout and the bank statement: the product (or the lines), the
    invoice number, the discount code."""
    from . import sales

    inv = (o.get("invoice") or {}).get("number")
    lines = sales.lines_of(o)
    if len(lines) > 1:
        what = ", ".join(
            x["name"] if int(x["count"]) == 1 else f"{x['count']} × {x['name']}" for x in lines
        )
    else:
        what = o["product_name"]
    if inv:
        what = f"{what} ({inv})"
    code = (o.get("discount") or {}).get("code")
    if code:
        what = f"{what} · code {code}"
    return " ".join(what.split())[:255]


# ── the order's payment ─────────────────────────────────────────────────────────────────────
def _no_card(svc: Services, o: dict[str, Any]) -> None:
    """No payment page: the order waits for a transfer (as salesstripe does)."""
    from . import sales

    inv = o.get("invoice") or {}
    if inv.get("number"):
        sales.queue_invoice_mail(svc, sales.store(svc).order(o["id"]) or o)
    elif not sales.booked(o):
        sales.wait_for_transfer(svc, o)


def make_payment(svc: Services, o: dict[str, Any]) -> None:
    """A Mollie payment for the order (its step ``card``). Mollie refusing leaves the transfer
    (flag card_failed); Mollie down leaves the step for the tick."""
    from . import sales

    st = sales.store(svc)
    env = sales.env_of(o)
    inv = o.get("invoice") or {}
    if not sales.mollie_ready(svc, env):
        st.update(o["id"], step="wait")
        _no_card(svc, o)
        return
    old = o.get("mollie") or {}
    if old.get("id") and not old.get("closed"):
        try:
            cancel_payment(svc, o)  # another amount or reference: the old one can't be paid
        except Exception as exc:  # noqa: BLE001 — it expires by itself; a late payment is flagged
            log.info(
                "sales: order %s: Mollie payment not cancelled: %s", o["id"], type(exc).__name__
            )
    attempt = int(old.get("attempt") or 0) + 1
    back = sales._with_order(o.get("return_url") or sales.thanks_url(svc), o["id"])
    gross = int(o["total"]["gross"])
    meta = {"belfry_order": o["id"]}
    if inv.get("number"):
        meta["invoice"] = inv["number"]
    body = {
        "amount": {"currency": sales.settings(svc)["currency"].upper(), "value": amount(gross)},
        "description": description(o),
        "redirectUrl": back,
        "cancelUrl": back,
        "webhookUrl": hook_url(svc, env),
        "metadata": meta,
    }
    try:
        got = _call(svc, "POST", "/payments", env, body, f"belfry-{o['id']}-{attempt}")
        pid = str(got.get("id") or "")
        checkout = ((got.get("_links") or {}).get("checkout") or {}).get("href")
        if not PAYMENT_ID.match(pid) or not checkout_ok(checkout):
            raise sales.Refused("Mollie gave no checkout")
    except sales.Refused as exc:
        log.warning("sales: order %s: no Mollie payment: %s", o["id"], exc)
        st.update(o["id"], step="wait", flags=sales._flag(o, "card_failed"), error=str(exc)[:200])
        _no_card(svc, o)
        return
    st.add_mollie(pid, o["id"], env)
    st.update(
        o["id"],
        step="wait",
        mollie={
            "id": pid,
            "checkout": checkout,
            "expires_at": _expires(got),
            "attempt": attempt,
            "made_for": gross,
            "invoice": inv.get("number") or "",
        },
        mollie_amounts={**(o.get("mollie_amounts") or {}), pid: gross},
        error=None,
    )
    log.info("sales: order %s: Mollie payment made", o["id"])
    if inv.get("number"):
        sales.queue_invoice_mail(svc, st.order(o["id"]) or o)


def cancel_payment(svc: Services, o: dict[str, Any]) -> None:
    """The order's open payment can't be paid any more. Mollie lets only some be cancelled
    (``isCancelable``); the others expire by themselves within the hour."""
    from . import sales

    pid = (o.get("mollie") or {}).get("id")
    if pid:
        _call(svc, "DELETE", f"/payments/{pid}", sales.env_of(o))


def _usable(o: dict[str, Any]) -> str | None:
    """The open payment's checkout when the buyer may be sent there now, else None."""
    m = o.get("mollie") or {}
    if (
        m.get("id")
        and not m.get("closed")
        and int(m.get("expires_at") or 0) > time.time() + FRESH
        and int(m.get("made_for") or -1) == int(o["total"]["gross"])
        and (m.get("invoice") or "") == ((o.get("invoice") or {}).get("number") or "")
        and checkout_ok(m.get("checkout"))
    ):
        return str(m["checkout"])
    return None


def checkout_for(svc: Services, oid: str, ip: str) -> str | None:
    """Where the buyer's card link goes: the open payment's checkout, or a new payment's
    (limited per order and per IP). None: the order's own page."""
    from . import sales

    st = sales.store(svc)
    o = st.order(oid)
    if (
        o is None
        or o["state"] not in ("pending", "invoiced")
        or not o["total"]["gross"]
        or not (o.get("mollie") or {}).get("id")
    ):
        return None
    got = _usable(o)
    if got:
        return got
    if not st.hit(f"mollie-link:{oid}", LINK_PER_ORDER_HOUR, 3600):
        return None
    if not st.hit(f"mollie-ip:{sales.ip_tag(svc, ip)}", LINK_PER_IP_HOUR, 3600):
        return None
    with sales._order_lock(oid):
        o = st.order(oid)
        if o is None or o["state"] not in ("pending", "invoiced"):
            return None
        if not _usable(o):
            st.update(oid, step="card")
    o = sales.advance(svc, oid) or o
    return _usable(st.order(oid) or o)


# ── the hook ────────────────────────────────────────────────────────────────────────────────
def handle(svc: Services, pid: str, env: str) -> str:
    """Mollie says payment PID of ENV changed → a short result. Only payments this belfry made
    are read from Mollie; only Mollie's answer counts."""
    from . import sales

    st = sales.store(svc)
    oid = st.mollie_order(pid, env)
    if oid is None:
        return "unknown"
    o = st.order(oid)
    if o is None or sales.env_of(o) != env:
        return "unknown_order"
    if not sales.mollie_ready(svc, env):
        return "not_set_up"
    try:
        pay = _call(svc, "GET", f"/payments/{pid}", env)
    except sales.Refused as exc:  # gone, or the key changed: calling again won't help
        log.warning("sales: order %s: Mollie would not show its payment: %s", oid, exc)
        return "refused"
    if pay.get("id") != pid or pay.get("mode") != ("live" if env == "live" else "test"):
        log.warning("sales: order %s: a Mollie payment of the wrong mode", oid)
        return "wrong_mode"
    meta = pay.get("metadata") if isinstance(pay.get("metadata"), dict) else {}
    status = str(pay.get("status") or "")
    result = status or "unknown"
    if status == "paid":
        result = _paid(svc, o, pid, pay, meta)
    elif status in ENDED and (o.get("mollie") or {}).get("id") == pid:
        with sales._order_lock(oid):
            cur = st.order(oid) or o
            m = cur.get("mollie") or {}
            if m.get("id") == pid:
                st.update(oid, mollie={**m, "closed": True})
    # money that went back: flagged for the admins, nothing closes by itself
    back = []
    if (minor_of(pay.get("amountRefunded")) or 0) > 0:
        back.append("mollie_refunded")
    if (minor_of(pay.get("amountChargedBack")) or 0) > 0:
        back.append("charged_back")
    if back:
        with sales._order_lock(oid):
            cur = st.order(oid) or o
            if not set(back) <= set(cur.get("flags") or []):
                st.update(oid, flags=sales._flag(cur, *back))
                log.warning("sales: order %s: %s at Mollie", oid, " and ".join(back))
        result = back[-1]
    return result


def _paid(svc: Services, o: dict[str, Any], pid: str, pay: dict[str, Any], meta: dict) -> str:
    from . import sales

    st = sales.store(svc)
    oid = o["id"]
    paid = minor_of(pay.get("amount"))
    made_for = int((o.get("mollie_amounts") or {}).get(pid, -2))
    currency = str((pay.get("amount") or {}).get("currency") or "").upper()
    inv = (o.get("invoice") or {}).get("number")
    ok = (
        paid == made_for
        and currency == sales.settings(svc)["currency"].upper()
        and meta.get("belfry_order") == oid
        and meta.get("invoice") in (None, inv)
    )
    if not ok:
        with sales._order_lock(oid):
            cur = st.order(oid) or o
            st.update(oid, flags=sales._flag(cur, "mollie_mismatch"))
        log.warning("sales: order %s: a Mollie payment that doesn't match it", oid)
        return "mismatch"
    if o["state"] in ("paid", "active"):
        if (o.get("paid") or {}).get("session") != pid:
            twice = [*(o.get("paid_twice") or []), pid][-10:]
            st.update(oid, flags=sales._flag(o, "paid_twice"), paid_twice=twice)
            log.warning("sales: order %s was paid twice (a second Mollie payment)", oid)
            return "paid_twice"
        return "paid"
    if made_for != int(o["total"]["gross"]):
        st.update(oid, flags=sales._flag(o, "paid_old_amount"))
    sales.mark_paid(svc, oid, "card", pid, session=pid, amount=paid)
    return "paid"


def _hook_id(body: bytes) -> str:
    if len(body) > 2048:
        return ""
    try:
        got = urllib.parse.parse_qs(body.decode("ascii"), max_num_fields=5).get("id") or [""]
    except (UnicodeDecodeError, ValueError):
        return ""
    return got[0] if PAYMENT_ID.match(got[0]) else ""


def register(app: FastAPI) -> None:
    from . import sales, salespay

    @app.post("/console/hooks/mollie", include_in_schema=False)
    async def mollie_hook(request: Request) -> JSONResponse:
        return await hook(request, "live")

    @app.post("/console/hooks/mollie/test", include_in_schema=False)
    async def mollie_hook_test(request: Request) -> JSONResponse:
        """The test environment's hook (Mollie's test mode): settles only test orders."""
        return await hook(request, "test")

    async def hook(request: Request, env: str) -> JSONResponse:
        s: Services = request.app.state.services
        st = sales.store(s)
        tag = sales.ip_tag(s, sales.client_ip(request))
        if not await run_in_threadpool(st.hit, f"mollie-hook:{tag}", HOOK_PER_IP_MINUTE, 60):
            return JSONResponse(
                {"error": "rate_limited"}, status_code=429, headers={"Retry-After": "60"}
            )
        pid = _hook_id(await request.body())
        if not pid:
            return JSONResponse({"error": "invalid"}, status_code=400)
        try:
            result = await run_in_threadpool(handle, s, pid, env)
        except Exception as exc:  # noqa: BLE001 — Mollie calls again (10 times in 26 hours)
            log.warning("sales: Mollie hook (%s) failed: %s", env, type(exc).__name__)
            return JSONResponse({"error": "failed"}, status_code=500)
        return JSONResponse({"result": result})

    @app.get("/console/pay/{oid}/card", include_in_schema=False)
    async def pay_by_card(oid: str, request: Request):
        """A Mollie order's card link: to the open payment's checkout at Mollie, or a new one;
        an ended, paid or unknown order goes to its own page."""
        s: Services = request.app.state.services
        given = str(request.query_params.get("t") or "").encode("utf-8", "replace")
        if not sales.own(s) or not sales.ORDER_RE.match(oid):
            return salespay._frame("<p>Not found.</p>", 404)
        if not hmac.compare_digest(given, salespay.page_token(s, oid).encode()):
            return RedirectResponse(f"/pay/{oid}", status_code=303)
        try:
            to = await run_in_threadpool(checkout_for, s, oid, sales.client_ip(request))
        except Exception as exc:  # noqa: BLE001 — the order's page says how else to pay
            log.warning("sales: order %s: card link failed: %s", oid, type(exc).__name__)
            to = None
        if to and checkout_ok(to):
            return RedirectResponse(to, status_code=303, headers={"Cache-Control": "no-store"})
        return RedirectResponse(f"/pay/{oid}", status_code=303)
