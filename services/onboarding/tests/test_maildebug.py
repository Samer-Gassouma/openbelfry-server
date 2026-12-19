"""SRV-130 / UI-92: the mailer records and logs what happened to each system mail (never an
address), and the set-up wizard's code step shows it under "Not received?" (maildebug.py)."""

# ruff: noqa: F811
from __future__ import annotations

import logging
import smtplib
import ssl
from types import SimpleNamespace

import pytest
from coincurve import PrivateKey
from fastapi.testclient import TestClient

from belfry_onboarding import maildebug, mailer

from .test_setup import first_session, folder, fresh, make_first_admin  # noqa: F401 — fixtures

TO = "ana.person@example.org"


def conf(host="smtp.lettermint.co", sender="belfry@commons.example"):
    return SimpleNamespace(
        community_name="Commons",
        mail_from=sender,
        nip05_domain="commons.example",
        smtp_host=host,
        smtp_port=587,
        smtp_encryption="starttls",
        smtp_user="lettermint",
        smtp_password="lm_token_1234567890",
    )


class Server:
    """A fake smtplib.SMTP: what it does at each stage is set on the class."""

    connect: Exception | None = None
    tls: Exception | None = None
    auth: Exception | None = None
    sender: tuple[int, bytes] = (250, b"OK")
    rcpt: dict[str, tuple[int, bytes]] = {}
    final: tuple[int, bytes] = (250, b"Message accepted for delivery id=abc123")

    def __init__(self, host, port, timeout=0):
        if Server.connect:
            raise Server.connect

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def starttls(self, context=None):
        if Server.tls:
            raise Server.tls

    def login(self, user, password):
        if Server.auth:
            raise Server.auth

    def data(self, body):
        return Server.final

    def send_message(self, msg, to_addrs):
        if Server.sender[0] != 250:
            raise smtplib.SMTPSenderRefused(*Server.sender, "belfry@commons.example")
        no = {r: Server.rcpt[r] for r in to_addrs if r in Server.rcpt}
        if len(no) == len(to_addrs):
            raise smtplib.SMTPRecipientsRefused(no)
        code, text = self.data(b"")
        if code != 250:
            raise smtplib.SMTPDataError(code, text)
        return no


@pytest.fixture
def smtp(monkeypatch):
    for k, v in (
        ("connect", None),
        ("tls", None),
        ("auth", None),
        ("sender", (250, b"OK")),
        ("rcpt", {}),
        ("final", (250, b"Message accepted for delivery id=abc123")),
    ):
        monkeypatch.setattr(Server, k, v)
    monkeypatch.setattr(smtplib, "SMTP", Server)
    mailer._outcomes.clear()
    maildebug._asked.clear()
    return Server


def code_mail(caplog, to=TO):
    with caplog.at_level(logging.INFO, logger="belfry_onboarding.mailer"):
        ok = mailer.Mailer(conf()).send(
            to, "123456 is your code", ["Your code: 123456"], kind="code"
        )
    return ok, "\n".join(r.getMessage() for r in caplog.records)


def no_address(text: str) -> None:
    assert "ana.person" not in text and TO not in text
    assert "123456" not in text  # nor the subject, which holds the code


# ── the mailer ──────────────────────────────────────────────────────────────────────────────
def test_an_accepted_mail_is_recorded_with_the_providers_reply(smtp, caplog):
    ok, logged = code_mail(caplog)
    assert ok
    out = mailer.last_outcome(TO.upper())
    assert out["result"] == "sent" and out["kind"] == "code" and out["code"] == 250
    assert out["text"] == "Message accepted for delivery id=abc123"
    assert out["host"] == "smtp.lettermint.co" and out["at"] > 0
    assert (
        "code mail" in logged and "accepted by smtp.lettermint.co: 250 Message accepted" in logged
    )
    assert "a•••@example.org" in logged
    no_address(logged)


def test_a_mail_refused_for_the_recipient(smtp, caplog):
    smtp.rcpt = {
        TO: (
            550,
            f"Recipient {TO} not in team. Unverified teams can send mail only to".encode(),
        )
    }
    ok, logged = code_mail(caplog)
    assert not ok
    out = mailer.last_outcome(TO)
    assert (out["result"], out["stage"], out["code"]) == ("refused", "rcpt", 550)
    assert "Unverified teams" in out["text"] and TO not in out["text"]
    assert (
        "refused by smtp.lettermint.co for the recipient: 550 Recipient a•••@example.org" in logged
    )
    no_address(logged)


