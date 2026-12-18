"""A host edits their event from the community's website (siteevents.py, docs/website-accounts.md
§6d, EV-92): the title and the description as a new version signed as the host, the questions
as the event's form, for the event's hosts only, and never from a preview."""

# ruff: noqa: F811
from __future__ import annotations

import json
import time

import pytest
from coincurve import PrivateKey
from fastapi.testclient import TestClient

from belfry_onboarding import checkin, community, mail, siteevents, sitesessions
from belfry_onboarding.app import create_app

from .test_events import GROUP, D
from .test_guests import _code, published, rsvc  # noqa: F401 — fixtures
from .test_holder_invites import nip98
from .test_roles import API, _tick, call, person, pk, world  # noqa: F401 — fixtures
from .test_sales import shop  # noqa: F401 — fixtures
from .test_sales_odoo import seller  # noqa: F401 — fixtures
from .test_sales_stripe import stripe  # noqa: F401 — fixtures
from .test_site_sessions import guest, login, sign_as, site  # noqa: F401
from .test_testers import envs  # noqa: F401 — fixtures
from .test_ticket_sales import fair, tk  # noqa: F401 — fixtures

H = {"Host": "belfry.belfry.test"}
EDIT = f"/events/{D}/edit"
QUESTIONS = f"/events/{D}/questions"
D2 = "2026-b0bs3v"


def put(c, key, path, data):
    body = json.dumps(data).encode()
    at = int(time.time()) - 50 + next(_tick) % 50
    auth = nip98(key, API + path, "PUT", body, created_at=at)
    headers = {**H, "Authorization": auth, "Content-Type": "application/json"}
    return c.put("/api/v1" + path, content=body, headers=headers)


@pytest.fixture
def ed(site, monkeypatch):
    """The fair's event (Ada's, who is also an admin of the belfry) on a belfry that asks
    questions; Ada's website session."""
    rsvc, w, ada = site
    monkeypatch.setattr(checkin, "groups_pubkey", lambda svc: pk(w.gkey))
    rsvc.settings.encrypted_format = 3
    mail._counts.clear()
    return rsvc, w, ada


def ada_site(c) -> PrivateKey:
    key = PrivateKey()
    r = login(c, key, "admin@belfry.test")
    assert r.status_code == 200 and r.json()["state"] == "signed_in", r.text
    return key


def versions(w, d=D):
    found = [e for e in w.comm.events if e["kind"] == 31923 and ["d", d] in e["tags"]]
    return sorted(found, key=lambda e: e["created_at"])


def forms(w):
    found = [e for e in w.comm.events if e["kind"] == 30168 and ["d", D] in e["tags"]]
    return sorted(found, key=lambda e: e["created_at"])


def event(c, key):
    r = call(c, key, f"/events/{D}", method="GET")
    assert r.status_code == 200, r.text
    return r.json()


