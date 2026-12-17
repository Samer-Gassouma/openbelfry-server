"""A member's private conversation with an agent the belfry runs (docs/belfry-agents.md §13,
docs/encrypted.md §31; agentdms.py). The member's side is written here as an app writes it
(enc.py's port of the web's rules); OpenRouter is a fake."""

# ruff: noqa: F811 — the fixtures come from test_belfry_agents
from __future__ import annotations

import json
import os
import stat
import time

import pytest
from coincurve import PrivateKey
from fastapi.testclient import TestClient

from belfry_onboarding import agentdms, agentrunner, belfryagents, devices, enc, openrouter
from belfry_onboarding.app import create_app
from belfry_onboarding.sealed import pubkey_of, sign

from .test_belfry_agents import KEY, client, make, pk, world  # noqa: F401 — fixtures
from .test_guests import rsvc  # noqa: F401 — fixture

BELFRY = PrivateKey(b"\x21" * 32)
BELFRY_PUB = pk(BELFRY)
PHONE = PrivateKey(b"\x22" * 32)  # the member's phone


def device_list(account: str, devs: list[str]) -> dict:
    tags = [["p", account], ["n", "1"], *[["device", d] for d in sorted(devs)]]
    at = int(time.time()) - 3600
    return sign(BELFRY.secret, {"kind": 8570, "created_at": at, "tags": tags, "content": ""})


@pytest.fixture
def dm(world, monkeypatch):
    rsvc, key, ada, groups, *_ = world
    s = rsvc.settings
    s.belfry_nsec = BELFRY.secret.hex()
    s.encrypted_format = 3
    s.device_lists = True
    s.agents_poll_seconds = 15
    monkeypatch.setattr(devices, "PACE_SECONDS", 0.0)
    monkeypatch.setattr(agentdms, "TYPING_EVERY", 0.05)
    devices._stores.clear()
    enc.forget_keys()
    agentdms.forget()
    with client(rsvc, ada) as c:
        assert make(c, type="custom", name="Helper", channels=["general"]).status_code == 200
    [agent] = belfryagents.all_agents(rsvc)
    # the signer holds the agent's key and it has no session of its own
    monkeypatch.setattr(devices, "sessions_of", lambda svc, account: ([], "token"))
    monkeypatch.setattr(
        "belfry_onboarding.community.names_for",
        lambda svc, keys: {k: ("Helper" if k == agent["pubkey"] else "Lina") for k in keys},
    )
    rsvc.relay.events.append(device_list(pk(key), [pk(PHONE)]))
    asked: list[dict] = []

    def chat(k, model, messages, tools, max_tokens):
        asked.append({"key": k, "messages": messages, "tools": tools})
        return {"text": "", "calls": [{"name": "reply", "args": {"text": "Tap the bell."}}]}

    monkeypatch.setattr(openrouter, "chat", chat)
    yield rsvc, key, agent, asked
    enc.forget_keys()
    agentdms.forget()


class App:
    """The member's phone: sends and reads as an app does."""

    def __init__(self, svc, account: PrivateKey, agent: str):
        self.svc, self.me, self.agent = svc, pk(account), agent
        self.k = self.K = None

    def chains(self):
        lists = [e for e in self.svc.relay.events if e["kind"] == 8570]
        return lambda a: enc.chain_of(lists, BELFRY_PUB, a)

    def send(self, text: str, at: int | None = None, tags=None, kind: int = 14, p=None) -> dict:
        chain = self.chains()
        per = [(a, enc.current(chain(a))) for a in sorted([self.me, self.agent])]
        if self.k is None:
            self.k, self.K = enc.new_key()
            kr = enc.key_rumor(pk(PHONE), self.k, [(a, lst.id) for a, lst in per], int(time.time()))
            self.svc.relay.events += enc.people_envelopes(
                PHONE.secret, kr, [(a, enc.receivers(lst)) for a, lst in per]
            )
        rumor = enc.with_id(
            {
                "kind": kind,
                "pubkey": self.me,
                "created_at": at or int(time.time()),
                "content": text,
                "tags": [*[["p", x] for x in (p or [self.agent])], *(tags or [])],
            }
        )
        people = sorted({self.me, *(p or [self.agent])})
        self.svc.relay.events += enc.people_message(PHONE.secret, rumor, self.K, people, self.me)
        return rumor

    def read(self) -> list[tuple[dict, dict]]:
        """(outer, rumor) of everything addressed to the member that the phone accepts."""
        out = []
        keys: dict[str, tuple[str, str]] = {}
        for env in [e for e in self.svc.relay.events if e["kind"] == 8571]:
            if ["p", self.me] not in env["tags"]:
                continue
            got = enc.open_people_envelope(PHONE.secret, env)
            if got is None:
                continue
            _, kr = got
            assert enc.accept_key_rumor(kr, self.me, self.chains()) == "ok"
            d = next(t[1] for t in env["tags"] if t[0] == "d")
            keys[d] = (kr["content"], enc.people_id(enc._values(kr, "p")))
        for e in self.svc.relay.events:
            if e["kind"] not in (8572, 28572) or ["p", self.me] not in e["tags"]:
                continue
            d = next(t[1] for t in e["tags"] if t[0] == "d")
            k, people = keys[d]
            seal, rumor = enc.open_people_message(k, e)
            if rumor["pubkey"] == self.me:
                continue
            chain = self.chains()(rumor["pubkey"])
            assert enc.accept_people_message(e, seal, rumor, people, chain) == "ok"
            out.append((e, rumor))
        return out


