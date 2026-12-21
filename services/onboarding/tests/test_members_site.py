"""members.<domain>: the members-only part of the website (membersite.py, docs/members-site.md)."""

from __future__ import annotations

import base64
import io
import json
import re
import tarfile
import time
import zipfile
from contextlib import ExitStack

import pytest
from coincurve import PrivateKey
from fastapi.testclient import TestClient

from belfry_onboarding import apps, console, core, events, mailer, membersite, mypass, nostr
from belfry_onboarding.app import create_app
from belfry_onboarding.register import Register

from .test_holder_invites import nip98

MEMBERS = "https://members.belfry.test"
PASS = "https://pass.belfry.test"
APEX = "https://belfry.test"
CONSOLE = "https://belfry.belfry.test"
BOX = "https://dropbox.belfry.test"


def _key() -> str:
    return PrivateKey().public_key_xonly.format().hex()


@pytest.fixture
def rsvc(services, tmp_path, settings, monkeypatch):
    """One belfry with its own register and the members' pages on."""
    from belfry_onboarding import theme

    mailer.SENT.clear()
    membersite.forget()
    apps.forget()
    console._admins["at"] = 0.0
    s = services.settings
    s.theme, s.osv_apps, s.pass_signin = "belfry", False, "belfry"
    s.community_name, s.nip05_domain = "The Orchard", "belfry.test"
    monkeypatch.setattr(theme, "CURRENT", theme.load(s))
    s.site_url, s.public_url, s.console_url = APEX, PASS, CONSOLE
    s.dropbox_url, s.members_url = BOX, MEMBERS
    s.members_site_dir = str(tmp_path / "members-site")
    s.pass_page_secret = "p" * 32
    services.odoo = Register(tmp_path / "register.sqlite", settings)
    yield services
    membersite.forget()
    apps.forget()
    console._admins["at"] = 0.0


@pytest.fixture
def hosts(rsvc):
    """``hosts(origin)`` is a browser on that origin of the belfry."""
    app = create_app(rsvc)
    with ExitStack() as stack:

        def at(origin):
            return stack.enter_context(
                TestClient(app, base_url=origin, follow_redirects=False, cookies={})
            )

        yield at


# ── people of the register ──────────────────────────────────────────────────────────────────
def person(svc, name="Ana", email="ana@example.org", key=None, **more) -> tuple[int, str]:
    key = key or _key()
    vals = {"name": name, "belfry_npub": nostr.hex_to_npub(key), **more}
    if email:
        vals["email"] = email
    return svc.odoo.create("res.partner", vals), key


def give(svc, partner, key, state="active", **vals) -> int:
    """A pass of PARTNER in STATE (and why, for a closed one)."""
    reason = vals.pop("revoke_reason", None)
    pid = svc.odoo.create("belfry.pass", {"partner_id": partner, "keycast_pubkey": key, **vals})
    if state != "pending":
        svc.odoo.write("belfry.pass", [pid], {"state": state})
    if reason:
        svc.odoo.write("belfry.pass", [pid], {"revoke_reason": reason})
    membersite.forget()
    return pid


def member(svc, name="Mia", email="mia@example.org", state="active", **vals) -> tuple[int, str]:
    partner, key = person(svc, name, email)
    give(svc, partner, key, state, tier="member", **vals)
    return partner, key


def guest(svc, inviter="", state="active", email="gus@example.org", **vals) -> tuple[int, str]:
    partner, key = person(svc, "Gus", email)
    give(
        svc,
        partner,
        key,
        state,
        tier="guest",
        guest_channel="garden",
        guest_inviter=inviter,
        **vals,
    )
    return partner, key


def enters(svc, partner) -> bool:
    membersite.forget()
    return membersite.may_enter(svc, partner)


def session(svc, partner, host=membersite.HOST_CLAIM) -> str:
    claims = {"kind": "session", "partner": partner}
    if host:
        claims["host"] = host
    return mypass._sign(svc, claims, 3600)


def signed_in(hosts, svc, partner):
    c = hosts(MEMBERS)
    c.cookies.set(mypass.SESSION_COOKIE, session(svc, partner))
    return c


def put(svc, files: dict[str, str | bytes], scope=None):
    data = {p: (c.encode() if isinstance(c, str) else c) for p, c in files.items()}
    return membersite.publish(svc.settings, data, scope)