# ── title and description ───────────────────────────────────────────────────────────────────
def test_a_hosts_site_session_edits_the_title_or_the_description(ed):
    rsvc, w, ada = ed
    first = versions(w)[-1]
    first["tags"] += [["notify", "1"], ["changed", "start"]]  # of that save only
    with TestClient(create_app(rsvc)) as c:
        key = ada_site(c)
        r = call(c, key, EDIT, {"title": "  Garden   day, bigger "})
        assert r.status_code == 200, r.text
        assert r.headers["cache-control"] == "no-store"
        got = r.json()
        assert got["title"] == "Garden day, bigger" and got["me"]["host"] is True
        assert got["description"] == first["content"]
        assert got == event(c, key)  # exactly what GET gives this caller
        new = versions(w)[-1]
        assert new["id"] != first["id"] and new["pubkey"] == pk(ada)  # the account, not the session
        assert (new["kind"], new["content"]) == (first["kind"], first["content"])
        assert new["created_at"] > first["created_at"]
        keep = [t for t in first["tags"] if t[0] not in ("title", "notify", "changed")]
        assert [t for t in new["tags"] if t[0] not in ("title", "changed")] == keep
        assert ["title", "Garden day, bigger"] in new["tags"]
        assert not any(t[0] == "notify" for t in new["tags"])  # nobody is mailed
        assert [t for t in new["tags"] if t[0] == "changed"] == [["changed", "title"]]

        r = call(c, key, EDIT, {"description": "Beans.\n\nAnd **peas**."})
        assert r.status_code == 200, r.text
        assert r.json()["description"] == "Beans.\n\nAnd **peas**."
        assert r.json()["title"] == "Garden day, bigger"
        third = versions(w)[-1]
        assert third["content"] == "Beans.\n\nAnd **peas**."
        assert [t for t in third["tags"] if t[0] != "changed"] == [
            t for t in new["tags"] if t[0] != "changed"
        ]
        # as it is already: answered, nothing published
        n = len(versions(w))
        r = call(c, key, EDIT, {"title": "Garden day, bigger", "description": third["content"]})
        assert r.status_code == 200 and len(versions(w)) == n
        # the account's own key does the same
        r = call(c, ada, EDIT, {"title": "Garden day", "description": ""})
        assert r.status_code == 200 and r.json()["description"] == "", r.text
        assert versions(w)[-1]["pubkey"] == pk(ada) and len(versions(w)) == n + 1


def test_only_the_hosts_edit(ed, monkeypatch):
    rsvc, w, ada = ed
    bob, _ = person(rsvc, "bob@belfry.test", "Bob")
    hana, _ = person(rsvc, "hana@belfry.test", "Hana")
    # an event of Bob's: Ada, an admin of the belfry, is no host of it
    w.put(bob, 9007, [["h", "ev-" + D2]])
    w.put(bob, 31923, [["d", D2], ["title", "Bob's do"], ["start", str(int(time.time()) + 9999)]])
    # Hana co-hosts the fair's event
    w.put(w.gkey, 9000, [["h", GROUP], ["p", pk(hana), "admin"]])
    with TestClient(create_app(rsvc)) as c:
        key = ada_site(c)
        kim = guest(c)
        for who in (kim, bob):
            r = call(c, who, EDIT, {"title": "Mine now"})
            assert r.status_code == 403 and r.json()["error"] == "not_host", r.text
            r = put(c, who, QUESTIONS, {"fields": []})
            assert r.status_code == 403 and r.json()["error"] == "not_host", r.text
        for who in (key, ada):
            r = call(c, who, f"/events/{D2}/edit", {"title": "Mine now"})
            assert r.status_code == 403 and r.json()["error"] == "not_host", r.text
            r = put(c, who, f"/events/{D2}/questions", {"fields": []})
            assert r.status_code == 403 and r.json()["error"] == "not_host", r.text
        assert len(versions(w)) == 1 and len(versions(w, D2)) == 1 and not forms(w)
        # a co-host is a host: the newest version is theirs, the event stays the creator's
        r = call(c, hana, EDIT, {"title": "Garden day with Hana"})
        assert r.status_code == 200 and r.json()["title"] == "Garden day with Hana", r.text
        assert versions(w)[-1]["pubkey"] == pk(hana)
        assert r.json()["coord"] == f"31923:{pk(ada)}:{D}"
        # no signature, a key nobody knows, no such event
        r = c.post("/api/v1" + EDIT, json={"title": "x"}, headers=H)
        assert r.status_code == 401 and r.json()["error"] == "unauthorized"
        r = call(c, PrivateKey(), EDIT, {"title": "x"})
        assert r.status_code == 401 and r.json()["error"] == "no_session"
        r = call(c, key, "/events/2026-zzzzzz/edit", {"title": "x"})
        assert r.status_code == 404 and r.json()["error"] == "unknown"
        # someone who holds their own key edits with it, in the chat
        monkeypatch.setattr(community, "member_signer", lambda svc, pid: None)
        n = len(versions(w))
        r = call(c, key, EDIT, {"title": "Another"})
        assert r.status_code == 409 and r.json()["error"] == "own_key"
        r = put(c, key, QUESTIONS, {"fields": [{"type": "shortText", "label": "Why?"}]})
        assert r.status_code == 409 and r.json()["error"] == "own_key"
        assert len(versions(w)) == n and not forms(w)