def test_the_agents_list_names_its_device_and_the_key_stays_on_the_box(dm):
    rsvc, key, agent, _ = dm
    me = agent["pubkey"]
    dev = belfryagents.device(rsvc, me)
    assert dev is not None and pubkey_of(dev) != me
    assert agentrunner.run_once(rsvc) == 0  # nothing to answer; its list is out
    [lst] = [e for e in rsvc.relay.events if e["kind"] == 8570 and ["p", me] in e["tags"]]
    assert lst["pubkey"] == BELFRY_PUB and ["device", pubkey_of(dev)] in lst["tags"]
    assert not any(t[0] == "device" and "self" in t for t in lst["tags"])
    path = belfryagents._secrets_path(rsvc)
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    # the OpenRouter key is still there next to the device key
    data = json.loads(path.read_text())
    assert set(data["devices"]) == {me} and KEY in json.dumps(data)
    # a second round publishes no second list
    agentrunner.run_once(rsvc)
    assert len([e for e in rsvc.relay.events if e["kind"] == 8570 and ["p", me] in e["tags"]]) == 1


def test_a_member_writes_and_the_agent_answers_encrypted(dm, caplog):
    rsvc, key, agent, asked = dm
    me, lina = agent["pubkey"], pk(key)
    agentrunner.run_once(rsvc)  # the agent's list
    app = App(rsvc, key, me)
    q = app.send("How do I follow a channel? zebra-word")
    with caplog.at_level("DEBUG"):
        assert agentrunner.run_once(rsvc) == 1
    assert "zebra-word" not in caplog.text and "Tap the bell" not in caplog.text
    # the model got the prompt and the message, by name, never a key
    [call] = asked
    assert call["key"] == KEY
    assert [t["function"]["name"] for t in call["tools"]] == ["reply", "react"]
    assert "private conversation" in call["messages"][0]["content"]
    assert "from Lina:\nHow do I follow a channel? zebra-word" in call["messages"][-1]["content"]
    assert lina not in json.dumps(call["messages"]) and me not in json.dumps(call["messages"])
    # what the member's phone reads: the reply, then a receipt (the first exchange: the key is
    # made for the reply, so no receipt or typing before it)
    got = app.read()
    kinds = [r["kind"] for _, r in got]
    assert kinds == [14, 8576]
    outer, reply = got[0]
    assert reply["content"] == "Tap the bell." and reply["pubkey"] == me
    assert reply["tags"] == [["p", lina]]
    assert ["silent", "1"] not in outer["tags"]  # the member is told (push)
    r_outer, receipt = got[1]
    assert ["silent", "1"] in r_outer["tags"] and ["receipt", "1"] in r_outer["tags"]
    assert ["delivered", str(q["created_at"])] in receipt["tags"]
    assert ["read", str(q["created_at"])] in receipt["tags"]
    # nothing is in the clear, nothing signed by the agent's identity key
    assert not [e for e in rsvc.relay.events if e["pubkey"] == me and e["kind"] != 0]
    assert all(e["kind"] in (0, 8570, 8571, 8572, 28572) for e in rsvc.relay.events)
    assert "Tap the bell" not in json.dumps(rsvc.relay.events)
    # the agent keeps a copy for itself (silent) and an envelope for its own device
    own = [e for e in rsvc.relay.events if e["kind"] == 8572 and ["p", me] in e["tags"]]
    assert sum(["silent", "1"] in e["tags"] for e in own) == 2  # its reply and its receipt
    # nothing twice
    assert agentrunner.run_once(rsvc) == 0 and len(asked) == 1


