"""Applications to an event as a thread with the hosts (eventapps.py,
docs/event-applications.md, EV-73 … EV-78): recorded at the belfry, never in the event's group;
comments and reactions by the applicant and the hosts; mails both ways; deciding; a priced
ticket approved is paid before anyone is let in."""

# ruff: noqa: F811
from __future__ import annotations

from coincurve import PrivateKey
from fastapi.testclient import TestClient

from belfry_onboarding import eventapps, events, mailer, sales, ticketsales
from belfry_onboarding.app import create_app

from .test_events import (  # noqa: F401 — fixtures
    GROUP,
    D,
    call,
    make_event,
    member,
    pk,
    rsvc,
    ticket,
    world,
)
from .test_holder_invites import nip98


def _body(m) -> str:
    return m.get_body(("plain",)).get_content()


def setup(rsvc, world):
    ada = member(rsvc, "ada@belfry.test", "Ada")
    bea = member(rsvc, "bea@belfry.test", "Bea")
    eve = member(rsvc, "eve@belfry.test", "Eve")
    make_event(world, ada)
    ticket(world, ada, "sp", "Speaker", closed=True, prompt="What will you show?")
    return ada, bea, eve


def test_an_application_goes_to_the_hosts_only_and_is_a_thread(rsvc, world, keycast):
    ada, bea, eve = setup(rsvc, world)
    with TestClient(create_app(rsvc)) as c:
        n = len(world.grp.events)
        mailer.SENT.clear()
        r = call(c, bea, "POST", f"/{D}/apply", {"ticket": "sp", "answer": "Compost tea"})
        assert r.status_code == 200, r.text
        app_id = r.json()["application"]
        assert len(world.grp.events) == n  # nothing in the event's group (EV-73)
        [told] = [m for m in mailer.SENT if "applied to Garden day" in m["Subject"]]
        assert told["To"] == "ada@belfry.test" and "Compost tea" in _body(told)

        # someone who is not a host reads nothing
        assert call(c, eve, "GET", f"/{D}/applications").json()["error"] == "not_host"
        assert call(c, eve, "GET", f"/{D}/applications/{app_id}").status_code == 403
        assert call(c, eve, "GET", f"/{D}/application").json()["error"] == "none"
        # the hosts' list: with the key /decide takes, without the thread
        listed = call(c, ada, "GET", f"/{D}/applications").json()
        [row] = listed["applications"]
        assert row["id"] == app_id and row["pubkey"] == pk(bea)
        assert row["state"] == "pending" and row["comment_count"] == 0
        assert row["person"]["name"] == "Bea" and row["ticket"]["title"] == "Speaker"
        assert listed["earlier"] == []
        assert call(c, ada, "GET", f"/{D}/applications?state=declined").json()["applications"] == []
        assert call(c, ada, "GET", f"/{D}/applications?state=nope").status_code == 422

        # the applicant's own view: "My application"
        mine = call(c, bea, "GET", f"/{D}/application").json()
        assert mine["answer"] == "Compost tea" and "pubkey" not in mine
        assert mine["event"]["title"] == "Garden day" and mine["comments"] == []
        everything = c.get(
            "/api/v1/me/applications",
            headers={
                "Host": "belfry.belfry.test",
                "Authorization": nip98(
                    bea, "https://belfry.belfry.test/api/v1/me/applications", "GET", b""
                ),
            },
        ).json()
        assert [a["id"] for a in everything["applications"]] == [app_id]

        # a host writes: the applicant is mailed, once an hour at most
        mailer.SENT.clear()
        r = call(
            c,
            ada,
            "POST",
            f"/{D}/applications/{app_id}/comments",
            {"text": "Which day suits you?", "client_id": "comment-0001"},
        )
        assert r.status_code == 201, r.text
        first = r.json()["comment"]
        assert first["author"]["role"] == "host" and first["author"]["name"] == "Ada"
        [m] = mailer.SENT
        assert m["To"] == "bea@belfry.test" and "Which day suits you?" in _body(m)
        assert "wrote about your application" in m["Subject"]
        # the same client_id again: answered, not written twice
        r = call(
            c,
            ada,
            "POST",
            f"/{D}/applications/{app_id}/comments",
            {"text": "Which day suits you?", "client_id": "comment-0001"},
        )
        assert r.headers.get("x-belfry-replayed") == "1"
        call(c, ada, "POST", f"/{D}/applications/{app_id}/comments", {"text": "And at what time?"})
        assert len(mailer.SENT) == 1  # one mail an hour per application and person
        # the applicant answers: the hosts are mailed
        mailer.SENT.clear()
        r = call(c, bea, "POST", f"/{D}/application/comments", {"text": "Saturday"})
        assert r.status_code == 201 and r.json()["comment"]["author"]["role"] == "applicant"
        assert [m["To"] for m in mailer.SENT] == ["ada@belfry.test"]
        assert call(c, bea, "POST", f"/{D}/application/comments", {"text": " "}).status_code == 422

        # reactions: on the application and on a comment, by either side
        r = call(c, ada, "POST", f"/{D}/applications/{app_id}/react", {"emoji": "+"})
        assert r.json() == {"reactions": [{"emoji": "👍", "count": 1, "mine": True}]}
        r = call(c, bea, "POST", f"/{D}/application/react", {"emoji": "👍"})
        assert r.json() == {"reactions": [{"emoji": "👍", "count": 2, "mine": True}]}
        r = call(c, bea, "POST", f"/{D}/application/react", {"emoji": "👍"})  # twice: the same
        assert r.json()["reactions"][0]["count"] == 2
        r = call(
            c,
            bea,
            "POST",
            f"/{D}/application/react",
            {"emoji": "🙏", "comment": first["id"]},
        )
        assert r.json() == {"reactions": [{"emoji": "🙏", "count": 1, "mine": True}]}
        bad = call(c, bea, "POST", f"/{D}/application/react", {"emoji": "🙏", "comment": "c_x"})
        assert bad.status_code == 422
        assert call(c, bea, "POST", f"/{D}/application/react", {"emoji": "ok"}).status_code == 422
        r = call(c, bea, "POST", f"/{D}/application/react", {"emoji": "👍", "remove": True})
        assert r.json() == {"reactions": [{"emoji": "👍", "count": 1}]}

        thread = call(c, ada, "GET", f"/{D}/applications/{app_id}").json()
        assert [x["text"] for x in thread["comments"]] == [
            "Which day suits you?",
            "And at what time?",
            "Saturday",
        ]
        assert thread["comments"][0]["reactions"] == [{"emoji": "🙏", "count": 1}]
        assert thread["comments"][0]["mine"] is True and thread["comments"][2]["mine"] is False
        assert thread["pubkey"] == pk(bea)


