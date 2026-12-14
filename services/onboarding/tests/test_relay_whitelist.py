"""Relay whitelist: rendering of the rnostr template and the sync points in core."""

from __future__ import annotations

import datetime as dt
import re

import pytest

from belfry_onboarding import core
from belfry_onboarding.relay_whitelist import (
    RelayWhitelist,
    WhitelistTemplateError,
    normalize_pubkeys,
    render,
    write_in_place,
)

from .conftest import HOOK_TOKEN, TEMPLATE, seed_paid_invoice

A = "a" * 64
B = "b" * 64


def whitelists(text: str) -> list[list[str]]:
    """Every marked pubkey_whitelist line of a rendered config, as lists of pubkeys."""
    out = []
    for m in re.finditer(r"^\s*pubkey_whitelist\s*=\s*\[(.*)\]\s*#\s*belfry:whitelist", text, re.M):
        out.append(re.findall(r'"([0-9a-f]{64})"', m.group(1)))
    return out


def test_template_has_a_req_and_an_event_whitelist():
    text = TEMPLATE.read_text()
    assert len(whitelists(text)) == 2
    assert "[auth.req]" in text and "[auth.event]" in text
    assert re.search(r"^\[auth\]\s*\nenabled = true", text, re.M)


def test_render_fills_every_marked_list_and_nothing_else():
    template = (
        "[auth]\nenabled = true\n[auth.req]\npubkey_whitelist = []  # belfry:whitelist\n"
        '[auth.event]\npubkey_whitelist = ["old"]  # belfry:whitelist\n'
        'event_pubkey_whitelist = ["keep"]\n'
    )
    out = render(template, [A, B])
    assert whitelists(out) == [[A, B], [A, B]]
    assert 'event_pubkey_whitelist = ["keep"]' in out
    assert render(template, []).count("pubkey_whitelist = []  # belfry:whitelist") == 2
    with pytest.raises(WhitelistTemplateError):
        render("[auth]\nenabled = true\n", [A])


def test_normalize_pubkeys_dedupes_lowercases_and_drops_garbage():
    assert normalize_pubkeys([B, A.upper(), A, "", None, "npub1xyz", "zz" * 32]) == [A, B]


def test_write_in_place_keeps_the_inode_and_reports_changes(tmp_path):
    path = tmp_path / "rnostr.toml"
    path.write_text("x" * 100)
    inode = path.stat().st_ino
    assert write_in_place(path, "short") is True
    assert path.read_text() == "short"
    assert path.stat().st_ino == inode  # rnostr --watch only sees in-place modifications
    assert write_in_place(path, "short") is False


def test_sync_adds_extra_pubkeys(tmp_path):
    wl = RelayWhitelist(str(TEMPLATE), str(tmp_path / "out.toml"), extra_pubkeys=f"{B}, ")
    result = wl.sync([A])
    assert result == {"pubkeys": 2, "changed": True, "path": str(tmp_path / "out.toml")}
    assert whitelists((tmp_path / "out.toml").read_text()) == [[A, B], [A, B]]
    assert wl.sync([A])["changed"] is False


def rendered(services) -> list[str]:
    lists = whitelists(services.whitelist.config_path.read_text())
    assert len(lists) == 2 and lists[0] == lists[1]
    return lists[0]


def test_activation_whitelists_the_pubkey_before_the_profile_is_published(
    services, odoo, relay, monkeypatch
):
    ids = seed_paid_invoice(odoo)
    seen: list[list[str]] = []
    original = relay.publish

    def publish(event, sign):
        seen.append(rendered(services))  # the whitelist as it was when the profile went out
        original(event, sign)

    monkeypatch.setattr(relay, "publish", publish)
    assert core.activate_pass(services, ids["invoice"]) == "activated"
    pubkey = next(iter(odoo.tables["belfry.pass"].values()))["keycast_pubkey"]
    assert seen == [[pubkey]] * 4  # profile, follows, relays, DM relays
    assert rendered(services) == [pubkey]


