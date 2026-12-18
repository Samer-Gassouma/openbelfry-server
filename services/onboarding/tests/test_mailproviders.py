"""UI-91: a code screen says from which address the code comes, and opens a known mailbox."""

from __future__ import annotations

import html
import json
import re

import pytest

from belfry_onboarding import mailer, mailproviders, passlogin
from belfry_onboarding.mailproviders import provider_for

SENDER = "belfry@belfry.test"
GMAIL = "https://mail.google.com/mail/u/0/#search/from%3Abelfry%40belfry.test"
SPAM = "If you don't see it, look in your spam folder."


@pytest.mark.parametrize(
    "address, label, url",
    [
        ("ana@gmail.com", "Open Gmail", GMAIL),
        ("ana@googlemail.com", "Open Gmail", GMAIL),
        ("ana@outlook.com", "Open Outlook", "https://outlook.live.com/mail/"),
        ("ana@hotmail.com", "Open Outlook", "https://outlook.live.com/mail/"),
        ("ana@live.com", "Open Outlook", "https://outlook.live.com/mail/"),
        ("ana@msn.com", "Open Outlook", "https://outlook.live.com/mail/"),
        ("ana@hotmail.fr", "Open Outlook", "https://outlook.live.com/mail/"),
        ("ana@outlook.fr", "Open Outlook", "https://outlook.live.com/mail/"),
        ("ana@live.fr", "Open Outlook", "https://outlook.live.com/mail/"),
        ("ana@hotmail.co.uk", "Open Outlook", "https://outlook.live.com/mail/"),
        ("ana@yahoo.com", "Open Yahoo Mail", "https://mail.yahoo.com/"),
        ("ana@yahoo.fr", "Open Yahoo Mail", "https://mail.yahoo.com/"),
        ("ana@yahoo.co.uk", "Open Yahoo Mail", "https://mail.yahoo.com/"),
        ("ana@ymail.com", "Open Yahoo Mail", "https://mail.yahoo.com/"),
        ("ana@icloud.com", "Open iCloud Mail", "https://www.icloud.com/mail"),
        ("ana@me.com", "Open iCloud Mail", "https://www.icloud.com/mail"),
        ("ana@mac.com", "Open iCloud Mail", "https://www.icloud.com/mail"),
        ("ana@proton.me", "Open Proton Mail", "https://mail.proton.me/"),
        ("ana@protonmail.com", "Open Proton Mail", "https://mail.proton.me/"),
        ("ana@pm.me", "Open Proton Mail", "https://mail.proton.me/"),
        ("ana@fastmail.com", "Open Fastmail", "https://app.fastmail.com/"),
        ("ana@fastmail.fm", "Open Fastmail", "https://app.fastmail.com/"),
    ],
)
def test_each_family_has_its_button(address, label, url):
    assert provider_for(address, SENDER) == (label, url)


def test_the_domain_is_matched_exactly_whatever_its_case():
    assert provider_for("  Ana.B@GMail.COM ", SENDER) == ("Open Gmail", GMAIL)
    # without a sender Gmail just opens
    assert provider_for("ana@gmail.com") == ("Open Gmail", "https://mail.google.com/")
    for other in (
        "ana@example.org",
        "ana@gmail.com.evil.example",
        "ana@notgmail.com",
        "ana@mail.gmail.com",
        "ana@gmail.co",
        "ana@yahoo.evil",
    ):
        assert provider_for(other, SENDER) is None


@pytest.mark.parametrize(
    "bad", ["", "gmail.com", "@gmail.com", "ana@", "a@b@gmail.com", "an a@gmail.com", None, "ana"]
)
def test_a_malformed_address_gets_no_button(bad):
    assert provider_for(bad, SENDER) is None


