"""PDF invoices made by the belfry itself (docs/sales.md §19; EV-76, EV-77, SRV-98, SRV-99,
SRV-115…119): the invoicing choice, the numbers without a gap, a card order's invoice when it
is paid and a transfer's at the checkout, the copy (Cc) that gets the invoices only, the
credit note of an order that ends, and an issued document that never changes."""

# ruff: noqa: F811
from __future__ import annotations

import datetime as dt

import pytest
from coincurve import PrivateKey
from fastapi.testclient import TestClient

from belfry_onboarding import invoicepdf, mailer, sales, salesodoo, ticketsales
from belfry_onboarding.app import create_app

from .test_events import D  # noqa: F401
from .test_gift_invites import buy_with_gifts
from .test_gift_invites import setup as gift_setup
from .test_guests import published, rsvc  # noqa: F401 — fixtures
from .test_roles import call, person, pk, world  # noqa: F401 — fixtures
from .test_sales import buy, free_code, shop  # noqa: F401 — fixtures
from .test_sales_console import H, post, signed_in
from .test_sales_noodoo import BANK, fete, mails, plain, text_of  # noqa: F401 — fixtures
from .test_sales_odoo import seller  # noqa: F401 — fixtures
from .test_sales_stripe import deliver, event, stripe  # noqa: F401 — fixtures
from .test_testers import LIVE_WH, TEST_WH, TESTER, envs, make_tester  # noqa: F401 — fixtures
from .test_testers import deliver as deliver_to
from .test_ticket_sales import ORG, admissions, fair, order, tk  # noqa: F401 — fixtures

COPY = "books@example.org"
SELLER = {
    "inv_name": "Example Collective SRL",
    "inv_address": ["Rue de l'Exemple 1", "1000 Brussels"],
    "inv_country": "Belgium",
    "inv_vat": "BE0123456789",
    "inv_footer": "Thank you.",
}
YEAR = dt.datetime.now(dt.UTC).year


def pdf_mode(rsvc, env: str = "live", **more) -> None:
    sales.save_settings(rsvc, {**SELLER, **more})
    sales.save_settings(rsvc, {"invoicing": "pdf"}, env)


def files(m) -> list[tuple[str, bytes]]:
    return [(a.get_filename(), a.get_payload(decode=True)) for a in m.iter_attachments()]


def docs(rsvc, env: str = "live", kind: str = "invoice") -> list[str]:
    return [r["number"] for r in sales.store(rsvc).documents(env, kind, YEAR)]


# ── the choice ──────────────────────────────────────────────────────────────────────────────
def test_the_invoicing_of_an_environment(envs):
    rsvc = envs[0]
    # an Odoo connected and nothing chosen: Odoo, as before
    assert sales.invoicing(rsvc) == "odoo" and sales.invoicing(rsvc, "test") == "odoo"
    # PDF chosen without the seller's details: not yet
    sales.save_settings(rsvc, {"invoicing": "pdf"})
    assert sales.invoicing(rsvc) == "odoo"
    sales.save_settings(rsvc, SELLER)
    assert sales.invoicing(rsvc) == "pdf" and sales.invoicing(rsvc, "test") == "odoo"
    assert sales.can_sell(rsvc) and ticketsales.missing(rsvc) == ""
    sales.save_settings(rsvc, {"invoicing": "pdf"}, "test")
    assert sales.invoicing(rsvc, "test") == "pdf"
    sales.save_settings(rsvc, {"invoicing": "odoo"})
    assert sales.invoicing(rsvc) == "odoo"
    sales.save_settings(rsvc, {"invoicing": "nonsense"})
    assert sales.settings(rsvc)["invoicing"] == "" and sales.invoicing(rsvc) == "odoo"


def test_with_no_odoo_nothing_changes_until_pdf_is_chosen(plain):
    rsvc = plain[0]
    assert sales.invoicing(rsvc) == ""
    sales.save_settings(rsvc, {"invoicing": "odoo"})  # no Odoo to use
    assert sales.invoicing(rsvc) == ""
    pdf_mode(rsvc)
    assert sales.invoicing(rsvc) == "pdf"
    assert invoicepdf.clean_prefix(" inv2 ") == "INV2"
    for bad in ("", "IN V", "INV/", "TOOLONGPREFIX", "é"):
        assert invoicepdf.clean_prefix(bad) == "", bad
    assert invoicepdf.address_lines("a\n\n b  c \nd\ne\nf") == ["a", "b c", "d", "e"]


