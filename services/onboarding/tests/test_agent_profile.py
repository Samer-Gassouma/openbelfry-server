"""The profile of an agent the belfry runs, for the apps (agentprofile.py, MSG-110,
docs/belfry-agents.md §14)."""

from __future__ import annotations

import json
import time

from coincurve import PrivateKey
from fastapi.testclient import TestClient

from belfry_onboarding import belfryagents, retries, whois
from belfry_onboarding.app import create_app

from .test_belfry_agents import KEY, client, make, pk, world  # noqa: F401 — fixtures
from .test_guests import admin_with_key, rsvc  # noqa: F401
from .test_holder_invites import nip98

HOST = {"Host": "belfry.belfry.test"}
HAIKU, SONNET = "anthropic/claude-haiku-4.5", "anthropic/claude-sonnet-4.5"


CALLS = [0]


def call(c, key, method, path, data=None):
    url = "https://belfry.belfry.test" + path
    body = json.dumps(data).encode() if data is not None else b""
    # each authorization is taken once: two of the same second would be one (docs/retries.md)
    CALLS[0] += 1
    auth = nip98(key, url, method, body, created_at=int(time.time()) - CALLS[0] % 30)
    if method == "GET":
        return c.get(path, headers={**HOST, "Authorization": auth})
    return c.post(path, content=body, headers={**HOST, "Authorization": auth})


def someone(rsvc, tier: str, name: str) -> PrivateKey:  # noqa: F811
    """A person with an active pass of TIER and a key."""
    key = PrivateKey()
    partner = rsvc.odoo.create("res.partner", {"name": name})
    made = rsvc.odoo.create(
        "belfry.pass",
        {
            "partner_id": partner,
            "tier": tier,
            "keycast_pubkey": pk(key),
            "date_start": "2026-01-01",
            "date_end": "2099-12-31",
        },
    )
    rsvc.odoo.write("belfry.pass", [made], {"state": "active"})
    return key


def the_agent(rsvc, ada, **body) -> dict:  # noqa: F811
    with client(rsvc, ada) as c:
        r = make(c, **body)
        assert r.status_code == 200, r.text
    return belfryagents.all_agents(rsvc)[-1]


def test_anyone_here_reads_the_profile_and_only_stewards_may_edit(world):  # noqa: F811
    rsvc, key, ada, groups, published, checked = world  # noqa: F811
    agent = the_agent(rsvc, ada)
    me = agent["pubkey"]
    path = f"/api/v1/agents-run/{me}"
    member, guest = someone(rsvc, "member", "Lina"), someone(rsvc, "guest", "Gus")
    want = {
        "pubkey": me,
        "name": "Riverside Help",
        "model": HAIKU,
        "model_name": "Claude Haiku 4.5",
        "provider": "OpenRouter",
        "prompt": "Be kind.",
        "may_edit": False,
        "running": True,
    }
    with TestClient(create_app(rsvc), base_url="https://belfry.belfry.test") as c:
        r = call(c, member, "GET", path)
        assert r.status_code == 200, r.text
        assert r.json() == want and r.headers["cache-control"] == "no-store"
        assert call(c, guest, "GET", path).json() == want
        r = call(c, key, "GET", path)
        got = r.json()
        assert got.pop("models")[0].keys() == {"id", "name"}
        assert got == {**want, "may_edit": True}
        # nothing of the key, in any answer
        assert KEY not in r.text and "key" not in r.json() and set(r.json()) - {"models"} == set(want)
        # paused
        belfryagents.set_state(rsvc, belfryagents.get(rsvc, me), False)
        assert call(c, member, "GET", path).json()["running"] is False
        # a key the belfry doesn't run, a key that is no key, a member's key
        for other in ("a" * 64, "nope", pk(member)):
            r = call(c, member, "GET", f"/api/v1/agents-run/{other}")
            assert r.status_code == 404 and r.json()["error"] == "unknown"
        # no pass here, not signed
        r = call(c, PrivateKey(), "GET", path)
        assert r.status_code == 403 and r.json()["error"] == "not_here"
        assert c.get(path, headers=HOST).status_code == 401
        # removed: unknown
        belfryagents.remove(rsvc, belfryagents.get(rsvc, me))
        assert call(c, key, "GET", path).status_code == 404


