"""A belfry on its own register and signer announces and serves only what it runs."""

from belfry_onboarding import discovery, pages


def _own(settings, tmp_path=None):
    settings.signer = "belfry"
    settings.register_mode = "belfry"
    settings.osv_apps = False
    settings.extra_apps = ""
    settings.theme_dir = str(tmp_path) if tmp_path else ""


def test_belfry_json_leaves_out_what_a_default_install_does_not_run(services):
    s = services.settings
    _own(s)
    doc = discovery.document(s)
    assert "mint" not in doc and "credential" not in doc and "shop" not in doc
    assert "keycast" not in doc["sign_in"]
    assert "invite_offer" not in doc["api"] and "wallet_pass_tokens" not in doc["api"]
    assert doc["skills"]["visitor"].endswith("/skills/visitor.md")


def test_belfry_json_keeps_them_where_the_first_set_up_runs(services):
    s = services.settings
    s.signer = "keycast"
    s.register_mode = "odoo"
    s.osv_apps = True
    doc = discovery.document(s)
    assert "keycast" in doc["sign_in"]
    assert bool(s.mint_url) == ("mint" in doc)
    assert bool(s.issuer_url) == ("credential" in doc)


def test_the_wallet_added_as_an_app_brings_the_mint_back(services):
    s = services.settings
    _own(s)
    s.extra_apps = "calendar wallet"
    assert bool(s.mint_url) == ("mint" in discovery.document(s))


def test_the_old_text_pages_are_gone_until_the_community_writes_its_own(
    services, client, tmp_path
):
    s = services.settings
    _own(s, tmp_path)
    for name in pages.PAGES:
        assert client.get(f"/{name}").status_code == 404
    (tmp_path / "pages").mkdir()
    (tmp_path / "pages" / "rules.md").write_text("# Our rules\n\nBe kind.\n", encoding="utf-8")
    r = client.get("/rules")
    assert r.status_code == 200 and "Be kind." in r.text
    assert client.get("/terms").status_code == 404


def test_they_stay_where_the_first_set_up_runs(services, client):
    services.settings.signer = "keycast"
    assert client.get("/help").status_code == 200


def test_a_new_install_starts_with_what_its_env_file_says_as_text(monkeypatch):
    """What install.sh writes for a new belfry (SRV-128) and what docker-compose.nowallet.yml
    passes (SRV-127) reach the service as text, the way Docker hands every value over."""
    from belfry_onboarding import console
    from belfry_onboarding.settings import Settings

    for name, value in {
        "HOOK_TOKEN": "x",
        "SIGNER": "belfry",
        "REGISTER": "belfry",
        "PASS_SIGNIN": "belfry",
        "OSV_APPS": "0",
        "ENCRYPTED_FORMAT": "3",
        "DEVICE_LISTS": "1",
        "ISSUER_URL": "",
        "VERIFIER_URL": "",
        "MINT_URL": "",
    }.items():
        monkeypatch.setenv(name, value)
    s = Settings(_env_file=None)
    assert s.encrypted_format == 3 and s.device_lists is True
    assert (s.issuer_url, s.verifier_url, s.mint_url) == ("", "", "")
    assert discovery.document(s)["encrypted"] == {"format": 3}
    # no issuer, verifier or mint: no status row asks for one that is not running
    names = " ".join(name for name, _, _ in console.checks(s))
    assert "mint" not in names and "issuer" not in names and "verifier" not in names


def test_without_the_wallets_services_nothing_is_built_for_them(settings):
    from belfry_onboarding import app

    settings.issuer_url = settings.verifier_url = settings.mint_url = ""
    made = app._build_services(settings)
    assert made.issuer is None and made.verifier is None and made.mint is None
