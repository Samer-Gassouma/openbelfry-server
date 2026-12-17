"""Tests described in words (testagent.py, docs/tests.md §8): added, changed and removed from
the console; run by the belfry's test agent in a browser with hard limits, or by a steward's own
agent that answers in the thread; recorded and gated like the tests that come with a belfry."""

# ruff: noqa: F811
from __future__ import annotations

import asyncio
import time

import pytest
from coincurve import PrivateKey
from fastapi.testclient import TestClient

from belfry_onboarding import (
    belfryagents,
    drops,
    mailer,
    openrouter,
    selftests,
    testagent,
    testbrowser,
)
from belfry_onboarding.app import create_app
from belfry_onboarding.groups_members import signed
from belfry_onboarding.settings import Settings

from .test_guests import published, rsvc  # noqa: F401 — fixtures
from .test_roles import call, person, pk, world  # noqa: F401 — fixtures
from .test_sales_console import H, post, signed_in
from .test_selftests import Relay, grelay  # noqa: F401 — fixtures

KEY = "sk-or-v1-" + "k" * 40
WHAT = "A visitor opens the website, follows the updates with an address and confirms it."


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    selftests._running.update(at=0.0, names=[])
    testagent._asks.clear()
    monkeypatch.setitem(testagent._make, "browser", None)
    yield
    assert not mailer._watched  # no run leaves an address watched
    assert not testagent._asks


@pytest.fixture
def ada(world):
    rsvc, _p, _k, key, ada_id, _s = world
    rsvc.settings.community_name = "Belfry Test"
    belfryagents._store_key(rsvc, partner=ada_id, key=KEY)
    return rsvc, key, ada_id


def own_agent(rsvc, owner: int, name="Scout"):
    key = PrivateKey()
    pid = rsvc.odoo.create("res.partner", {"name": name})
    rsvc.odoo.create(
        "belfry.pass",
        {
            "partner_id": pid,
            "tier": "agent",
            "state": "active",
            "agent_owner": owner,
            "keycast_pubkey": pk(key),
        },
    )
    return key


def add(rsvc, ada_id, **kw):
    args = {
        "name": "Follow from the website",
        "what": WHAT,
        "blocking": True,
        "agent": "belfry",
        "partner": ada_id,
        "by": "Ada Admin",
    }
    return testagent.add(rsvc, **{**args, **kw})


class Browser:
    """The tests' browser, as far as the agent's tools need it."""

    def __init__(self, allowed):
        self.allowed = allowed
        self.did: list[tuple] = []
        self.closed = False

    def _view(self, url="https://belfry.test/"):
        return {
            "url": url,
            "title": "Belfry Test",
            "text": "Follow our updates. " + "word " * 2000,
            "fields": ["Your e-mail address (email)"],
            "buttons": ["Follow"],
        }

    def open(self, url):
        self.did.append(("open", url))
        return self._view(url)

    def click(self, text):
        self.did.append(("click", text))
        if text == "Nowhere":
            raise testbrowser.BrowserError("Nothing on the page says “Nowhere”.")
        return self._view()

    def type(self, field, text):
        self.did.append(("type", field, text))
        return self._view()

    def press_enter(self):
        self.did.append(("enter",))
        return self._view()

    def view(self):
        return self._view()

    def wait(self, seconds):
        self.did.append(("wait", seconds))

    def screenshot(self):
        self.did.append(("shot",))
        return b"\xff\xd8\xff\xe0jpeg"

    def close(self):
        self.closed = True


