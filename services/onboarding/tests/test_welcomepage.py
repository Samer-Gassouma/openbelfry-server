"""belfry.<domain>/welcome (welcomepage.py): the first admin's first page."""

# ruff: noqa: F811
from __future__ import annotations

import json
import os

from belfry_onboarding import apps, branding, console, drops, guests, welcomepage

from .fakes import flash_of
from .test_branding import FakeRelay
from .test_console import CONSOLE, belfry, make_admin, member, sign_in, web  # noqa: F401
from .test_setup import first_session, folder, fresh, make_first_admin  # noqa: F401

PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x40\x00\x00\x00\x40\x08\x06\x00\x00\x00"
    + b"\x00" * 32
)


def admin(web, belfry, odoo, authentik, monkeypatch):
    """Alice, signed in as an admin with a key on her pass; the belfry's relay is a fake."""
    alice = member(odoo, "Alice")
    make_admin(authentik, "alice@example.org")
    for p in odoo.tables["belfry.pass"].values():
        p.setdefault("keycast_pubkey", "c" * 64)
    monkeypatch.setattr(apps, "admin_pubkeys", lambda svc: {"c" * 64})
    belfry.relay = FakeRelay()
    branding._cache.update(at=0.0, profile={}, created_at=0)
    return alice, sign_in(web, belfry, alice)