def test_revoke_and_expiry_remove_the_pubkey_but_a_second_active_pass_keeps_it(
    services, odoo, monkeypatch
):
    monkeypatch.setattr(core, "today", lambda: dt.date(2027, 1, 28))
    first = seed_paid_invoice(odoo, tier="day")  # ends 2027-01-26
    core.activate_pass(services, first["invoice"])
    second = seed_paid_invoice(odoo, tier="full", partner_id=first["partner"])
    odoo.get("payment.transaction", second["transaction"])["provider_reference"] = "pi_2"
    core.activate_pass(services, second["invoice"])
    other = seed_paid_invoice(odoo, tier="week")
    odoo.get("payment.transaction", other["transaction"])["provider_reference"] = "pi_3"
    core.activate_pass(services, other["invoice"])
    passes = {p["invoice_id"]: p for p in odoo.tables["belfry.pass"].values()}
    same_partner_key = passes[first["invoice"]]["keycast_pubkey"]
    other_key = passes[other["invoice"]]["keycast_pubkey"]
    assert passes[second["invoice"]]["keycast_pubkey"] == same_partner_key
    assert rendered(services) == sorted([same_partner_key, other_key])

    # expiry of the day pass: the partner still holds the full pass, key stays
    assert core.expire(services)["expired"] == [passes[first["invoice"]]["id"]]
    assert rendered(services) == sorted([same_partner_key, other_key])

    # steward revocation of the other participant removes their key
    assert core.revoke_pass(services, passes[other["invoice"]]["id"], "steward") == "revoked"
    assert rendered(services) == [same_partner_key]

    # a won dispute brings it back
    assert core.reactivate_pass(services, passes[other["invoice"]]["id"]) == "reactivated"
    assert rendered(services) == sorted([same_partner_key, other_key])


def test_whitelist_failure_does_not_block_activation_or_revocation(services, odoo, caplog):
    services.whitelist.template_path = services.whitelist.template_path / "missing"
    ids = seed_paid_invoice(odoo)
    assert core.activate_pass(services, ids["invoice"]) == "activated"
    pass_id = next(iter(odoo.tables["belfry.pass"].values()))["id"]
    assert core.revoke_pass(services, pass_id, "steward") == "revoked"
    assert "relay whitelist not updated" in caplog.text


def test_no_whitelist_configured_is_a_no_op(services, odoo):
    services.whitelist = None
    ids = seed_paid_invoice(odoo)
    assert core.activate_pass(services, ids["invoice"]) == "activated"
    assert core.sync_relay_whitelist(services) is None


def test_sync_endpoint_and_startup_sync(client, services, odoo):
    # the app's lifespan synced on start: the file exists with an empty whitelist
    assert rendered(services) == []
    ids = seed_paid_invoice(odoo)
    core.activate_pass(services, ids["invoice"])
    # somebody edits the rendered file by hand; the endpoint restores the derived state
    services.whitelist.config_path.write_text("broken")
    r = client.post(f"/admin/sync-relay?token={HOOK_TOKEN}")
    assert r.status_code == 200
    assert r.json()["result"] == "synced" and r.json()["pubkeys"] == 1
    assert len(rendered(services)) == 1
    assert client.post("/admin/sync-relay?token=wrong").status_code == 401


def test_the_relay_is_named_after_the_community():
    from belfry_onboarding.relay_whitelist import render

    out = render(TEMPLATE.read_text(), [], 'Belfry "Brussels"')
    assert 'name = "Belfry \\"Brussels\\""' in out
    assert 'description = "Belfry \\"Brussels\\" community relay. Members only (NIP-42)."' in out
    assert "Open Source Village" not in out
    # without a name the template's neutral text stays
    assert 'description = "Community relay. Members only (NIP-42)."' in render(
        TEMPLATE.read_text(), []
    )