def test_declined_then_asked_again_keeps_the_thread(rsvc, world, keycast):
    ada, bea, _eve = setup(rsvc, world)
    with TestClient(create_app(rsvc)) as c:
        app_id = call(c, bea, "POST", f"/{D}/apply", {"ticket": "sp", "answer": "A"}).json()[
            "application"
        ]
        call(c, bea, "POST", f"/{D}/application/comments", {"text": "Hello"})
        r = call(c, ada, "POST", f"/{D}/decide", {"application": app_id, "action": "decline"})
        assert r.json()["state"] == "declined"
        me = call(c, bea, "GET", f"/{D}").json()["me"]
        assert me["declined"] is True and me["applied"] is False
        assert me["application"]["state"] == "declined"
        r = call(c, bea, "POST", f"/{D}/apply", {"ticket": "sp", "answer": "B"})
        assert r.json()["application"] == app_id and "already" not in r.json()
        mine = call(c, bea, "GET", f"/{D}/application").json()
        assert (mine["state"], mine["answer"]) == ("pending", "B")
        assert [x["text"] for x in mine["comments"]] == ["Hello"]
        # an unknown application id
        r = call(c, ada, "POST", f"/{D}/decide", {"application": "ap_nothere", "action": "approve"})
        assert r.status_code == 404 and r.json()["error"] == "unknown"