def test_one_of_two_recipients_refused(smtp, caplog):
    other = "bo@example.net"
    smtp.rcpt = {other: (550, b"No such user")}
    with caplog.at_level(logging.INFO, logger="belfry_onboarding.mailer"):
        assert mailer.Mailer(conf()).send([TO, other], "Hello", ["Hi"])
    assert mailer.last_outcome(TO)["result"] == "sent"
    assert mailer.last_outcome(other)["result"] == "refused"
    assert mailer.last_outcome(other)["kind"] == "system"


def test_a_mail_refused_for_the_sender_and_for_the_message(smtp, caplog):
    smtp.sender = (550, b"The sending domain commons.example is not verified. See: https://x")
    ok, logged = code_mail(caplog)
    out = mailer.last_outcome(TO)
    assert not ok and (out["result"], out["stage"], out["code"]) == ("refused", "from", 550)
    assert "for the sender: 550 The sending domain commons.example is not verified" in logged
    smtp.sender = (250, b"OK")
    smtp.final = (550, b"5.7.1 not allowed")
    ok, logged = code_mail(caplog)
    out = mailer.last_outcome(TO)
    assert not ok and (out["result"], out["stage"], out["text"]) == (
        "refused",
        "data",
        "5.7.1 not allowed",
    )
    assert "for the message: 550 5.7.1 not allowed" in logged
    no_address(logged)


def test_a_refused_sign_in(smtp, caplog):
    smtp.auth = smtplib.SMTPAuthenticationError(535, b"5.7.8 Authentication failed")
    ok, logged = code_mail(caplog)
    out = mailer.last_outcome(TO)
    assert not ok and (out["result"], out["stage"], out["code"]) == ("refused", "auth", 535)
    assert "refused by smtp.lettermint.co at sign-in: 535 5.7.8 Authentication failed" in logged
    no_address(logged)


@pytest.mark.parametrize(
    "exc, stage, words",
    [
        (ConnectionRefusedError(111, "refused"), "connect", "it refused the connection"),
        (TimeoutError("timed out"), "connect", "it did not answer in time"),
        (OSError("network is unreachable"), "connect", "the connection failed"),
    ],
)
def test_a_provider_that_cannot_be_reached(smtp, caplog, exc, stage, words):
    smtp.connect = exc
    ok, logged = code_mail(caplog)
    out = mailer.last_outcome(TO)
    assert not ok and (out["result"], out["stage"], out["text"]) == ("failed", stage, words)
    assert f"could not reach smtp.lettermint.co, {words} ({type(exc).__name__})" in logged
    no_address(logged)


def test_a_failed_secure_connection(smtp, caplog):
    smtp.tls = ssl.SSLError("certificate verify failed")
    ok, _ = code_mail(caplog)
    out = mailer.last_outcome(TO)
    assert not ok and (out["result"], out["stage"]) == ("failed", "tls")
    assert out["text"] == "the secure connection (TLS) could not be set up"


def test_no_provider_is_recorded_too(smtp, caplog):
    s = conf(host="")
    with caplog.at_level(logging.INFO, logger="belfry_onboarding.mailer"):
        assert not mailer.Mailer(s).send(TO, "123456 is your code", ["x"], kind="code")
    assert mailer.last_outcome(TO)["text"] == mailer.NO_PROVIDER
    no_address("\n".join(r.getMessage() for r in caplog.records))


def test_outcomes_are_bounded_and_forgotten(smtp, monkeypatch):
    for i in range(mailer.OUTCOME_KEEP + 30):
        mailer._record([f"p{i}@example.org"], {"kind": "code", "result": "sent"})
    assert len(mailer._outcomes) == mailer.OUTCOME_KEEP
    assert mailer.last_outcome("p0@example.org") is None
    last = f"p{mailer.OUTCOME_KEEP + 29}@example.org"
    assert mailer.last_outcome(last)["result"] == "sent"
    real = mailer.time.time
    monkeypatch.setattr(mailer.time, "time", lambda: real() + mailer.OUTCOME_SECONDS + 5)
    assert mailer.last_outcome(last) is None


def test_a_reply_is_cleaned():
    raw = b"550 bad\r\nthing\x00\x1b[31m <script>x</script> " + b"a" * 500
    out = mailer.clean_reply(raw, [TO])
    assert len(out) == mailer.REPLY_MAX and out.endswith("…")
    assert "\n" not in out and "\x00" not in out and "\x1b" not in out
    assert mailer.clean_reply(f"no {TO.upper()} here", [TO]) == "no a•••@example.org here"


# ── DNS ─────────────────────────────────────────────────────────────────────────────────────
def dns(records):
    asked = []

    def resolve(name, rtype):
        asked.append((name, rtype))
        got = records.get((name, rtype), [])
        if isinstance(got, Exception):
            raise got
        return got

    resolve.asked = asked
    return resolve


