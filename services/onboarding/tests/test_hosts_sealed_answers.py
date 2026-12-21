"""Answers for the hosts only (docs/hosts-answers.md, EV-66/EV-67): the event publishes
``["hosts_key", K, group]``, a ticket's ``question`` tags say who sees each answer, and a
join request (9021) carries the hosts' answers sealed for K (``sealed.py``) — the belfry
checks the tag's shape and carries it, never opens it; only a host holding K's secret does.
On a belfry with threads (format 3, docs/event-applications.md) ``/apply`` refuses ``sealed``
as ``private_answers``: the answers go in the encrypted thread instead."""

# ruff: noqa: F811
from __future__ import annotations

import json
import time

import pytest
from coincurve import PrivateKey
from fastapi.testclient import TestClient

from belfry_onboarding import eventapps, events, sealed
from belfry_onboarding.app import create_app
from belfry_onboarding.holder_invites import ApiError
from belfry_onboarding.sealed import hosts_key_of, sign

from .test_events import (  # noqa: F401 — fixtures
    GROUP,
    D,
    HOST,
    call,
    member,
    pk,
    rsvc,
    world,
)

TICKET = f"{D}:fam"
ANSWERS = {"kids": "2", "ages": "7, 10", "photos": "yes"}
QUESTIONS = [
    ["question", "kids", "How many kids?", "hosts", "number"],
    ["question", "diet", "Dietary wishes?", "all"],
    ["question", "photos", "Photos ok?", "hosts", "yes_no"],
]


@pytest.fixture
def tsvc(rsvc):
    rsvc.settings.encrypted_format = 3
    return rsvc


def hosts_key(secret: PrivateKey) -> dict[str, str]:
    return {"key": pk(secret), "group": f"ev-{D}-hosts"}


def event_with(world, host: PrivateKey, published: dict[str, str] | None, dup: bool = False):
    """The Garden day event, with a ``hosts_key`` tag (twice, when DUP) on its latest version."""
    start = int(time.time()) + 7 * 86400
    tags = [
        ["d", D],
        ["title", "Garden day"],
        ["start", str(start)],
        ["end", str(start + 3 * 3600)],
        ["start_tzid", "Europe/Brussels"],
        ["location", "The garden"],
        ["h", GROUP],
        ["visibility", "public"],
    ]
    if published:
        tag = ["hosts_key", published["key"], published["group"]]
        tags.append(tag)
        if dup:
            tags.append(list(tag))
    world.put(host, 9007, [["h", GROUP]])
    world.admins(GROUP, [pk(host)])
    return world.put(host, 31923, tags, "We plant beans.")


def ticket_q(world, host: PrivateKey, questions=QUESTIONS, prompt="Anything else?"):
    tags = [
        ["d", TICKET],
        ["a", f"31923:{pk(host)}:{D}"],
        ["h", GROUP],
        ["title", "Family"],
        ["t", "ticket"],
        ["closed"],
    ]
    if prompt:
        tags.append(["prompt", prompt])
    tags += [list(q) for q in questions]
    return world.put(host, 30402, tags)


def get_event(c) -> dict:
    r = c.get(f"/api/v1/events/{D}", headers=HOST)
    assert r.status_code == 200, r.text
    return r.json()


# ── the sealed tag itself (sealed.py) ───────────────────────────────────────────────────────
def test_only_a_holder_of_the_hosts_secret_opens_the_answers():
    secret, other = PrivateKey(), PrivateKey()
    applicant = pk(PrivateKey())
    tag = sealed.seal_hosts_answers(pk(secret), D, TICKET, applicant, ANSWERS)
    assert tag[0] == "sealed" and tag[1] == pk(secret)
    # the plaintext is nowhere in what is carried
    assert "7, 10" not in tag[3]
    kw = {"event": D, "ticket": TICKET, "by": applicant}
    assert sealed.open_hosts_answers(secret.secret, tag, **kw) == ANSWERS
    assert sealed.open_hosts_answers(secret.secret, tag[1:], **kw) == ANSWERS
    with pytest.raises(ValueError):
        sealed.open_hosts_answers(other.secret, tag, **kw)
    # copied into another application, it names the wrong event / ticket / applicant: refused
    for event, ticket, by in (
        ("other1", TICKET, applicant),
        (D, f"{D}:pro", applicant),
        (D, TICKET, pk(other)),
    ):
        with pytest.raises(ValueError):
            sealed.open_hosts_answers(secret.secret, tag, event=event, ticket=ticket, by=by)
    with pytest.raises(ValueError):
        tampered = [*tag[:3], "tampered"]
        sealed.open_hosts_answers(secret.secret, tampered, **kw)