def readers_of(text: str) -> list[list[str]]:
    out = []
    for m in re.finditer(r"^\s*readers\s*=\s*\[(.*)\]\s*#\s*belfry:readers", text, re.M):
        out.append(re.findall(r'"([0-9a-f]{64})"', m.group(1)))
    return out


def test_template_marks_the_private_kinds_readers():
    text = TEMPLATE.read_text()
    assert readers_of(text) == [[]]
    section = text.split("[private_kinds]", 1)[1].split("\n[", 1)[0]
    assert "readers = []  # belfry:readers" in section


def test_render_fills_the_readers_line_and_leaves_it_empty_without_a_key():
    template = (
        "[auth.req]\npubkey_whitelist = []  # belfry:whitelist\n"
        "[private_kinds]\nkinds = [8572]\nreaders = []  # belfry:readers\n"
    )
    out = render(template, [A, B], readers=[B.upper(), "garbage"])
    assert readers_of(out) == [[B]]
    assert whitelists(out) == [[A, B]]
    assert readers_of(render(template, [A])) == [[]]
    assert readers_of(render(template, [A], readers=[])) == [[]]
    # a template without the marker is rendered as before
    assert "readers" not in render("[auth.req]\npubkey_whitelist = []  # belfry:whitelist\n", [A])


def test_sync_renders_the_belfry_key_as_reader_and_whitelists_it(tmp_path):
    config = tmp_path / "rnostr.toml"
    wl = RelayWhitelist(str(TEMPLATE), str(config), extra_pubkeys="", readers=B)
    result = wl.sync([A])
    text = config.read_text()
    assert readers_of(text) == [[B]]
    assert whitelists(text) == [[A, B], [A, B]]
    assert result["pubkeys"] == 2
    # no belfry key: empty readers
    RelayWhitelist(str(TEMPLATE), str(config)).sync([A])
    assert readers_of(config.read_text()) == [[]]


def test_the_app_names_the_belfry_key_as_reader(settings, tmp_path):
    from belfry_onboarding import homepage
    from belfry_onboarding.app import build_services

    s = settings.model_copy(
        update={
            "belfry_nsec": "01" * 32,
            "relay_config_template": str(TEMPLATE),
            "relay_config_path": str(tmp_path / "rnostr.toml"),
        }
    )
    key = homepage.belfry_pubkey(s)
    assert len(key) == 64
    wl = build_services(s).whitelist
    assert wl is not None and wl.readers == [key]
    wl.sync([A])
    text = (tmp_path / "rnostr.toml").read_text()
    assert readers_of(text) == [[key]]
    assert key in whitelists(text)[0]


# ── the relay's own hosts ([auth_hosts], relay patch 0004) ──────────────────────────────────
def hosts_of(text: str) -> list[list[str]]:
    return [
        re.findall(r'"([^"]*)"', m.group(1))
        for m in re.finditer(
            r"^hosts\s*=\s*\[([^\]]*)\]\s*# belfry:relay-hosts", text, re.MULTILINE
        )
    ]


def test_template_has_the_hosts_line_in_a_section_of_its_own():
    import tomllib

    text = TEMPLATE.read_text()
    assert hosts_of(text) == [[]]
    parsed = tomllib.loads(text)
    # its own top-level section: older relay images refuse unknown fields of [auth] and
    # [private_kinds], and ignore sections they do not know
    assert parsed["auth_hosts"] == {"hosts": []}
    assert set(parsed["auth"]) == {"enabled", "req", "event"}
    assert set(parsed["private_kinds"]) == {"kinds", "max_skew", "readers"}