def verdicts(checks):
    return {c["id"]: c["verdict"] for c in checks}


def test_lettermint_checks_only_what_is_fixed(monkeypatch):
    fake = dns(
        {
            ("lm-bounces.commons.example", "CNAME"): ["bounces.lmta.net."],
            ("_dmarc.commons.example", "TXT"): ["v=DMARC1; p=none; rua=mailto:x@commons.example"],
        }
    )
    monkeypatch.setattr(maildebug, "RESOLVE", fake)
    checks = maildebug.dns_checks(conf())
    assert verdicts(checks) == {"return": "ok", "dmarc": "ok"}
    # DKIM names are the account's own: never asked, never a cross
    assert not any("_domainkey" in name for name, _ in fake.asked)
    lines = maildebug.check_lines("smtp.lettermint.co", checks)
    texts = [(x["mark"], x["text"]) for x in lines]
    assert ("✓", "Return-Path and SPF: lm-bounces.commons.example is in place.") in texts
    assert ("✓", "DMARC: found, policy none.") in texts
    dkim = [x for x in lines if x["text"].startswith("DKIM")]
    assert dkim and dkim[0]["mark"] == "" and "dash.lettermint.co" in dkim[0]["text"]


def test_lettermint_missing_and_wrong_records(monkeypatch):
    monkeypatch.setattr(maildebug, "RESOLVE", dns({}))
    checks = maildebug.dns_checks(conf())
    assert verdicts(checks) == {"return": "missing", "dmarc": "missing"}
    lines = [(x["mark"], x["text"]) for x in maildebug.check_lines("smtp.lettermint.co", checks)]
    assert (
        "✗",
        "Return-Path and SPF: no record. Add a CNAME record named lm-bounces.commons.example "
        "with the value bounces.lmta.net",
    ) in lines
    assert any(m == "✗" and "TXT record named _dmarc.commons.example" in t for m, t in lines)
    monkeypatch.setattr(
        maildebug,
        "RESOLVE",
        dns(
            {
                ("lm-bounces.commons.example", "CNAME"): ["parking.example.net."],
                ("_dmarc.commons.example", "TXT"): ["v=DMARC1; p=reject; aspf=s"],
            }
        ),
    )
    checks = maildebug.dns_checks(conf())
    assert verdicts(checks) == {"return": "wrong", "dmarc": "ok"}
    lines = [(x["mark"], x["text"]) for x in maildebug.check_lines("smtp.lettermint.co", checks)]
    assert any(m == "✗" and "holds something else (parking.example.net.)" in t for m, t in lines)
    assert any(m == "✗" and "aspf=s to aspf=r" in t for m, t in lines)


def test_dmarc_of_a_parent_and_dns_that_does_not_answer(monkeypatch):
    s = conf(sender="belfry@town.commons.example")
    monkeypatch.setattr(
        maildebug,
        "RESOLVE",
        dns(
            {
                ("lm-bounces.town.commons.example", "CNAME"): OSError("DNS: Timeout"),
                ("_dmarc.commons.example", "TXT"): ["v=DMARC1; p=reject; sp=quarantine"],
            }
        ),
    )
    checks = maildebug.dns_checks(s)
    assert verdicts(checks) == {"return": "unknown", "dmarc": "ok"}
    lines = [(x["mark"], x["text"]) for x in maildebug.check_lines("smtp.lettermint.co", checks)]
    assert ("✓", "DMARC: found, policy quarantine (from _dmarc.commons.example).") in lines
    assert any(m == "?" and "could not be checked" in t for m, t in lines)