# ── a card order: its invoice when it is paid ───────────────────────────────────────────────
def test_a_pass_paid_by_card_gets_its_invoice_once_paid(plain, keycast):
    rsvc, made, vies = plain
    pdf_mode(rsvc, mail_cc=COPY)
    me = PrivateKey()
    mailer.SENT.clear()
    st = sales.store(rsvc)
    with TestClient(create_app(rsvc)) as c:
        got = buy(c, me).json()
        oid = got["order"]
        assert got["state"] == "pending" and got["invoice"] is None and got["card_url"]
        o = st.order(oid)
        assert o["books"] == "none" and o["invoicing"] == "pdf" and not o.get("pdf_invoice")
        # nothing is invoiced before it is paid, whatever the tick does
        sales.tick(rsvc, force=True)
        assert docs(rsvc) == [] and not mailer.SENT
        assert made[-1]["client_reference_id"] == oid
        assert deliver(c, event(oid, oid, 20000)).json()["result"] == "paid"
        o = st.order(oid)
        number = f"INV/{YEAR}/00001"
        assert o["state"] == "active" and o["step"] == "done" and o["invoice"] == {}
        assert o["pdf_invoice"]["number"] == number and o["pdf_invoice"]["paid_when_issued"]
        assert docs(rsvc) == [number]
        # the order's answer: the number, the page, and where the PDF is
        got = call(c, me, f"/checkout/{oid}", method="GET").json()
        inv = got["invoice"]
        assert inv["number"] == number and inv["url"].endswith(f"/pay/{oid}")
        assert f"/pay/{oid}/invoice.pdf?t=" in inv["pdf"]
        path = inv["pdf"].split("belfry.test", 1)[1]
        r = c.get(path, headers=H)
        assert r.status_code == 200 and r.headers["content-type"] == "application/pdf"
        assert r.content.startswith(b"%PDF") and r.headers["cache-control"] == "no-store"
        stored = st.document(number)["pdf"]
        assert r.content == stored
        # not without the token, and not with another order's
        assert c.get(f"/pay/{oid}/invoice.pdf", headers=H).status_code == 404
        bad = c.get(
            f"/pay/{oid}/invoice.pdf?t={invoicepdf.token(rsvc, 'o_' + 'x' * 16)}", headers=H
        )
        assert bad.status_code == 404
        # signed, as the order is: its buyer only
        r = call(c, me, f"/checkout/{oid}/invoice.pdf", method="GET")
        assert r.status_code == 200 and r.content == stored
        assert (
            call(c, PrivateKey(), f"/checkout/{oid}/invoice.pdf", method="GET").status_code == 404
        )
        assert f"Invoice {number}" in c.get(f"/pay/{oid}", headers=H).text
        # the same event again: nothing twice
        deliver(c, event(oid, oid, 20000, eid="evt_2"))
        sales.tick(rsvc, force=True)
        assert docs(rsvc) == [number]
    # the invoice, with its PDF, copied to the Cc exactly as the buyer gets it
    (m,) = mails(f"Your invoice {number}")
    assert m["To"] == "ada@example.org" and m["Cc"] == COPY
    assert files(m) == [(f"Invoice INV-{YEAR}-00001.pdf", stored)]
    assert "It is paid: nothing to do." in text_of(m) and "€200.00" in text_of(m)
    # the ready mail goes to the buyer alone, names the invoice and is no receipt
    (m,) = mails("Your Two-week pass")
    assert m["Cc"] is None and not files(m)
    body = text_of(m)
    assert f"Paid: €200.00 (invoice {number})." in body
    assert salesmail_apart() in body and "Receipt ORDER" not in body
    assert vies.asked == []
    # what was issued: the seller, the buyer, the order's own amounts
    data = st.document(number)["data"]
    assert data["seller"]["name"] == "Example Collective SRL" and data["test"] is False
    assert data["buyer"]["name"] == "Ada Lovelace" and data["buyer"]["email"] == "ada@example.org"
    assert data["total"] == {"net": 16529, "vat": 3471, "gross": 20000}
    assert data["unit_with_vat"] is True and data["paid"]["how"] == "card"
    assert data["lines"] == [
        {"text": "Two-week pass", "count": 1, "unit": 20000, "rate": 21.0}
        | {"net": 16529, "vat": 3471, "gross": 20000}
    ]