def test_only_the_sender_varies_in_a_link_and_it_is_encoded():
    odd = 'be"l<fry>&x=1@belfry.test'
    label, url = provider_for("ana@gmail.com", odd)
    assert url.startswith("https://mail.google.com/mail/u/0/#search/from%3A")
    assert not set('"<>& ') & set(url)
    # the other providers' links are fixed
    assert provider_for("ana@yahoo.com", odd)[1] == "https://mail.yahoo.com/"
    assert "<fry>" not in mailproviders.sentence(odd) and "<fry>" not in mailproviders.button(odd)


def test_the_script_gets_the_same_table():
    d = mailproviders.data(SENDER)
    assert d["from"] == SENDER
    for domain, i in d["domains"].items():
        assert tuple(d["open"][i]) == provider_for(f"x@{domain}", SENDER)
    b = mailproviders.button(SENDER)
    assert " hidden>" in b and 'target="_blank" rel="noopener"' in b and "href=" not in b
    table = json.loads(html.unescape(re.search(r'data-providers="([^"]+)"', b).group(1)))
    assert table == json.loads(json.dumps(d))
    shown = mailproviders.button(SENDER, "ana@gmail.com")
    assert f'href="{html.escape(GMAIL)}"' in shown and ">Open Gmail</a>" in shown
    assert " hidden" not in shown


def test_the_sentence_names_the_sender_only_when_there_is_one():
    s = mailproviders.sentence(SENDER)
    assert f'It comes from <span class="from">{SENDER}</span>. </span>{SPAM}' in s
    none = mailproviders.sentence("")
    assert "data-mail-from hidden" in none and none.endswith(SPAM)


def test_the_sender_is_the_mailers_own(settings):
    settings.nip05_domain = "belfry.test"
    settings.smtp_host, settings.mail_from = "", ""
    assert not mailer.ready(settings) and mailer.shown_sender(settings) == ""
    settings.smtp_host = "mailpit"  # the local catch-all of an install without a provider
    assert mailer.shown_sender(settings) == ""
    settings.smtp_host = "smtp.lettermint.co"
    assert mailer.shown_sender(settings) == "belfry@belfry.test"
    settings.mail_from = "Village Hall <hello@village.example>"
    assert mailer.shown_sender(settings) == "hello@village.example"
    assert mailer.Mailer(settings).sender().endswith("<hello@village.example>")
    settings.mail_from = "hello@village.example"
    assert mailer.from_address(settings) == "hello@village.example"


def flow(email: str = "") -> dict:
    f = passlogin.new_flow()
    if email:
        f["pending"] = {"email": email}
    return f


def test_the_sign_in_page_says_where_the_code_comes_from(services):
    s = services.settings
    s.nip05_domain, s.smtp_host, s.mail_from = "belfry.test", "smtp.resend.com", ""
    page = passlogin.page(services, flow("ana@gmail.com"))
    assert 'we sent to <strong class="to">ana@gmail.com</strong>.' in page
    assert f'It comes from <span class="from">{SENDER}</span>. </span>{SPAM}</p>' in page
    assert f'href="{html.escape(GMAIL)}"' in page and ">Open Gmail</a>" in page
    assert "function openMail" in page  # the script does the same for an address typed here
    # another domain: the sentence, no button
    page = passlogin.page(services, flow("ana@example.org"))
    assert SPAM in page and "Open Gmail</a>" not in page and "data-open-mail" in page
    assert re.search(r"<a [^>]*data-open-mail[^>]* hidden></a>", page)
    # nothing typed yet
    assert re.search(r"<a [^>]*data-open-mail[^>]* hidden></a>", passlogin.page(services, flow()))


def test_without_a_mail_provider_no_sender_is_named(services):
    s = services.settings
    s.nip05_domain, s.smtp_host = "belfry.test", "mailpit"
    page = passlogin.page(services, flow("ana@gmail.com"))
    assert "data-mail-from hidden" in page and SPAM in page and SENDER not in page
    assert 'href="https://mail.google.com/"' in page and ">Open Gmail</a>" in page