def test_resend_records_and_its_own_word(monkeypatch):
    s = conf(host="smtp.resend.com")
    s.smtp_password = "re_key_12345678"
    monkeypatch.setattr(
        maildebug,
        "RESOLVE",
        dns(
            {
                ("resend._domainkey.commons.example", "TXT"): ["p=MIGfMA0GCS"],
                ("send.commons.example", "MX"): ["10 feedback-smtp.eu-west-1.amazonses.com."],
            }
        ),
    )
    checks = maildebug.dns_checks(s)
    assert verdicts(checks) == {"dkim": "ok", "spf": "missing", "return": "ok", "dmarc": "missing"}
    lines = maildebug.check_lines("smtp.resend.com", checks)
    spf = next(x for x in lines if x["text"].startswith("SPF"))
    assert spf["mark"] == "✗" and "v=spf1 include:amazonses.com ~all" in spf["text"]
    dmarc = next(x for x in lines if x["text"].startswith("DMARC"))
    assert dmarc["mark"] == ""  # Resend verifies without one: said, not crossed
    assert not any(x["text"].startswith("DKIM: its record names") for x in lines)

    calls = []

    def http(url, params=None, headers=None, timeout=0):
        calls.append((url, headers))
        return SimpleNamespace(
            status_code=200,
            json=lambda: {"data": [{"name": "commons.example", "status": "pending"}]},
        )

    monkeypatch.setattr(maildebug, "HTTP", http)
    st = maildebug.provider_status(s)
    assert st == {"provider": "Resend", "domain": "commons.example", "state": "pending"}
    assert calls[0][0] == "https://api.resend.com/domains"
    assert maildebug.status_lines(st)[0]["mark"] == "✗"
    monkeypatch.setattr(
        maildebug, "HTTP", lambda *a, **k: SimpleNamespace(status_code=401, json=lambda: {})
    )
    assert maildebug.provider_status(s) is None  # a sending-only key: nothing to say


def test_lettermint_is_never_asked_over_its_api(monkeypatch):
    def http(*a, **k):
        raise AssertionError("no API call with a project token")

    monkeypatch.setattr(maildebug, "HTTP", http)
    assert maildebug.provider_status(conf()) is None


def test_the_lines_of_an_attempt():
    host = "smtp.lettermint.co"
    assert (
        maildebug.attempt_lines("Lettermint", host, None)[0]["text"] == "No mail has been sent yet."
    )
    sent = {"at": 1700000000, "result": "sent", "code": 250, "text": "Message accepted id=1"}
    assert maildebug.attempt_lines("Lettermint", host, sent) == [
        {
            "mark": "✓",
            "at": 1700000000,
            "text": "accepted by Lettermint (250 Message accepted id=1)",
        }
    ]
    no = {
        "at": 5,
        "result": "refused",
        "stage": "rcpt",
        "code": 550,
        "text": "Recipient a•••@example.org not in team. Unverified teams can send mail only to…",
    }
    lines = maildebug.attempt_lines("Lettermint", host, no)
    assert lines[0]["text"].startswith("refused by Lettermint for the recipient: 550 Recipient")
    assert "has not approved this account yet" in lines[1]["text"]
    down = {
        "at": 5,
        "result": "failed",
        "stage": "connect",
        "code": 0,
        "text": "it did not answer in time",
    }
    assert maildebug.attempt_lines("Lettermint", host, down)[0]["text"] == (
        "could not reach Lettermint (it did not answer in time)"
    )


# ── the wizard ──────────────────────────────────────────────────────────────────────────────
@pytest.fixture
def waiting(fresh, folder, odoo, authentik, keycast, monkeypatch, smtp):
    """The first admin exists and mail is on: the wizard is at its code step."""
    _, csrf = first_session(fresh, folder)
    r = make_first_admin(fresh, folder, csrf, PrivateKey().public_key_xonly.format().hex())
    assert r.status_code == 200, r.text
    s = fresh.app.state.services.settings
    s.smtp_host, s.mail_from = "smtp.lettermint.co", f"Belfry <belfry@{s.nip05_domain}>"
    fake = dns({(f"lm-bounces.{s.nip05_domain}", "CNAME"): ["bounces.lmta.net."]})
    monkeypatch.setattr(maildebug, "RESOLVE", fake)
    return fresh, csrf, fake, s


def test_the_code_step_has_the_expander(waiting):
    fresh, _, _, _ = waiting
    page = fresh.get("/setup").text
    assert '<details data-mail-debug><summary class="quiet">Not received?</summary>' in page
    assert "'/setup/mail-debug'" in page and "textContent" in page


def test_the_claimant_sees_what_happened(waiting, smtp):
    fresh, csrf, _, s = waiting
    r = fresh.post("/setup/mail-debug", json={"csrf": csrf})
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    d = r.json()
    texts = [x["text"] for x in d["lines"]]
    assert texts[0] == f"Sent from belfry@{s.nip05_domain} through Lettermint."
    assert texts[1] == "No mail has been sent yet."
    assert texts[-1] == "Check your spam folder. Then 'Send a new code'."
    assert "xavier@example.org" not in r.text  # the address itself is never in the answer
    # a refused mail, with words that try to be markup
    evil = (
        b"<script>alert(1)</script> Recipient xavier@example.org not in team.\r\n\x07" + b"z" * 400
    )
    smtp.rcpt = {"xavier@example.org": (550, evil)}
    assert not mailer.Mailer(s).send("xavier@example.org", "1 is your code", ["x"], kind="code")
    d = fresh.post("/setup/mail-debug", json={"csrf": csrf}).json()
    line = d["lines"][1]
    assert line["mark"] == "✗" and line["at"] > 0
    assert line["text"].startswith("refused by Lettermint for the recipient: 550 <script>alert(1)")
    assert "xavier@example.org" not in line["text"] and "\x07" not in line["text"]
    assert len(d["attempt"]["text"]) <= mailer.REPLY_MAX
    assert "has not approved this account yet" in d["lines"][2]["text"]
    # the answer is JSON: the page sets it as text, never as HTML
    assert r.headers["content-type"].startswith("application/json")