def test_render_fills_the_hosts_line_and_leaves_it_empty_without_hosts():
    import tomllib

    from belfry_onboarding.relay_whitelist import render

    template = TEMPLATE.read_text()
    out = render(template, [A], hosts=["wss://Relay.Example.org/", "relay", "relay"])
    assert hosts_of(out) == [["relay", "relay.example.org"]]
    assert tomllib.loads(out)["auth_hosts"] == {"hosts": ["relay", "relay.example.org"]}
    assert whitelists(out) == [[A], [A]]
    assert hosts_of(render(template, [A])) == [[]]
    assert hosts_of(render(template, [A], hosts=[])) == [[]]
    # a template without the marker is rendered as before
    old = "[auth.req]\npubkey_whitelist = []  # belfry:whitelist\n"
    assert "hosts" not in render(old, [A], hosts=["relay"])


def test_hosts_are_plain_host_names_or_dropped():
    from belfry_onboarding.relay_whitelist import host_of, normalize_hosts

    for value, host in {
        "ws://relay:8080": "relay",
        "wss://relay.example.org": "relay.example.org",
        "WSS://Relay.Example.ORG.:443/path?x#y": "relay.example.org",
        "relay.example.org": "relay.example.org",
        "relay.example.org:8080": "relay.example.org",
        "ws://localhost:3090": "localhost",
        "ws://10.0.0.7:8080": "10.0.0.7",
        "": "",
        "wss://": "",
        "wss://[::1]:8080": "",
        "wss://user@relay.example.org": "",
        "wss://relay.example.org@relay.other.net": "",
        'wss://re"lay.example.org': "",
        "wss://relay example.org": "",
        "wss://-relay.example.org": "",
    }.items():
        assert host_of(value) == host, value
    assert normalize_hosts(["ws://relay:8080", "", None, "wss://[::1]", "Relay", "x y"]) == [
        "relay"
    ]


def test_sync_renders_the_hosts(tmp_path):
    config = tmp_path / "rnostr.toml"
    # as the app passes them: one string, names or addresses, blanks or commas between them
    wl = RelayWhitelist(
        str(TEMPLATE), str(config), hosts="ws://relay:8080, wss://relay.belfry.test relay.old.test"
    )
    wl.sync([A])
    assert hosts_of(config.read_text()) == [["relay", "relay.belfry.test", "relay.old.test"]]
    wl = RelayWhitelist(str(TEMPLATE), str(config))
    wl.sync([A])
    assert hosts_of(config.read_text()) == [[]]


def _env_settings(monkeypatch, tmp_path, **env: str):
    """Settings read from the environment, every value a string, as Compose passes them."""
    from belfry_onboarding.settings import Settings

    base = {
        "REGISTER_PATH": str(tmp_path / "register.sqlite"),
        "RELAY_CONFIG_TEMPLATE": str(TEMPLATE),
        "RELAY_CONFIG_PATH": str(tmp_path / "rnostr.toml"),
        "HOOK_TOKEN": HOOK_TOKEN,
        "ODOO_URL": "http://odoo.test",
        "ODOO_API_KEY": "odoo-key",
        "AUTHENTIK_TOKEN": "ak-token",
        "KEYCAST_ADMIN_TOKEN": "kc-admin",
        "KEYCAST_SERVICE_TOKEN": "kc-service",
    }
    for name in (
        "RELAY_URL",
        "COMMUNITY_RELAY_URL",
        "NIP05_DOMAIN",
        "ALSO_DOMAINS",
        "REDIRECT_DOMAINS",
    ):
        monkeypatch.delenv(name, raising=False)
    for name, value in {**base, **env}.items():
        monkeypatch.setenv(name, value)
    return Settings(_env_file=None)


def test_the_relay_hosts_of_a_belfry_in_production(monkeypatch, tmp_path):
    from belfry_onboarding.relay_whitelist import relay_hosts

    s = _env_settings(
        monkeypatch,
        tmp_path,
        RELAY_URL="ws://relay:8080",
        COMMUNITY_RELAY_URL="wss://relay.belfry.test",
        NIP05_DOMAIN="belfry.test",
    )
    assert relay_hosts(s) == ["relay", "relay.belfry.test", "relay.members.belfry.test"]