def test_the_sealed_shape_the_belfry_checks():
    secret = PrivateKey()
    published = hosts_key(secret)
    tag = sealed.seal_hosts_answers(pk(secret), D, TICKET, pk(PrivateKey()), ANSWERS)
    assert sealed.clean_sealed(tag[1:], published) == tag
    for bad in (
        sealed.seal_hosts_answers(pk(PrivateKey()), D, TICKET, pk(PrivateKey()), ANSWERS)[1:],
        [tag[1], "not-a-key", tag[3]],
        [tag[1], tag[2], "x" * 6001],
        [tag[1], tag[2]],
        [tag[1], tag[2], tag[3], "extra"],
        "sealed",
        None,
    ):
        with pytest.raises(ValueError):
            sealed.clean_sealed(bad, published)
    # and answers too big to seal at all (4000 bytes of plaintext, §4)
    with pytest.raises(ValueError):
        sealed.seal_hosts_answers(pk(secret), D, TICKET, pk(PrivateKey()), {"kids": "2" * 5000})


def test_hosts_key_of_reads_exactly_one_valid_tag():
    secret = PrivateKey()
    published = hosts_key(secret)
    one = {"tags": [["hosts_key", published["key"], published["group"]]]}
    assert hosts_key_of(one) == published == events._hosts_key(one)
    assert hosts_key_of({"tags": []}) is None
    assert hosts_key_of({"tags": [one["tags"][0], list(one["tags"][0])]}) is None
    assert hosts_key_of({"tags": [["hosts_key", "nope", "pod-hosts-x"]]}) is None
    assert hosts_key_of({"tags": [["hosts_key", published["key"], ""]]}) is None
    assert hosts_key_of(None) is None


# ── the event and its ticket's questions ────────────────────────────────────────────────────
def test_the_event_publishes_its_hosts_key_and_asks_its_questions(rsvc, world, keycast):
    ada = member(rsvc, "ada@belfry.test", "Ada")
    secret = PrivateKey()
    published = hosts_key(secret)
    event_with(world, ada, published)
    ticket_q(world, ada)
    with TestClient(create_app(rsvc)) as c:
        j = get_event(c)
        assert j["hosts_key"] == published
        [t] = j["tickets"]
        by_id = {q["id"]: q for q in t["questions"]}
        assert by_id["kids"] == {
            "id": "kids",
            "text": "How many kids?",
            "who": "hosts",
            "type": "number",
        }
        assert by_id["photos"]["type"] == "yes_no" and by_id["photos"]["who"] == "hosts"
        assert by_id["diet"] == {
            "id": "diet",
            "text": "Dietary wishes?",
            "who": "all",
            "type": "text",
        }
        # the old prompt tag: one text question for all (id prompt, first)
        assert t["questions"][0] == {
            "id": "prompt",
            "text": "Anything else?",
            "who": "all",
            "type": "text",
        }


def test_a_hosts_question_without_a_hosts_key_is_not_shown_to_applicants(rsvc, world, keycast):
    ada, bea = member(rsvc, "ada@belfry.test", "Ada"), member(rsvc, "bea@belfry.test", "Bea")
    event_with(world, ada, None)
    ticket_q(world, ada)
    with TestClient(create_app(rsvc)) as c:
        j = get_event(c)
        assert j["hosts_key"] is None
        [t] = j["tickets"]
        assert [q["id"] for q in t["questions"]] == ["prompt", "diet"]  # no kids / photos yet
        # the host still sees their own questions while the key is being set up
        mine = call(c, ada, "GET", f"/{D}").json()
        assert [q["id"] for q in mine["tickets"][0]["questions"]] == [
            "prompt",
            "kids",
            "diet",
            "photos",
        ]
        # an applicant is not a host: still hidden
        theirs = call(c, bea, "GET", f"/{D}").json()
        assert [q["id"] for q in theirs["tickets"][0]["questions"]] == ["prompt", "diet"]
    # a malformed question tag is skipped, never shown
    world.comm.events.clear()
    event_with(world, ada, None)
    ticket_q(
        world,
        ada,
        questions=[
            ["question", "Kids!", "Bad id?", "hosts"],
            ["question", "ok", "Fine?", "nobody"],
            ["question", "ok2", "Also fine?", "all", "essay"],
            ["question", "diet", "Dietary wishes?", "all"],
            ["question", "diet", "Again?", "hosts"],
        ],
        prompt=None,
    )
    with TestClient(create_app(rsvc)) as c:
        [t] = get_event(c)["tickets"]
        assert t["questions"] == [
            {"id": "diet", "text": "Dietary wishes?", "who": "all", "type": "text"}
        ]