def test_others_learn_nothing(waiting):
    fresh, csrf, fake, _ = waiting
    before = len(fake.asked)
    stranger = TestClient(fresh.app, base_url="https://belfry.belfry.test")
    assert stranger.post("/setup/mail-debug", json={"csrf": csrf}).status_code == 403
    assert stranger.post("/setup/mail-debug", json={}).status_code == 403
    assert stranger.get("/setup/mail-debug").status_code in (403, 404, 405)
    # the claimant without the page's csrf, or from another origin
    assert fresh.post("/setup/mail-debug", json={"csrf": "x"}).status_code == 403
    r = fresh.post(
        "/setup/mail-debug", json={"csrf": csrf}, headers={"Origin": "https://evil.example"}
    )
    assert r.status_code == 403 and "lines" not in r.json()
    assert len(fake.asked) == before  # and nothing was looked up for them


def test_an_open_session_is_refused_once_someone_claimed(
    fresh, folder, odoo, authentik, keycast, smtp
):
    first = fresh.get("/setup")
    csrf = first.text.split('data-csrf="')[1].split('"')[0]
    other = TestClient(fresh.app, base_url="https://belfry.belfry.test")
    other_csrf = other.get("/setup").text.split('data-csrf="')[1].split('"')[0]
    # before anyone claimed: an open session gets no more than "no mail provider"
    d = other.post("/setup/mail-debug", json={"csrf": other_csrf}).json()
    assert d["ready"] is False and "checks" not in d
    assert (
        make_first_admin(
            fresh, folder, csrf, PrivateKey().public_key_xonly.format().hex()
        ).status_code
        == 200
    )
    assert other.post("/setup/mail-debug", json={"csrf": other_csrf}).status_code == 403


def test_dns_is_asked_once_per_ten_seconds_per_session(waiting, monkeypatch):
    fresh, csrf, fake, _ = waiting
    now = [1000.0]
    monkeypatch.setattr(maildebug.time, "monotonic", lambda: now[0])
    a = fresh.post("/setup/mail-debug", json={"csrf": csrf}).json()
    n = len(fake.asked)
    assert n > 0
    now[0] += 4
    b = fresh.post("/setup/mail-debug", json={"csrf": csrf}).json()
    assert len(fake.asked) == n and b["checks"] == a["checks"]
    now[0] += maildebug.EVERY
    fresh.post("/setup/mail-debug", json={"csrf": csrf})
    assert len(fake.asked) == 2 * n


def test_send_a_new_code_leaves_a_record(waiting, smtp, caplog, tmp_path):
    """With the belfry's own register the code mail goes through this mailer, as a "code"."""
    from belfry_onboarding.register import Register

    fresh, csrf, _, s = waiting
    fresh.app.state.services.odoo = Register(tmp_path / "register.sqlite", s)
    with caplog.at_level(logging.INFO, logger="belfry_onboarding.mailer"):
        r = fresh.post("/setup/verify/send", json={"csrf": csrf})
    assert r.status_code == 200, r.text
    out = mailer.last_outcome("xavier@example.org")
    assert out["kind"] == "code" and out["result"] == "sent"
    d = fresh.post("/setup/mail-debug", json={"csrf": csrf}).json()
    assert d["lines"][1]["text"].startswith("accepted by Lettermint (250 Message accepted")
    logged = "\n".join(x.getMessage() for x in caplog.records if x.name.endswith("mailer"))
    assert "code mail" in logged and "xavier@example.org" not in logged
    # UI-93: a refused one is said on the code step itself, and the expander tells too
    smtp.final = (550, b"5.7.1 not allowed")
    r = fresh.post("/setup/verify/send", json={"csrf": csrf})
    assert r.status_code == 502
    assert r.json()["message"] == (
        "The code was not sent: refused by Lettermint for the message: 550 5.7.1 not allowed."
    )
    d = fresh.post("/setup/mail-debug", json={"csrf": csrf}).json()
    assert d["lines"][1]["text"] == "refused by Lettermint for the message: 550 5.7.1 not allowed"