def salesmail_apart() -> str:
    from belfry_onboarding import salesmail

    return salesmail.OWN_INVOICE_APART


def test_odoo_connected_and_pdf_chosen_never_asks_odoo(envs, keycast, monkeypatch):
    rsvc, live_odoo, _test_odoo, _made = envs
    pdf_mode(rsvc)

    def no_odoo(*a, **k):
        raise AssertionError("PDF invoices: nothing may ask Odoo for this order")

    with TestClient(create_app(rsvc)) as c:
        monkeypatch.setattr(salesodoo, "client", no_odoo)
        got = buy(c, PrivateKey()).json()
        oid = got["order"]
        assert sales.store(rsvc).order(oid)["books"] == "none"
        ev = {**event(oid, oid, 20000), "livemode": True}
        assert deliver_to(c, ev, LIVE_WH, "/hooks/stripe").json()["result"] == "paid"
        o = sales.store(rsvc).order(oid)
        assert o["state"] == "active" and o["pdf_invoice"]["number"] == f"INV/{YEAR}/00001"
    assert not live_odoo.records.get("account.move")


# ── a transfer: the invoice at the checkout, the ticket only when paid ──────────────────────
def test_a_ticket_by_transfer_is_invoiced_at_once_and_given_when_paid(fete, world, keycast):
    rsvc, w, ada, _made, vies = fete
    tk(w, ada, "day", "Day ticket", ["price", "50", "EUR"], ["vat", "21"], ["quantity", "5"])
    sales.save_settings(rsvc, BANK)
    pdf_mode(rsvc, mail_cc=COPY, inv_prefix="OSV")
    me = PrivateKey()
    mailer.SENT.clear()
    st = sales.store(rsvc)
    number = f"OSV/{YEAR}/00001"
    with TestClient(create_app(rsvc), base_url="https://belfry.belfry.test") as c:
        r = order(c, me, pay="invoice", billing={**ORG, "street": "Rue 1", "zip": "1000"})
        assert r.status_code == 201, r.text
        got = r.json()
        oid = got["order"]
        ref = sales.reference_of(oid)
        assert got["state"] == "pending" and got["invoice"]["number"] == number
        assert got["invoice"]["communication"] == ref and got["reference"] == ref
        assert got["total"] == {"net": 50.0, "vat": 10.5, "gross": 60.5, "percent_off": 0}
        assert vies.asked == []
        # the invoice by mail with its PDF and how to pay; no ticket yet (EV-76)
        (m,) = mails(f"Your invoice {number}")
        body = text_of(m)
        assert m["Cc"] == COPY and f"use the communication {ref}" in body
        assert "yours once the payment has arrived" in body and "cancel it here" in body
        ((name, pdf),) = files(m)
        assert name == f"Invoice OSV-{YEAR}-00001.pdf" and pdf == st.document(number)["pdf"]
        assert not mails("How to pay")
        assert admissions(w) == []
        data = st.document(number)["data"]
        assert data["paid"] is None and data["bank"]["iban"] == BANK["bank_iban"]
        assert data["reference"] == ref and data["unit_with_vat"] is False
        assert data["buyer"] == {
            "kind": "organisation",
            "name": "Acme",
            "lines": ["Rue 1", "1000 Brussels", "BE"],
            "vat": "BE0123456789",
            "email": "gus@example.org",
        }
        assert data["total"] == {"net": 5000, "vat": 1050, "gross": 6050}
        page = c.get(f"/pay/{oid}", headers=H).text
        assert f"Invoice {number}" in page and ref in page and "BE68 5390 0754 7034" in page
        sales.tick(rsvc, force=True)
        assert st.order(oid)["state"] == "pending" and admissions(w) == []
        # the console: waiting for a transfer, with the invoice; the PDF as it was issued
        signed_in(c, rsvc, world[4])
        t = c.get("/sales", headers=H).text
        head = t[t.index("Waiting for a transfer") : t.index("<h2>Orders</h2>")]
        assert f"Invoice {number}" in head and ref in head and "No invoice" not in head
        assert "nothing is invoiced" not in t and f"Invoice {number} (PDF)" in t
        r = c.get("/sales/document", params={"number": number}, headers=H)
        assert r.status_code == 200 and r.content == pdf
        assert c.get("/sales/document", params={"number": "OSV/1/1"}, headers=H).status_code == 404
        # marked paid: admitted now, a short word, and no second invoice
        mailer.SENT.clear()
        post(c, "/sales/order", id=oid, reason="statement of 21 Dec", do="paid")
        o = st.order(oid)
        assert o["state"] == "active" and len(admissions(w)) == 1
        assert docs(rsvc) == [number] and not mails("Your invoice")
        (m,) = mails("Your Day ticket · Garden day")
        body = text_of(m)
        assert f"Paid: €60.50 (invoice {number})." in body and m["Cc"] is None
        assert salesmail_apart() not in body and "receipt" not in str(m["Subject"])
        # what was issued stays what it was: still the invoice that asked for the transfer
        assert st.document(number)["pdf"] == pdf
        assert call(c, me, f"/checkout/{oid}/invoice.pdf", method="GET").content == pdf
        # an invoice of the belfry's own is never reissued
        post(c, "/sales/reissue", id=oid, do="run", number=number, why="mistake")
        assert docs(rsvc) == [number] and not st.order(oid).get("reissued")
        # refunded by hand: a credit note cancels it, mailed to the buyer and the copy
        mailer.SENT.clear()
        post(c, "/sales/order", id=oid, reason="refunded by transfer", do="refunded")
        o = st.order(oid)
        credit = f"OSV-CN/{YEAR}/00001"
        assert o["pdf_invoice"]["credited"] and o["pdf_invoice"]["credit_number"] == credit
        (m,) = mails(f"Credit note {credit}")
        assert m["Cc"] == COPY and "was refunded" in text_of(m)
        ((name, cpdf),) = files(m)
        assert name == f"Credit note OSV-CN-{YEAR}-00001.pdf" and cpdf.startswith(b"%PDF")
        cdata = st.document(credit)["data"]
        assert cdata["cancels"]["number"] == number and cdata["reason"] == "refunded"
        assert cdata["total"] == {"net": -5000, "vat": -1050, "gross": -6050}
        assert f"Credit note {credit} (PDF)" in c.get("/sales", headers=H).text
        sales.tick(rsvc, force=True)
        assert docs(rsvc, kind="credit") == [credit]


