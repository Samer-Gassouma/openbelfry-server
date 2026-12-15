"""The charter (charter.py, iOS SPEC 19.32): the parser against the app's vector, the public
read and belfry.json's ``charter``."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from belfry_onboarding import apps, charter, followers
from belfry_onboarding.app import create_app

from .fakes import FakeRelay

VECTOR = Path(__file__).parent / "data" / "charter.json"
ADMIN = "a" * 64


def test_the_list_id_is_the_apps_one():
    assert charter.LIST_ID == "d93ecde52eff27c7"


def test_the_parser_matches_the_vector():
    v = json.loads(VECTOR.read_text())
    got = charter.parse(v["events"], set(v["admins"]))
    want = v["expected"]
    assert [r["id"] for r in got] == [r["id"] for r in want]
    for g, w in zip(got, want, strict=True):
        assert g["title"] == w["title"] and g["about"] == w["about"]
        assert g["order"] == w["order"] and g["text_at"] == w["textAt"]
        assert g["agreed"] == w["agreed"]
        assert g["stale"] == sorted(w["stale"])
    me = v["me"]
    assert [r["id"] for r in got if me not in r["agreed"]] == v["me_to_agree"]
    assert max(r["agreed"][me] for r in got) == v["me_agreed_at"]


def ev(i, kind, pubkey, at, tags, content=""):
    return {
        "id": f"{i:064x}",
        "kind": kind,
        "pubkey": pubkey,
        "created_at": at,
        "tags": [["t", charter.LIST_ID], ["h", "charter"], *tags],
        "content": content,
    }


def test_order_none_last_and_long_titles_cut():
    got = charter.parse(
        [
            ev(1, 2100, ADMIN, 10, [["each", "1"]], "No order"),
            ev(2, 2100, ADMIN, 20, [["each", "1"], ["order", "3"]], "x" * 400),
            ev(3, 2100, ADMIN, 30, [["each", "1"], ["order", "nope"]], "   "),  # empty: ignored
        ],
        {ADMIN},
    )
    assert [r["title"][:2] for r in got] == ["xx", "No"]
    assert len(got[0]["title"]) == 300 and got[1]["order"] is None


@pytest.fixture
def relay(monkeypatch):
    r = FakeRelay()
    monkeypatch.setattr(followers, "_relay", lambda svc: (r, lambda t: {**t, "pubkey": "f" * 64}))
    monkeypatch.setattr(apps, "admin_pubkeys", lambda svc: {ADMIN})
    charter.forget()
    yield r
    charter.forget()


def test_anyone_reads_the_charter_and_belfry_json_says_it_exists(services, relay):
    with TestClient(create_app(services)) as c:
        assert c.get("/api/charter").json() == {"agreements": []}
        charter.forget()
        assert c.get("/.well-known/belfry.json").json()["charter"] is False
        relay.events += [
            ev(1, 2100, ADMIN, 10, [["each", "1"], ["order", "1"], ["about", "Be kind."]], "Care"),
            ev(2, 2100, "b" * 64, 11, [["each", "1"]], "Not an admin's"),
            ev(
                3,
                2101,
                ADMIN,
                12,
                [["e", f"{1:064x}"], ["action", "edit"], ["order", "1"]],
                "Care!",
            ),
        ]
        charter.forget()
        r = c.get("/api/charter")
        assert r.status_code == 200 and "max-age=60" in r.headers["cache-control"]
        assert r.json() == {
            "agreements": [
                {
                    "id": f"{1:064x}",
                    "title": "Care!",
                    "about": "",
                    "order": 1,
                    "added": 10,
                    "text_at": 12,
                }
            ]
        }
        assert c.get("/.well-known/belfry.json").json()["charter"] is True


def test_a_relay_that_is_down_never_blocks_belfry_json(services, relay):
    relay.fail = True
    with TestClient(create_app(services)) as c:
        r = c.get("/api/charter")
        assert r.status_code == 503 and r.json()["error"] == "unavailable"
        doc = c.get("/.well-known/belfry.json")
        assert doc.status_code == 200 and "charter" not in doc.json()


def test_a_tick_is_a_thumbs_up_reaction_and_its_deletion_unticks():
    """ONB-102 (2026-12-15): a 👍 reaction on the agreement; a kind 5 by its author removes it;
    an older 2101 done still counts, the newest of the two decides."""
    from belfry_onboarding import charter as ch

    admin, ana, bo = "a" * 64, "b" * 64, "c" * 64
    rule = {
        "id": "r1",
        "kind": 2100,
        "pubkey": admin,
        "created_at": 10,
        "content": "Be kind",
        "tags": [["t", ch.LIST_ID], ["h", ch.GROUP], ["each", "1"]],
    }

    def react(i, who, at, content="👍"):
        return {
            "id": i,
            "kind": 7,
            "pubkey": who,
            "created_at": at,
            "content": content,
            "tags": [["e", "r1"], ["p", admin], ["k", "2100"], ["h", ch.GROUP]],
        }

    old = {
        "id": "o1",
        "kind": 2101,
        "pubkey": bo,
        "created_at": 20,
        "content": "",
        "tags": [["e", "r1"], ["action", "done"], ["t", ch.LIST_ID], ["h", ch.GROUP]],
    }
    undo = {
        "id": "d1",
        "kind": 5,
        "pubkey": ana,
        "created_at": 40,
        "content": "",
        "tags": [["e", "x1"], ["k", "7"], ["h", ch.GROUP]],
    }
    forged = {
        "id": "d2",
        "kind": 5,
        "pubkey": admin,
        "created_at": 50,
        "content": "",
        "tags": [["e", "x2"], ["k", "7"], ["h", ch.GROUP]],
    }
    out = ch.parse(
        [
            rule,
            react("x1", ana, 30),
            undo,
            old,
            react("x2", bo, 45),
            forged,
            react("x3", admin, 46, "🔥"),
        ],
        {admin},
    )
    assert set(out[0]["agreed"]) == {bo}  # ana took hers back; bo's stays; 🔥 is no tick
    assert ch.tick_tags("r1", admin) == [["e", "r1"], ["p", admin], ["k", "2100"], ["h", ch.GROUP]]


def test_the_apps_reaction_cases():
    """belfry-ios vectors/charter.json `reaction_cases` (ONB-102): the server reads ticks as the
    apps do."""
    import json
    import pathlib

    from belfry_onboarding import charter as ch

    data = json.loads((pathlib.Path(__file__).parent / "data" / "charter.json").read_text())
    admins = set(data["admins"])
    for case in data["reaction_cases"]:
        got = {r["id"]: r for r in ch.parse(case["events"], admins)}
        for want in case["expected"]:
            r = got[want["id"]]
            assert r["agreed"] == want["agreed"], case["name"]
            assert r["stale"] == sorted(want["stale"]), case["name"]