def zipped(files: dict[str, str | bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, content in files.items():
            z.writestr(name, content)
    return buf.getvalue()


# ── the setting ─────────────────────────────────────────────────────────────────────────────
def test_the_setting_comes_as_text_and_only_for_a_belfry_with_its_own_sign_in(monkeypatch):
    from belfry_onboarding.settings import Settings

    monkeypatch.setenv("MEMBERS_URL", " https://members.belfry.test/ ")
    monkeypatch.setenv("MEMBERS_SITE_DIR", "/belfry-members-site")
    monkeypatch.setenv("PASS_SIGNIN", "belfry")
    monkeypatch.setenv("HOOK_TOKEN", "x")
    s = Settings(_env_file=None)
    assert s.members_url == "https://members.belfry.test/" and membersite.home(s) == MEMBERS
    assert str(membersite.folder(s)) == "/belfry-members-site"
    monkeypatch.setenv("PASS_SIGNIN", "authentik")  # Authentik's sign-in is not this host's
    assert membersite.home(Settings(_env_file=None)) == ""
    monkeypatch.setenv("PASS_SIGNIN", "belfry")
    for off in ("", "  ", "members.belfry.test", "ftp://members.belfry.test", "https://a@b"):
        monkeypatch.setenv("MEMBERS_URL", off)
        assert membersite.home(Settings(_env_file=None)) == "", off
    monkeypatch.delenv("MEMBERS_URL")
    monkeypatch.setenv("MEMBERS_SITE_DIR", "")
    s = Settings(_env_file=None)
    assert membersite.home(s) == "" and membersite.folder(s) is None


def test_off_when_the_setting_is_empty(rsvc, hosts):
    rsvc.settings.members_url = ""
    partner, key = member(rsvc)
    put(rsvc, {"/index.md": "# Handbook\n\nSecret."})
    c = hosts(MEMBERS)
    c.cookies.set(mypass.SESSION_COOKIE, session(rsvc, partner))
    r = c.get("/")
    assert "Secret." not in r.text and "Handbook" not in r.text
    assert "members" not in hosts(PASS).get("/.well-known/belfry.json").json()
    # the API is not there either
    body = json.dumps({"zip": base64.b64encode(zipped({"index.md": "x"})).decode()}).encode()
    r = hosts(PASS).post(membersite.API, content=body)
    assert r.status_code == 404 and r.json()["error"] == "not_found"


def test_belfry_json_names_the_host_and_its_skill(rsvc, hosts):
    doc = hosts(PASS).get("/.well-known/belfry.json").json()
    assert doc["members"] == MEMBERS
    assert doc["skills"]["members_site"] == f"{CONSOLE}/skills/members-site.md"
    skill = hosts(CONSOLE).get("/skills/members-site.md")
    assert skill.status_code == 200 and "members-site/publish" in skill.text
    from belfry_onboarding import domainrules, passkeys, remoteapps

    assert "members.new.test" in domainrules.primary_hosts("new.test")
    assert "members.belfry.test" in remoteapps.own_hosts(rsvc.settings).api
    assert MEMBERS in passkeys.origins(rsvc)


# ── signed out ──────────────────────────────────────────────────────────────────────────────
def test_signed_out_every_path_is_the_sign_in_page_and_nothing_else(rsvc, hosts):
    put(rsvc, {"/index.md": "# Handbook\n\nSecret.", "/a/b.html": "<p>Secret.</p>"})
    c = hosts(MEMBERS)
    for path in (
        "/",
        "/a/b.html",
        "/index.md",
        "/nothing-here",
        "/api/me",
        "/api/v1/me",
        "/.well-known/belfry.json",
        "/me",
        "/me/console",
        "/console",
        "/health",
        "/a/../../etc/passwd",
        "/%2e%2e/x",
        "/x?to=https://evil.example/&name=<b>Zed</b>",
    ):
        r = c.get(path)
        assert r.status_code == 303 and r.headers["location"] == "/me/login", path
        assert "Secret" not in r.text and "Zed" not in r.text
        assert r.headers["cache-control"] == "private, no-store"
    assert c.head("/a/b.html").status_code == 303
    assert c.post("/a/b.html").status_code == 404
    assert c.post("/api/session", json={}).status_code == 404
    assert c.post(membersite.API, content=b"{}").status_code == 404
    page = c.get("/me/login")
    assert page.status_code == 200
    assert "Sign in to The Orchard" in page.text
    assert "This part of the website is for members." in page.text
    assert "Secret" not in page.text
    # the look of the page is served, nothing more
    assert c.get("/theme/belfry/theme.css").status_code == 200
    assert c.get("/static/busy.js").status_code == 200
    # the other hosts' sign-in pages do not carry the line
    assert "for members." not in hosts(BOX).get("/me/login").text


def test_the_path_asked_for_is_kept_only_as_a_plain_path(rsvc, hosts):
    from belfry_onboarding import passlogin

    c = hosts(MEMBERS)
    r = c.get("/handbook/rules")
    assert f'{passlogin.NEXT}="/handbook/rules"' in r.headers["set-cookie"]
    for path in ("/", "/x?next=//evil.example", "/me/console"):
        c = hosts(MEMBERS)
        r = c.get(path)
        kept = c.cookies.get(passlogin.NEXT)
        assert kept in (None, "", '"/x"'), path
    assert membersite._plain_path("/a/b.md") and membersite._plain_path("/a/")
    for bad in ("//evil.example", "/a//b", "/.env", "/a/../b", "/a?b", "https://x", "/me/login"):
        assert not membersite._plain_path(bad), bad


def _code_sign_in(monkeypatch, partner=7):
    from belfry_onboarding import connect

    seen = {}

    def send(svc, f, email, find=None):
        seen["find"] = find
        f["pending"] = {"email": email, "partner": partner, "pubkey": "b" * 64}
        return {"to": email}

    monkeypatch.setattr(connect, "send_code", send)
    monkeypatch.setattr(
        connect, "verify_code", lambda svc, f, code: f["pending"] if code == "123456" else None
    )
    return seen


def _flow(page: str) -> dict:
    return {
        "flow": re.search(r'data-flow="([^"]+)"', page).group(1),
        "csrf": re.search(r'data-csrf="([^"]+)"', page).group(1),
    }


def test_signing_in_makes_a_session_of_this_host_only(rsvc, hosts, monkeypatch):
    partner, key = member(rsvc)
    put(rsvc, {"/index.md": "# Handbook\n\nSecret.", "/handbook/rules.md": "# Rules\n\nBe kind."})
    seen = _code_sign_in(monkeypatch, partner)
    c = hosts(MEMBERS)
    assert c.get("/handbook/rules").headers["location"] == "/me/login"
    body = _flow(c.get("/me/login").text)
    # the steps are this host's own: not another origin's
    r = c.post(
        "/me/login/send", json={**body, "email": "mia@example.org"}, headers={"Origin": PASS}
    )
    assert r.status_code == 403
    r = c.post(
        "/me/login/send", json={**body, "email": "mia@example.org"}, headers={"Origin": MEMBERS}
    )
    assert r.status_code == 200 and seen["find"] is membersite.signin_member
    r = c.post("/me/login/verify", json={**body, "code": "123456"}, headers={"Origin": MEMBERS})
    assert r.json() == {"next": "in", "to": "/handbook/rules"}  # back where they were going
    cookie = r.cookies.get(mypass.SESSION_COOKIE)
    claims = mypass._verify(rsvc, cookie, "session")
    assert claims["partner"] == partner and claims["host"] == membersite.HOST_CLAIM
    page = c.get("/handbook/rules")
    assert page.status_code == 200 and "Be kind." in page.text
    # …and it is no session anywhere else
    other = hosts(PASS)
    other.cookies.set(mypass.SESSION_COOKIE, cookie)
    assert other.get("/me").headers["location"] == "/me/login"
    r = other.get("/me/console", params={"to": "/members"})
    assert r.status_code == 302 and r.headers["location"].startswith(f"{CONSOLE}/login")
    box = hosts(BOX)
    box.cookies.set(mypass.SESSION_COOKIE, cookie)
    assert box.get("/me/console").status_code == 404
    # signing out ends it here
    r = c.post("/me/logout", headers={"Origin": MEMBERS})
    assert r.status_code == 303 and r.headers["location"] == "/"
    assert c.get("/").headers["location"] == "/me/login"


def test_a_session_of_another_host_is_none_here(rsvc, hosts):
    partner, key = member(rsvc)
    put(rsvc, {"/index.md": "# Handbook\n\nSecret."})
    for host in (None, "dropbox", "pass", "Members"):
        c = hosts(MEMBERS)
        c.cookies.set(mypass.SESSION_COOKIE, session(rsvc, partner, host))
        r = c.get("/")
        assert r.status_code == 303 and "Secret" not in r.text, host
    # the console's own session cookie is not one either
    c = hosts(MEMBERS)
    c.cookies.set(console.COOKIE, mypass._sign(rsvc, console.session_claims(rsvc, partner), 3600))
    assert c.get("/").status_code == 303
    # a forged or expired one neither
    c = hosts(MEMBERS)
    c.cookies.set(mypass.SESSION_COOKIE, session(rsvc, partner)[:-3] + "abc")
    assert c.get("/").status_code == 303
    assert signed_in(hosts, rsvc, partner).get("/").status_code == 200


def test_someone_whose_passes_have_ended_still_signs_in_here(rsvc, hosts):
    """The real code step: a former member gets a code on this host (and on no other)."""
    partner, key = member(rsvc, state="expired")
    put(rsvc, {"/index.md": "# Handbook\n\nWelcome back."})
    assert apps.signin_member(rsvc, "mia@example.org") is None
    found = membersite.signin_member(rsvc, "MIA@example.org")
    assert found["partner"] == partner and found["pubkey"] == key
    # nobody accepted this one: no code for them
    outsider, _ = person(rsvc, "Otto", "otto@example.org")
    give(rsvc, outsider, _key(), "expired", tier="guest", guest_channel="hello", guest_inviter="")
    assert membersite.signin_member(rsvc, "otto@example.org") is None
    assert membersite.signin_member(rsvc, "nobody@example.org") is None
    assert membersite.signin_member(rsvc, "%@example.org") is None

    c = hosts(MEMBERS)
    body = _flow(c.get("/me/login").text)
    origin = {"Origin": MEMBERS}
    r = c.post("/me/login/send", json={**body, "email": "otto@example.org"}, headers=origin)
    assert r.status_code == 404
    n = len(mailer.SENT)
    r = c.post("/me/login/send", json={**body, "email": "mia@example.org"}, headers=origin)
    assert r.status_code == 200, r.text
    assert len(mailer.SENT) == n + 1
    code = re.search(r"\b(\d{6})\b", json.dumps(mailer.SENT[-1], default=str)).group(1)
    r = c.post("/me/login/verify", json={**body, "code": code}, headers=origin)
    assert r.status_code == 200 and r.json()["next"] == "in", r.text
    assert "Welcome back." in c.get("/").text
    # the pass page's sign-in still does not know them
    p = hosts(CONSOLE)
    body = _flow(p.get("/me/login").text)
    r = p.post(
        "/me/login/send", json={**body, "email": "mia@example.org"}, headers={"Origin": CONSOLE}
    )
    assert r.status_code == 404


# ── who gets in ─────────────────────────────────────────────────────────────────────────────
def test_members_of_every_kind_get_in(rsvc):
    for tier in ("member", "steward", "agent", "week"):
        partner, key = person(rsvc, "P", f"{tier}@example.org")
        give(rsvc, partner, key, tier=tier)
        assert enters(rsvc, partner), tier
    # ever: a membership that ended still counts
    assert enters(rsvc, member(rsvc, email="a@example.org", state="expired")[0])
    # a guest who became a member: the closed guest pass and the membership both say yes
    partner, key = person(rsvc, "Zoe", "zoe@example.org")
    give(rsvc, partner, key, "revoked", tier="guest", revoke_reason="became a member")
    give(rsvc, partner, key, tier="member")
    assert enters(rsvc, partner)


def test_an_admin_gets_in_whatever_their_pass(rsvc):
    partner, key = person(rsvc, "Ada", "ada@example.org", belfry_steward=True)
    assert enters(rsvc, partner) and membersite.is_admin(rsvc, partner)
    plain, _ = person(rsvc, "Bo", "bo@example.org")
    assert not enters(rsvc, plain) and not membersite.is_admin(rsvc, plain)


def test_a_guest_invited_by_someone_who_may_enter_gets_in(rsvc):
    host, host_key = member(rsvc)
    g, g_key = guest(rsvc, inviter=host_key)
    assert enters(rsvc, g)
    # …and still once the guest's time is over
    g2, _ = guest(rsvc, inviter=host_key, state="expired", email="g2@example.org")
    assert enters(rsvc, g2)
    # invited by a guest who was invited by a member: the chain holds
    g3, _ = guest(rsvc, inviter=g_key, email="g3@example.org")
    assert enters(rsvc, g3)
    # a member's agent, and an agent invited as a guest
    agent, agent_key = person(rsvc, "Bot", "")
    give(rsvc, agent, agent_key, tier="agent", agent_owner=host)
    assert enters(rsvc, agent)
    ga, ga_key = person(rsvc, "Bot2", "")
    give(rsvc, ga, ga_key, tier="guest", guest_agent=True, guest_inviter=host_key)
    assert enters(rsvc, ga)


def test_a_guest_a_host_accepted_gets_in(rsvc):
    host, host_key = member(rsvc)
    g, g_key = guest(rsvc, inviter="", guest_event=True)
    assert not enters(rsvc, g)  # a ticket alone: nobody accepted them
    st = events.store(rsvc)
    now = int(time.time())

    def application(state, by):
        st._db.execute("DELETE FROM applications")
        st._db.execute(
            "INSERT INTO applications (id, d, pubkey, ticket, state, created, updated, decided_by,"
            " decided_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("a1", "abc123", g_key, "abc123:t1", state, now, now, by, now),
        )
        st._db.commit()

    for state in ("approved", "paid", "in"):
        application(state, host_key)
        assert enters(rsvc, g), state
    for state in ("pending", "declined", "withdrawn"):
        application(state, host_key)
        assert not enters(rsvc, g), state
    application("approved", None)  # nobody named: nobody accepted
    assert not enters(rsvc, g)
    application("approved", _key())  # a host who is nobody here
    assert not enters(rsvc, g)


def test_who_is_kept_out(rsvc):
    host, host_key = member(rsvc)
    assert not membersite.may_enter(rsvc, None) and not membersite.may_enter(rsvc, 99999)
    # no pass at all: an applicant to the belfry, a contact from a form
    assert not enters(rsvc, person(rsvc, "No", "no@example.org")[0])
    # a website visitor who opened a thread or a request: a guest nobody invited
    assert not enters(rsvc, guest(rsvc, inviter="", email="w@example.org")[0])
    # a ticket taken or bought, a pass given away: an event's guest with no host's yes
    assert not enters(rsvc, guest(rsvc, inviter="", guest_event=True, email="t@example.org")[0])
    # not accepted yet: a pending pass of any kind
    assert not enters(rsvc, member(rsvc, email="p@example.org", state="pending")[0])
    assert not enters(
        rsvc, guest(rsvc, inviter=host_key, state="pending", email="q@example.org")[0]
    )
    # an applicant to an event the hosts declined
    assert not enters(
        rsvc, guest(rsvc, inviter="", guest_event=True, state="revoked", email="d@example.org")[0]
    )
    # invited by a key nobody holds, by someone who may not enter, or by themselves
    assert not enters(rsvc, guest(rsvc, inviter=_key(), email="x@example.org")[0])
    w, w_key = guest(rsvc, inviter="", email="w2@example.org")
    assert not enters(rsvc, guest(rsvc, inviter=w_key, email="y@example.org")[0])
    me, my_key = person(rsvc, "Self", "self@example.org")
    give(rsvc, me, my_key, tier="guest", guest_inviter=my_key)
    assert not enters(rsvc, me)
    # two guests who "invited" each other
    a, a_key = person(rsvc, "A", "aa@example.org")
    b, b_key = person(rsvc, "B", "bb@example.org")
    give(rsvc, a, a_key, tier="guest", guest_inviter=b_key)
    give(rsvc, b, b_key, tier="guest", guest_inviter=a_key)
    assert not enters(rsvc, a) and not enters(rsvc, b)
    # a membership closed for money, or for a reason nobody wrote down
    for reason in ("refund", "chargeback", "credit note", ""):
        p, k = person(rsvc, "R", f"r{len(reason)}@example.org")
        give(rsvc, p, k, "revoked", tier="member", revoke_reason=reason)
        assert not enters(rsvc, p), reason


def test_someone_taken_out_no_longer_gets_in(rsvc, monkeypatch):
    host, host_key = member(rsvc)
    for i, reason in enumerate(sorted(membersite.REMOVED)):
        p, k = person(rsvc, "Out", f"out{i}@example.org")
        give(rsvc, p, k, "expired", tier="member")  # what they held before counts no more
        give(rsvc, p, k, "revoked", tier="member", revoke_reason=reason)
        assert not enters(rsvc, p), reason
        give(rsvc, p, k, "expired", tier="guest", guest_inviter=host_key)
        assert not enters(rsvc, p), reason
        give(rsvc, p, k, "active", tier="member")  # let in again: they are back
        assert enters(rsvc, p), reason
    # the console's own removal
    p, k = member(rsvc, email="gone@example.org")
    assert enters(rsvc, p)

    def close(svc, pass_id, reason):  # core.revoke_pass, without the signer and the relays
        svc.odoo.write("belfry.pass", [pass_id], {"state": "revoked", "revoke_reason": reason})

    monkeypatch.setattr(core, "revoke_pass", close)
    console.remove_member(rsvc, p)
    assert not enters(rsvc, p)
    # a membership that simply ended is not a removal
    for i, reason in enumerate(sorted(membersite.ENDED_QUIETLY)):
        p, k = person(rsvc, "Was", f"was{i}@example.org")
        give(rsvc, p, k, "revoked", tier="member", revoke_reason=reason)
        assert enters(rsvc, p), reason


def test_the_answer_is_kept_for_a_moment_and_a_broken_register_lets_nobody_in(rsvc, monkeypatch):
    p, k = member(rsvc)
    assert membersite.may_enter(rsvc, p)
    calls = []
    monkeypatch.setattr(membersite, "_enters", lambda *a: calls.append(1) or True)
    assert membersite.may_enter(rsvc, p) and calls == []
    membersite.forget()

    def broken(*a):
        raise RuntimeError("down")

    monkeypatch.setattr(membersite, "_enters", broken)
    assert not membersite.may_enter(rsvc, p)


def test_signed_in_but_no_member_sees_one_fixed_page(rsvc, hosts):
    put(rsvc, {"/index.md": "# Handbook\n\nSecret.", "/a.css": "body{}"})
    w, _ = guest(rsvc, inviter="")
    c = signed_in(hosts, rsvc, w)
    for path in ("/", "/a.css", "/index.md", "/nothing", "/<b>x</b>"):
        r = c.get(path)
        assert r.status_code == 403, path
        assert "This part is for members of The Orchard." in r.text
        assert 'href="https://chat.belfry.test/apply"' in r.text
        assert "Secret" not in r.text and "body{}" not in r.text and "<b>x</b>" not in r.text
        assert r.headers["x-robots-tag"] == "noindex"


# ── the pages ───────────────────────────────────────────────────────────────────────────────
def test_the_default_page(rsvc, hosts):
    p, _ = member(rsvc)
    r = signed_in(hosts, rsvc, p).get("/")
    assert r.status_code == 200
    assert "Members' pages" in r.text and "The Orchard" in r.text
    assert "Nothing has been published here yet." in r.text
    assert "How to publish" not in r.text  # a member is told nothing about publishing
    assert r.headers["cache-control"] == "private, no-store"
    assert r.headers["x-robots-tag"] == "noindex"
    assert "script-src 'self';" in r.headers["content-security-policy"]
    assert "'unsafe-inline'" not in r.headers["content-security-policy"].split("style-src")[0]
    assert signed_in(hosts, rsvc, p).get("/anything").status_code == 404
    admin, _ = person(rsvc, "Ada", "ada@example.org", belfry_steward=True)
    r = signed_in(hosts, rsvc, admin).get("/")
    assert "How to publish" in r.text and "belfry members-site publish" in r.text
    assert f'href="{CONSOLE}/skills/members-site.md"' in r.text
    # no folder for the pages at all: the same default page
    rsvc.settings.members_site_dir = ""
    assert "Nothing has been published" in signed_in(hosts, rsvc, p).get("/").text


def test_markdown_is_rendered_in_the_belfrys_frame_and_files_are_served(rsvc, hosts):
    p, _ = member(rsvc)
    put(
        rsvc,
        {
            "/index.md": "# Handbook\n\nHello **members**. <script>alert(1)</script>\n\n- one\n- 2",
            "/rules.md": "# Rules\n\nBe kind.",
            "/guide/index.md": "# Guide\n\nStart here.",
            "/guide/map.png": b"\x89PNG\r\n\x1a\nxx",
            "/app/index.html": "<!doctype html><title>App</title><p>Plain HTML.</p>",
            "/app/site.css": "body{color:red}",
            "/app/app.js": "console.log(1)",
            "/doc.pdf": b"%PDF-1.4",
            "/notes.txt": "plain",
        },
    )
    c = signed_in(hosts, rsvc, p)
    r = c.get("/")
    assert r.status_code == 200 and "<title>Handbook</title>" in r.text
    assert "<strong>members</strong>" in r.text and "<li>one</li><li>2</li>" in r.text
    assert "<script>alert(1)</script>" not in r.text  # Markdown's text is escaped
    assert "The Orchard" in r.text and "/theme/" in r.text and "Sign out" in r.text  # the frame
    for path in ("/rules", "/rules.md"):
        r = c.get(path)
        assert r.status_code == 200 and "Be kind." in r.text and "<title>Rules</title>" in r.text
    assert "Start here." in c.get("/guide/").text
    r = c.get("/guide")
    assert r.status_code == 302 and r.headers["location"] == "/guide/"
    r = c.get("/app/")
    assert r.text.startswith("<!doctype html><title>App</title>")  # HTML as it was published
    assert r.headers["content-type"].startswith("text/html")
    assert c.get("/app/index.html").status_code == 200
    kinds = {
        "/app/site.css": "text/css",
        "/app/app.js": "text/javascript",
        "/guide/map.png": "image/png",
        "/doc.pdf": "application/pdf",
        "/notes.txt": "text/plain",
    }
    for path, kind in kinds.items():
        r = c.get(path)
        assert r.status_code == 200 and r.headers["content-type"].startswith(kind), path
        assert r.headers["cache-control"] == "private, no-store"
        assert r.headers["x-robots-tag"] == "noindex"
        assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert c.get("/doc.pdf").content == b"%PDF-1.4"
    r = c.get("/nothing")
    assert r.status_code == 404 and "There is no such page here." in r.text
    assert c.get("/me").status_code == 404 and c.get("/me/console").status_code == 404


def test_traversal_and_dotfiles_are_refused(rsvc, hosts, tmp_path):
    p, _ = member(rsvc)
    put(rsvc, {"/index.md": "# Handbook", "/a/b.txt": "fine"})
    base = membersite.folder(rsvc.settings)
    (tmp_path / "outside.txt").write_text("OUTSIDE")
    (base / "secret.txt").write_text("PREVIOUS")  # next to current/, not in it
    cur = base / "current"
    (cur / ".env").write_text("HIDDEN")
    (cur / ".git").mkdir()
    (cur / ".git" / "config.txt").write_text("HIDDEN")
    (cur / "link.txt").symlink_to(tmp_path / "outside.txt")
    (cur / "up").symlink_to(tmp_path)
    (cur / "data.bin").write_bytes(b"HIDDEN")  # a kind of file the pages never serve
    c = signed_in(hosts, rsvc, p)
    assert c.get("/a/b.txt").text == "fine"
    for path in (
        "/.env",
        "/.git/config.txt",
        "/../secret.txt",
        "/a/../../secret.txt",
        "/%2e%2e/secret.txt",
        "/a/%2e%2e/%2e%2e/secret.txt",
        "/..%2fsecret.txt",
        "/a/..%5c..%5csecret.txt",
        "/link.txt",
        "/up/outside.txt",
        "/data.bin",
        "//etc/passwd",
        "/a/b.txt%00.md",
        "/published.json",
    ):
        r = c.get(path)
        assert r.status_code in (404, 302), path
        assert "HIDDEN" not in r.text and "OUTSIDE" not in r.text and "PREVIOUS" not in r.text, path
    for path in ("/.env", "/a/../b", "/a\\b", "/a/./b", "/" + "x" * 300):
        assert membersite.find(rsvc.settings, path)[0] == "none", path


# ── publishing ──────────────────────────────────────────────────────────────────────────────
def test_publish_replaces_and_keeps_the_version_before(rsvc):
    out = put(rsvc, {"/index.md": "one", "/old.md": "old"})
    assert out == {"files": 2, "added": 2, "changed": 0, "removed": 0, "paths": []}
    out = put(rsvc, {"/index.md": "two", "/new.md": "new"})
    assert out == {"files": 2, "added": 1, "changed": 1, "removed": 1, "paths": []}
    base = membersite.folder(rsvc.settings)
    assert (base / "current" / "index.md").read_text() == "two"
    assert not (base / "current" / "old.md").exists()
    assert (base / "previous" / "old.md").read_text() == "old"
    put(rsvc, {"/index.md": "three"})
    assert (base / "previous" / "index.md").read_text() == "two"  # one version back, no more
    assert not (base / "previous" / "old.md").exists()
    st = membersite.status(rsvc.settings)
    assert st["files"] == 1 and st["previous"] and st["url"] == MEMBERS and st["published_at"]


def test_a_scoped_publish_changes_only_that_folder(rsvc):
    put(rsvc, {"/index.md": "home", "/handbook/a.md": "a", "/handbook/b.md": "b", "/x/y.md": "y"})
    out = put(
        rsvc,
        {"/handbook/a.md": "A", "/handbook/c.md": "c", "/index.md": "ignored"},
        ["/handbook/"],
    )
    assert out == {"files": 4, "added": 1, "changed": 1, "removed": 1, "paths": ["/handbook/"]}
    cur = membersite.folder(rsvc.settings) / "current"
    assert (cur / "index.md").read_text() == "home" and (cur / "x" / "y.md").read_text() == "y"
    assert (cur / "handbook" / "a.md").read_text() == "A"
    assert (cur / "handbook" / "c.md").exists() and not (cur / "handbook" / "b.md").exists()
    put(rsvc, {"/index.md": "HOME"}, ["/index.md"])  # one file
    assert (cur / "index.md").read_text() == "HOME" and (cur / "handbook" / "a.md").exists()
    assert membersite.clean_scope(None) is None and membersite.clean_scope(["/"]) is None
    for bad in (["handbook/"], ["/a/../b/"], ["/.x/"], "/handbook/", ["/a"] * 11, ["/noext"]):
        with pytest.raises(membersite.PublishError) as e:
            membersite.clean_scope(bad)
        assert e.value.code == "invalid_paths"


def test_the_zip_is_checked(rsvc, monkeypatch):
    good = membersite.files_from_zip(
        zipped({"index.md": "# Hi", "a/b.html": "<p>", "./c.css": "x", "a/": ""})
    )
    assert sorted(good) == ["/a/b.html", "/c.css", "/index.md"]
    for name in (
        "../up.md",
        "a/../../up.md",
        "/abs.md",
        ".env",
        ".hidden/a.md",
        "a/.b.md",
        "a\\b.md",
        "a//b.md",
        "sp ace.md",
        "é.md",
        "me/login.html",
        "x" * 250 + ".md",
    ):
        with pytest.raises(membersite.PublishError) as e:
            membersite.files_from_zip(zipped({"index.md": "ok", name: "x"}))
        assert e.value.code == "invalid_path" and e.value.status == 422, name
    for name in ("run.sh", "a.exe", "data.json", "noext", "a.php", "a.md.bin"):
        with pytest.raises(membersite.PublishError) as e:
            membersite.files_from_zip(zipped({name: "x"}))
        assert e.value.code == "invalid_type", name
    for junk, code in ((b"not a zip", "invalid_zip"), (zipped({}), "empty")):
        with pytest.raises(membersite.PublishError) as e:
            membersite.files_from_zip(junk)
        assert e.value.code == code
    # a link is no file of the site
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        info = zipfile.ZipInfo("link.md")
        info.external_attr = 0o120777 << 16
        z.writestr(info, "/etc/passwd")
    with pytest.raises(membersite.PublishError) as e:
        membersite.files_from_zip(buf.getvalue())
    assert e.value.code == "invalid_path"
    # too big, too many
    monkeypatch.setattr(membersite, "MAX_ZIP", 200)
    with pytest.raises(membersite.PublishError) as e:
        membersite.files_from_zip(b"x" * 201)
    assert e.value.code == "too_large" and e.value.status == 413
    monkeypatch.setattr(membersite, "MAX_ZIP", 10**7)
    monkeypatch.setattr(membersite, "MAX_FILE", 100)
    with pytest.raises(membersite.PublishError) as e:  # small as a zip, big once unpacked
        membersite.files_from_zip(zipped({"index.md": "a" * 5000}))
    assert e.value.code == "too_large"
    monkeypatch.setattr(membersite, "MAX_FILES", 3)
    with pytest.raises(membersite.PublishError) as e:
        membersite.files_from_zip(zipped({f"p{i}.md": "x" for i in range(4)}))
    assert e.value.code == "too_many"
    # publish() checks the paths again itself, and needs a folder
    with pytest.raises(membersite.PublishError):
        membersite.publish(rsvc.settings, {"/../x.md": b"x"})
    with pytest.raises(membersite.PublishError):
        membersite.publish(rsvc.settings, {"/.env": b"x"})
    rsvc.settings.members_site_dir = ""
    with pytest.raises(membersite.PublishError) as e:
        membersite.publish(rsvc.settings, {"/index.md": b"x"})
    assert e.value.code == "no_storage"


def _admin(svc, monkeypatch) -> PrivateKey:
    key = PrivateKey()
    hexkey = key.public_key_xonly.format().hex()
    partner, _ = person(svc, "Ada", "ada@example.org", key=hexkey)
    give(svc, partner, hexkey, tier="member")
    monkeypatch.setattr(console, "admin_emails", lambda s: {"ada@example.org"})
    apps.forget()
    return key


def _publish(client, key, data, base=PASS, path=membersite.API):
    body = json.dumps(data).encode()
    auth = nip98(key, base + path, "POST", body)
    return client.post(
        path, content=body, headers={"Authorization": auth, "Content-Type": "application/json"}
    )


def _b64(files) -> str:
    return base64.b64encode(zipped(files)).decode()


def test_an_admin_publishes_over_the_api(rsvc, hosts, monkeypatch):
    key = _admin(rsvc, monkeypatch)
    api = hosts(PASS)
    r = _publish(api, key, {"zip": _b64({"index.md": "# Handbook\n\nFresh.", "a/b.md": "# B"})})
    assert r.status_code == 200, r.text
    assert r.json() == {
        "ok": True,
        "files": 2,
        "added": 2,
        "changed": 0,
        "removed": 0,
        "paths": [],
        "url": MEMBERS,
    }
    assert r.headers["cache-control"] == "no-store"
    p, _ = member(rsvc)
    assert "Fresh." in signed_in(hosts, rsvc, p).get("/").text
    # the same endpoint as the belfry's API, signed with its own address
    time.sleep(1.1)
    r = _publish(
        hosts(CONSOLE),
        key,
        {"zip": _b64({"handbook/x.md": "# X", "index.md": "no"}), "paths": ["/handbook/"]},
        base=CONSOLE,
        path="/api/v1/members-site/publish",
    )
    assert r.status_code == 200, r.text
    assert r.json()["files"] == 3 and r.json()["paths"] == ["/handbook/"]
    assert "Fresh." in signed_in(hosts, rsvc, p).get("/").text  # outside the scope: untouched
    assert signed_in(hosts, rsvc, p).get("/handbook/x").status_code == 200
    # a browser of the belfry's own pages may call it (CORS, also on a refusal)
    r = api.post(membersite.API, content=b"{}", headers={"Origin": "https://chat.belfry.test"})
    assert r.status_code == 401 and r.json()["error"] == "unauthorized"
    assert r.headers.get("access-control-allow-origin") == "https://chat.belfry.test"


def test_what_the_api_refuses(rsvc, hosts, monkeypatch):
    key = _admin(rsvc, monkeypatch)
    api = hosts(PASS)
    assert api.post(membersite.API, content=b"{}").status_code == 401

    def refused(data, status, code):
        time.sleep(1.1)  # the same signed request twice in a second is a replay
        r = _publish(api, key, data)
        assert (r.status_code, r.json()["error"]) == (status, code), r.text

    refused({}, 400, "invalid_json")
    refused({"zip": 5}, 400, "invalid_json")
    refused({"zip": "not base64 !!"}, 422, "invalid_zip")
    refused({"zip": base64.b64encode(b"nope").decode()}, 422, "invalid_zip")
    refused({"zip": _b64({"../x.md": "x"})}, 422, "invalid_path")
    refused({"zip": _b64({".env": "x"})}, 422, "invalid_path")
    refused({"zip": _b64({"a.exe": "x"})}, 422, "invalid_type")
    refused({"zip": _b64({"index.md": "x"}), "paths": ["handbook"]}, 422, "invalid_paths")
    refused({"zip": _b64({"index.md": "x"}), "client_id": "short"}, 422, "invalid")
    refused({"zip": "A" * (membersite.MAX_ZIP * 4 // 3 + 2000)}, 413, "too_large")
    assert not (membersite.folder(rsvc.settings) / "current").exists()  # nothing was written
    # a member who is no admin, a guest, a stranger
    for holder in (member(rsvc), guest(rsvc, inviter="")):
        k = PrivateKey()
        rsvc.odoo.write(
            "belfry.pass",
            [
                p["id"]
                for p in rsvc.odoo.search_read(
                    "belfry.pass", [["partner_id", "=", holder[0]]], ["id"]
                )
            ],
            {"keycast_pubkey": k.public_key_xonly.format().hex()},
        )
        r = _publish(api, k, {"zip": _b64({"index.md": "x"})})
        assert (r.status_code, r.json()["error"]) == (403, "not_admin")
    r = _publish(api, PrivateKey(), {"zip": _b64({"index.md": "x"})})
    assert (r.status_code, r.json()["error"]) == (403, "not_admin")
    assert not (membersite.folder(rsvc.settings) / "current").exists()


def test_a_repeated_publish_is_answered_once(rsvc, hosts, monkeypatch):
    key = _admin(rsvc, monkeypatch)
    api = hosts(PASS)
    data = {"zip": _b64({"index.md": "one"}), "client_id": "publish-0001"}
    first = _publish(api, key, data)
    assert first.status_code == 200, first.text
    put(rsvc, {"/index.md": "changed since"})
    time.sleep(1.1)
    again = _publish(api, key, data)
    assert again.status_code == 200 and again.json() == first.json()
    assert again.headers.get("x-belfry-replayed") == "1"
    cur = membersite.folder(rsvc.settings) / "current"
    assert (cur / "index.md").read_text() == "changed since"  # not published a second time


def test_the_servers_command(rsvc, capsys):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        for name, content in {
            "./index.md": b"# Handbook",
            "./a/b.html": b"<p>",
            "./.git/config": b"x",  # left out, as the homepage's command does
            "./.DS_Store": b"x",
        }.items():
            info = tarfile.TarInfo(name)
            info.size = len(content)
            tar.addfile(info, io.BytesIO(content))
        link = tarfile.TarInfo("./evil.md")
        link.type, link.linkname = tarfile.SYMTYPE, "/etc/passwd"
        tar.addfile(link)
    assert membersite.cli(rsvc.settings, "members-site-publish", buf.getvalue()) == 0
    assert "2 files" in capsys.readouterr().out
    cur = membersite.folder(rsvc.settings) / "current"
    assert sorted(p.name for p in cur.rglob("*") if p.is_file()) == ["b.html", "index.md"]
    assert membersite.cli(rsvc.settings, "members-site-status") == 0
    out = capsys.readouterr().out
    assert MEMBERS in out and "2 files" in out
    # a file the pages do not take stops the whole publish
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        info = tarfile.TarInfo("./run.sh")
        info.size = 1
        tar.addfile(info, io.BytesIO(b"x"))
    assert membersite.cli(rsvc.settings, "members-site-publish", buf.getvalue()) == 2
    assert "Not published" in capsys.readouterr().err
    assert membersite.cli(rsvc.settings, "members-site-publish", b"junk") == 2
    assert (cur / "index.md").exists()