def test_an_unpaid_invoice_gets_a_credit_note_and_a_late_payment_a_new_invoice(fete, keycast):
    rsvc, w, ada, _made, _v = fete
    tk(w, ada, "day", "Day ticket", ["price", "50", "EUR"], ["quantity", "5"])
    sales.save_settings(rsvc, BANK)
    pdf_mode(rsvc, mail_cc=COPY)
    mailer.SENT.clear()
    st = sales.store(rsvc)
    first, second = f"INV/{YEAR}/00001", f"INV/{YEAR}/00002"
    with TestClient(create_app(rsvc)) as c:
        oid = order(c, PrivateKey(), pay="invoice").json()["order"]
        assert st.order(oid)["pdf_invoice"]["number"] == first
        # the reminder names the invoice and is not copied (the copy gets invoices only)
        st.update(oid, hold_until=sales.iso(sales.now() + dt.timedelta(days=1)))
        sales.tick(rsvc, force=True)
        (m,) = mails("is held until")
        assert f"(invoice {first}, €50.00)" in text_of(m) and m["Cc"] is None
        st.update(oid, hold_until=sales.iso(sales.now() - dt.timedelta(minutes=1)))
        sales.tick(rsvc, force=True)
        o = st.order(oid)
        credit = f"INV-CN/{YEAR}/00001"
        assert o["state"] == "expired" and o["step"] == "done"
        assert o["pdf_invoice"]["credit_number"] == credit and admissions(w) == []
        (m,) = mails(f"Credit note {credit}")
        assert "ended without a payment" in text_of(m) and m["Cc"] == COPY
        assert st.document(credit)["data"]["reason"] == "unpaid"
        # a ticket without VAT: no word about it, the amount alone
        data = st.document(first)["data"]
        assert data["total"] == {"net": 5000, "vat": 0, "gross": 5000}
        # the transfer came after all: reopened, with a new invoice (paid); the old pair stays
        sales.reopen_paid(rsvc, oid, "came on day 8", "Ada Admin")
        o = st.order(oid)
        assert o["state"] == "active" and len(admissions(w)) == 1
        assert o["pdf_invoice"]["number"] == second and o["invoice_round"] == 2
        assert o["history"][-1]["number"] == first and o["history"][-1]["credit_number"] == credit
        assert docs(rsvc) == [first, second] and docs(rsvc, kind="credit") == [credit]
        assert st.document(second)["data"]["paid"]["how"] == "transfer"
        assert invoicepdf.numbers(o) == [
            ("invoice", second),
            ("invoice", first),
            ("credit", credit),
        ]
        # an order cancelled by an admin: the same credit note
        other = order(c, PrivateKey(), email="b@example.org", pay="invoice").json()["order"]
        sales.cancel(rsvc, other, "by mistake", "Ada Admin")
        o = st.order(other)
        assert o["state"] == "cancelled" and o["pdf_invoice"]["credited"]
        assert docs(rsvc, kind="credit") == [credit, f"INV-CN/{YEAR}/00002"]


