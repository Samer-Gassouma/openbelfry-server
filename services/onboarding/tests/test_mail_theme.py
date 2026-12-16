"""Mails in the community's own look (mailtheme.py, SRV-89): a theme folder restyles them and
takes Belfry's name out; without one every mail stays exactly as it was."""

from __future__ import annotations

import hashlib
import json
import types

import pytest
from fastapi.testclient import TestClient

from belfry_onboarding import branding, followers, mailer, mailtheme, mentions, theme
from belfry_onboarding.app import create_app

NAME = "Example Commons"
POSTS = [
    {
        "id": "a" * 64,
        "pubkey": "b" * 64,
        "created_at": 1765000000,
        "content": "Hello https://x.test/a and **bold**",
        "kind": 9,
        "tags": [["h", "general"]],
    }
]


def _svc(settings, folder: str):
    settings.theme_dir = folder
    settings.community_name = NAME
    settings.site_url = "https://ex.test"
    settings.public_url = "https://pass.ex.test"
    settings.console_url = "https://belfry.ex.test"
    settings.nip05_domain = "ex.test"
    theme.CURRENT = theme.load(settings)
    return types.SimpleNamespace(settings=settings)


@pytest.fixture(autouse=True)
def _plain(monkeypatch):
    """No branding read from a relay: its colour and logo are the defaults."""
    monkeypatch.setitem(branding._cache, "profile", {})
    monkeypatch.setattr(followers, "channel_label", lambda svc, c: "#general")
    yield
    theme.CURRENT = None