def scripted(monkeypatch, turns, tokens=100, cost=0.001):
    """OpenRouter, answering with the next of TURNS (each a list of (tool, args)) for ever."""
    seen: list[list[dict]] = []
    made: list[Browser] = []

    def step(key, model, messages, tools, max_tokens):
        assert key == KEY and {t["function"]["name"] for t in tools} >= {"open", "done"}
        seen.append([dict(m) for m in messages])
        n = len(seen) - 1
        calls = [
            {"id": f"c{n}-{i}", "name": name, "args": args}
            for i, (name, args) in enumerate(turns[min(n, len(turns) - 1)])
        ]
        return {
            "message": {"role": "assistant", "content": "", "tool_calls": []},
            "text": "",
            "calls": calls,
            "tokens": tokens,
            "cost": cost,
        }

    def make(settings, allowed):
        made.append(Browser(allowed))
        return made[-1]

    monkeypatch.setattr(openrouter, "step", step)
    monkeypatch.setitem(testagent._make, "browser", make)
    monkeypatch.setattr(
        drops,
        "upload",
        lambda svc, files: [
            ["imeta", f"url https://blossom.belfry.test/{i}.jpg", "m image/jpeg", f"alt {f[0]}"]
            for i, f in enumerate(files)
        ],
    )
    return seen, made


def run(rsvc, tid, by="Ada Admin"):
    spec = selftests.specs(rsvc)[tid]
    return testagent.run_belfry(rsvc, tid, spec, by)


# ── the settings arrive as text ─────────────────────────────────────────────────────────────
def test_the_settings_are_read_from_the_environment_as_text(monkeypatch):
    for k, v in {
        "HOOK_TOKEN": "hook",  # required, as on every box
        "TESTS_BROWSER_URL": "http://tests-browser:9222",
        "TESTS_AGENT_STEPS": "7",
        "TESTS_AGENT_SECONDS": "",
        "TESTS_AGENT_COST": "0.05",
        "TESTS_AGENT_TOKENS": "nonsense",
    }.items():
        monkeypatch.setenv(k, v)
    s = Settings()

    class Svc:
        settings = s

    assert s.tests_browser_url == "http://tests-browser:9222"
    assert testagent._limit(Svc, "tests_agent_steps", 25) == 7
    assert testagent._limit(Svc, "tests_agent_seconds", 180) == 180
    assert testagent._limit(Svc, "tests_agent_cost", 0.5) == 0.05
    assert testagent._limit(Svc, "tests_agent_tokens", 150000) == 150000  # not a number


# ── add, change, remove ─────────────────────────────────────────────────────────────────────
def test_a_described_test_is_a_thread_like_the_others_and_can_be_changed_and_removed(ada, grelay):
    rsvc, key, ada_id = ada
    bot = own_agent(rsvc, ada_id)
    for bad, code in (
        ({"name": " "}, "name"),
        ({"what": "short"}, "what"),
        ({"agent": "f" * 64}, "agent"),  # not an agent of this steward
    ):
        with pytest.raises(testagent.TestError) as exc:
            add(rsvc, ada_id, **bad)
        assert exc.value.code == code
    tid = add(rsvc, ada_id, by_key=pk(key))
    assert selftests.ADDED.match(tid)
    spec = selftests.specs(rsvc)[tid]
    assert spec["kind"] == "added" and spec["title"] == "Follow from the website"
    assert spec["about"] == WHAT and spec["agent"] == "belfry" and spec["owner"] == ada_id
    assert selftests.blocking(rsvc, tid)
    root = next(e for e in grelay.events if e["kind"] == 9)
    assert ["l", tid, "belfry/test"] in root["tags"] and ["h", "tests"] in root["tags"]
    assert ["by", pk(key)] in root["tags"] and WHAT in root["content"]
    assert not [t for t in root["tags"] if t[0] == "p"]  # the belfry's agent: nobody to mention
    assert selftests.stored(rsvc)["threads"][tid] == root["id"]
    # changed: its own agent runs it now; the words go in the thread as an edit
    testagent.edit(
        rsvc,
        tid,
        name="Follow",
        what=WHAT + " Then unfollows.",
        blocking=False,
        agent=pk(bot),
        partner=ada_id,
    )
    spec = selftests.specs(rsvc)[tid]
    assert spec["title"] == "Follow" and spec["agent"] == pk(bot)
    assert not selftests.blocking(rsvc, tid)
    edit = grelay.events[-1]
    assert edit["kind"] == 1010 and ["e", root["id"]] in edit["tags"] and ["k", "9"] in edit["tags"]
    assert ["p", pk(bot)] in edit["tags"] and "Then unfollows." in edit["content"]
    # the agent was let in the closed channel, as a plain member
    assert [e for e in grelay.events if e["kind"] == 9000 and ["p", pk(bot)] in e["tags"]]
    # the tests that come with the belfry stay as they are
    for call_ in (
        lambda: testagent.edit(
            rsvc, "follow", name="x", what=WHAT, blocking=True, agent="belfry", partner=ada_id
        ),
        lambda: testagent.remove(rsvc, "follow", ada_id),
    ):
        with pytest.raises(testagent.TestError) as exc:
            call_()
        assert exc.value.code == "default"
    testagent.remove(rsvc, tid, ada_id)
    assert tid not in selftests.specs(rsvc) and tid not in selftests.stored(rsvc)["blocking"]
    gone = grelay.events[-1]
    assert gone["kind"] == 9005 and ["e", root["id"]] in gone["tags"]
    with pytest.raises(testagent.TestError):
        testagent.remove(rsvc, tid, ada_id)