# ── numbers ─────────────────────────────────────────────────────────────────────────────────
def test_numbers_have_no_gap_and_a_document_is_kept_once(plain):
    rsvc = plain[0]
    st = sales.store(rsvc)
    when = dt.datetime(2026, 12, 17, 10, tzinfo=dt.UTC)

    def build(number):
        return {"number": number}, b"%PDF " + number.encode()

    def fails(number):
        raise RuntimeError("the drawing failed")

    a = st.issue_document("live", "invoice", "INV", when, "o_a", 1, build)
    assert a["number"] == "INV/2026/00001" and a["seq"] == 1
    # a number is used only when its document is kept: a failure leaves no gap
    with pytest.raises(RuntimeError):
        st.issue_document("live", "invoice", "INV", when, "o_b", 1, fails)
    b = st.issue_document("live", "invoice", "INV", when, "o_b", 1, build)
    assert b["number"] == "INV/2026/00002"
    # once per order, round and kind: asked again, the same document (even with a new prefix)
    again = st.issue_document("live", "invoice", "NEW", when, "o_a", 1, fails)
    assert again["number"] == "INV/2026/00001"
    assert st.document("INV/2026/00001")["pdf"] == b"%PDF INV/2026/00001"
    # a new prefix goes on in the same sequence; credit notes, the test environment and
    # another year each have their own
    c = st.issue_document("live", "invoice", "NEW", when, "o_c", 1, build)
    assert c["number"] == "NEW/2026/00003"
    assert st.issue_document("live", "credit", "INV-CN", when, "o_a", 1, build)["seq"] == 1
    assert st.issue_document("test", "invoice", "TEST-INV", when, "o_t", 1, build)["seq"] == 1
    later = when.replace(year=2027)
    d = st.issue_document("live", "invoice", "INV", later, "o_d", 1, build)
    assert d["number"] == "INV/2027/00001"
    assert st.issue_document("live", "invoice", "INV", when, "o_a", 2, build)["seq"] == 4
    assert [r["seq"] for r in st.documents("live", "invoice", 2026)] == [1, 2, 3, 4]
    assert st.document("INV/2026/99999") is None
    cfg = sales.settings(rsvc)
    assert invoicepdf.prefix_of(cfg, "live", "invoice") == "INV"
    assert invoicepdf.prefix_of({"inv_prefix": "osv!"}, "test", "credit") == "TEST-INV-CN"
    assert invoicepdf.prefix_of({"inv_prefix": "OSV"}, "test", "credit") == "TEST-OSV-CN"