def test_what_an_edit_refuses(ed):
    rsvc, w, ada = ed
    with TestClient(create_app(rsvc)) as c:
        key = ada_site(c)
        bad = [
            ({}, "body"),
            ({"client_id": "abcdefgh-1"}, "body"),
            ({"title": ""}, "title"),
            ({"title": "   "}, "title"),
            ({"title": "x" * 121}, "title"),
            ({"title": "two\nlines"}, "title"),
            ({"title": 7}, "title"),
            ({"description": "x" * 10001}, "description"),
            ({"description": None}, "description"),
            ({"title": "Fine", "start": "1"}, "body"),
        ]
        for body, field in bad:
            r = call(c, key, EDIT, body)
            assert r.status_code == 422 and r.json()["error"] == "invalid", (body, r.text)
            assert r.json()["field"] == field
            assert "x" * 50 not in r.text  # nothing of the request comes back
        assert len(versions(w)) == 1
        r = call(c, key, EDIT, {"title": "x" * 120, "description": "y" * 10000})
        assert r.status_code == 200, r.text
        # a cancelled event is not edited from the website
        w.put(ada, 1985, [["h", GROUP], ["L", "belfry/event-status"], ["l", "cancelled"]])
        r = call(c, key, EDIT, {"title": "Back on"})
        assert r.status_code == 409 and r.json()["error"] == "cancelled"
        r = put(c, key, QUESTIONS, {"fields": []})
        assert r.status_code == 409 and r.json()["error"] == "cancelled"


def test_a_repeat_with_a_client_id_is_answered_not_done_twice(ed):
    rsvc, w, ada = ed
    with TestClient(create_app(rsvc)) as c:
        key = ada_site(c)
        body = {"title": "Garden day two", "client_id": "edit-0001"}
        r = call(c, key, EDIT, body)
        assert r.status_code == 200 and "x-belfry-replayed" not in r.headers
        n = len(versions(w))
        assert not any("client" in t[0] for t in versions(w)[-1]["tags"])
        call(c, key, EDIT, {"title": "Garden day three"})
        again = call(c, key, EDIT, body)
        assert again.status_code == 200 and again.headers["x-belfry-replayed"] == "1"
        assert again.json() == r.json() and len(versions(w)) == n + 1
        q = {"fields": [{"type": "shortText", "label": "Why?"}], "client_id": "form-0001"}
        r = put(c, key, QUESTIONS, q)
        assert r.status_code == 200, r.text
        again = put(c, key, QUESTIONS, q)
        assert again.headers["x-belfry-replayed"] == "1" and again.json() == r.json()
        assert len(forms(w)) == 1
        r = call(c, key, EDIT, {"title": "x", "client_id": "no"})
        assert r.status_code == 422 and r.json()["error"] == "invalid"


def test_a_signer_or_a_relay_that_fails_says_when_to_ask_again(ed, monkeypatch):
    rsvc, w, ada = ed
    with TestClient(create_app(rsvc)) as c:
        key = ada_site(c)

        def broken(svc, pid):
            raise RuntimeError("down")

        with monkeypatch.context() as m:
            m.setattr(community, "member_signer", broken)
            r = call(c, key, EDIT, {"title": "Another"})
            assert r.status_code == 503 and r.json()["error"] == "signer"
            assert r.headers["retry-after"] == "5"
        with monkeypatch.context() as m:
            m.setattr(w.comm, "publish", lambda e, sign: (_ for _ in ()).throw(OSError("x")))
            r = call(c, key, EDIT, {"title": "Another"})
            assert r.status_code == 503 and r.json()["error"] == "relay"
            assert r.headers["retry-after"] == "5"
        assert len(versions(w)) == 1


