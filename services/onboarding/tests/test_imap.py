"""Mail apps: IMAP mailboxes and SMTP submission (imap.py, mail.submit, docs/imap.md)."""

from __future__ import annotations

from pathlib import Path

import pytest

from belfry_onboarding import checkin, discovery, imap, mail, whois
from belfry_onboarding.holder_invites import ApiError

from .test_mail import ANA_PUB, m, message  # noqa: F401 — the fixture

BEA = "b" * 64  # a member of the closed group
GUEST = "c" * 64
AGENT = "d" * 64
OTHER = "e" * 64  # a member with no mailbox


@pytest.fixture
def im(m, monkeypatch, tmp_path):  # noqa: F811
    s = m.settings
    s.imap = True
    s.register_path = str(tmp_path / "register.sqlite")
    monkeypatch.setattr(imap, "SCRYPT_N", 2**10)
    monkeypatch.setattr(imap, "_stores", {})
    monkeypatch.setattr(imap, "_fails", {})
    monkeypatch.setattr(
        whois,
        "kinds",
        lambda svc: {
            ANA_PUB: "member",
            BEA: "member",
            OTHER: "member",
            GUEST: "guest",
            AGENT: "agent",
        },
    )
    names = {"ana": ANA_PUB, "bea": BEA}
    monkeypatch.setattr(m.keycast, "pubkey_for_name", lambda n: names.get(n))
    monkeypatch.setattr(
        imap, "address_of", lambda svc, a: "ana@belfry.test" if a == ANA_PUB else ""
    )
    calls: list = []
    held: dict = {}

    def doveadm(svc, command, params):
        if command in ("mailboxList", "expunge", "mailboxDelete"):
            # Dovecot finds the mailbox through the userdb: unknown there, nothing is done
            if imap.userdb_answer(svc, {"user": params["user"]})[0] != "ok":
                raise RuntimeError("User doesn't exist")
        calls.append((command, params))
        if command == "mailboxCryptokeyGenerate":
            # what Dovecot's userdb is told while it makes the keys: asked from another thread,
            # as Dovecot asks over HTTP (a lock held across doveadm would hang here)
            import threading

            t = threading.Thread(
                target=lambda: held.update(during=imap.userdb_answer(svc, {"user": params["user"]}))
            )
            t.start()
            t.join(5)
            assert not t.is_alive(), "the userdb lookup hung while the keys were made"
        if command == "mailboxList":
            return [{"mailbox": "INBOX"}, {"mailbox": "hello@belfry.test"}]
        return []

    monkeypatch.setattr(imap, "doveadm", doveadm)
    delivered: list = []
    monkeypatch.setattr(imap, "lmtp", lambda svc, box, data: delivered.append((box, data)))
    m.imap_calls, m.imap_held, m.delivered = calls, held, delivered
    return m


def code_of(fn) -> tuple[int, str]:
    with pytest.raises(ApiError) as exc:
        fn()
    return exc.value.status, exc.value.error


def turn_on(im, who=ANA_PUB, name="Laptop") -> dict:
    return imap.api(im, who, {"action": "on", "name": name})


# ── the secret, the passwords ───────────────────────────────────────────────────────────────
def test_the_mailbox_secret_opens_only_with_its_password(monkeypatch):
    monkeypatch.setattr(imap, "SCRYPT_N", 2**10)
    secret = b"s" * 32
    password, row = imap.make_password(ANA_PUB, "x", secret, set())
    assert len(password) == 23 and password[:5] == row["id"]
    check, priv = imap.derive(imap.normalize(password)[5:], row["salt"])
    assert check == row["check_"]
    assert imap.unwrap(row["wrap"], priv) == secret
    _, other = imap.derive("wrongwrongwrong", row["salt"])
    with pytest.raises(Exception):  # noqa: B017 — AES-GCM refuses
        imap.unwrap(row["wrap"], other)
    # typed in capitals, without dashes: the same password
    assert imap.normalize(password.upper().replace("-", " ")) == imap.normalize(password)
    # nothing in the row is the secret or the password
    assert secret not in row["wrap"] and password.encode() not in b"".join(
        v for v in row.values() if isinstance(v, bytes)
    )


# ── off by default ──────────────────────────────────────────────────────────────────────────
def test_off_nothing_happens(m, monkeypatch, tmp_path):  # noqa: F811
    m.settings.register_path = str(tmp_path / "register.sqlite")
    monkeypatch.setattr(imap, "_stores", {})
    assert m.settings.imap is False
    assert code_of(lambda: imap.api(m, ANA_PUB, {"action": "on", "name": "x"})) == (409, "imap_off")
    assert imap.document(m.settings) is None and "imap" not in discovery.document(m.settings)
    assert imap.auth_answer(m, {"user": "ana", "password": "x"}) == ("unknown", {})
    seen = []
    monkeypatch.setattr(imap, "lmtp", lambda *a: seen.append(a))
    code, _ = mail.deliver(m, message(), "203.0.113.5", "h", "bob@example.org", ["ana@belfry.test"])
    assert code == 250 and seen == []
    assert imap.after_delivery(m, [ANA_PUB], [], b"x", {}) is None
    assert not Path(tmp_path / "imap.sqlite").exists()  # no store is ever made


