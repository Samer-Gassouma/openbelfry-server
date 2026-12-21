"""Already signed in to belfry.<domain>: /me/login goes on instead of asking again."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from belfry_onboarding import console, mypass
from belfry_onboarding.app import create_app

CONSOLE = {"Host": "belfry.belfry.test"}


@pytest.fixture
def belfry(services):
    s = services.settings
    s.pass_signin = "belfry"
    s.pass_page_oidc_client_secret = "pass-secret"
    s.pass_page_secret = "p" * 32
    s.site_url = "https://belfry.test"
    s.public_url = "https://pass.belfry.test"
    s.console_url = "https://belfry.belfry.test"
    s.community_name = "Example Commons"
    return services


@pytest.fixture
def web(belfry):
    with TestClient(create_app(belfry), base_url="https://belfry.belfry.test") as c:
        yield c


def signed_in_cookie(svc, partner: int) -> str:
    return mypass._sign(svc, {"kind": "console", "partner": partner, "csrf": "c" * 16}, 3600)


def test_signed_in_login_goes_to_the_safe_target(web, belfry, odoo):
    partner = odoo.add("res.partner", name="Alice", email="alice@example.org")
    odoo.add("belfry.pass", partner_id=partner, tier="week", state="active")
    web.cookies.set(console.COOKIE, signed_in_cookie(belfry, partner))

    r = web.get("/me/login", headers=CONSOLE, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/"

    web.cookies.set("belfry_pass_next", "/me/console?to=%2Fmembers")
    r = web.get("/me/login", headers=CONSOLE, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/members"
    assert 'data-base="/me/login"' not in r.text

    # another host's target is never followed
    web.cookies.set("belfry_pass_next", "/me/console?to=%2F%2Fevil.example%2Fx")
    r = web.get("/me/login", headers=CONSOLE, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/"


def test_anonymous_or_invalid_session_still_sees_the_form(web, belfry, odoo):
    partner = odoo.add("res.partner", name="Alice", email="alice@example.org")
    r = web.get("/me/login", headers=CONSOLE, follow_redirects=False)
    assert r.status_code == 200 and 'data-base="/me/login"' in r.text

    web.cookies.set(console.COOKIE, "not-a-session")
    r = web.get("/me/login", headers=CONSOLE, follow_redirects=False)
    assert r.status_code == 200 and 'data-base="/me/login"' in r.text

    web.cookies.set(console.COOKIE, signed_in_cookie(belfry, partner))
    web.cookies.set("belfry_pass_next", "/me/console?to=%2Fmembers")
    r = web.get("/me/login", headers={"Host": "pass.belfry.test"}, follow_redirects=False)
    assert r.status_code == 302  # the pass host's own behaviour is unchanged