# ── the questions ───────────────────────────────────────────────────────────────────────────
def test_the_questions_are_set_replaced_and_emptied(ed):
    rsvc, w, ada = ed
    tk(w, ada, "day", "Day ticket")
    with TestClient(create_app(rsvc)) as c:
        key = ada_site(c)
        assert event(c, key)["questions"] is None
        fields = [
            {"type": "shortText", "label": " What will you bring? ", "required": True},
            {"id": "food", "type": "radioButton", "label": "Food",
             "options": [["v", "Vegan"], ["o", "Other"]]},
            {"type": "checkboxes", "label": "Days", "options": [{"label": "Sat"}, {"label": "Sun"}],
             "required": False, "tickets": [f"{D}:day"]},
            {"type": "paragraph", "label": "Anything else?"},
        ]  # fmt: skip
        r = put(c, key, QUESTIONS, {"fields": fields})
        assert r.status_code == 200 and r.headers["cache-control"] == "no-store", r.text
        q = r.json()["questions"]
        assert q == event(c, key)["questions"]  # exactly what GET gives
        form = forms(w)[-1]
        assert form["pubkey"] == pk(ada) and form["content"] == ""
        assert q["id"] == form["id"] and q["coord"] == f"30168:{pk(ada)}:{D}"
        assert form["tags"][:2] == [["d", D], ["name", "Garden day"]]
        a, b, cc, d = q["fields"]
        assert (a["render"], a["label"], a["required"]) == (
            "shortText",
            "What will you bring?",
            True,
        )
        assert len(a["id"]) == 6 and a["id"].isalnum() and a["id"] == a["id"].lower()
        assert b == {
            "id": "food",
            "render": "radioButton",
            "label": "Food",
            "options": [{"id": "v", "label": "Vegan"}, {"id": "o", "label": "Other"}],
            "required": False,
        }
        assert cc["options"] == [{"id": "a1", "label": "Sat"}, {"id": "a2", "label": "Sun"}]
        assert cc["tickets"] == [f"{D}:day"] and d["render"] == "paragraph"
        # the tags, as the chat writes them
        assert form["tags"][3] == [
            "field", "food", "option", "Food", '[["v","Vegan"],["o","Other"]]',
            '{"renderElement":"radioButton","required":false}',
        ]  # fmt: skip
        assert form["tags"][2][2:] == [
            "text", "What will you bring?", "[]", '{"renderElement":"shortText","required":true}',
        ]  # fmt: skip
        assert json.loads(form["tags"][4][5])["tickets"] == [f"{D}:day"]

        # what GET gave goes back as it is: the ids stay, nothing is published
        r = put(c, key, QUESTIONS, {"fields": q["fields"]})
        assert r.status_code == 200 and r.json()["questions"] == q and len(forms(w)) == 1
        # replaced: one question changed, one gone, one new; the kept ids are the same
        kept = [{**a, "label": "What do you bring?"}, b, {"type": "shortText", "label": "New"}]
        r = put(c, key, QUESTIONS, {"fields": kept})
        assert r.status_code == 200, r.text
        now = r.json()["questions"]
        assert [f["id"] for f in now["fields"]][:2] == [a["id"], "food"]
        assert now["fields"][0]["label"] == "What do you bring?" and len(now["fields"]) == 3
        assert len(forms(w)) == 2 and forms(w)[1]["created_at"] > forms(w)[0]["created_at"]
        assert now == event(c, key)["questions"]
        # nothing else is written: no line in any thread, no notice
        assert not [e for e in w.grp.events if e["kind"] == 9]
        # emptied: a form with no questions
        r = put(c, key, QUESTIONS, {"fields": []})
        assert r.status_code == 200 and r.json()["questions"]["fields"] == []
        assert [t[0] for t in forms(w)[-1]["tags"]] == ["d", "name"]
        assert event(c, key)["questions"]["fields"] == []