def test_from_the_console_a_steward_adds_changes_and_removes_one(ada, grelay, monkeypatch):
    rsvc, _key, ada_id = ada
    rsvc.settings.pass_page_oidc_client_secret = "pass-secret"
    rsvc.settings.pass_page_secret = "p" * 32
    bot = own_agent(rsvc, ada_id)
    _bob, bob_id = person(rsvc, "bob@example.org", "Bob")
    started = []
    monkeypatch.setattr(
        selftests, "start", lambda app, names, by: started.append((names, by)) or True
    )
    with TestClient(create_app(rsvc), base_url="https://belfry.belfry.test") as c:
        signed_in(c, rsvc, bob_id)
        assert c.get("/tests/add", headers=H).status_code == 403
        post(c, "/tests/add", name="Mine", what=WHAT, agent="belfry", blocking="1")
        assert not selftests.added(rsvc)
        signed_in(c, rsvc, ada_id)
        form = c.get("/tests/add", headers=H).text
        # the board's words (console/tests-add)
        for words in (
            "Add a test",
            "Described to a test agent",
            "What should happen",
            "Say it as you would to a person: who does what, and what should happen.",
            "Belfry Test Tester · run by the belfry",
            "Scout · your own agent",
            "Uses your saved OpenRouter key. Or pick one of your own agents.",
            "On by default. Off: a failure is reported, nothing waits.",
            "Add the test",
            'data-busy-label="Adding…"',
        ):
            assert words in form, words
        assert KEY not in form
        # refused: the form comes back with what was typed and fixed words
        r = post(c, "/tests/add", name="<b>Mine</b>", what="no", agent="belfry", blocking="1")
        assert r.status_code == 422 and "Say what should happen" in r.text
        assert "&lt;b&gt;Mine&lt;/b&gt;" in r.text and "<b>Mine</b>" not in r.text
        r = post(c, "/tests/add", name="Follow it", what=WHAT, agent="belfry", blocking="1")
        (tid,) = selftests.added(rsvc)
        assert r.status_code == 303 and r.headers["location"] == f"/tests/t/{tid}"
        assert started == [([tid], "Ada Admin")]  # it runs once now
        page = c.get(f"/tests/t/{tid}", headers=H).text
        assert "Added by Ada Admin · a thread in #tests (closed)" in page
        assert "Described to Belfry Test Tester." in page and "Change this test" in page
        lst = c.get("/tests", headers=H).text
        assert "Added · 1" in lst and "Follow it" in lst and "Added by Ada Admin: " in lst
        # changed
        assert WHAT in c.get(f"/tests/t/{tid}/edit", headers=H).text
        post(c, f"/tests/t/{tid}/edit", name="Follow", what=WHAT, agent=pk(bot))
        spec = selftests.specs(rsvc)[tid]
        assert spec["title"] == "Follow" and spec["agent"] == pk(bot)
        assert not selftests.blocking(rsvc, tid)  # the switch was off in the form
        assert "Described to Scout." in c.get(f"/tests/t/{tid}", headers=H).text
        # removed, asked first
        assert "Remove “Follow”?" in c.get(f"/tests/t/{tid}/remove", headers=H).text
        post(c, f"/tests/t/{tid}/remove")
        assert not selftests.added(rsvc)
        assert "Added · " not in c.get("/tests", headers=H).text
        assert post(c, "/tests/t/follow/remove").status_code == 303
        assert "follow" in selftests.specs(rsvc)


