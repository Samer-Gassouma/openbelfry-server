"""Card payments through Mollie (salesmollie.py, docs/sales.md §21): the payment made from the
order, the belfry's own card link, the unsigned hook that reads only payments the belfry made,
refunds and chargebacks flagged, one provider per environment, the console's Mollie page."""

# ruff: noqa: F811
from __future__ import annotations

import json
import re
import time

import httpx
import pytest
from coincurve import PrivateKey
from fastapi.testclient import TestClient

from belfry_onboarding import sales, salesmollie
from belfry_onboarding.app import create_app

from .test_guests import published, rsvc  # noqa: F401 — fixtures
from .test_roles import call, person, pk, world  # noqa: F401 — fixtures
from .test_sales import buy, shop  # noqa: F401 — fixtures
from .test_sales_console import CSRF, H, admin, post, signed_in  # noqa: F401 — fixtures
from .test_sales_odoo import seller  # noqa: F401 — fixtures

LIVE = "live_" + "L" * 30
TEST = "test_" + "T" * 30
API = "https://api.mollie.com/v2"


class FakeMollie:
    """Mollie's payments as the API answers them; ``mode`` follows the key."""

    def __init__(self, router):
        self.payments: dict[str, dict] = {}
        self.made: list[dict] = []
        self.reads: list[str] = []
        self.cancelled: list[str] = []
        self.fail = 0
        self.down = False
        self.key_answer = 200
        router.post(f"{API}/payments").mock(side_effect=self.create)
        router.get(url__regex=rf"{API}/payments/tr_\w+").mock(side_effect=self.get)
        router.delete(url__regex=rf"{API}/payments/tr_\w+").mock(side_effect=self.delete)
        router.get(f"{API}/methods").mock(side_effect=self.methods)

    @staticmethod
    def mode(request) -> str:
        return "test" if request.headers["authorization"].startswith("Bearer test_") else "live"

    def create(self, request: httpx.Request) -> httpx.Response:
        if self.fail:
            return httpx.Response(self.fail, json={"status": self.fail, "title": "nope"})
        body = json.loads(request.content)
        self.made.append(
            {
                "body": body,
                "idem": request.headers.get("idempotency-key"),
                "auth": request.headers.get("authorization"),
            }
        )
        pid = f"tr_fake{len(self.made)}"
        self.payments[pid] = {
            "resource": "payment",
            "id": pid,
            "mode": self.mode(request),
            "status": "open",
            "amount": body["amount"],
            "metadata": body["metadata"],
            "expiresAt": "2999-01-01T00:00:00+00:00",
            "_links": {
                "checkout": {"href": f"https://www.mollie.com/checkout/select-method/{pid}"}
            },
        }
        return httpx.Response(201, json=self.payments[pid])

    def get(self, request: httpx.Request) -> httpx.Response:
        pid = request.url.path.rsplit("/", 1)[-1]
        self.reads.append(pid)
        if self.down:
            return httpx.Response(503, json={"status": 503})
        if pid not in self.payments:
            return httpx.Response(404, json={"status": 404})
        return httpx.Response(200, json=self.payments[pid])

    def delete(self, request: httpx.Request) -> httpx.Response:
        pid = request.url.path.rsplit("/", 1)[-1]
        self.cancelled.append(pid)
        if pid in self.payments:
            self.payments[pid]["status"] = "canceled"
        return httpx.Response(200, json=self.payments.get(pid, {}))

    def methods(self, request: httpx.Request) -> httpx.Response:
        return httpx.Response(self.key_answer, json={"_embedded": {"methods": []}})


@pytest.fixture
def mollie(seller, router):
    rsvc = seller[0]
    rsvc.settings.pass_page_secret = "p" * 32
    sales.set_secret(rsvc, "mollie_key", LIVE)
    return seller, FakeMollie(router)


def hook(c, pid: str, path: str = "/hooks/mollie"):
    return c.post(
        path,
        content=f"id={pid}".encode(),
        headers={**H, "Content-Type": "application/x-www-form-urlencoded"},
    )


def card(c, url: str):
    path = url.split("belfry.belfry.test", 1)[1]
    return c.get(path, headers=H, follow_redirects=False)


