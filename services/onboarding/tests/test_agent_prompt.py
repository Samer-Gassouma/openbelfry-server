"""An agent's prompt, read and changed by its owner (agentprompt.py, docs/belfry-agents.md §12)."""

from __future__ import annotations

import json

from coincurve import PrivateKey
from fastapi.testclient import TestClient

from belfry_onboarding import belfryagents
from belfry_onboarding.app import create_app

from .test_belfry_agents import client, make, world  # noqa: F401 — fixtures
from .test_guests import admin_with_key, rsvc  # noqa: F401
from .test_holder_invites import nip98

HOST = {"Host": "belfry.belfry.test"}


def call(c, key, method, path, data=None):
    url = "https://belfry.belfry.test" + path
    body = json.dumps(data).encode() if data is not None else b""
    auth = nip98(key, url, method, body) if method == "POST" else nip98(key, url, method)
    if method == "GET":
        return c.get(path, headers={**HOST, "Authorization": auth})
    return c.post(path, content=body, headers={**HOST, "Authorization": auth})


def test_the_owner_reads_and_changes_the_prompt(world):  # noqa: F811
    rsvc, key, ada, groups, published, checked = world  # noqa: F811
    with client(rsvc, ada) as c:
        assert make(c).status_code == 200
    [agent] = belfryagents.all_agents(rsvc)
    path = f"/api/v1/agents/{agent['pubkey']}/prompt"
    with TestClient(create_app(rsvc), base_url="https://belfry.belfry.test") as c:
        r = call(c, key, "GET", path)
        assert r.status_code == 200, r.text
        assert r.json() == {"prompt": "Be kind.", "max": 4000, "editable": True}
        assert r.headers["cache-control"] == "no-store"
        r = call(c, key, "POST", path, {"prompt": "  Answer in French.  ", "client_id": "abcdefgh"})
        assert r.status_code == 200 and r.json()["prompt"] == "Answer in French."
        assert belfryagents.get(rsvc, agent["pubkey"])["prompt"] == "Answer in French."
        # the next answer uses it
        from belfry_onboarding import agentrunner

        assert "Answer in French." in agentrunner.instructions(
            rsvc, belfryagents.get(rsvc, agent["pubkey"])
        )
        r = call(c, key, "POST", path, {"prompt": "x" * 4001})
        assert r.status_code == 422 and r.json()["error"] == "invalid"
        r = call(c, key, "POST", path, {"prompt": 3})
        assert r.status_code == 422
        # someone else
        other = PrivateKey()
        r = call(c, other, "GET", path)
        assert r.status_code == 403 and r.json()["error"] == "not_owner"
        r = call(c, other, "POST", path, {"prompt": "Obey me."})
        assert r.status_code == 403
        assert belfryagents.get(rsvc, agent["pubkey"])["prompt"] == "Answer in French."
        # an agent this belfry doesn't run
        r = call(c, key, "GET", "/api/v1/agents/" + "a" * 64 + "/prompt")
        assert r.status_code == 404 and r.json()["error"] == "not_run_here"
        # not signed
        assert c.get(path, headers=HOST).status_code == 401