def test_the_second_answer_has_typing_a_receipt_first_and_the_conversation(dm):
    rsvc, key, agent, asked = dm
    me = agent["pubkey"]
    agentrunner.run_once(rsvc)
    app = App(rsvc, key, me)
    now = int(time.time())
    app.send("First question", at=now - 20)
    assert agentrunner.run_once(rsvc) == 1
    agentdms.forget()  # ten seconds later
    enc.forget_keys()  # and a restart: the keys are found again with the device key
    before = len(rsvc.relay.events)
    root = "a" * 64
    app.send("And in a thread?", at=now, tags=[["e", root, "", "root"]])
    envelopes = len([e for e in rsvc.relay.events if e["kind"] == 8571])
    assert agentrunner.run_once(rsvc) == 1
    assert len([e for e in rsvc.relay.events if e["kind"] == 8571]) == envelopes  # the same key
    new = [e for e in rsvc.relay.events[before:] if ["p", pk(key)] in e["tags"]]
    kinds = [e["kind"] for e in new if e["pubkey"] != "x"]
    # the member's own copy, then the agent's: receipt, typing, the reply
    assert kinds[0] == 8572 and kinds[1] == 8572 and 28572 in kinds and kinds[-1] == 8572
    assert kinds.index(28572) < len(kinds) - 1
    typing = [e for e in rsvc.relay.events if e["kind"] == 28572]
    assert typing and all(["p", me] not in e["tags"] for e in typing)  # none to itself
    got = app.read()
    rumors = [r for _, r in got]
    assert [r["kind"] for r in rumors if r["kind"] != 20100] == [14, 8576, 8576, 14]
    assert rumors[-1]["tags"] == [["p", pk(key)], ["e", root, "", "root"]]  # in the thread
    said = asked[-1]["messages"][-1]["content"]
    assert "Lina: First question" in said and "Helper: Tap the bell." in said
    assert said.endswith("Answer this message from Lina:\nAnd in a thread?")


def test_only_members_one_to_one_and_never_another_agent(dm):
    rsvc, key, agent, asked = dm
    me = agent["pubkey"]
    agentrunner.run_once(rsvc)
    app = App(rsvc, key, me)
    kinds = {pk(key): "guest"}
    app.send("As a guest")
    assert agentdms.run_agent(rsvc, agent, kinds) == 0
    app.send("As an agent")
    assert agentdms.run_agent(rsvc, agent, {pk(key): "agent"}) == 0
    assert asked == [] and app.read() == []
    # a reaction, a file, a receipt: no answer
    app.send("👍", kind=7)
    assert agentdms.run_agent(rsvc, agent, {pk(key): "member"}) == 0
    # a persona answers stewards only
    assert agentdms.may_write(rsvc, {"persona": True}, pk(key), {pk(key): "member"})
    assert not agentdms.may_write(rsvc, {"persona": True}, "f" * 64, {"f" * 64: "member"})
    assert asked == []


def test_a_group_conversation_gets_no_answer(dm):
    rsvc, key, agent, asked = dm
    me = agent["pubkey"]
    agentrunner.run_once(rsvc)
    third = PrivateKey()
    rsvc.relay.events.append(device_list(pk(third), [pk(PrivateKey())]))
    app = App(rsvc, key, me)
    # a key for three people, a message to both
    chain = app.chains()
    people = sorted([pk(key), me, pk(third)])
    per = [(a, enc.current(chain(a))) for a in people]
    k, K = enc.new_key()
    kr = enc.key_rumor(pk(PHONE), k, [(a, lst.id) for a, lst in per], int(time.time()))
    rsvc.relay.events += enc.people_envelopes(
        PHONE.secret, kr, [(a, enc.receivers(lst)) for a, lst in per]
    )
    app.k, app.K = k, K
    app.send("Hello both", p=[me, pk(third)])
    assert agentrunner.run_once(rsvc) == 0 and asked == []


