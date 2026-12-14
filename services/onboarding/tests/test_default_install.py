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