def test_a_testers_invoice_has_its_own_numbers_and_says_test(envs, keycast):
    rsvc, live_odoo, test_odoo, _made = envs
    pdf_mode(rsvc, "test", mail_cc=COPY)
    assert sales.invoicing(rsvc) == "odoo" and sales.invoicing(rsvc, "test") == "pdf"
    tess, _pid = make_tester(rsvc)
    mailer.SENT.clear()
    st = sales.store(rsvc)
    number = f"TEST-INV/{YEAR}/00001"
    with TestClient(create_app(rsvc)) as c:
        got = buy(c, tess, email=TESTER).json()
        oid = got["order"]
        assert got["test"] is True and st.order(oid)["invoicing"] == "pdf"
        ev = {**event(oid, oid, 20000, eid="evt_t"), "livemode": False}
        assert deliver_to(c, ev, TEST_WH, "/hooks/stripe/test").json()["result"] == "paid"
        assert st.order(oid)["pdf_invoice"]["number"] == number
        assert docs(rsvc, "test") == [number] and docs(rsvc) == []
        assert st.document(number)["data"]["test"] is True
        # production still invoices in its Odoo
        got = buy(c, PrivateKey(), email="ada@example.org", pay="invoice").json()
        assert (
            got["state"] == "invoiced" and sales.store(rsvc).order(got["order"])["books"] == "odoo"
        )
    assert len(live_odoo.records["account.move"]) == 1
    assert not test_odoo.records.get("account.move")
    (m,) = mails(f"Your invoice {number}")
    assert str(m["Subject"]).startswith("[TEST]") and m["Cc"] == COPY


# ── the document ────────────────────────────────────────────────────────────────────────────
def test_the_same_document_is_the_same_bytes(plain):
    rsvc = plain[0]
    pdf_mode(rsvc)
    doc = invoicepdf.sample(rsvc)
    assert doc["sample"] is True and doc["buyer"]["name"] == "Sample Buyer Ltd"
    logo = invoicepdf._logo(rsvc)
    assert logo and logo[0]  # the belfry's default mark when no logo is set
    a, b = invoicepdf.render(doc, logo), invoicepdf.render(doc, logo)
    assert a == b and a.startswith(b"%PDF") and len(a) > 5000
    assert invoicepdf.render({**doc, "number": "INV/2026/00002"}, logo) != a
    # without a logo, and with one that can't be drawn, an invoice is still made
    assert invoicepdf.render(doc, None).startswith(b"%PDF")
    assert invoicepdf.render(doc, (b"not a picture", 1.0)).startswith(b"%PDF")
    # many lines run onto more pages
    rows = [dict(doc["lines"][0], text=f"Line {i} " + "long " * 30) for i in range(60)]
    assert invoicepdf.render({**doc, "lines": rows}, logo).count(b"/Type /Page\n") > 1
    assert (
        invoicepdf.money(-6050) == "−€60.50" and invoicepdf.money(123456, "CHF") == "1,234.56 CHF"
    )
    assert invoicepdf.filename("INV/2026/00001") == "Invoice INV-2026-00001.pdf"


def test_a_code_shows_as_a_line_and_the_total_is_the_orders(plain, keycast):
    rsvc = plain[0]
    pdf_mode(rsvc)
    code = free_code(rsvc, percent=50)
    st = sales.store(rsvc)
    with TestClient(create_app(rsvc)) as c:
        got = buy(c, PrivateKey(), code=code, billing={**ORG, "street": "Rue 1"}).json()
        oid = got["order"]
        assert got["total"]["gross"] == 121.0
        assert deliver(c, event(oid, oid, 12100)).json()["result"] == "paid"
    data = st.document(st.order(oid)["pdf_invoice"]["number"])["data"]
    full, off = data["lines"]
    assert full == {
        "text": "Two-week pass",
        "count": 1,
        "unit": 20000,
        "rate": 21.0,
        "net": 20000,
        "vat": 4200,
        "gross": 24200,
    }
    assert off["text"] == "Discount 50%" and off["count"] is None
    assert (off["net"], off["vat"], off["gross"]) == (-10000, -2100, -12100)
    assert data["total"] == {"net": 10000, "vat": 2100, "gross": 12100}
    assert data["rates"] == [{"rate": 21.0, "net": 10000, "vat": 2100}]
    # a free order has no invoice
    with TestClient(create_app(rsvc)) as c:
        got = buy(c, PrivateKey(), email="b@example.org", code=free_code(rsvc)).json()
        assert got["state"] == "active" and got["invoice"] is None
    assert not st.order(got["order"]).get("pdf_invoice") and len(docs(rsvc)) == 1