@pytest.fixture
def folder(tmp_path):
    d = tmp_path / "theme"
    d.mkdir()
    (d / "theme.json").write_text(
        json.dumps(
            {
                "name": NAME,
                "url": "https://commons.example",
                "footer": "Made together · [Our rules](/rules)",
                "wordmark": False,
            }
        )
    )
    (d / "custom.css").write_text(
        """/* the community's colours */
:root { --c-ink: #222222; --accent: #2a6f97; --bg: #fffdf5; --fg: var(--c-ink);
  --border: #00000022; --font-sans: 'Geist', system-ui, sans-serif; }
@media (prefers-color-scheme: dark) { :root { --bg: #0b0b0b; --accent: #ff00aa; } }
:root[data-theme] { --accent: #00ff00; }
"""
    )
    (d / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
    return d


def sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def test_without_a_theme_folder_every_mail_is_as_before(settings, tmp_path):
    """Hashes of the mails made by the code before SRV-89, with the same inputs."""
    svc = _svc(settings, str(tmp_path / "none"))
    assert not mailtheme.look(settings).custom
    _, confirm = followers.confirm_mail(svc, "tok1", followers.GENERAL, "weekly")
    assert sha(confirm) == "2163d38e8a0754a3041d5afabc4dab2d5563984fcea953dfddfa118e8a58ab37"
    f = {"token": "tok1", "frequency": "asap", "channel": followers.GENERAL}
    digest = followers.digest_mail(svc, f, POSTS, {"b" * 64: "Ada"})[1]
    assert sha(digest) == "c1463ba4accaef4cb05fbe540cb222a05f765836e460d2a6ec002d6cb9535e7c"
    plain = mailer.Mailer(settings)._html(
        ["Hi", ["see ", ("here", "https://x.test")]], ("https://x.test/c", "Go"), "foot", ["after"]
    )
    assert sha(plain) == "3f0174473e7d4103e10dad1584687c82508477eeef1ff43203cb8ab38ad97a9a"
    assert "#a4532b" in confirm


def test_an_empty_folder_is_no_theme(settings, tmp_path):
    (tmp_path / "theme").mkdir()
    (tmp_path / "theme" / "custom.css").write_text(":root{--accent:#2a6f97}")
    svc = _svc(settings, str(tmp_path / "theme"))
    _, confirm = followers.confirm_mail(svc, "tok1")
    assert "#2a6f97" not in confirm and "#a4532b" in confirm


def test_the_confirmation_mail_takes_the_theme(settings, folder):
    svc = _svc(settings, str(folder))
    _, html = followers.confirm_mail(svc, "tok1", followers.GENERAL, "weekly")
    assert "background:#2a6f97" in html and "color:#ffffff" in html  # white on the blue
    assert "background:#fffdf5" in html and "color:#222222" in html
    assert "1px solid #dddbd4" in html  # the border's alpha laid on the page colour
    assert "font-family:'Geist', system-ui, sans-serif" in html
    assert "#ff00aa" not in html and "#00ff00" not in html and "#0b0b0b" not in html
    assert "#a4532b" not in html and "#f4f0e8" not in html
    assert 'src="https://belfry.ex.test/theme/custom/logo.png?v=' in html
    assert "Made together · " in html
    assert '<a href="https://commons.example/rules"' in html  # a path made absolute
    assert "belfry" not in html.replace("belfry.ex.test", "").lower()


def test_digests_and_summaries_take_the_theme(settings, folder):
    svc = _svc(settings, str(folder))
    f = {"token": "tok1", "frequency": "asap", "channel": followers.GENERAL}
    html = followers.digest_mail(svc, f, POSTS, {"b" * 64: "Ada"})[1]
    assert 'href="https://x.test/a" style="color:#2a6f97"' in html
    assert "unsubscribe" in html and "Made together" in html and "#a4532b" not in html
    week = dict(f, frequency="weekly", channel="general")
    html = followers.summary_mail(svc, week, POSTS, {"b" * 64: "Ada"}, 2)[1]
    assert "#a4532b" not in html and "#2a6f97" in html and "Made together" in html


def test_a_light_accent_gives_dark_button_words_and_text_coloured_links(settings, folder):
    (folder / "custom.css").write_text(":root{--accent:#d6ff52}")
    lk = mailtheme.look(_svc(settings, str(folder)).settings)
    assert lk.on_accent == "#111111" and lk.link == lk.fg


def test_an_svg_only_theme_shows_the_name(settings, folder):
    (folder / "logo.png").unlink()
    (folder / "logo.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'/>")
    svc = _svc(settings, str(folder))
    _, html = followers.confirm_mail(svc, "tok1")
    assert "<img" not in html and f">{NAME}</span>" in html


def test_system_mails_take_the_theme(settings, folder):
    _svc(settings, str(folder))
    settings.smtp_host = ""
    mailer.SENT.clear()
    mailer.Mailer(settings).send(
        "ada@example.org", "Your code", ["Your code is 123456."], ("https://x.test", "Open")
    )
    msg = mailer.SENT[-1]
    html = msg.get_body(("html",)).get_content()
    text = msg.get_body(("plain",)).get_content()
    assert "background:#2a6f97" in html and "Made together" in html
    assert "belfry" not in html.replace("belfry.ex.test", "").lower()
    assert "Our rules (https://commons.example/rules)" in text


def test_the_mention_digest_takes_the_theme(settings, folder):
    svc = _svc(settings, str(folder))
    links = {"weekly": "https://x.test/w", "off": "https://x.test/o"}
    body, text = mentions.digest(svc, "Ada", POSTS, {}, NAME, "daily", "weekly", links)
    assert "Stop them" in body and "Made together" in body and "Made together" in text
    assert "belfry" not in body.replace("belfry.ex.test", "").lower()


def test_a_dead_follow_link_names_the_community(services, tmp_path, folder, monkeypatch):
    monkeypatch.setattr(followers, "odoo", lambda *a, **k: {"state": "unknown"})
    s = services.settings
    s.site_url, s.community_name = "https://belfry.test", NAME
    s.theme_dir = str(tmp_path / "none")
    with TestClient(create_app(services), base_url="https://belfry.test") as c:
        page = c.get("/follow?t=" + "x" * 20 + "&f=%3Cb%3Ehi").text
    assert f'<a href="https://belfry.test/">Subscribe again on the {NAME} website</a>' in page
    assert "<b>hi" not in page
    s.theme_dir = str(folder)
    with TestClient(create_app(services), base_url="https://belfry.test") as c:
        page = c.get("/follow?t=" + "x" * 20).text
    assert f'<a href="https://commons.example">Subscribe again on the {NAME} website</a>' in page