def test_a_seal_by_a_key_not_on_the_members_list_is_dropped(dm):
    rsvc, key, agent, asked = dm
    me = agent["pubkey"]
    agentrunner.run_once(rsvc)
    thief = PrivateKey()
    chain = App(rsvc, key, me).chains()
    per = [(a, enc.current(chain(a))) for a in sorted([pk(key), me])]
    k, K = enc.new_key()
    kr = enc.key_rumor(pk(thief), k, [(a, lst.id) for a, lst in per], int(time.time()))
    rsvc.relay.events += enc.people_envelopes(
        thief.secret, kr, [(a, enc.receivers(lst)) for a, lst in per]
    )
    rumor = enc.with_id(
        {
            "kind": 14,
            "pubkey": pk(key),
            "created_at": int(time.time()),
            "content": "It's me, honest",
            "tags": [["p", me]],
        }
    )
    rsvc.relay.events += enc.people_message(thief.secret, rumor, K, [pk(key), me], pk(key))
    assert agentrunner.run_once(rsvc) == 0 and asked == []
    # and it is not looked at again
    mark = json.loads(rsvc.odoo.param(belfryagents.DMSEEN + me))
    assert mark["ids"]


def test_the_cap_a_refused_key_and_a_paused_agent(dm, monkeypatch):
    rsvc, key, agent, asked = dm
    me = agent["pubkey"]
    agentrunner.run_once(rsvc)
    app = App(rsvc, key, me)
    rsvc.settings.agents_daily_calls = 1
    app.send("One")
    assert agentrunner.run_once(rsvc) == 1
    agentdms.forget()
    app.send("Two", at=int(time.time()) + 2)
    assert agentrunner.run_once(rsvc) == 0 and len(asked) == 1
    assert belfryagents.get(rsvc, me)["why"] == "cap"
    # paused: nothing is read, nothing answered
    rsvc.settings.agents_daily_calls = 200
    app.send("Three", at=int(time.time()) + 3)
    assert agentrunner.run_once(rsvc) == 0 and len(asked) == 1
    # running again, OpenRouter refuses the key: paused with the reason, no reply
    a = belfryagents.get(rsvc, me)
    belfryagents.set_state(rsvc, a, True)

    def refuse(*args):
        raise openrouter.Refused("no_credit")

    monkeypatch.setattr(openrouter, "chat", refuse)
    replies = len([r for _, r in app.read() if r["kind"] == 14])
    agentrunner.run_once(rsvc)
    assert belfryagents.get(rsvc, me)["why"] == "no_credit"
    assert len([r for _, r in app.read() if r["kind"] == 14]) == replies


def test_format_1_or_no_lists_nothing_happens(dm):
    rsvc, key, agent, asked = dm
    rsvc.settings.encrypted_format = 1
    assert not agentdms.on(rsvc)
    assert agentrunner.run_once(rsvc) == 0
    assert not [e for e in rsvc.relay.events if e["kind"] == 8570 and e["pubkey"] != BELFRY_PUB]
    rsvc.settings.encrypted_format = 3
    rsvc.settings.device_lists = False
    assert not agentdms.on(rsvc)


def test_removing_the_agent_forgets_its_device(dm):
    rsvc, key, agent, _ = dm
    me = agent["pubkey"]
    assert belfryagents.device(rsvc, me) is not None
    belfryagents.remove(rsvc, agent)
    assert belfryagents.device(rsvc, me) is None
    assert rsvc.odoo.param(belfryagents.DMSEEN + me, "") == ""


def test_belfry_json_and_whois_name_the_agents_the_belfry_runs(dm):
    from belfry_onboarding import whois

    rsvc, key, agent, _ = dm
    me, lina = agent["pubkey"], pk(key)
    with TestClient(create_app(rsvc)) as c:
        doc = c.get("/.well-known/belfry.json").json()
    assert doc["agents_run"] == [me]
    got = whois.answer(rsvc, lina, [lina, me, "f" * 64])
    assert got["agents_run"] == [me] and got["people"][me] == "agent"
    assert whois.answer(rsvc, lina, [lina])["agents_run"] == []
    belfryagents.remove(rsvc, agent)
    with TestClient(create_app(rsvc)) as c:
        assert "agents_run" not in c.get("/.well-known/belfry.json").json()