# ── the belfry's test agent ─────────────────────────────────────────────────────────────────
def test_the_belfrys_agent_runs_it_in_the_browser_and_says_how_it_went(ada, grelay, monkeypatch):
    rsvc, _key, ada_id = ada
    tid = add(rsvc, ada_id)
    seen, made = scripted(
        monkeypatch,
        [
            [("open", {"url": "https://belfry.test/"})],
            [("open", {"url": "https://example.com/"}), ("new_address", {"kind": "visitor"})],
            [
                ("type", {"field": "Your e-mail address", "text": "x"}),
                ("click", {"text": "Follow"}),
            ],
            [
                ("click", {"text": "Nowhere"}),
                ("read_mail", {"address": "nobody@example.org"}),
                ("type", {"field": "Your e-mail address", "text": "someone@example.org"}),
            ],
            [("screenshot", {"caption": "The page says thanks"}), ("read", {})],
            [("done", {"status": "passed", "words": "The visitor follows the updates."})],
        ],
    )
    monkeypatch.setattr(selftests, "MAIL_WAIT", 0.05)
    res = run(rsvc, tid)
    assert res.status == "passed" and res.said == "The visitor follows the updates."
    assert res.agent == "Belfry Test Tester"
    (b,) = made
    assert b.closed
    # only the belfry's own sites: the other address never reached the browser
    assert [d[1] for d in b.did if d[0] == "open"] == ["https://belfry.test/"]
    assert b.allowed("chat.belfry.test") and b.allowed("belfry.test")
    assert not b.allowed("example.com") and not b.allowed("belfry.test.example.com")
    titles = [s.title for s in res.steps]
    assert "Opened belfry.test/" in titles and "Clicked “Follow”" in titles
    assert "Got a visitor's address" in titles
    said = {m["tool_call_id"]: m["content"] for m in seen[-1] if m.get("role") == "tool"}
    assert said["c1-0"].startswith("That did not work: Only https addresses of this belfry")
    assert "@belfry-tests.invalid" in said["c1-1"]
    assert said["c3-0"].startswith("That did not work: Nothing on the page says")
    assert said["c3-1"].startswith("That is not one of your addresses")
    # a real person's address is never typed anywhere, whatever the test's words say
    assert said["c3-2"].startswith("That did not work: Only addresses from new_address")
    assert not [d for d in b.did if d[0] == "type" and "example.org" in d[2]]
    # what it read long ago was cut, so a long run stays cheap
    assert len(said["c0-0"]) < 500 and "older page was cut" in said["c0-0"]
    # its pictures: the one it took and how it ended, uploaded as the belfry's
    assert [t[-1] for t in res.shots] == ["alt The page says thanks", "alt How it ended"]
    # recorded like any run: a message in the test's thread with the status label and imeta
    selftests.record(rsvc, res, selftests.specs(rsvc)[tid])
    msg = grelay.events[-1]
    assert msg["kind"] == 1111 and ["l", "passed", "belfry/test-status"] in msg["tags"]
    assert [t for t in msg["tags"] if t[0] == "imeta"] == res.shots
    assert "The visitor follows the updates." in msg["content"]
    assert msg["content"].rstrip().endswith("https://blossom.belfry.test/1.jpg")
    assert selftests.runs(rsvc, tid)[0]["agent"] == "Belfry Test Tester"
    assert KEY not in str(selftests.stored(rsvc))