def test_pay_through_mollie_end_to_end(mollie, keycast):
    (rsvc, fake, _v), m = mollie
    with TestClient(create_app(rsvc)) as c:
        r = buy(c, PrivateKey(), pay="card", return_url="https://belfry.test/tickets/thanks")
        assert r.status_code == 201, r.text
        got = r.json()
        oid = got["order"]
        # the buyer's card link is the belfry's own: Mollie's payments live under an hour
        assert re.match(rf"^https://belfry\.belfry\.test/pay/{oid}/card\?t=\w+$", got["card_url"])
        b = m.made[0]["body"]
        assert b["amount"] == {"currency": "EUR", "value": "200.00"}
        assert b["description"] == "Two-week pass" and "lines" not in b
        assert b["metadata"] == {"belfry_order": oid}
        assert b["redirectUrl"] == f"https://belfry.test/tickets/thanks?order={oid}"
        assert b["webhookUrl"] == "https://belfry.belfry.test/hooks/mollie"
        assert m.made[0]["idem"] == f"belfry-{oid}-1" and m.made[0]["auth"] == f"Bearer {LIVE}"
        # the link: a wrong token goes to the order's page, the right one to Mollie's checkout
        bad = card(c, got["card_url"].replace("?t=", "?t=x"))
        assert bad.status_code == 303 and bad.headers["location"] == f"/pay/{oid}"
        r = card(c, got["card_url"])
        assert r.status_code == 303
        assert r.headers["location"] == "https://www.mollie.com/checkout/select-method/tr_fake1"
        assert len(m.made) == 1  # the open payment is reused
        # the hook: not an id → 400; an id the belfry never made → 200, Mollie never asked
        assert hook(c, "nope").status_code == 400
        r = hook(c, "tr_someoneelse")
        assert r.status_code == 200 and r.json()["result"] == "unknown" and m.reads == []
        # still open: nothing
        assert hook(c, "tr_fake1").json()["result"] == "open"
        assert sales.store(rsvc).order(oid)["state"] == "pending"
        # paid at Mollie: the pass opens, the invoice is made and paid
        m.payments["tr_fake1"]["status"] = "paid"
        assert hook(c, "tr_fake1").json()["result"] == "paid"
        o = sales.store(rsvc).order(oid)
        assert o["state"] == "active" and o["step"] == "done" and o["paid"]["ref"] == "tr_fake1"
        move = fake.records["account.move"][o["invoice"]["move_id"]]
        assert move["payment_state"] == "paid" and move["paid_journal"] == 7
        assert hook(c, "tr_fake1").json()["result"] == "paid"  # Mollie again: nothing new
        # once paid, the link goes to the order's page
        assert card(c, got["card_url"]).headers["location"] == f"/pay/{oid}"
        # a refund, then a chargeback: flagged, nothing closes by itself
        m.payments["tr_fake1"]["amountRefunded"] = {"currency": "EUR", "value": "200.00"}
        assert hook(c, "tr_fake1").json()["result"] == "mollie_refunded"
        m.payments["tr_fake1"]["amountChargedBack"] = {"currency": "EUR", "value": "200.00"}
        assert hook(c, "tr_fake1").json()["result"] == "charged_back"
        o = sales.store(rsvc).order(oid)
        assert {"mollie_refunded", "charged_back"} <= set(o["flags"]) and o["state"] == "active"


def test_a_payment_that_does_not_match_and_mollie_down(mollie, keycast):
    (rsvc, _f, _v), m = mollie
    with TestClient(create_app(rsvc)) as c:
        oid = buy(c, PrivateKey(), pay="card").json()["order"]
        m.payments["tr_fake1"].update(status="paid", amount={"currency": "EUR", "value": "1.00"})
        assert hook(c, "tr_fake1").json()["result"] == "mismatch"
        o = sales.store(rsvc).order(oid)
        assert "mollie_mismatch" in o["flags"] and o["state"] == "pending"
        # another mode than the hook's: never settles
        m.payments["tr_fake1"].update(amount={"currency": "EUR", "value": "200.00"}, mode="test")
        assert hook(c, "tr_fake1").json()["result"] == "wrong_mode"
        # Mollie can't be read: 500, Mollie calls again
        m.payments["tr_fake1"]["mode"] = "live"
        m.down = True
        r = hook(c, "tr_fake1")
        assert r.status_code == 500 and r.json() == {"error": "failed"}
        # Mollie says no such payment: answered, nothing changes
        m.down = False
        del m.payments["tr_fake1"]
        assert hook(c, "tr_fake1").json()["result"] == "refused"


