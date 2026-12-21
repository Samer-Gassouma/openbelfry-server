"""Client IP behind trusted proxies (clientip.py) and the per-IP code limit that relies on it."""

from __future__ import annotations

import itertools
import json
import time
from types import SimpleNamespace

import pytest
from coincurve import PrivateKey
from fastapi.testclient import TestClient

from belfry_onboarding import applyverified, clientip
from belfry_onboarding.app import create_app

from .test_applyverified import WHY, belfry  # noqa: F401 — fixtures
from .test_guestapply import agreement, groups  # noqa: F401 — fixtures
from .test_guests import published, rsvc  # noqa: F401 — fixtures
from .test_holder_invites import nip98
from .test_roles import API, world  # noqa: F401 — fixtures

_tick = itertools.count(1)


def _req(peer: str, xff: str | None = None, trusted: str | None = None, settings=None):
    headers = {} if xff is None else {"x-forwarded-for": xff}
    req = SimpleNamespace(
        client=SimpleNamespace(host=peer),
        headers=headers,
        app=SimpleNamespace(state=SimpleNamespace(services=None)),
    )
    if trusted is not None:
        settings = SimpleNamespace(trusted_proxies=trusted)
    if settings is not None:
        req.app.state.services = SimpleNamespace(settings=settings)
    return req


def _ip(peer: str, xff: str | None = None, trusted: str | None = None) -> str:
    return clientip.client_ip(_req(peer, xff, trusted))


@pytest.fixture(autouse=True)
def fresh_limits():
    applyverified.PER_IP._seen.clear()
    yield
    applyverified.PER_IP._seen.clear()


def test_untrusted_peer_ignores_spoofed_forwarded_for():
    assert _ip("203.0.113.9", "198.51.100.1", trusted="127.0.0.0/8") == "203.0.113.9"
    assert _ip("203.0.113.9", "198.51.100.1, 203.0.113.9", "") == "203.0.113.9"


def test_trusted_peer_uses_forwarded_client():
    assert _ip("127.0.0.1", "198.51.100.7", trusted="127.0.0.0/8") == "198.51.100.7"
    # Spaces around the comma and a client-supplied left entry are not the client
    xff = "203.0.113.50, 198.51.100.7, 127.0.0.1"
    assert _ip("172.18.0.2", xff, trusted="172.16.0.0/12,127.0.0.0/8") == "198.51.100.7"


def test_multi_hop_chain_skips_trusted_proxies_from_the_right():
    trusted = "127.0.0.0/8,172.16.0.0/12,10.0.0.0/8"
    assert _ip("172.18.0.2", "198.51.100.7, 10.0.0.4, 172.18.0.9", trusted) == "198.51.100.7"
    # only trusted hops: fall back to the peer
    assert _ip("172.18.0.2", "10.0.0.4, 127.0.0.1", trusted) == "172.18.0.2"


def test_garbage_and_missing_header_fall_back_to_peer():
    trusted = "127.0.0.0/8"
    assert _ip("127.0.0.1", None, trusted) == "127.0.0.1"
    assert _ip("127.0.0.1", "", trusted) == "127.0.0.1"
    assert _ip("127.0.0.1", "not-an-ip", trusted) == "127.0.0.1"
    assert _ip("127.0.0.1", "198.51.100.7, garbage", trusted) == "127.0.0.1"
    assert _ip("127.0.0.1", "198.51.100.7,", trusted) == "127.0.0.1"


def test_ipv6_and_cidr_matching():
    trusted = "::1,2001:db8:1::/48"
    assert _ip("::1", "2001:db8:2::5", trusted) == "2001:db8:2::5"
    assert _ip("2001:db8:1::2", "2001:db8:2::5", trusted) == "2001:db8:2::5"
    assert _ip("2001:db8:2::9", "2001:db8:2::5", trusted) == "2001:db8:2::9"
    # IPv4 mapped to IPv6 matches the IPv4 CIDR
    assert _ip("::ffff:127.0.0.1", "198.51.100.7, 127.0.0.1", "127.0.0.0/8") == "198.51.100.7"


def test_settings_trusted_proxies_is_used(world, monkeypatch):  # noqa: F811
    rsvc = world[0]
    req = _req("203.0.113.5", "198.51.100.4", settings=rsvc.settings)
    assert clientip.client_ip(req) == "203.0.113.5"  # default: not a trusted proxy
    monkeypatch.setattr(rsvc.settings, "trusted_proxies", "203.0.113.0/24")
    assert clientip.client_ip(req) == "198.51.100.4"


def _call_with_xff(c, key, path, data, xff):
    at = int(time.time()) - 50 + next(_tick) % 50
    body = json.dumps(data).encode()
    headers = {
        "Host": "belfry.belfry.test",
        "Authorization": nip98(key, API + path, "POST", body, created_at=at),
        "Content-Type": "application/json",
        "X-Forwarded-For": xff,
    }
    return c.post("/api/v1" + path, content=body, headers=headers)


def test_applyverified_limit_keyed_by_real_client_and_spoofed_header_cannot_dodge(
    belfry, monkeypatch
):  # noqa: F811
    rsvc, _k, _ada, rule, _g = belfry
    monkeypatch.setattr(applyverified, "PER_IP", applyverified.Limiter(2, 3600))
    monkeypatch.setattr(rsvc.settings, "trusted_proxies", "127.0.0.0/8")
    # untrusted direct peer (203.0.113.9): rotating X-Forwarded-For does not reset the budget
    with TestClient(create_app(rsvc), client=("203.0.113.9", 5000)) as c:
        for n in range(2):
            body = {"email": f"n{n}@example.org", "motivation": WHY, "agreed": [rule]}
            r = _call_with_xff(c, PrivateKey(), "/apply/start", body, f"198.51.100.{n + 1}")
            assert r.status_code == 202, r.text
        r = _call_with_xff(
            c, PrivateKey(), "/login/start", {"email": "x@example.org"}, "198.51.100.99"
        )
        assert r.status_code == 429 and r.json()["error"] == "too_many"
    # trusted proxy (127.0.0.1): the limit follows the client address in X-Forwarded-For
    with TestClient(create_app(rsvc), client=("127.0.0.1", 5000)) as c:
        bodies = [
            {"email": f"m{n}@example.org", "motivation": WHY, "agreed": [rule]} for n in range(3)
        ]
        assert (
            _call_with_xff(c, PrivateKey(), "/apply/start", bodies[0], "198.51.100.1").status_code
            == 202
        )
        assert (
            _call_with_xff(c, PrivateKey(), "/apply/start", bodies[1], "198.51.100.1").status_code
            == 202
        )
        r = _call_with_xff(c, PrivateKey(), "/apply/start", bodies[2], "198.51.100.1")
        assert r.status_code == 429 and r.json()["error"] == "too_many"
        # another real client behind the same proxy still has its own budget
        r = _call_with_xff(c, PrivateKey(), "/apply/start", bodies[2], "198.51.100.2")
        assert r.status_code == 202, r.text