def test_a_run_has_hard_limits(ada, grelay, monkeypatch):
    rsvc, _key, ada_id = ada
    tid = add(rsvc, ada_id)
    loop = [[("read", {})]]
    # turns of the model
    rsvc.settings.tests_agent_steps = "4"
    seen, made = scripted(monkeypatch, loop)
    res = run(rsvc, tid)
    # a limit says nothing about the feature: skipped, with the limit as the reason (SRV-112)
    assert res.status == "skipped" and res.said.startswith("The agent did not finish in 4 steps.")
    assert "not judged" in res.said and len(seen) == 4 and made[0].closed
    # tokens
    rsvc.settings.tests_agent_steps = ""
    rsvc.settings.tests_agent_tokens = "250"
    seen, _ = scripted(monkeypatch, loop, tokens=100)
    res = run(rsvc, tid)
    assert res.status == "skipped" and "limit of tokens" in res.said and len(seen) == 3
    # dollars
    rsvc.settings.tests_agent_tokens = ""
    rsvc.settings.tests_agent_cost = "0.25"
    seen, _ = scripted(monkeypatch, loop, cost=0.2)
    res = run(rsvc, tid)
    assert res.status == "skipped" and "cost more" in res.said and len(seen) == 2
    # seconds
    rsvc.settings.tests_agent_cost = ""
    rsvc.settings.tests_agent_seconds = "0.01"
    seen, _ = scripted(monkeypatch, [[("wait", {"seconds": 0.05})]])
    monkeypatch.setattr(Browser, "wait", lambda self, s: time.sleep(0.03))
    res = run(rsvc, tid)
    assert res.status == "skipped" and "did not finish in" in res.said and len(seen) <= 2
    # none of them could stop an update, though the test is a blocking one
    assert selftests.blocking(rsvc, tid)
    # an agent that ends without a judgement of its own: skipped too
    scripted(monkeypatch, [[("done", {"status": "meh", "words": "Hm."})]])
    res = run(rsvc, tid)
    assert res.status == "skipped" and "without saying how it went" in res.said
    # pictures and addresses
    rsvc.settings.tests_agent_seconds = ""
    seen, _ = scripted(
        monkeypatch,
        [
            [("screenshot", {"caption": f"p{i}"}) for i in range(9)],
            [("new_address", {"kind": "visitor"}) for _ in range(7)],
            [("done", {"status": "failed", "words": "Nothing happened."})],
        ],
    )
    res = run(rsvc, tid)
    assert res.status == "failed" and len(res.shots) == testagent.SHOTS
    said = [m["content"] for m in seen[-1] if m.get("role") == "tool"]
    assert sum(1 for s in said if s == "Kept.") == testagent.SHOTS
    assert sum(1 for s in said if s.startswith("visitor-")) == testagent.VISITORS