def test_an_expired_payment_gives_a_new_one_within_limits(mollie):
    (rsvc, _f, _v), m = mollie
    with TestClient(create_app(rsvc)) as c:
        got = buy(c, PrivateKey(), pay="card").json()
        oid = got["order"]
        st = sales.store(rsvc)
        for n in range(2, 2 + salesmollie.LINK_PER_ORDER_HOUR):
            o = st.order(oid)
            st.update(oid, mollie={**o["mollie"], "expires_at": int(time.time()) + 30})
            r = card(c, got["card_url"])
            assert r.headers["location"].endswith(f"tr_fake{n}"), n
            assert m.made[-1]["idem"] == f"belfry-{oid}-{n}"
        # the old one was cancelled each time; past the limit, the order's own page
        assert m.cancelled == [f"tr_fake{n}" for n in range(1, 1 + salesmollie.LINK_PER_ORDER_HOUR)]
        o = st.order(oid)
        st.update(oid, mollie={**o["mollie"], "expires_at": 0})
        assert card(c, got["card_url"]).headers["location"] == f"/pay/{oid}"
        # Mollie refusing at checkout: pay by transfer instead
        m.fail = 422
        oid2 = buy(c, PrivateKey(), pay="card", email="z@example.org").json()["order"]
        o2 = st.order(oid2)
        assert o2["step"] == "wait" and "card_failed" in o2["flags"]
    # an order that ends cancels its payment
    m.fail = 0
    o = st.order(oid)
    st.update(oid, mollie={**o["mollie"], "closed": False})
    before = len(m.cancelled)
    sales.cancel(rsvc, oid, "test", "Ada")
    assert len(m.cancelled) == before + 1 and st.order(oid)["mollie"]["closed"] is True


def test_one_provider_per_environment_and_an_open_order_keeps_its_own(mollie, router):
    (rsvc, _f, _v), m = mollie
    made: list[str] = []

    def session(request):
        made.append("cs")
        n = len(made)
        return httpx.Response(
            200,
            json={
                "id": f"cs_test_{n}",
                "url": f"https://checkout.stripe.com/c/pay/cs_test_{n}",
                "expires_at": int(time.time()) + 86400,
            },
        )

    router.post("https://api.stripe.com/v1/checkout/sessions").mock(side_effect=session)
    router.post(url__regex=r"https://api\.stripe\.com/v1/checkout/sessions/.+/expire").mock(
        return_value=httpx.Response(200, json={})
    )
    assert sales.card_provider(rsvc) == "mollie"
    sales.set_secret(rsvc, "stripe_key", "rk_live_" + "k" * 24)
    assert sales.card_provider(rsvc) == "stripe"  # both, none picked: Stripe, as before
    with TestClient(create_app(rsvc)) as c:
        a = buy(c, PrivateKey(), pay="card").json()
        assert a["card_url"].startswith("https://checkout.stripe.com/") and not m.made
        sales.save_settings(rsvc, {"pay_provider": "mollie"})
        assert sales.card_provider(rsvc) == "mollie"
        assert sales.card_provider(rsvc, "test") == ""  # the test environment has neither
        b = buy(c, PrivateKey(), pay="card", email="z@example.org").json()
        assert "/card?t=" in b["card_url"] and len(m.made) == 1
        # the Stripe order's session expires: a new one at Stripe, not at Mollie
        st = sales.store(rsvc)
        o = st.order(a["order"])
        st.update(a["order"], stripe={**o["stripe"], "expires_at": int(time.time()) - 5})
        st.update(a["order"], step="card")
        sales.advance(rsvc, a["order"])
        assert len(made) == 2 and len(m.made) == 1
    # a key that is gone: back to the one connected
    sales.set_secret(rsvc, "mollie_key", None)
    assert sales.card_provider(rsvc) == "stripe"