def test_two_hosts_key_tags_publish_none(rsvc, world, keycast):
    ada = member(rsvc, "ada@belfry.test", "Ada")
    event_with(world, ada, hosts_key(PrivateKey()), dup=True)
    ticket_q(world, ada, prompt=None)
    with TestClient(create_app(rsvc)) as c:
        j = get_event(c)
        assert j["hosts_key"] is None
        assert [q["id"] for q in j["tickets"][0]["questions"]] == ["diet"]


# ── a join request carrying the sealed answers ──────────────────────────────────────────────
def join_request(applicant: PrivateKey, sealed_tags: list[list[str]], ticket: str = TICKET):
    return sign(
        applicant.secret,
        {
            "kind": 9021,
            "created_at": int(time.time()),
            "content": "We are two grown-ups.",
            "tags": [["h", GROUP], ["ticket", ticket], *sealed_tags],
        },
    )


def test_a_join_request_is_checked_by_shape_and_opened_only_by_a_host(rsvc, world, keycast):
    ada, bea = member(rsvc, "ada@belfry.test", "Ada"), member(rsvc, "bea@belfry.test", "Bea")
    secret = PrivateKey()
    published = hosts_key(secret)
    event_with(world, ada, published)
    ticket_q(world, ada)
    ev = events.load(rsvc, D)
    t = events.tickets(rsvc, ev)[0]
    tag = sealed.seal_hosts_answers(published["key"], D, TICKET, pk(bea), ANSWERS)
    assert events.check_request(ev, pk(bea), t, join_request(bea, [tag]), False)["id"]
    # a plain request (answers for all, in the content) still holds
    assert events.check_request(ev, pk(bea), t, join_request(bea, []), False)["id"]

    def refused(tags):
        with pytest.raises(ApiError) as caught:
            events.check_request(ev, pk(bea), t, join_request(bea, tags), False)
        assert caught.value.error == "bad_request"

    refused([sealed.seal_hosts_answers(pk(PrivateKey()), D, TICKET, pk(bea), ANSWERS)])
    refused([tag, tag])  # one sealed tag per request
    refused([["sealed", tag[1], "not-a-key", tag[3]]])
    refused([["sealed", tag[1], tag[2], "x" * 6001]])
    refused([["sealed", tag[1], tag[2]]])
    # the host opens what the belfry only carried
    carried = join_request(bea, [tag])
    got = sealed.open_hosts_answers(
        secret.secret, sealed.sealed_in(carried["tags"]), event=D, ticket=TICKET, by=pk(bea)
    )
    assert got == ANSWERS


def test_no_sealed_tag_without_a_published_hosts_key(rsvc, world, keycast):
    ada, bea = member(rsvc, "ada@belfry.test", "Ada"), member(rsvc, "bea@belfry.test", "Bea")
    event_with(world, ada, None)
    ticket_q(world, ada)
    ev = events.load(rsvc, D)
    t = events.tickets(rsvc, ev)[0]
    tag = sealed.seal_hosts_answers(pk(PrivateKey()), D, TICKET, pk(bea), ANSWERS)
    with pytest.raises(ApiError) as caught:
        events.check_request(ev, pk(bea), t, join_request(bea, [tag]), False)
    assert caught.value.error == "bad_request"


# ── from a website (a belfry without threads): the signer signs the tag as given ────────────
def test_a_website_application_carries_the_sealed_tag_and_the_belfry_never_reads_it(
    rsvc, world, keycast, monkeypatch
):
    from belfry_onboarding import sitesessions

    ada, bea = member(rsvc, "ada@belfry.test", "Ada"), member(rsvc, "bea@belfry.test", "Bea")
    secret = PrivateKey()
    published = hosts_key(secret)
    event_with(world, ada, published)
    ticket_q(world, ada)
    site = PrivateKey()
    partner = eventapps._partner(rsvc, pk(bea))
    assert partner
    rsvc.odoo.site_put(pk(site), partner, "Firefox", int(time.time()), 10)
    monkeypatch.setattr(sitesessions, "signer", lambda svc, acct: lambda e: sign(bea.secret, e))
    tag = sealed.seal_hosts_answers(published["key"], D, TICKET, pk(bea), ANSWERS)
    with TestClient(create_app(rsvc)) as c:
        body = {"ticket": "fam", "answer": "We are two grown-ups.", "sealed": tag[1:]}
        r = call(c, site, "POST", f"/{D}/apply", body)
        assert r.status_code == 200, r.text
        assert r.json() == {"applied": True, "waitlist": False, "ticket": TICKET}
        [req] = [e for e in world.grp.events if e["kind"] == 9021]
        assert req["pubkey"] == pk(bea) and sealed.valid_event(req)
        assert req["content"] == "We are two grown-ups."  # answers for all only
        assert ["sealed", *tag[1:]] in req["tags"]
        assert "7, 10" not in json.dumps(req)  # the belfry never saw the answers
        assert sealed.open_hosts_answers(
            secret.secret, sealed.sealed_in(req["tags"]), event=D, ticket=TICKET, by=pk(bea)
        ) == ANSWERS
        # a bad shape is refused before anything is signed or handed in (the signer is not
        # even asked): another key's K, a payload too long, a sealed tag with no hosts' key
        n = len(world.grp.events)
        for bad in (
            sealed.seal_hosts_answers(pk(PrivateKey()), D, TICKET, pk(bea), ANSWERS)[1:],
            [tag[1], tag[2], "x" * 6001],
            [tag[1], "not-a-key", tag[3]],
            "sealed",
        ):
            r = call(c, site, "POST", f"/{D}/apply", {**body, "sealed": bad})
            assert r.status_code == 422 and r.json()["error"] == "invalid", r.text
            assert len(world.grp.events) == n