def test_what_is_not_set_up_is_skipped_and_a_skipped_test_stops_nothing(ada, grelay, monkeypatch):
    rsvc, _key, ada_id = ada
    rsvc.settings.tests_before = "update"
    tid = add(rsvc, ada_id)
    # no browser on this belfry
    res = run(rsvc, tid)
    assert res.status == "skipped" and "BELFRY_TESTS_BROWSER=1" in res.steps[0].words

    # the browser does not answer
    def down(settings, allowed):
        raise testbrowser.Unreachable("down")

    monkeypatch.setitem(testagent._make, "browser", down)
    assert run(rsvc, tid).status == "skipped"
    # OpenRouter refuses the key, or is down
    seen, made = scripted(monkeypatch, [[("read", {})]])

    def refused(*a, **k):
        raise openrouter.Refused("no_credit")

    monkeypatch.setattr(openrouter, "step", refused)
    res = run(rsvc, tid)
    assert res.status == "skipped" and "no credit" in res.said and made[0].closed
    assert not res.shots
    # the steward's saved key is gone
    belfryagents._store_key(rsvc, partner=ada_id, key="")
    res = run(rsvc, tid)
    assert res.status == "skipped" and "no OpenRouter key saved" in res.steps[0].words

    # the gate treats a described test like the others: skipped never blocks
    async def nothing(app, svc, name, by):
        return selftests.Result(name, "passed", [], 0.1, 1, by)

    monkeypatch.setattr(selftests, "_one", nothing)
    with TestClient(create_app(rsvc)) as c:
        out = asyncio.run(selftests.gate(c.app, "update"))
        assert out["ran"] and out["blocked"] == [] and out["warned"] == []
        assert selftests.last(rsvc)[tid]["status"] == "skipped"
        # failed and blocking: it stops the update, by its own name
        belfryagents._store_key(rsvc, partner=ada_id, key=KEY)
        scripted(monkeypatch, [[("done", {"status": "failed", "words": "The form is gone."})]])
        out = asyncio.run(selftests.gate(c.app, "update"))
        assert out["blocked"] == [tid] and "Follow from the website" in out["message"]
        selftests.set_blocking(rsvc, tid, False)
        out = asyncio.run(selftests.gate(c.app, "update"))
        assert out["blocked"] == [] and out["warned"] == [tid]


def test_a_testers_address_is_a_ghost_that_goes_with_the_run(ada, grelay, monkeypatch):
    rsvc, _key, ada_id = ada
    tid = add(rsvc, ada_id)
    people = len(rsvc.odoo.search_read("res.partner", [], ["id"]))
    seen, _ = scripted(
        monkeypatch,
        [
            [("new_address", {"kind": "tester"}), ("new_address", {"kind": "tester"})],
            [("done", {"status": "skipped", "words": "Nothing is on sale."})],
        ],
    )
    res = run(rsvc, tid)
    assert res.status == "skipped"
    said = [m["content"] for m in seen[-1] if m.get("role") == "tool"]
    assert said[0] == said[1] and said[0].startswith("tester-") and "test order" in said[0]
    assert len(rsvc.odoo.search_read("res.partner", [], ["id"])) == people