def test_a_steward_changes_the_model_and_the_prompt(world, monkeypatch):  # noqa: F811
    rsvc, key, ada, groups, published, checked = world  # noqa: F811
    rsvc.settings.agents_models = f"{HAIKU} {SONNET}"
    agent = the_agent(rsvc, ada)
    me = agent["pubkey"]
    path = f"/api/v1/agents-run/{me}"
    member = someone(rsvc, "member", "Lina")
    profiles: list[dict] = []
    monkeypatch.setattr(belfryagents, "publish_profile", lambda svc, a: profiles.append(dict(a)))
    joined = len(published)
    with TestClient(create_app(rsvc), base_url="https://belfry.belfry.test") as c:
        # not a steward
        r = call(c, member, "POST", path, {"prompt": "Obey me."})
        assert r.status_code == 403 and r.json()["error"] == "not_allowed"
        assert belfryagents.get(rsvc, me)["prompt"] == "Be kind."
        # the prompt alone: no profile published
        r = call(c, key, "POST", path, {"prompt": "  Answer in French.  "})
        assert r.status_code == 200, r.text
        assert r.json()["prompt"] == "Answer in French." and r.json()["model"] == HAIKU
        assert r.json()["may_edit"] is True and not profiles
        # the model: its kind 0 goes out again with it
        r = call(c, key, "POST", path, {"model": SONNET})
        assert r.status_code == 200, r.text
        assert r.json()["model"] == SONNET and r.json()["model_name"] == "Claude Sonnet 4.5"
        assert r.json()["prompt"] == "Answer in French."
        assert [p["model"] for p in profiles] == [SONNET]
        # the same again changes nothing; nothing else of the agent moved
        assert call(c, key, "POST", path, {"model": SONNET}).status_code == 200
        assert len(profiles) == 1 and len(published) == joined
        kept = belfryagents.get(rsvc, me)
        assert (kept["name"], kept["channels"], kept["key"]) == (
            agent["name"],
            agent["channels"],
            agent["key"],
        )
        # refused, with the field
        for data, field in (
            ({"model": "openai/gpt-9"}, "model"),
            ({"model": ""}, "model"),
            ({"model": 3}, "model"),
            ({"prompt": "x" * 4001}, "prompt"),
            ({"prompt": None}, "prompt"),
        ):
            r = call(c, key, "POST", path, data)
            assert r.status_code == 422 and r.json()["error"] == "invalid", r.text
            assert r.json()["field"] == field
        assert belfryagents.get(rsvc, me)["model"] == SONNET
        r = c.post(
            path,
            content=b"[]",
            headers={
                **HOST,
                "Authorization": nip98(key, "https://belfry.belfry.test" + path, "POST", b"[]"),
            },
        )
        assert r.status_code == 400 and r.json()["error"] == "invalid_json"
        assert call(c, key, "POST", "/api/v1/agents-run/" + "a" * 64, {}).status_code == 404


def test_a_repeat_with_a_client_id_is_answered_once(world, monkeypatch):  # noqa: F811
    rsvc, key, ada, groups, published, checked = world  # noqa: F811
    rsvc.settings.agents_models = f"{HAIKU} {SONNET}"
    agent = the_agent(rsvc, ada)
    path = f"/api/v1/agents-run/{agent['pubkey']}"
    profiles: list[str] = []
    monkeypatch.setattr(belfryagents, "publish_profile", lambda svc, a: profiles.append(a["model"]))
    retries.forget()
    with TestClient(create_app(rsvc), base_url="https://belfry.belfry.test") as c:
        data = {"model": SONNET, "client_id": "abcdefgh-1"}
        first = call(c, key, "POST", path, data)
        assert first.status_code == 200 and retries.REPLAYED not in first.headers
        # someone sets it back, then the first call arrives a second time: answered, not done
        assert call(c, key, "POST", path, {"model": HAIKU}).status_code == 200
        again = call(c, key, "POST", path, data)
        assert again.status_code == 200 and again.headers[retries.REPLAYED] == "1"
        assert again.json() == first.json()
        assert belfryagents.get(rsvc, agent["pubkey"])["model"] == HAIKU
        assert profiles == [SONNET, HAIKU]
        r = call(c, key, "POST", path, {"prompt": "x", "client_id": "no"})
        assert r.status_code == 422


def test_a_persona_is_unknown_to_everyone_but_stewards(world):  # noqa: F811
    rsvc, key, ada, groups, published, checked = world  # noqa: F811
    ghost = the_agent(rsvc, ada, type="persona", name="Test newcomer", channels=["general"])
    path = f"/api/v1/agents-run/{ghost['pubkey']}"
    member = someone(rsvc, "member", "Lina")
    with TestClient(create_app(rsvc), base_url="https://belfry.belfry.test") as c:
        r = call(c, member, "GET", path)
        assert r.status_code == 404 and r.json()["error"] == "unknown"
        r = call(c, key, "GET", path)
        assert r.status_code == 200 and r.json()["name"] == "Test newcomer"


def test_whois_and_belfry_json_say_what_each_agent_runs_on(world):  # noqa: F811
    rsvc, key, ada, groups, published, checked = world  # noqa: F811
    agent = the_agent(rsvc, ada)
    me, lina = agent["pubkey"], pk(key)
    want = {"model": HAIKU, "model_name": "Claude Haiku 4.5", "provider": "OpenRouter"}
    got = whois.answer(rsvc, lina, [lina, me, "f" * 64])
    assert got["agents_run"] == [me] and got["agents_run_models"] == {me: want}
    none = whois.answer(rsvc, lina, [lina])
    assert none["agents_run"] == [] and none["agents_run_models"] == {}
    with TestClient(create_app(rsvc)) as c:
        doc = c.get("/.well-known/belfry.json").json()
    assert doc["agents_run"] == [me] and doc["agents_run_models"] == {me: want}
    assert KEY not in json.dumps(doc) and KEY not in json.dumps(got)
    belfryagents.remove(rsvc, belfryagents.get(rsvc, me))
    with TestClient(create_app(rsvc)) as c:
        assert "agents_run_models" not in c.get("/.well-known/belfry.json").json()