def test_test_orders_use_the_test_hook_only(mollie):
    (rsvc, _f, _v), m = mollie
    sales.set_secret(rsvc, "mollie_key", TEST, "test")
    st = sales.store(rsvc)
    st.add_mollie("tr_testone", "o_" + "a" * 20, "test")
    with TestClient(create_app(rsvc)) as c:
        # a test payment on the production hook is unknown there: Mollie is not asked
        assert hook(c, "tr_testone").json()["result"] == "unknown" and m.reads == []
        assert hook(c, "tr_testone", "/hooks/mollie/test").json()["result"] == "unknown_order"
    assert salesmollie.hook_url(rsvc, "test").endswith("/hooks/mollie/test")


def test_the_hook_is_rate_limited_per_ip(mollie, monkeypatch):
    (rsvc, _f, _v), _m = mollie
    monkeypatch.setattr(salesmollie, "HOOK_PER_IP_MINUTE", 3)
    with TestClient(create_app(rsvc)) as c:
        codes = [hook(c, "tr_nothing").status_code for _ in range(4)]
    assert codes == [200, 200, 200, 429]


def test_amounts_and_checkout_addresses():
    assert salesmollie.amount(20000) == "200.00" and salesmollie.amount(5) == "0.05"
    assert salesmollie.minor_of({"currency": "EUR", "value": "12.50"}) == 1250
    assert salesmollie.minor_of("12.50") is None
    assert salesmollie.checkout_ok("https://www.mollie.com/checkout/x")
    assert not salesmollie.checkout_ok("http://www.mollie.com/checkout/x")
    assert not salesmollie.checkout_ok("https://mollie.com.evil.test/x")
    assert not salesmollie.checkout_ok("https://evilmollie.com/x")


def test_the_console_mollie_page(admin, router):
    rsvc, ada_id = admin
    m = FakeMollie(router)
    with TestClient(create_app(rsvc)) as c:
        signed_in(c, rsvc, ada_id)
        t = c.get("/plugins", headers=H).text
        assert "/plugins/mollie" in t
        t = c.get("/plugins/mollie", headers=H).text
        assert "Production" in t and "Test" in t and "Not set up" in t
        t = c.get("/plugins/mollie/live", headers=H).text
        assert "Cancel" in t and "Clear" not in t and "/hooks/mollie" in t
        # refused by its form: nothing asked of Mollie
        post(c, "/plugins/mollie/live", key="sk_live_nope")
        assert "starts with live_ or test_" in c.get("/plugins/mollie/live", headers=H).text
        post(c, "/plugins/mollie/live", key=TEST)
        assert "That is a test key" in c.get("/plugins/mollie/live", headers=H).text
        post(c, "/plugins/mollie/test", key=LIVE)
        assert "That is a live key" in c.get("/plugins/mollie/test", headers=H).text
        # Mollie refuses it, or can't be reached: not saved
        m.key_answer = 401
        post(c, "/plugins/mollie/live", key=LIVE)
        assert "did not take that key" in c.get("/plugins/mollie/live", headers=H).text
        m.key_answer = 503
        post(c, "/plugins/mollie/live", key=LIVE)
        assert "could not be reached" in c.get("/plugins/mollie/live", headers=H).text
        assert not sales.mollie_ready(rsvc)
        # taken
        m.key_answer = 200
        r = post(c, "/plugins/mollie/live", key=LIVE)
        assert r.status_code == 303
        t = c.get("/plugins/mollie/live", headers=H).text
        assert "Mollie saved" in t and LIVE not in t and LIVE[-4:] in t
        assert sales.secret(rsvc, "mollie_key") == LIVE and not sales.mollie_ready(rsvc, "test")
        # with Stripe connected too, the choice shows on both pages and is saved
        sales.set_secret(rsvc, "stripe_key", "rk_live_" + "k" * 24)
        assert 'name="provider" value="mollie"' in c.get("/plugins/mollie/live", headers=H).text
        assert 'name="provider" value="stripe"' in c.get("/plugins/stripe/live", headers=H).text
        post(c, "/plugins/mollie/live", provider="mollie")
        assert sales.card_provider(rsvc) == "mollie"
        post(c, "/plugins/stripe/live", provider="stripe")
        assert sales.card_provider(rsvc) == "stripe"
        post(c, "/plugins/stripe/live", provider="paypal")
        assert sales.card_provider(rsvc) == "stripe"
        # csrf
        c.post("/plugins/mollie/live", data={"csrf": "x", "key": "live_" + "N" * 30}, headers=H)
        assert sales.secret(rsvc, "mollie_key") == LIVE
