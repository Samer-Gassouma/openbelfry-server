"""The sales setting ``mail_cc`` (docs/sales.md §5, SRV-77): every sales mail to a buyer is
copied to one address, as a ``Cc:`` header and an SMTP recipient."""

# ruff: noqa: F811
from __future__ import annotations

import logging

from coincurve import PrivateKey
from fastapi.testclient import TestClient

from belfry_onboarding import mailer, sales, salesmail
from belfry_onboarding.app import create_app
from belfry_onboarding.settings import Settings

from .test_events import D  # noqa: F401
from .test_gift_invites import buy_gifts_only, codes, setup
from .test_guests import published, rsvc  # noqa: F401 — fixtures
from .test_roles import call, person, pk, world  # noqa: F401 — fixtures
from .test_sales import buy, shop  # noqa: F401 — fixtures
from .test_sales_console import CSRF, H, admin, post, signed_in  # noqa: F401
from .test_sales_noodoo import BANK, fete, plain  # noqa: F401 — fixtures
from .test_sales_odoo import seller  # noqa: F401 — fixtures
from .test_sales_stripe import event, stripe  # noqa: F401 — fixtures
from .test_testers import TESTER, envs, make_tester  # noqa: F401 — fixtures
from .test_ticket_sales import admissions, fair, order, pay_card, tk  # noqa: F401

COPY = "books@example.org"


def test_the_setting_is_one_address(rsvc, monkeypatch):
    assert sales.mail_cc_of(" Books@Example.org ") == COPY
    for bad in ("", None, "books", "a@b.co, c@d.co", "a@b.co;c@d.co", "Books <a@b.co>", ["a@b.co"]):
        assert sales.mail_cc_of(bad) == "", bad
    assert sales.settings(rsvc)["mail_cc"] == ""
    # the environment's string, when the console has none
    monkeypatch.setenv("SALES_MAIL_CC", COPY)
    monkeypatch.setenv("HOOK_TOKEN", "h" * 32)
    rsvc.settings.sales_mail_cc = Settings().sales_mail_cc
    assert sales.settings(rsvc)["mail_cc"] == COPY
    sales.save_settings(rsvc, {"mail_cc": "other@example.org"})
    assert sales.settings(rsvc)["mail_cc"] == "other@example.org"
    rsvc.settings.sales_mail_cc = "not an address"
    sales.save_settings(rsvc, {"mail_cc": ""})
    assert sales.settings(rsvc)["mail_cc"] == ""


class Conn:
    sent: list = []

    def __init__(self, *a, **k):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def starttls(self, **k):
        pass

    def login(self, *a):
        pass

    def send_message(self, msg, to_addrs):
        Conn.sent.append((msg, list(to_addrs)))
        return {}


def test_the_mailer_copies_as_header_and_recipient(monkeypatch, caplog):
    import smtplib
    from types import SimpleNamespace

    monkeypatch.setattr(smtplib, "SMTP", Conn)
    Conn.sent = []
    s = SimpleNamespace(
        community_name="Belfry",
        mail_from="belfry@belfry.test",
        nip05_domain="belfry.test",
        smtp_host="smtp.test",
        smtp_port=587,
        smtp_encryption="starttls",
        smtp_user="",
        smtp_password="",
    )
    m = mailer.Mailer(s)
    with caplog.at_level(logging.INFO):
        assert m.send("buyer@example.org", "Hi", ["Hello"], cc=COPY)
    msg, rcpts = Conn.sent[-1]
    assert msg["Cc"] == COPY and msg["To"] == "buyer@example.org"
    assert rcpts == ["buyer@example.org", COPY]
    assert COPY not in caplog.text and "buyer@example.org" not in caplog.text
    # no copy: no header, one recipient (every other caller)
    assert m.send("buyer@example.org", "Hi", ["Hello"])
    msg, rcpts = Conn.sent[-1]
    assert msg["Cc"] is None and rcpts == ["buyer@example.org"]
    # never the same address twice
    assert m.send("Books@example.org", "Hi", ["Hello"], cc=COPY)
    msg, rcpts = Conn.sent[-1]
    assert msg["Cc"] is None and rcpts == ["Books@example.org"]


def test_a_buyers_mails_are_copied(fair, keycast):
    rsvc, w, ada, _l, _t, _made = fair
    setup(rsvc, w, ada)
    sales.save_settings(rsvc, {"mail_cc": COPY})
    mailer.SENT.clear()
    with TestClient(create_app(rsvc)) as c:
        r = buy_gifts_only(c, PrivateKey())
        assert r.status_code == 201, r.text
        oid = r.json()["order"]
        sales.mark_paid(rsvc, oid, "hand", "seen")
    assert codes(rsvc, oid)
    receipt = [m for m in mailer.SENT if "give away" in str(m["Subject"])][-1]
    assert receipt["Cc"] == COPY and receipt["To"] == "gus@example.org"
    # a test order's mails too
    make_tester(rsvc)
    mailer.SENT.clear()
    with TestClient(create_app(rsvc)) as c:
        r = buy_gifts_only(c, PrivateKey(), email=TESTER)
        assert r.status_code == 201, r.text
        sales.mark_paid(rsvc, r.json()["order"], "hand", "seen")
    test_mail = [m for m in mailer.SENT if str(m["Subject"]).startswith("[TEST]")][-1]
    assert test_mail["Cc"] == COPY
    # off: no copy
    sales.save_settings(rsvc, {"mail_cc": ""})
    mailer.SENT.clear()
    with TestClient(create_app(rsvc)) as c:
        r = buy_gifts_only(c, PrivateKey(), email="ann@example.org")
        sales.mark_paid(rsvc, r.json()["order"], "hand", "seen")
    assert mailer.SENT and all(m["Cc"] is None for m in mailer.SENT)


def test_the_example_of_a_corrected_invoice_is_not_copied(rsvc):
    sales.save_settings(rsvc, {"mail_cc": COPY})
    example = {"kind": "invoice_reissued", "ref": "o_x:2:x1", "address": "admin@example.org"}
    buyer = {"kind": "invoice_reissued", "ref": "o_x:2", "address": "buyer@example.org"}
    assert salesmail.cc_of(rsvc, example) is None
    assert salesmail.cc_of(rsvc, buyer) == COPY
    for kind in salesmail.BUILD:
        assert salesmail.cc_of(rsvc, {"kind": kind, "ref": "o_x", "address": "b@example.org"})
    # never to the copy's own address
    assert salesmail.cc_of(rsvc, {"kind": "receipt", "ref": "o_x", "address": COPY}) is None


def test_the_console_saves_it(admin):
    rsvc, ada_id = admin
    with TestClient(create_app(rsvc), base_url="https://belfry.belfry.test") as c:
        signed_in(c, rsvc, ada_id)
        r = post(c, "/sales/mails", mail_cc="nope", mail_closing="See you soon!")
        assert r.status_code == 303
        assert sales.settings(rsvc)["mail_cc"] == ""
        r = post(c, "/sales/mails", mail_cc=" Books@Example.org", mail_closing="See you soon!")
        assert r.status_code == 303
        st = sales.settings(rsvc)
        assert st["mail_cc"] == COPY and st["mail_closing"] == "See you soon!"
        page = c.get("/sales", headers=H)
        assert 'name="mail_cc"' in page.text and COPY in page.text
        r = post(c, "/sales/mails", mail_cc="", mail_closing="")
        assert sales.settings(rsvc)["mail_cc"] == "" and sales.settings(rsvc)["mail_closing"] == ""