def test_on_the_belfry_tells_apps_where_to_connect(im):
    assert imap.document(im.settings) == {
        "host": "belfry.test",
        "imap": 993,
        "smtp": 465,
        "submission": 587,
    }
    assert discovery.document(im.settings)["imap"]["host"] == "belfry.test"


def test_the_setting_is_read_from_text(settings):
    """Docker passes "1" / "0" as text (the outage of 2026-11-23 came from a setting that did
    not take text)."""
    from belfry_onboarding.settings import Settings

    assert Settings.model_fields["imap"].default is False
    data = settings.model_dump(by_alias=True)
    for text, want in (("1", True), ("0", False), ("", False)):
        assert Settings.model_validate({**data, "IMAP": text}).imap is want


# ── the API ─────────────────────────────────────────────────────────────────────────────────
def test_members_only(im):
    assert code_of(lambda: turn_on(im, GUEST)) == (403, "guest")
    assert code_of(lambda: turn_on(im, AGENT)) == (403, "agent")
    assert code_of(lambda: turn_on(im, "f" * 64)) == (403, "not_member")


def test_turning_on_makes_keys_locked_by_a_secret_only_a_password_opens(im):
    got = turn_on(im)
    assert got["on"] is True and len(got["password"]) == 23
    assert got["server"]["imap"] == {"port": 993, "security": "tls"}
    assert got["server"]["username"] == "ana@belfry.test"
    [(command, params)] = im.imap_calls
    box = params["user"]
    assert command == "mailboxCryptokeyGenerate" and params["userKeyOnly"] is True
    assert box.startswith("m") and ANA_PUB not in box  # a random name, not the member's
    # Dovecot got the secret only while it made the keys
    state, during = im.imap_held["during"]
    assert state == "ok" and len(during["mail_crypt_private_password"]) == 64
    assert imap.userdb_answer(im, {"user": box}) == ("ok", {"home": f"/srv/mail/{box}"})
    # the password opens it, and gives Dovecot the same secret
    state, fields = imap.auth_answer(im, {"user": "ana@belfry.test", "password": got["password"]})
    assert state == "ok" and fields["user"] == box
    assert fields["userdb_mail_crypt_private_password"] == during["mail_crypt_private_password"]
    st = imap.status(im, ANA_PUB)
    assert st["on"] and [p["ready"] for p in st["passwords"]] == [True]
    assert st["passwords"][0]["last_used"]
    assert code_of(lambda: turn_on(im)) == (409, "already_on")


def test_a_login_that_does_not_pass(im, monkeypatch):
    got = turn_on(im)
    pw = got["password"]
    assert imap.auth_answer(im, {"user": "ana", "password": pw})[0] == "ok"  # the bare name
    assert imap.auth_answer(im, {"user": "ana@belfry.test", "password": pw[:-1] + "x"})[0] in (
        "fail",
    )
    assert imap.auth_answer(im, {"user": "ana@elsewhere.org", "password": pw})[0] == "unknown"
    assert imap.auth_answer(im, {"user": "bea@belfry.test", "password": pw})[0] == "unknown"
    # another member's password never opens this mailbox
    turn_on(im, BEA)
    bea_pw = imap.api(im, BEA, {"action": "create", "name": "x"})["password"]
    assert imap.auth_answer(im, {"user": "ana", "password": bea_pw})[0] == "fail"
    # no longer a member: refused
    monkeypatch.setattr(whois, "kinds", lambda svc: {ANA_PUB: "guest"})
    assert imap.auth_answer(im, {"user": "ana", "password": pw})[0] == "fail"


def test_too_many_wrong_passwords_lock_the_mailbox_for_a_while(im):
    pw = turn_on(im)["password"]
    for _ in range(imap.FAILS_PER_BOX):
        assert imap.auth_answer(im, {"user": "ana", "password": "aaaaa-bbbbb-ccccc-ddddd"})[0] == (
            "fail"
        )
    assert imap.auth_answer(im, {"user": "ana", "password": pw})[0] == "fail"