def test_a_belfry_that_moved_keeps_its_old_relay_name_but_no_redirect_domain(monkeypatch, tmp_path):
    from belfry_onboarding.relay_whitelist import relay_hosts

    s = _env_settings(
        monkeypatch,
        tmp_path,
        RELAY_URL="ws://relay:8080",
        COMMUNITY_RELAY_URL="wss://relay.new.test",
        NIP05_DOMAIN="new.test",
        ALSO_DOMAINS="Old.test, older.test.",
        REDIRECT_DOMAINS="short.test",
    )
    assert relay_hosts(s) == [
        "relay",
        "relay.members.new.test",
        "relay.new.test",
        "relay.old.test",
        "relay.older.test",
    ]
    # a name that is not accepted as an also-domain (under the primary) adds nothing
    s = _env_settings(
        monkeypatch,
        tmp_path,
        RELAY_URL="ws://relay:8080",
        COMMUNITY_RELAY_URL="wss://relay.new.test",
        NIP05_DOMAIN="new.test",
        ALSO_DOMAINS="sub.new.test not_a_name",
    )
    assert relay_hosts(s) == ["relay", "relay.members.new.test", "relay.new.test"]


def test_the_relay_hosts_on_a_development_machine_and_without_a_relay(monkeypatch, tmp_path):
    from belfry_onboarding.relay_whitelist import relay_hosts

    # Compose's defaults (make up): the service reaches ws://relay:8080, browsers localhost:3090
    s = _env_settings(
        monkeypatch,
        tmp_path,
        RELAY_URL="ws://relay:8080",
        COMMUNITY_RELAY_URL="ws://localhost:3090",
    )
    assert relay_hosts(s) == ["localhost", "relay"]
    # nothing set: no list, so the relay does not check
    assert relay_hosts(_env_settings(monkeypatch, tmp_path)) == []


def test_every_relay_host_is_one_no_outside_app_gets_an_auth_for(monkeypatch, tmp_path):
    """The list is only as good as the signers' refusal: an AUTH (kind 22242) naming any host
    rendered for the relay must be forbidden to a remote app."""
    from belfry_onboarding import remoteapps
    from belfry_onboarding.relay_whitelist import relay_hosts

    for env in (
        {"COMMUNITY_RELAY_URL": "wss://relay.new.test", "NIP05_DOMAIN": "new.test"},
        {
            "COMMUNITY_RELAY_URL": "wss://relay.new.test",
            "NIP05_DOMAIN": "new.test",
            "ALSO_DOMAINS": "old.test older.test",
        },
        {"COMMUNITY_RELAY_URL": "ws://localhost:3090"},
        {"COMMUNITY_RELAY_URL": "wss://community.elsewhere.test", "NIP05_DOMAIN": "new.test"},
    ):
        s = _env_settings(monkeypatch, tmp_path, RELAY_URL="ws://relay:8080", **env)
        own = remoteapps.own_hosts(s)
        hosts = relay_hosts(s)
        assert hosts
        for host in hosts:
            assert host in own.relays or own.under(host), (host, env)


def test_the_app_renders_the_relay_hosts(monkeypatch, tmp_path):
    from belfry_onboarding.app import build_services

    s = _env_settings(
        monkeypatch,
        tmp_path,
        RELAY_URL="ws://relay:8080",
        COMMUNITY_RELAY_URL="wss://relay.new.test",
        NIP05_DOMAIN="new.test",
        ALSO_DOMAINS="old.test",
    )
    wl = build_services(s).whitelist
    assert wl is not None
    assert wl.hosts == ["relay", "relay.members.new.test", "relay.new.test", "relay.old.test"]
    wl.sync([A])
    assert hosts_of((tmp_path / "rnostr.toml").read_text()) == [
        ["relay", "relay.members.new.test", "relay.new.test", "relay.old.test"]
    ]
