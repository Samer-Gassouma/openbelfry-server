"""Patrons (patrons.py, docs/sales.md §17): who bought passes to give away for an event."""

# ruff: noqa: F811
from __future__ import annotations

from coincurve import PrivateKey
from fastapi.testclient import TestClient

from belfry_onboarding import patrons, sales
from belfry_onboarding.app import create_app

from .test_events import D
from .test_gift_invites import DAY1, FULL, ITEMS, buy_gifts_only, codes, order, redeem, setup
from .test_guests import published, rsvc  # noqa: F401 — fixtures
from .test_roles import call, person, pk, world  # noqa: F401 — fixtures
from .test_sales import buy, shop  # noqa: F401 — fixtures
from .test_sales_console import H
from .test_sales_noodoo import BANK, fete, plain  # noqa: F401 — fixtures
from .test_sales_odoo import seller  # noqa: F401 — fixtures
from .test_sales_stripe import event, stripe  # noqa: F401 — fixtures
from .test_testers import TESTER, envs, make_tester  # noqa: F401 — fixtures
from .test_ticket_sales import admissions, fair, pay_card, tk  # noqa: F401

ORG = {"kind": "organisation", "name": "Acme Garden Co", "city": "Bern", "country": "CH"}


def paid(rsvc, r) -> str:
    assert r.status_code == 201, r.text
    oid = r.json()["order"]
    sales.mark_paid(rsvc, oid, "hand", "seen")
    return oid


def get(c, event=D, **headers):
    return c.get("/api/v1/patrons", params={"event": event}, headers={**H, **headers})


def test_the_patrons_of_an_event(fair, keycast, monkeypatch):
    rsvc, w, ada, _l, _t, _made = fair
    setup(rsvc, w, ada)
    patrons.forget()
    with TestClient(create_app(rsvc)) as c:
        # a public buyer, twice: one row, merged by address
        a1 = paid(rsvc, buy_gifts_only(c, PrivateKey(), public_name=True))
        paid(
            rsvc,
            buy_gifts_only(
                c, PrivateKey(), items=[{"ticket": "day", "count": 1}], email="GUS@example.org"
            ),
        )
        # an organisation, public
        paid(
            rsvc,
            buy_gifts_only(
                c,
                PrivateKey(),
                email="acme@example.org",
                items=[{"ticket": FULL, "count": 4}],
                billing=ORG,
                public_name=True,
            ),
        )
        # someone who didn't agree: counted, never named
        paid(
            rsvc,
            buy_gifts_only(c, PrivateKey(), email="ann@example.org", name="Ann Hidden"),
        )
        # not counted: unpaid, refunded, a tester's
        r = buy_gifts_only(c, PrivateKey(), email="unpaid@example.org", public_name=True)
        assert r.status_code == 201
        refunded = paid(
            rsvc, buy_gifts_only(c, PrivateKey(), email="ref@example.org", public_name=True)
        )
        o = sales.store(rsvc).order(refunded)
        sales.store(rsvc).update(refunded, flags=[*o.get("flags", []), "refunded"])
        make_tester(rsvc)
        r = buy_gifts_only(c, PrivateKey(), email=TESTER, public_name=True)
        assert r.status_code == 201, r.text
        sales.mark_paid(rsvc, r.json()["order"], "hand", "seen")
        # one of Gus's links used
        code = codes(rsvc, a1)[0]["code"]
        assert redeem(c, PrivateKey(), code, DAY1).status_code == 201
        patrons.forget()
        r = get(c)
        assert r.status_code == 200, r.text
        assert r.headers["cache-control"] == "public, max-age=60"
        got = r.json()
        assert got == {
            "patrons": [
                {"name": "Acme Garden Co", "two_week": 4, "day": 0, "given": 0},
                {"name": "Gus Guest", "two_week": 1, "day": 3, "given": 1},
            ],
            "anonymous": {"patrons": 1, "passes": 3},
            "totals": {"patrons": 3, "passes": 11, "given": 1, "left": 10},
        }
        for never in ("example.org", "Hidden", a1, "€", "gross"):
            assert never not in r.text
        # the website and its previews read it
        r = get(c, Origin="https://preview.belfry.test")
        assert r.headers.get("access-control-allow-origin") == "https://preview.belfry.test"
        # an unknown event
        r = get(c, event="nothere")
        assert r.status_code == 404 and r.json()["error"] == "unknown_event"
        r = c.get("/api/v1/patrons", headers=H)
        assert r.status_code == 404 and r.json()["error"] == "unknown_event"


def test_a_profile_name_and_picture_for_an_account(fair, keycast, monkeypatch):
    rsvc, w, ada, _l, _t, _made = fair
    setup(rsvc, w, ada)
    patrons.forget()
    with TestClient(create_app(rsvc)) as c:
        # the buyer's own ticket and passes: an account, admitted with a key
        oid = paid(rsvc, order(c, PrivateKey(), ticket=FULL, items=ITEMS, public_name=True))
        key = sales.store(rsvc).order(oid).get("ticket_pubkey")
        assert key
        monkeypatch.setattr(
            patrons,
            "_profiles",
            lambda svc, keys: {
                key: {"name": "Gussie", "picture": "https://blossom.belfry.test/" + "b" * 64}
            },
        )
        got = get(c).json()
        assert got["patrons"] == [
            {
                "name": "Gussie",
                "two_week": 1,
                "day": 2,
                "given": 0,
                "picture": "https://blossom.belfry.test/" + "b" * 64,
            }
        ]
        # a picture that is not https is left out
        patrons.forget()
        monkeypatch.setattr(
            patrons, "_profiles", lambda svc, keys: {key: {"name": "G", "picture": "http://x/y"}}
        )
        assert "picture" not in get(c).json()["patrons"][0]


def test_a_members_only_event_has_no_patrons(fair, keycast, monkeypatch):
    import dataclasses

    from belfry_onboarding import events

    rsvc, w, ada, _l, _t, _made = fair
    setup(rsvc, w, ada)
    patrons.forget()
    ev = events.load(rsvc, D)
    hidden = dataclasses.replace(ev, visibility="members")
    monkeypatch.setattr(events, "resolve", lambda svc, link: (hidden, None))
    with TestClient(create_app(rsvc)) as c:
        r = get(c)
        assert r.status_code == 404 and r.json()["error"] == "unknown_event"


def test_too_many_from_one_address(fair, keycast):
    rsvc, w, ada, _l, _t, _made = fair
    setup(rsvc, w, ada)
    patrons.forget()
    patrons.PER_IP.__init__(2, 60)
    try:
        with TestClient(create_app(rsvc)) as c:
            assert get(c).status_code == 200
            assert get(c).status_code == 200
            r = get(c)
            assert r.status_code == 429 and r.json()["error"] == "too_many"
    finally:
        patrons.PER_IP.__init__(120, 60)