def test_a_priced_ticket_approved_is_paid_before_anyone_is_let_in(
    rsvc, world, keycast, monkeypatch
):
    ada = member(rsvc, "ada@belfry.test", "Ada")
    bea = member(rsvc, "bea@belfry.test", "Bea")
    make_event(world, ada)
    ticket(world, ada, "pro", "Pro", closed=True, price=["50", "EUR"])
    # the checkout sells it (the switch on): stands in for sales' settings here
    monkeypatch.setattr(ticketsales, "sells", lambda svc, ev, t, who: True)
    with TestClient(create_app(rsvc)) as c:
        app_id = call(c, bea, "POST", f"/{D}/apply", {"ticket": "pro"}).json()["application"]
        n = len(world.grp.events)
        mailer.SENT.clear()
        r = call(c, ada, "POST", f"/{D}/decide", {"application": app_id, "action": "approve"})
        assert r.json() == {"approved": True, "state": "approved", "application": app_id}
        assert len(world.grp.events) == n  # nobody let in at the approval
        assert any("You can now get your ticket" in m["Subject"] for m in mailer.SENT)
        assert eventapps.approved_for(rsvc, pk(bea), f"{D}:pro")
        me = call(c, bea, "GET", f"/{D}").json()["me"]
        assert me["application"]["state"] == "approved" and me["applied"] is True
        # approving again changes nothing; the host may still admit at once, paid elsewhere
        r = call(c, ada, "POST", f"/{D}/decide", {"application": app_id, "action": "approve"})
        assert r.json()["state"] == "approved" and len(world.grp.events) == n
        r = call(
            c,
            ada,
            "POST",
            f"/{D}/decide",
            {"application": app_id, "action": "approve", "paid": True},
        )
        assert r.json()["state"] == "in"
        put = world.grp.events[-1]
        assert put["kind"] == 9000 and ["paid", "paid"] in put["tags"]
        assert call(c, bea, "GET", f"/{D}/application").json()["state"] == "in"


def test_a_host_s_website_session_decides(rsvc, world, keycast, monkeypatch):
    from belfry_onboarding import sitesessions

    ada, bea, _eve = setup(rsvc, world)
    with TestClient(create_app(rsvc)) as c:
        app_id = call(c, bea, "POST", f"/{D}/apply", {"ticket": "sp"}).json()["application"]
        site_key = PrivateKey()
        real = sitesessions.acting

        def acting(svc, key):
            if key == pk(site_key):
                return pk(ada), {"pubkey": pk(ada), "partner": 1}
            return real(svc, key)

        monkeypatch.setattr(sitesessions, "acting", acting)
        # the website is an app like any other (EV-84): a host's website session decides
        r = call(c, site_key, "POST", f"/{D}/decide", {"application": app_id, "action": "approve"})
        assert r.status_code == 200 and r.json()["application"] == app_id
        # a host's website session reads and writes in the thread
        assert call(c, site_key, "GET", f"/{D}/applications").status_code == 200
        r = call(c, site_key, "POST", f"/{D}/applications/{app_id}/comments", {"text": "Hi"})
        assert r.status_code == 201 and r.json()["comment"]["author"]["role"] == "host"


def test_checkout_takes_a_closed_ticket_only_from_an_approved_applicant(rsvc, world, keycast):
    ada, bea, eve = setup(rsvc, world)
    ev = events.load(rsvc, D)
    t = next(x for x in events.tickets(rsvc, ev) if x.id == "sp")
    t.priced, t.amount, t.currency = True, "50", "EUR"
    assert ticketsales._why_not(rsvc, ev, t, "EUR") == "needs_application"
    assert not ticketsales._approved(rsvc, pk(bea), t)
    row, _ = eventapps.record(rsvc, ev, t, pk(bea), "x", False)
    eventapps._set_state(rsvc, row["id"], "approved", pk(ada))
    assert ticketsales._approved(rsvc, pk(bea), t)
    assert not ticketsales._approved(rsvc, pk(eve), t)
    # the approved applicant whose only pass waits: the order is on their account
    assert eventapps.checkout_account(rsvc, pk(eve), t.d) is None
    assert sales.own(rsvc)
    assert GROUP == "ev-" + D