def test_the_page_is_for_admins(web, belfry, odoo, authentik):
    r = web.get("/welcome", headers=CONSOLE, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login?to=/welcome"
    alice = member(odoo, "Alice")
    sign_in(web, belfry, alice)
    r = web.get("/welcome", headers=CONSOLE)
    assert r.status_code == 403 and "for the belfry's stewards" in r.text
    assert "Your public profile" not in r.text and "agent-win" not in r.text
    make_admin(authentik, "alice@example.org")
    assert web.get("/welcome", headers=CONSOLE).status_code == 200


def test_it_shows_the_public_profile_and_three_ways_to_invite(
    web, belfry, odoo, authentik, monkeypatch
):
    _, csrf = admin(web, belfry, odoo, authentik, monkeypatch)
    page = web.get("/welcome?msg=Hacked&err=Hacked", headers=CONSOLE).text
    assert "Hacked" not in page  # nothing from the address
    assert '<h2 class="nm" id="pf-name" data-view>Example Commons</h2>' in page
    assert "Your public profile" in page and 'id="pf-edit"' in page  # view mode, with Edit
    assert welcomepage.PLACEHOLDER in page  # a new belfry: the placeholder line (welcome/new)
    assert 'src="/theme/belfry/logo.svg' in page  # the default mark
    assert "Shown on the homepage, in the chat and in e-mails" in page
    assert f"0/{welcomepage.DESCRIPTION_MAX}" in page
    for title in ("Agent", "Steward", "Member"):
        assert f"<b>{title}</b>" in page
    assert 'data-open="agent-win"' in page and 'data-open="admin-win"' in page
    assert 'data-open="member-win"' in page
    shots = os.environ.get("WELCOME_SHOT")
    if shots:  # the lead's screenshots: the rendered page, written only when asked
        with open(shots, "w") as f:
            f.write(page)
    # the Agent window: Copy a prompt or Create a new agent
    assert "Copy a prompt" in page and "Create a new agent" in page
    assert (
        "Join the belfry at belfry.test as my agent: follow https://belfry.belfry.test/agents.md"
        in page
    )
    # the Member window: the apply address with its QR; Skip the application, off
    assert "Skip the application" in page and "https://belfry.test/apply" in page
    member_win = page.split('id="member-win"', 1)[1]
    assert "<svg" in member_win.split("data-qrbox hidden>", 1)[1][:200]
    assert page.count('action="/members/link"') == 2
    assert 'name="as" value="admin"' in page and 'name="as" value="member"' in page
    assert f'name="csrf" value="{csrf}"' in page
    assert "c" * 64 not in page and "npub1" not in page  # no key as text
    assert "/static/busy.js" in page
    # the windows use the Add people route as it is
    monkeypatch.setattr(
        guests, "make_channel_invite", lambda *a: {"url": "https://chat.belfry.test/join/tok"}
    )
    monkeypatch.setattr("belfry_onboarding.holder_invites.holder", lambda svc, pk: {})
    r = web.post("/members/link", headers=CONSOLE, data={"csrf": csrf, "as": "admin"})
    assert r.json() == {"url": "https://chat.belfry.test/join/tok"}
    # the QR of a link just got: only one of this belfry's hosts
    r = web.post(
        "/invite-qr",
        headers=CONSOLE,
        json={"csrf": csrf, "url": "https://chat.belfry.test/join/tok"},
    )
    assert r.status_code == 200 and r.json()["svg"].startswith("<svg")
    r = web.post(
        "/invite-qr", headers=CONSOLE, json={"csrf": csrf, "url": "https://evil.example/x"}
    )
    assert r.status_code == 422 and "evil" not in r.text
    assert (
        web.post(
            "/invite-qr", headers=CONSOLE, json={"csrf": "no", "url": "https://belfry.test/x"}
        ).status_code
        == 403
    )


def test_saving_a_description_republishes_the_belfrys_profile(
    web, belfry, odoo, authentik, monkeypatch
):
    _, csrf = admin(web, belfry, odoo, authentik, monkeypatch)
    relay = belfry.relay
    r = web.post(
        "/welcome",
        headers=CONSOLE,
        data={"csrf": "wrong", "description": "Ours"},
        follow_redirects=False,
    )
    assert r.status_code == 303 and flash_of(r) == welcomepage.NOT_ADMIN and not relay.events
    r = web.post(
        "/welcome",
        headers=CONSOLE,
        data={"csrf": csrf, "description": "x" * (welcomepage.DESCRIPTION_MAX + 1)},
        follow_redirects=False,
    )
    assert flash_of(r) == welcomepage.TOO_LONG and not relay.events
    r = web.post(
        "/welcome",
        headers=CONSOLE,
        data={"csrf": csrf, "description": "  A place of our own  "},
        follow_redirects=False,
    )
    assert r.status_code == 303 and r.headers["location"] == "/welcome"
    assert flash_of(r) == "Saved."
    [k0] = [e for e in relay.events if e["kind"] == 0]
    from belfry_onboarding.homepage import belfry_pubkey

    assert k0["pubkey"] == belfry_pubkey(belfry.settings)  # the belfry's own key signed it
    profile = json.loads(k0["content"])
    assert profile["about"] == "A place of our own" and profile["name"] == "Example Commons"
    page = web.get("/welcome", headers=CONSOLE).text
    assert "A place of our own</p>" in page and welcomepage.PLACEHOLDER + "</p>" not in page
    assert 'id="pf-saved">' in page  # "Saved" top right, once
    assert 'id="pf-saved" hidden>' in web.get("/welcome", headers=CONSOLE).text
    branding._cache.update(at=0.0, profile={}, created_at=0)


def test_a_member_cannot_save(web, belfry, odoo, authentik):
    alice = member(odoo, "Alice")
    csrf = sign_in(web, belfry, alice)
    belfry.relay = FakeRelay()
    r = web.post(
        "/welcome",
        headers=CONSOLE,
        data={"csrf": csrf, "description": "Mine"},
        follow_redirects=False,
    )
    assert flash_of(r) == welcomepage.NOT_ADMIN and not belfry.relay.events


def test_a_logo_is_a_picture_by_its_bytes(web, belfry, odoo, authentik, monkeypatch):
    _, csrf = admin(web, belfry, odoo, authentik, monkeypatch)
    relay = belfry.relay
    stored = []

    def upload(svc, files):
        stored.extend(files)
        return [["imeta", "url https://blossom.belfry.test/abc.png", "m image/png"]]

    monkeypatch.setattr(drops, "upload", upload)

    def send(name, ctype, body, **more):
        return web.post(
            "/welcome",
            headers=CONSOLE,
            data={"csrf": csrf, **more},
            files={"logo": (name, body, ctype)},
            follow_redirects=False,
        )

    # the name and the type the browser sent are not believed
    r = send("logo.png", "image/png", b"<svg xmlns='http://www.w3.org/2000/svg'><script/></svg>")
    assert flash_of(r) == welcomepage.BAD_SVG  # an SVG is never believed by its name either
    r = send("logo.png", "image/png", b"GIF89a" + b"\x01\x00\x01\x00" + b"\x00" * 20)
    assert flash_of(r) == welcomepage.NOT_A_PICTURE
    r = send("logo.png", "image/png", PNG + b"\x00" * welcomepage.LOGO_BYTES)
    assert flash_of(r) == welcomepage.TOO_BIG
    assert not stored and not relay.events
    r = send("../../evil.exe", "application/octet-stream", PNG, description="Ours")
    assert flash_of(r) == "Saved."
    assert stored == [("", "image/png", PNG)]  # typed by its bytes; the file's name goes nowhere
    profile = json.loads(relay.events[-1]["content"])
    assert profile["picture"] == "https://blossom.belfry.test/abc.png"
    assert profile["about"] == "Ours"
    page = web.get("/welcome", headers=CONSOLE).text
    assert 'src="https://blossom.belfry.test/abc.png"' in page
    assert "Go back to the default logo" in page
    r = web.post(
        "/welcome",
        headers=CONSOLE,
        data={"csrf": csrf, "description": "Ours", "logo_default": "1"},
        follow_redirects=False,
    )
    assert flash_of(r) == "Saved."
    assert "picture" not in json.loads(relay.events[-1]["content"])

    def refuse(svc, files):
        raise RuntimeError("Blossom refused : 500")

    monkeypatch.setattr(drops, "upload", refuse)
    assert flash_of(send("a.png", "image/png", PNG)) == welcomepage.NOT_STORED
    branding._cache.update(at=0.0, profile={}, created_at=0)


def test_the_wizard_ends_on_the_welcome_page(fresh, folder, odoo, authentik, keycast):
    from coincurve import PrivateKey

    page, csrf = first_session(fresh, folder)
    done = page.split('data-step="done"', 1)[1].split("</section>", 1)[0]
    assert 'href="/welcome">Open your belfry</a>' in done
    # the first admin is signed in to the console from the account step on: the page opens
    session = PrivateKey().public_key_xonly.format().hex()
    assert make_first_admin(fresh, folder, csrf, session).status_code == 200
    r = fresh.get("/welcome", follow_redirects=False)
    assert r.status_code == 200 and "Your public profile" in r.text
    # and they have a key to act with (saving, making links)
    made = json.loads((folder / "first-admin.json").read_text())
    assert made["username"] == "xavier"
    partner = next(iter(odoo.tables["belfry.pass"].values()))["partner_id"]
    partner = partner[0] if isinstance(partner, (list, tuple)) else partner
    assert console.partner_pubkey(fresh.app.state.services, partner)