def test_what_the_questions_refuse(ed):
    rsvc, w, ada = ed
    ok = {"type": "shortText", "label": "Why?"}
    choice = {"type": "radioButton", "label": "Pick"}
    bad = [
        {},
        {"fields": "x"},
        {"fields": [ok], "name": "x"},
        {"fields": [ok] * 51},
        {"fields": ["x"]},
        {"fields": [{"type": "text", "label": "Why?"}]},
        {"fields": [{"label": "Why?"}]},
        {"fields": [{**ok, "label": ""}]},
        {"fields": [{**ok, "label": "x" * 501}]},
        {"fields": [{**ok, "required": "yes"}]},
        {"fields": [{**ok, "id": "prompt"}]},
        {"fields": [{**ok, "id": "No"}]},
        {"fields": [{**ok, "id": "same1"}, {**ok, "id": "same1"}]},
        {"fields": [{**ok, "options": [["a", "A"]]}]},
        {"fields": [{**ok, "extra": 1}]},
        {"fields": [choice]},
        {"fields": [{**choice, "options": []}]},
        {"fields": [{**choice, "options": [["a", "A"]] * 2}]},
        {"fields": [{**choice, "options": [["a;b", "A"]]}]},
        {"fields": [{**choice, "options": [["a", ""]]}]},
        {"fields": [{**choice, "options": [[f"o{i}", "A"] for i in range(51)]}]},
        {"fields": [{**ok, "tickets": ["2026-zzzzzz:vip"]}]},
        {"fields": [{**ok, "tickets": "all"}]},
    ]
    with TestClient(create_app(rsvc)) as c:
        key = ada_site(c)
        for body in bad:
            r = put(c, key, QUESTIONS, body)
            assert r.status_code == 422 and r.json()["error"] == "invalid", (body, r.text)
            assert r.json()["field"].startswith("fields")
        assert not forms(w)
        many = [{**choice, "options": [[f"o{i}", "A"] for i in range(50)]}] + [ok] * 49
        assert put(c, key, QUESTIONS, {"fields": many}).status_code == 200
        # a belfry that runs no questions (format 1)
        rsvc.settings.encrypted_format = 1
        r = put(c, key, QUESTIONS, {"fields": [ok]})
        assert r.status_code == 409 and r.json()["error"] == "unsupported"


# ── the website, never its previews ─────────────────────────────────────────────────────────
def test_the_website_reaches_them_and_a_preview_never(ed):
    rsvc, _w, _ada = ed

    def preflight(c, path, origin, method):
        return c.options(
            "/api/v1" + path,
            headers={**H, "Origin": origin, "Access-Control-Request-Method": method},
        )

    with TestClient(create_app(rsvc)) as c:
        for path, method in ((EDIT, "POST"), (QUESTIONS, "PUT")):
            r = preflight(c, path, "https://belfry.test", method)
            assert r.status_code == 204
            assert r.headers["access-control-allow-origin"] == "https://belfry.test"
            assert method in r.headers["access-control-allow-methods"]
            for origin in ("https://preview.belfry.test", "https://evil.example"):
                assert preflight(c, path, origin, method).status_code == 403, (path, origin)
        # an answer to a preview's own call carries no CORS header: its script reads nothing
        key = ada_site(c)
        body = json.dumps({"title": "From a preview"}).encode()
        auth = nip98(key, API + EDIT, "POST", body, created_at=int(time.time()) - 55)
        r = c.post(
            "/api/v1" + EDIT,
            content=body,
            headers={**H, "Authorization": auth, "Origin": "https://preview.belfry.test"},
        )
        assert "access-control-allow-origin" not in r.headers


def test_the_tags_of_a_version(ed):
    tags = [["d", D], ["name", "Old"], ["start", "1"], ["notify", "1"], ["changed", "start"]]
    assert siteevents.version_tags(tags, None) == tags[:3]
    assert siteevents.version_tags(tags, "New") == [["d", D], ["name", "New"], ["start", "1"]]
    both = [["title", "Old", "x"], ["name", "Older"]]
    assert siteevents.version_tags(both, "New") == [["title", "New", "x"], ["name", "Older"]]
    assert siteevents.version_tags([["d", D]], "New") == [["d", D], ["title", "New"]]
    assert sitesessions.HEX.match(pk(PrivateKey()))