A1, A2, GONE = "a1" * 32, "a2" * 32, "ff" * 32


def test_the_charter_agreements_accepted_ride_with_the_application(
    rsvc, world, keycast, monkeypatch
):
    from belfry_onboarding import apply, applyverified

    ada, bea, _eve = setup(rsvc, world)
    rules = [{"id": A1, "title": "Be kind"}, {"id": A2, "title": "Leave no trace"}]
    monkeypatch.setattr(apply, "_agreements", lambda svc: rules)
    applyverified.PER_IP.__init__(1000, 3600)
    with TestClient(create_app(rsvc)) as c:
        # malformed: refused before anything is kept
        r = call(c, bea, "POST", f"/{D}/apply", {"ticket": "sp", "answer": "A", "agreed": "x"})
        assert r.status_code == 422 and r.json()["error"] == "invalid"
        assert eventapps.find(rsvc, D, pk(bea)) is None
        # kept only for agreements that exist now
        body = {"ticket": "sp", "answer": "A", "agreed": [A1, GONE, A1]}
        app_id = call(c, bea, "POST", f"/{D}/apply", body).json()["application"]
        mine = call(c, bea, "GET", f"/{D}/application").json()
        assert mine["agreed"] == [{"id": A1, "title": "Be kind"}]
        [row] = call(c, ada, "GET", f"/{D}/applications").json()["applications"]
        assert row["agreed"] == [{"id": A1, "title": "Be kind"}]
        # the same again: nothing new; a changed ``agreed`` while pending is an update
        r = call(c, bea, "POST", f"/{D}/apply", body)
        assert r.json().get("already") is True
        r = call(c, bea, "POST", f"/{D}/apply", {**body, "agreed": [A1, A2]})
        assert r.status_code == 200 and "already" not in r.json()
        assert r.json()["application"] == app_id
        assert [a["title"] for a in call(c, bea, "GET", f"/{D}/application").json()["agreed"]] == [
            "Be kind",
            "Leave no trace",
        ]
        # no ``agreed`` in the body leaves what is stored
        call(c, bea, "POST", f"/{D}/apply", {"ticket": "sp", "answer": "B"})
        row = eventapps.find(rsvc, D, pk(bea))
        assert eventapps.agreed_ids(row) == [A1, A2] and row["answer"] == "B"
        # nothing was published for it (ONB-102 reactions come only with membership)
        assert not [e for e in world.grp.events if e.get("kind") == 7]

        # a new person: ``agreed`` rides with the code (EV-70) and is kept at the code
        gus = PrivateKey()
        form = {"ticket": "sp", "name": "Gus", "email": "gus@example.org", "answer": "Hi"}
        r = call(c, gus, "POST", f"/{D}/apply", {**form, "agreed": [A2, GONE]})
        assert r.status_code == 202
        sent = mailer.SENT[-1]["Subject"][:6]
        r = call(c, gus, "POST", f"/{D}/apply/verify", {"email": "gus@example.org", "code": sent})
        assert r.status_code == 200, r.text
        row = eventapps.find(rsvc, D, r.json()["pubkey"])
        assert eventapps.agreed_ids(row) == [A2]


def test_an_older_applications_table_gets_the_agreed_column(tmp_path):
    import sqlite3

    path = tmp_path / "events.sqlite"
    db = sqlite3.connect(path)
    db.execute(
        "CREATE TABLE applications (id TEXT PRIMARY KEY, d TEXT, pubkey TEXT, ticket TEXT,"
        " answer TEXT DEFAULT '', waitlist INTEGER DEFAULT 0, state TEXT, created INTEGER,"
        " updated INTEGER, decided_by TEXT, decided_at INTEGER, UNIQUE (d, pubkey))"
    )
    db.execute(
        "INSERT INTO applications (id, d, pubkey, ticket, state, created, updated)"
        " VALUES ('ap_old', 'x', 'k', 't', 'pending', 1, 1)"
    )
    db.commit()
    db.close()
    st = events.Store(str(path))
    [row] = st.rows("SELECT * FROM applications", ())
    assert row["agreed"] is None and eventapps.agreed_ids(row) == []