def test_a_second_password_waits_until_a_working_one_logs_in(im):
    first = turn_on(im)["password"]
    second = imap.api(im, ANA_PUB, {"action": "create", "name": "Phone"})
    assert second["ready"] is False
    assert imap.auth_answer(im, {"user": "ana", "password": second["password"]})[0] == "fail"
    assert imap.auth_answer(im, {"user": "ana", "password": first})[0] == "ok"
    ok, fields = imap.auth_answer(im, {"user": "ana", "password": second["password"]})
    assert ok == "ok" and fields["userdb_mail_crypt_private_password"]
    # with a working password typed in, a new one works at once
    third = imap.api(im, ANA_PUB, {"action": "create", "name": "Tablet", "unlock": first})
    assert third["ready"] is True
    assert code_of(
        lambda: imap.api(im, ANA_PUB, {"action": "create", "name": "x", "unlock": "nope"})
    ) == (401, "wrong_unlock")
    assert code_of(lambda: imap.api(im, ANA_PUB, {"action": "create", "name": ""})) == (
        422,
        "invalid",
    )


def test_passwords_are_deleted_one_by_one_but_never_the_last_working_one(im):
    got = turn_on(im)
    waiting = imap.api(im, ANA_PUB, {"action": "create", "name": "Phone"})
    assert code_of(lambda: imap.api(im, ANA_PUB, {"action": "delete", "id": got["id"]})) == (
        409,
        "last_password",
    )
    assert imap.api(im, ANA_PUB, {"action": "delete", "id": waiting["id"]}) == {
        "deleted": waiting["id"]
    }
    assert imap.auth_answer(im, {"user": "ana", "password": waiting["password"]})[0] == "fail"
    assert code_of(lambda: imap.api(im, ANA_PUB, {"action": "delete", "id": "zzzzz"})) == (
        404,
        "unknown_password",
    )
    for i in range(imap.MAX_PASSWORDS - 1):
        imap.api(im, ANA_PUB, {"action": "create", "name": f"n{i}"})
    assert code_of(lambda: imap.api(im, ANA_PUB, {"action": "create", "name": "x"})) == (
        409,
        "too_many",
    )


def test_turning_off_deletes_the_mailbox(im):
    pw = turn_on(im)["password"]
    box = im.imap_calls[0][1]["user"]
    assert imap.api(im, ANA_PUB, {"action": "off"}) == {"on": False, "deleted": True}
    assert imap.store(im).passwords(ANA_PUB) == [] and imap.store(im).box(ANA_PUB) is None
    commands = [c for c, _ in im.imap_calls]
    assert (
        "expunge" in commands
        and ("mailboxDelete", {"user": box, "mailbox": ["hello@belfry.test"]}) in im.imap_calls
    )
    assert imap.auth_answer(im, {"user": "ana", "password": pw})[0] == "unknown"
    assert imap.userdb_answer(im, {"user": box})[0] == "unknown"
    assert code_of(lambda: imap.api(im, ANA_PUB, {"action": "off"})) == (409, "not_on")


def test_no_mailbox_when_dovecot_does_not_answer(im, monkeypatch):
    def down(svc, command, params):
        raise OSError("refused")

    monkeypatch.setattr(imap, "doveadm", down)
    assert code_of(lambda: turn_on(im)) == (503, "imap_unavailable")
    assert imap.store(im).box(ANA_PUB) is None


# ── delivery ────────────────────────────────────────────────────────────────────────────────
def _group(monkeypatch, closed=True, members=None, private=False):
    members = {ANA_PUB, BEA, GUEST, OTHER} if members is None else members
    monkeypatch.setattr(
        checkin,
        "group_state",
        lambda svc, g: checkin.GroupState(
            group=g,
            relay_admins=set(),
            creator=BEA,
            by_role=set(),
            stewards=set(),
            members=set(members),
            closed=closed,
        ),
    )
    monkeypatch.setattr(mail, "private_group", lambda svc, g: private)
    from belfry_onboarding import mailforward

    monkeypatch.setattr(mailforward, "alias", lambda svc, g: "hello")


def test_who_gets_which_copy(im, monkeypatch):
    turn_on(im)
    turn_on(im, BEA)
    _group(monkeypatch)
    raw = message(extra="X-Belfry-Folder: INBOX/../../evil\r\n")
    boxes = {imap.store(im).box(ANA_PUB): "ana", imap.store(im).box(BEA): "bea"}
    got = imap.copies(im, [ANA_PUB], ["hello-1234"], raw, {"aligned": True})
    seen = sorted((boxes[b], what) for b, _, what in got)
    # Ana: her inbox and the group's folder; Bea: the group's folder (no copy for the guest or
    # the member without a mailbox)
    assert seen == [("ana", "group"), ("ana", "inbox"), ("bea", "group")]
    for _, data, what in got:
        assert b"evil" not in data  # the sender's own folder header is gone
        if what == "group":
            assert data.startswith(b"X-Belfry-Folder: hello@belfry.test\r\n")
        else:
            assert b"X-Belfry-Folder" not in data
    # unverified senders: no folder copy (v1)
    got = imap.copies(im, [], ["hello-1234"], raw, {"aligned": False})
    assert got == []