def test_a_paid_order_whose_invoice_failed_gets_it_at_the_tick(plain, keycast, monkeypatch):
    rsvc = plain[0]
    pdf_mode(rsvc)
    st = sales.store(rsvc)
    real = invoicepdf.render

    def broken(*a, **k):
        raise RuntimeError("no font")

    mailer.SENT.clear()
    with TestClient(create_app(rsvc)) as c:
        oid = buy(c, PrivateKey()).json()["order"]
        monkeypatch.setattr(invoicepdf, "render", broken)
        assert deliver(c, event(oid, oid, 20000)).json()["result"] == "paid"
        # the pass opens whatever happened to the invoice; no number was used
        o = st.order(oid)
        assert o["state"] == "active" and not o.get("pdf_invoice") and docs(rsvc) == []
        assert "Receipt ORDER" in text_of(mails("Two-week pass")[0])
        monkeypatch.setattr(invoicepdf, "render", real)
        sales.tick(rsvc, force=True)
    number = f"INV/{YEAR}/00001"
    assert st.order(oid)["pdf_invoice"]["number"] == number
    (m,) = mails(f"Your invoice {number}")
    assert files(m)[0][1] == st.document(number)["pdf"]


# ── the console ─────────────────────────────────────────────────────────────────────────────
def test_the_invoicing_page(plain, world):
    rsvc = plain[0]
    ada_id = world[4]
    _bob, bob_id = person(rsvc, "bob@example.org", "Bob")
    form = {
        "inv_name": "Example Collective SRL",
        "inv_address": "Rue de l'Exemple 1\n1000 Brussels",
        "inv_country": "Belgium",
        "inv_vat": "BE0123456789",
        "inv_prefix": "osv",
        "inv_footer": "Thank you.",
        "mail_cc": COPY,
    }
    with TestClient(create_app(rsvc), base_url="https://belfry.belfry.test") as c:
        r = c.get("/plugins/invoicing", headers=H, follow_redirects=False)
        assert r.status_code == 303 and "/login" in r.headers["location"]
        r = c.get("/plugins/invoicing/live/preview.pdf", headers=H, follow_redirects=False)
        assert r.status_code == 303
        signed_in(c, rsvc, bob_id)
        assert c.get("/plugins/invoicing", headers=H).status_code == 403
        assert c.get("/plugins/invoicing/live/preview.pdf", headers=H).status_code == 404
        post(c, "/plugins/invoicing/live", invoicing="pdf", **form)
        assert sales.invoicing(rsvc) == "" and sales.settings(rsvc)["inv_name"] == ""
        signed_in(c, rsvc, ada_id)
        t = c.get("/plugins/invoicing", headers=H).text
        assert "Generate a PDF invoice" in t and "Use Odoo" in t and "No Odoo connected" in t
        assert "Preview the PDF invoice" in t and "Odoo connection settings" in t
        assert "Copy to (Cc)" in t and "get a receipt by mail and no invoice" in t
        assert "Invoicing" in c.get("/plugins", headers=H).text
        # refused, with nothing saved: PDF without who it is from, Odoo with none connected,
        # a prefix that is none, a copy that is no address
        for bad in (
            {**form, "invoicing": "pdf", "inv_name": ""},
            {**form, "invoicing": "pdf", "inv_address": " \n "},
            {**form, "invoicing": "odoo"},
            {**form, "invoicing": "pdf", "inv_prefix": "IN V"},
            {**form, "invoicing": "pdf", "mail_cc": "a@b.co, c@d.co"},
        ):
            post(c, "/plugins/invoicing/live", **bad)
            assert sales.invoicing(rsvc) == "" and sales.settings(rsvc)["inv_name"] == "", bad
        assert post(c, "/plugins/invoicing/nope", invoicing="pdf", **form).status_code == 303
        assert sales.invoicing(rsvc) == ""
        # the details alone, with nothing chosen
        post(c, "/plugins/invoicing/live", **form)
        st = sales.settings(rsvc)
        assert sales.invoicing(rsvc) == "" and st["inv_name"] == "Example Collective SRL"
        post(c, "/plugins/invoicing/live", invoicing="pdf", **form)
        st = sales.settings(rsvc)
        assert sales.invoicing(rsvc) == "pdf" and sales.invoicing(rsvc, "test") == ""
        assert st["inv_address"] == ["Rue de l'Exemple 1", "1000 Brussels"]
        assert (
            st["inv_prefix"] == "OSV" and st["mail_cc"] == COPY and st["inv_footer"] == "Thank you."
        )
        t = c.get("/plugins/invoicing", headers=H).text
        assert 'value="pdf" checked' in t and "own PDF invoice" in t
        assert 'value="OSV"' in t and "Example Collective SRL" in t
        # the test environment's own choice, on its own tab
        post(c, "/plugins/invoicing/test", invoicing="pdf", **form)
        assert sales.invoicing(rsvc, "test") == "pdf"
        t = c.get("/plugins/invoicing?env=test", headers=H).text
        assert 'value="pdf" checked' in t and "/plugins/invoicing/test/preview.pdf" in t
        # the preview: a sample, nothing kept, no number taken
        r = c.get("/plugins/invoicing/live/preview.pdf", headers=H)
        assert r.status_code == 200 and r.headers["content-type"] == "application/pdf"
        assert r.content.startswith(b"%PDF") and r.headers["cache-control"] == "no-store"
        assert c.get("/plugins/invoicing/nope/preview.pdf", headers=H).status_code == 404
        assert docs(rsvc) == [] and docs(rsvc, "test") == []
        # the Sales page says what the copy gets now
        assert "only the invoices and credit notes are copied" in c.get("/sales", headers=H).text
        # nothing chosen again: receipts, as before
        post(c, "/plugins/invoicing/live", **form)
        assert sales.invoicing(rsvc) == ""