# ── the hosts' list, and a belfry with threads ──────────────────────────────────────────────
def test_a_ticket_question_counts_as_asking_its_holder(rsvc, world, keycast):
    from belfry_onboarding import eventthreads

    ada = member(rsvc, "ada@belfry.test", "Ada")
    secret = PrivateKey()
    hosts_q = [["question", "kids", "How many kids?", "hosts"]]
    event_with(world, ada, hosts_key(secret))
    ticket_q(world, ada, questions=hosts_q, prompt=None)
    assert eventthreads.asks(rsvc, events.load(rsvc, D), TICKET) is True
    # a hosts question with no hosts' key is not shown to applicants: nothing to ask
    world.comm.events.clear()
    event_with(world, ada, None)
    ticket_q(world, ada, questions=hosts_q, prompt=None)
    assert eventthreads.asks(rsvc, events.load(rsvc, D), TICKET) is False
    # a question for all needs no key
    world.comm.events.clear()
    event_with(world, ada, None)
    ticket_q(world, ada, questions=[["question", "diet", "Diet?", "all"]], prompt=None)
    assert eventthreads.asks(rsvc, events.load(rsvc, D), TICKET) is True


def test_the_hosts_list_shows_the_sealed_tag_still_sealed(tsvc, world, keycast):
    ada, bea, eve = (
        member(tsvc, "ada@belfry.test", "Ada"),
        member(tsvc, "bea@belfry.test", "Bea"),
        member(tsvc, "eve@belfry.test", "Eve"),
    )
    secret = PrivateKey()
    published = hosts_key(secret)
    event_with(world, ada, published)
    ticket_q(world, ada)
    tag = sealed.seal_hosts_answers(published["key"], D, TICKET, pk(bea), ANSWERS)
    world.grp.events.append(join_request(bea, [tag]))
    with TestClient(create_app(tsvc)) as c:
        listed = call(c, ada, "GET", f"/{D}/applications").json()
        [earlier] = listed["earlier"]
        assert earlier["answer"] == "We are two grown-ups."
        assert earlier["sealed"] == tag[1:]
        assert sealed.open_hosts_answers(
            secret.secret, earlier["sealed"], event=D, ticket=TICKET, by=pk(bea)
        ) == ANSWERS
        # nobody else reads the applications list (the sealed tag rides only in it)
        assert call(c, eve, "GET", f"/{D}/applications").json()["error"] == "not_host"
        assert call(c, bea, "GET", f"/{D}/applications").json()["error"] == "not_host"


def test_on_a_belfry_with_threads_sealed_goes_in_the_thread_not_apply(tsvc, world, keycast):
    ada, bea = member(tsvc, "ada@belfry.test", "Ada"), member(tsvc, "bea@belfry.test", "Bea")
    secret = PrivateKey()
    published = hosts_key(secret)
    event_with(world, ada, published)
    ticket_q(world, ada)
    tag = sealed.seal_hosts_answers(published["key"], D, TICKET, pk(bea), ANSWERS)
    with TestClient(create_app(tsvc)) as c:
        r = call(c, bea, "POST", f"/{D}/apply", {"ticket": "fam", "sealed": tag[1:]})
        assert r.status_code == 422 and r.json()["error"] == "private_answers"
        assert eventapps.find(tsvc, D, pk(bea)) is None
        assert not [e for e in world.grp.events if e["kind"] == 9021]