@pytest.mark.parametrize(
    "closed,private,group",
    [(False, False, "open-1"), (True, True, "priv-1"), (True, False, "ev-1234")],
)
def test_no_folder_for_open_channels_private_groups_or_events(
    im, monkeypatch, closed, private, group
):
    turn_on(im)
    _group(monkeypatch, closed=closed, private=private)
    assert imap.copies(im, [], [group], message(), {"aligned": True}) == []


def test_mail_in_hands_the_copies_over_after_it_delivered(im):
    turn_on(im)
    code, _ = mail.deliver(
        im, message(), "203.0.113.5", "h", "bob@example.org", ["ana@belfry.test"]
    )
    assert code == 250
    import time

    for _ in range(50):
        if im.delivered:
            break
        time.sleep(0.02)
    [(box, data)] = im.delivered
    assert box == imap.store(im).box(ANA_PUB) and b"Subject: Hello" in data


def test_the_folder_header_is_removed_even_when_folded():
    raw = (
        b"From: a@b.c\r\nX-Belfry-Folder: one\r\n  two\r\nSubject: s\r\n"
        b"x-belfry-folder: again\r\n\r\nbody X-Belfry-Folder: kept\r\n"
    )
    assert imap.strip_folder_header(raw) == (
        b"From: a@b.c\r\nSubject: s\r\n\r\nbody X-Belfry-Folder: kept\r\n"
    )


# ── sending ─────────────────────────────────────────────────────────────────────────────────
def test_submission_logins_and_sessions(im):
    pw = turn_on(im)["password"]
    account, _, pid, value = imap.check_login(im, "ana@belfry.test", pw, secret=False)
    assert account == ANA_PUB and value is None
    token = imap.session_token(im, account, pid)
    assert imap.session_account(im, token) == ANA_PUB
    assert imap.session_account(im, token[:-1] + ("0" if token[-1] != "0" else "1")) is None
    imap.api(im, ANA_PUB, {"action": "off"})
    assert imap.session_account(im, token) is None  # its password is gone


def test_a_mail_app_sends_only_as_its_member_or_a_group_they_answer_for(im, monkeypatch):
    sent = []
    monkeypatch.setattr(
        mail, "_try_send", lambda svc, f, rcpts, data: sent.append((f, rcpts, data)) or (250, "OK")
    )
    own = message(frm="Ana <ana@belfry.test>", to="bob@example.org")
    assert imap.send(im, ANA_PUB, "ana@belfry.test", ["bob@example.org"], own) == (250, "OK")
    assert sent[0][0] == "ana@belfry.test" and sent[0][1] == ["bob@example.org"]
    # someone else's address
    other = message(frm="Bea <bea@belfry.test>", to="bob@example.org")
    code, why = imap.send(im, ANA_PUB, "bea@belfry.test", ["bob@example.org"], other)
    assert code == 550 and why.startswith("5.7.1")
    # the envelope and the From header must agree
    code, _ = imap.send(im, ANA_PUB, "bea@belfry.test", ["bob@example.org"], own)
    assert code == 550
    assert len(sent) == 1


def test_a_reply_as_a_group_is_posted_in_its_thread(im, monkeypatch):
    monkeypatch.setattr(mail, "_try_send", lambda svc, f, rcpts, data: (250, "OK"))
    monkeypatch.setattr(mail, "channel_exists", lambda svc, c: c == "hello-1234")
    monkeypatch.setattr(
        mail, "channel_id", lambda svc, local: "hello-1234" if local == "hello" else None
    )
    monkeypatch.setattr(mail, "inbox_on", lambda svc, c: True)
    monkeypatch.setattr(mail, "group_admins", lambda svc, c: {ANA_PUB})
    monkeypatch.setattr(mail, "thread_of", lambda svc, c, refs: {"id": "f" * 64} if refs else None)
    cards = []
    monkeypatch.setattr(
        mail,
        "sent_card",
        lambda svc, ch, sender, msg, rcpts, reply_to: cards.append((ch, sender, reply_to)),
    )
    raw = message(
        frm="Hello <hello@belfry.test>",
        to="marie@example.org",
        extra="In-Reply-To: <m0@example.org>\r\n",
    )
    assert imap.send(im, ANA_PUB, "hello@belfry.test", ["marie@example.org"], raw)[0] == 250
    assert cards == [("hello-1234", ANA_PUB, "f" * 64)]
    # a member who does not run the group may not answer as it
    monkeypatch.setattr(mail, "group_admins", lambda svc, c: set())
    assert imap.send(im, ANA_PUB, "hello@belfry.test", ["marie@example.org"], raw)[0] == 550
    assert len(cards) == 1