def test_an_order_with_passes_to_give_away_has_a_line_each(fair, keycast):
    rsvc, w, ada, live_odoo, _t, _made = fair
    gift_setup(rsvc, w, ada)
    pdf_mode(rsvc, mail_cc=COPY)
    mailer.SENT.clear()
    st = sales.store(rsvc)
    with TestClient(create_app(rsvc)) as c:
        got = buy_with_gifts(c, PrivateKey()).json()
        oid = got["order"]
        gross = round(got["total"]["gross"] * 100)
        ev = {**event(oid, oid, gross), "livemode": True}
        assert deliver_to(c, ev, LIVE_WH, "/hooks/stripe").json()["result"] == "paid"
    o = st.order(oid)
    data = st.document(o["pdf_invoice"]["number"])["data"]
    assert len(data["lines"]) == len(sales.lines_of(o)) > 1
    assert [x["text"] for x in data["lines"]] == [
        "Two weeks · Garden day",
        "Day pass (any day) (to give away)",
        "Two weeks · Garden day (to give away)",
    ]
    assert data["total"] == {k: o["total"][k] for k in ("net", "vat", "gross")}
    assert sum(x["gross"] for x in data["lines"]) == o["total"]["gross"]
    assert sum(x["net"] for x in data["lines"]) == o["total"]["net"]
    assert not live_odoo.records.get("account.move")
    # the passes to give away go to the buyer alone; the copy gets the invoice only
    assert [m["Cc"] for m in mailer.SENT if m["Cc"]] == [COPY]
    assert len(mails("Your invoice INV/")) == 1 and len(mailer.SENT) > 1