# ── a steward's own agent ───────────────────────────────────────────────────────────────────
def test_an_own_agent_is_asked_in_the_thread_and_its_answer_is_the_run(ada, grelay, monkeypatch):
    rsvc, _key, ada_id = ada
    rsvc.settings.pass_page_secret = "p" * 32
    bot = own_agent(rsvc, ada_id)
    eve = PrivateKey()
    tid = add(rsvc, ada_id, agent=pk(bot))
    spec = selftests.specs(rsvc)[tid]
    root = next(e for e in grelay.events if e["kind"] == 9)
    assert ["p", pk(bot)] in root["tags"]
    monkeypatch.setattr(testagent, "POLL", 0.01)
    publish = grelay.publish
    got = {}

    with TestClient(create_app(rsvc)) as c:

        def answering(event, sign):
            publish(event, sign)
            if event["kind"] != 1111 or ["p", pk(bot)] not in event["tags"]:
                return
            # the belfry asked: the agent reads the mail of its own run, then answers
            assert "Run this test now" in event["content"] and "nostr:npub1" in event["content"]
            assert call(c, eve, "/tests/mailbox", {"test": tid}).status_code == 409
            assert call(c, bot, "/tests/mailbox", {"test": "d-000000"}).status_code == 409
            box = call(c, bot, "/tests/mailbox", {"test": tid}).json()
            assert box["address"].endswith("@belfry-tests.invalid") and box["mails"] == []
            mailer.Mailer(rsvc.settings).send_html(
                box["address"],
                "Confirm",
                '<p>Your code is 123456. <a href="https://belfry.test/follow/confirm/abc">Yes'
                '</a> <a href="https://example.com/x">no</a></p>',
                {},
            )
            again = call(c, bot, "/tests/mailbox", {"test": tid}).json()
            assert again["address"] == box["address"]
            (m,) = again["mails"]
            assert m["subject"] == "Confirm" and m["code"] == "123456"
            assert m["links"] == ["https://belfry.test/follow/confirm/abc"]
            got["box"] = box
            # a run by someone else, or without the label, is not the answer
            for key, tags in (
                (eve, [["L", "belfry/test-status"], ["l", "passed", "belfry/test-status"]]),
                (bot, []),
            ):
                grelay.events.append(
                    signed(
                        key,
                        {
                            "kind": 1111,
                            "created_at": int(time.time()),
                            "content": "no",
                            "tags": [*selftests.reply_tags(root), *tags],
                        },
                    )
                )
            grelay.events.append(
                signed(
                    bot,
                    {
                        "kind": 1111,
                        "created_at": int(time.time()),
                        "content": "The form is gone. https://blossom.belfry.test/s.png",
                        "tags": [
                            *selftests.reply_tags(root),
                            ["L", "belfry/test-status"],
                            ["l", "failed", "belfry/test-status"],
                            ["imeta", "url https://blossom.belfry.test/s.png", "alt The page"],
                        ],
                    },
                )
            )

        monkeypatch.setattr(grelay, "publish", answering)
        res = testagent.ask_own(rsvc, tid, spec, "Ada Admin")
        assert got and res.status == "failed" and res.agent == "Scout"
        assert res.said == "The form is gone." and res.event == grelay.events[-1]["id"]
        assert res.shots == [["imeta", "url https://blossom.belfry.test/s.png", "alt The page"]]
        # the belfry keeps the result; it posts no second run message
        n = len(grelay.events)
        selftests.record(rsvc, res, spec)
        assert not [e for e in grelay.events[n:] if e["kind"] in (9, 1111)]
        assert selftests.last(rsvc)[tid]["status"] == "failed"
        # the run is over: no mailbox any more
        assert call(c, bot, "/tests/mailbox", {"test": tid}).status_code == 409


def test_an_own_agent_that_does_not_answer_is_skipped(ada, grelay, monkeypatch):
    rsvc, _key, ada_id = ada
    bot = own_agent(rsvc, ada_id)
    tid = add(rsvc, ada_id, agent=pk(bot))
    spec = selftests.specs(rsvc)[tid]
    monkeypatch.setattr(testagent, "POLL", 0.01)
    rsvc.settings.tests_agent_wait = "0.05"
    res = testagent.ask_own(rsvc, tid, spec, "Ada Admin")
    assert res.status == "skipped" and "Scout did not answer" in res.steps[-1].words
    # the agent is no longer one here
    for p in rsvc.odoo.search_read("belfry.pass", [["tier", "=", "agent"]], ["id"]):
        rsvc.odoo.write("belfry.pass", [p["id"]], {"state": "revoked"})
    res = testagent.ask_own(rsvc, tid, spec, "Ada Admin")
    assert res.status == "skipped" and "no longer an agent here" in res.steps[0].words


# ── the tests' browser, without one ─────────────────────────────────────────────────────────
def test_without_an_address_there_is_no_browser():
    class S:
        tests_browser_url = ""

    with pytest.raises(testbrowser.NotSetUp):
        testbrowser.connect(S, lambda host: True)
    S.tests_browser_url = "http://127.0.0.1:9"  # nothing listens
    with pytest.raises(testbrowser.Unreachable):
        testbrowser.connect(S, lambda host: True)
