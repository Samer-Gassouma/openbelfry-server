"""Applications to an event: records of the belfry, a thread between the applicant and the
event's hosts (docs/event-applications.md, EV-73 … EV-78).

An application is no longer a join request (9021) in the event's group: it is a row of the
events store (``events.sqlite``), with its comments and reactions, served through the API
below. Only the applicant and the event's hosts (creator + co-hosts by role) read it. Not end
to end encrypted: the belfry reads it, as the public requests.

- ``GET  /api/events/<link>/application`` (the applicant), ``…/application/comments``,
  ``…/application/react``;
- ``GET  /api/me/applications`` (every application of the account);
- ``GET  /api/events/<link>/applications`` (hosts), ``…/applications/<id>``,
  ``…/applications/<id>/comments``, ``…/applications/<id>/react``;
- deciding stays ``POST /api/events/<d>/decide`` (events.decide calls ``decide`` here).

Nobody is named by a key in what the applicant reads; hosts get the applicant's ``pubkey``
(what ``/decide`` takes). Nothing logs an address.
"""

from __future__ import annotations

import json
import logging
import secrets
import time
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from . import events, retries
from .core import Services, m2o_id
from .holder_invites import ApiError

log = logging.getLogger(__name__)

API = "/api/events"
MINE = "/api/me/applications"
NO_STORE = {"Cache-Control": "no-store"}
ALPHABET = "abcdefghijkmnpqrstuvwxyz23456789"
ANSWER_MAX = 2000
TEXT_MAX = 8000
STORED = ("pending", "approved", "declined")
STATES = ("pending", "approved", "paid", "in", "declined", "withdrawn")
COMMENTS = events.Limiter(30, 3600)  # per person, an hour
REACTIONS = events.Limiter(60, 3600)
MAIL_EVERY = 3600  # one comment mail per application and person an hour at most


def _id(prefix: str) -> str:
    return prefix + "".join(secrets.choice(ALPHABET) for _ in range(12))


def _now() -> int:
    return int(time.time())


# ── the records ─────────────────────────────────────────────────────────────────────────────
def get(svc: Services, app_id: str) -> dict[str, Any] | None:
    rows = events.store(svc).rows("SELECT * FROM applications WHERE id = ?", (app_id,))
    return rows[0] if rows else None


def find(svc: Services, d: str, pubkey: str) -> dict[str, Any] | None:
    rows = events.store(svc).rows(
        "SELECT * FROM applications WHERE d = ? AND pubkey = ?", (d, pubkey)
    )
    return rows[0] if rows else None


def of_event(svc: Services, d: str) -> list[dict[str, Any]]:
    return events.store(svc).rows("SELECT * FROM applications WHERE d = ?", (d,))


def of_person(svc: Services, pubkey: str) -> list[dict[str, Any]]:
    return events.store(svc).rows("SELECT * FROM applications WHERE pubkey = ?", (pubkey,))


def record(
    svc: Services,
    ev: events.Event,
    t: events.Ticket,
    pubkey: str,
    answer: str,
    waitlist: bool,
    agreed: list[str] | None = None,
) -> tuple[dict[str, Any], str]:
    """PUBKEY's application for T. → (the row, what happened: ``new`` | ``again`` (declined
    before, pending again) | ``updated`` (pending: its ticket / answer / agreed changed) |
    ``same`` | ``already`` (approved or further: nothing changed)). AGREED: the charter's
    agreements accepted (ids that exist now); None leaves what is stored."""
    st = events.store(svc)
    now = _now()
    answer = answer.strip()[:ANSWER_MAX]
    with st._lock:
        row = find(svc, ev.d, pubkey)
        if row is None:
            app_id = _id("ap_")
            st.run(
                "INSERT INTO applications (id, d, pubkey, ticket, answer, waitlist, state, "
                "created, updated, agreed) VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?)",
                (
                    app_id,
                    ev.d,
                    pubkey,
                    t.d,
                    answer,
                    int(waitlist),
                    now,
                    now,
                    json.dumps(agreed or []),
                ),
            )
            return get(svc, app_id) or {}, "new"
        if row["state"] == "approved":
            return row, "already"
        kept = agreed_ids(row)
        wanted = kept if agreed is None else list(agreed)
        if row["state"] in ("declined", "withdrawn"):
            st.run(
                "UPDATE applications SET state = 'pending', ticket = ?, answer = ?, waitlist = ?,"
                " agreed = ?, updated = ?, decided_by = NULL, decided_at = NULL,"
                " withdrawn_at = NULL WHERE id = ?",
                (t.d, answer, int(waitlist), json.dumps(wanted), now, row["id"]),
            )
            return get(svc, row["id"]) or row, "again"
        same = (row["ticket"], row["answer"], bool(row["waitlist"])) == (t.d, answer, waitlist)
        if same and wanted == kept:
            return row, "same"
        st.run(
            "UPDATE applications SET ticket = ?, answer = ?, waitlist = ?, agreed = ?, "
            "updated = ? WHERE id = ?",
            (t.d, answer, int(waitlist), json.dumps(wanted), now, row["id"]),
        )
        return get(svc, row["id"]) or row, "updated"


def agreed_ids(row: dict[str, Any]) -> list[str]:
    """The agreement ids stored on an application ([] for rows from before the column)."""
    try:
        got = json.loads(row.get("agreed") or "[]")
    except ValueError:
        return []
    return [str(i) for i in got if isinstance(i, str)] if isinstance(got, list) else []


def agreed_view(svc: Services, row: dict[str, Any]) -> list[dict[str, str]]:
    """``[{id, title}]`` of the agreements the applicant accepted, titles as the charter has
    them now; an agreement deleted since keeps its id with an empty title (relay down: the
    same)."""
    ids = agreed_ids(row)
    if not ids:
        return []
    from . import apply as apply_mod

    titles = {r["id"]: r["title"] for r in apply_mod._agreements(svc)}
    return [{"id": i, "title": titles.get(i, "")} for i in ids]


def _set_state(svc: Services, app_id: str, state: str, by: str) -> None:
    events.store(svc).run(
        "UPDATE applications SET state = ?, decided_by = ?, decided_at = ?, updated = ? "
        "WHERE id = ?",
        (state, by, _now(), _now(), app_id),
    )


def approved_for(svc: Services, pubkey: str | None, ticket_d: str) -> bool:
    """Whether PUBKEY's application for the ticket TICKET_D is approved (and so may be paid
    for through the checkout, though the ticket takes an application)."""
    if not pubkey or not ticket_d or ":" not in ticket_d:
        return False
    if not _own(svc):
        return False
    row = find(svc, ticket_d.split(":", 1)[0], pubkey)
    return bool(row and row["state"] == "approved" and row["ticket"] == ticket_d)


def checkout_account(svc: Services, key: str, ticket_d: str) -> dict[str, Any] | None:
    """The account an approved applicant pays with when it has no active pass yet (a new
    person: their only pass waits for the hosts): the shape of ``sales.account_of``."""
    if not approved_for(svc, key, ticket_d):
        return None
    for p in events.passes_of(svc, key):
        pid = m2o_id(p.get("partner_id"))
        if pid and p.get("state") == "pending":
            row = svc.odoo.read_one("res.partner", pid, ["name", "email", "belfry_pending_email"])
            row = row or {}
            return {
                "partner": pid,
                "name": row.get("name") or "",
                "email": row.get("email") or "",
                "verified": bool(row.get("email")),
                "pending": (row.get("belfry_pending_email") or "").strip().lower(),
            }
    return None


def comments_of(svc: Services, app_id: str) -> list[dict[str, Any]]:
    return events.store(svc).rows(
        "SELECT * FROM application_comments WHERE app = ? ORDER BY at, id", (app_id,)
    )


def reactions_of(svc: Services, app_id: str) -> list[dict[str, Any]]:
    return events.store(svc).rows(
        "SELECT * FROM application_reactions WHERE app = ? ORDER BY at", (app_id,)
    )


def _summary(rows: list[dict[str, Any]], me: str | None) -> list[dict[str, Any]]:
    from .webrequests import _summary as summary

    return summary([{**r, "id": ""} for r in rows], me)


def _own(svc: Services) -> bool:
    from . import invite

    return invite.own(svc)


# ── what someone reads ──────────────────────────────────────────────────────────────────────
def state_of(svc: Services, ev: events.Event, row: dict[str, Any], ppl: events.People) -> str:
    """The state as the applicant and the hosts read it: ``in`` once they hold a ticket of the
    event; ``paid`` once an order for it is paid and the 9000 is not there yet."""
    if row["pubkey"] in ppl.holders:
        return "in"
    if row["state"] == "approved":
        try:
            from . import sales

            for o in sales.store(svc).orders(("paid", "active"), key=row["pubkey"]):
                if o.get("ticket") == row["ticket"] and sales.env_of(o) == "live":
                    return "paid"
        except Exception as exc:  # noqa: BLE001 — "approved" then
            log.info("eventapps: orders not read: %s", type(exc).__name__)
    return row["state"]


def _people(svc: Services, keys: set[str]) -> dict[str, dict[str, Any]]:
    from . import eventchat

    try:
        return eventchat.people(svc, keys)
    except ApiError:
        raise
    except Exception as exc:  # noqa: BLE001 — "Somebody" then
        log.info("eventapps: names not read: %s", type(exc).__name__)
        return {}


def _people_named(svc: Services, keys: set[str]) -> dict[str, dict[str, Any]]:
    """``_people``, and for someone with no profile name the name on their account (an
    applicant gave one; the belfry knows it): never "Somebody" for a person it knows."""
    from .eventchat import NOBODY

    found = _people(svc, keys)
    for k in keys:
        if (found.get(k) or {}).get("name") not in (None, "", NOBODY):
            continue
        try:
            pid = _partner(svc, k)
            row = svc.odoo.read_one("res.partner", pid, ["name"]) if pid else None
        except Exception:  # noqa: BLE001 — "Somebody" then
            row = None
        if row and str(row.get("name") or "").strip():
            found[k] = {**(found.get(k) or {}), "name": " ".join(str(row["name"]).split())[:100]}
    return found


def _person(found: dict[str, dict[str, Any]], key: str) -> dict[str, Any]:
    from .eventchat import NOBODY

    p = found.get(key) or {}
    return {"name": p.get("name") or NOBODY, "picture": p.get("picture"), "slug": p.get("slug")}


def view(
    svc: Services,
    ev: events.Event,
    row: dict[str, Any],
    viewer: str,
    host: bool,
    ppl: events.People,
    tks: list[events.Ticket] | None = None,
    full: bool = True,
) -> dict[str, Any]:
    """An application as VIEWER reads it (docs/event-applications.md §2)."""
    tks = tks if tks is not None else events.tickets(svc, ev)
    t = next((x for x in tks if x.d == row["ticket"]), None)
    notes = comments_of(svc, row["id"])
    reacts = reactions_of(svc, row["id"])
    keys = {row["pubkey"], *(c["pubkey"] for c in notes)}
    found = _people_named(svc, keys) if full else _people_named(svc, {row["pubkey"]})
    state = state_of(svc, ev, row, ppl)
    last = max([row["created"], row["updated"], row["decided_at"] or 0, *(c["at"] for c in notes)])
    out: dict[str, Any] = {
        "id": row["id"],
        "event": {
            "d": ev.d,
            "link": events.link_of(svc, ev),
            "title": ev.title,
            "start": events._iso(ev.start),
        },
        "ticket": {
            "d": row["ticket"],
            "title": t.title if t else "Ticket",
            "priced": bool(t and t.priced),
        },
        "waitlist": bool(row["waitlist"]),
        "state": state,
        "answer": row["answer"],
        "agreed": agreed_view(svc, row),
        "created": row["created"],
        "updated": row["updated"],
        "decided_at": row["decided_at"],
        "last_activity": last,
        "person": _person(found, row["pubkey"]),
        "reactions": _summary([r for r in reacts if not r["target"]], viewer),
    }
    if full:
        out["comments"] = [
            {
                "id": c["id"],
                "author": {
                    **_person(found, c["pubkey"]),
                    "role": "applicant" if c["pubkey"] == row["pubkey"] else "host",
                },
                "at": c["at"],
                "text": c["text"],
                "mine": c["pubkey"] == viewer,
                "reactions": _summary([r for r in reacts if r["target"] == c["id"]], viewer),
            }
            for c in notes
        ]
    else:
        out["comment_count"] = len(notes)
    pay: dict[str, Any] = {}
    if t is not None and state == "approved":
        try:
            pay = events.sale_fields(svc, ev, [t], ppl, row["pubkey"]).get(t.d, {})
        except Exception:  # noqa: BLE001 — no checkout then
            pay = {}
    out["can_pay"] = bool(pay.get("can_pay"))
    out["checkout_url"] = pay.get("checkout_url") if out["can_pay"] else None
    out["kind"] = row.get("kind") or "application"
    out["answers_sent_at"] = row.get("answers_sent_at")
    out.update(_thread_fields(svc, ev, row["pubkey"]))
    if host:
        out["pubkey"] = row["pubkey"]
        out["email_known"] = bool(events._email_of(svc, row["pubkey"], ev.group))
    return out


def _thread_fields(svc: Services, ev: events.Event, pubkey: str) -> dict[str, Any]:
    """``thread``, ``hosts`` and ``conversation_url`` once the event's applications are
    encrypted threads (eventthreads.py); nothing otherwise."""
    from . import eventthreads

    thread = eventthreads.thread_id(svc, ev.d, pubkey)
    if not thread:
        return {}
    return {
        "thread": thread,
        "hosts": eventthreads.hosts_group_id(svc, ev.d),
        "conversation_url": f"https://chat.{events.domain(svc)}/#/c/{thread}",
    }


def me_fields(svc: Services, ev: events.Event, viewer: str, ppl: events.People) -> dict[str, Any]:
    """What ``GET /events/<link>`` adds to ``me`` (docs/event-applications.md §4)."""
    if not _own(svc):
        return {}
    row = find(svc, ev.d, viewer)
    if row is None:
        return {"application": None}
    state = state_of(svc, ev, row, ppl)
    out: dict[str, Any] = {
        "application": {
            "id": row["id"],
            "state": state,
            "ticket": row["ticket"],
            "waitlist": bool(row["waitlist"]),
        }
    }
    if state in ("pending", "approved"):
        out.update(applied=True, waitlist=bool(row["waitlist"]), declined=False)
    elif state == "declined":
        out.update(applied=False, declined=True)
    elif state == "withdrawn":
        out.update(applied=False, declined=False, withdrawn=True)
    out["application"].update(_thread_fields(svc, ev, viewer))
    return out


def waiting(svc: Services, ev: events.Event) -> list[str]:
    """The keys whose application waits (pending or approved): cancellation mails."""
    if not _own(svc):
        return []
    return [r["pubkey"] for r in of_event(svc, ev.d) if r["state"] in ("pending", "approved")]


# ── mails and push ──────────────────────────────────────────────────────────────────────────
def _partner(svc: Services, pubkey: str) -> int | None:
    for p in events.passes_of(svc, pubkey):
        pid = m2o_id(p.get("partner_id"))
        if pid:
            return int(pid)
    return None


def _name(svc: Services, pubkey: str) -> str:
    return _person(_people_named(svc, {pubkey}), pubkey)["name"]


def _push(svc: Services, ev: events.Event, keys: list[str], title: str, body: str) -> int:
    """Push type ``event_application`` to KEYS' phones (when push is on), following their
    Mentions switch and the event's own level, as ``event_invite`` does."""
    from . import push as push_mod

    sent = 0
    try:
        if not push_mod.enabled(svc):
            return 0
        devices = svc.odoo.push_devices(keys)
        if not devices:
            return 0
        gateway = push_mod.Gateway(svc)
        plain = {
            "v": 1,
            "domain": svc.settings.nip05_domain,
            "type": "event_application",
            "title": title[:120],
            "body": body[:240],
            "channel": ev.group,
            "url": events.chat_url(svc, ev),
        }
        for d in devices:
            partner = m2o_id(d.get("partner_id"))
            if partner:
                prefs = push_mod.get_settings(svc, int(partner))
                if push_mod.allowed(prefs, ev.group, "mention") is None:
                    continue
            if gateway.send(d, push_mod.encrypt(d["key"], push_mod.fit(plain)), ev.group, True) == (
                "ok"
            ):
                sent += 1
    except Exception:  # noqa: BLE001 — the mail tells them too
        log.exception("events %s: no push for an application", ev.d)
    return sent


def _mail(
    svc: Services,
    to: str,
    subject: str,
    lines: list[str],
    button: tuple[str, str],
    partner: int | None = None,
) -> bool:
    from . import sitenotify
    from .mailer import Mailer

    after = []
    if partner:
        after = ["Change or stop these e-mails: " + sitenotify.settings_url(svc, partner)]
    try:
        return Mailer(svc.settings).send(to, subject, lines, button=button, after=after)
    except Exception as exc:  # noqa: BLE001 — a mail
        log.warning("events: an application mail was not sent: %s", type(exc).__name__)
        return False


def _hosts_mail(svc: Services, ev: events.Event, subject: str, lines: list[str]) -> int:
    n = 0
    for h in sorted(ev.hosts):
        email = events._email_of(svc, h, "")
        if email and _mail(
            svc, email, subject, lines, (events.chat_url(svc, ev), "Open the applications")
        ):
            n += 1
    return n


def tell_hosts_new(svc: Services, ev: events.Event, row: dict[str, Any], t: events.Ticket) -> None:
    name = _name(svc, row["pubkey"])
    what = "joined the waitlist of" if row["waitlist"] else "applied to"
    lines = [f"{name} {what} {ev.title}.", f"Ticket: {t.title}."]
    if row["answer"]:
        lines.append(row["answer"][:1000])
    lines.append("Open the event's applications to answer.")
    _hosts_mail(svc, ev, f"{name} {what} {ev.title}", lines)
    _push(svc, ev, sorted(ev.hosts), f"{name} {what} {ev.title}", t.title)


def _comment_mail(
    svc: Services, ev: events.Event, row: dict[str, Any], author: str, text: str
) -> None:
    from . import sitenotify

    st = events.store(svc)
    name = _name(svc, author)
    hour = _now() // MAIL_EVERY
    if author == row["pubkey"]:
        subject = f"{name} wrote about their application to {ev.title}"
        lines = [f"{name} wrote about their application to {ev.title}:", text[:1500]]
        for h in sorted(ev.hosts):
            partner = _partner(svc, h)
            if sitenotify.pref(svc, partner, "replies") == "off":
                continue
            email = events._email_of(svc, h, "")
            if email and st.once(f"appmail:{row['id']}:{h}:{hour}"):
                _mail(
                    svc,
                    email,
                    subject,
                    lines,
                    (events.chat_url(svc, ev), "Open the applications"),
                    partner,
                )
        _push(svc, ev, sorted(ev.hosts), subject, text[:200])
        return
    who = row["pubkey"]
    partner = _partner(svc, who)
    subject = f"{name} wrote about your application to {ev.title}"
    if sitenotify.pref(svc, partner, "replies") != "off":
        email = events._email_of(svc, who, ev.group)
        if email and st.once(f"appmail:{row['id']}:{who}:{hour}"):
            _mail(
                svc,
                email,
                subject,
                [f"{name} wrote about your application to {ev.title}:", text[:1500]],
                (events.url_of(svc, ev), "My application"),
                partner,
            )
    _push(svc, ev, [who], subject, text[:200])


def _approved_mail(
    svc: Services, ev: events.Event, row: dict[str, Any], t: events.Ticket, ppl: events.People
) -> None:
    email = events._email_of(svc, row["pubkey"], ev.group)
    if not email:
        return
    url = ""
    try:
        url = (
            events.sale_fields(svc, ev, [t], ppl, row["pubkey"]).get(t.d, {}).get("checkout_url")
            or ""
        )
    except Exception:  # noqa: BLE001 — the event's page then
        url = ""
    _mail(
        svc,
        email,
        f"You can now get your ticket for {ev.title}",
        [
            f"The hosts of {ev.title} accepted your application for {t.title}.",
            "Pay for your ticket to get in: the event's conversation opens for you once it is"
            " paid.",
        ],
        (url or events.url_of(svc, ev), "Pay for your ticket"),
    )
    _push(svc, ev, [row["pubkey"]], f"You can now get your ticket for {ev.title}", t.title)


def _declined_mail(svc: Services, ev: events.Event, pubkey: str) -> None:
    for p in events.passes_of(svc, pubkey):
        if p.get("guest_channel") == ev.group and p.get("state") == "pending":
            svc.odoo.write("belfry.pass", [p["id"]], {"state": "revoked"})
    email = events._email_of(svc, pubkey, ev.group)
    if email:
        _mail(
            svc,
            email,
            f"About {ev.title}",
            [
                f"The hosts of {ev.title} could not give you a place this time.",
                "Thank you for asking.",
            ],
            (events.url_of(svc, ev), "My application"),
        )


# ── deciding (events.decide) ────────────────────────────────────────────────────────────────
def decide(
    svc: Services, ev: events.Event, caller: str, row: dict[str, Any], data: dict[str, Any]
) -> dict[str, Any]:
    """A host's answer to an application recorded here (docs/event-applications.md §3)."""
    action = data.get("action")
    tks = events.tickets(svc, ev)
    wanted = str(data.get("ticket") or "") or row["ticket"]
    t = events._pick(tks, wanted)
    if t is None:
        raise ApiError(404, "no_ticket", "Pick one of the event's tickets.")
    who = row["pubkey"]
    if action == "decline":
        ppl = events.people(svc, ev)
        if who in ppl.holders:
            # they hold a ticket already: taking it back is the group's 9001, as before
            if not events.publish(svc, 9001, [["h", ev.group], ["p", who], ["by", caller]]):
                raise ApiError(503, "relay", "The event could not be reached. Try again.")
        if row["state"] == "declined":
            return {"declined": True, "state": "declined", "application": row["id"]}
        _set_state(svc, row["id"], "declined", caller)
        _declined_mail(svc, ev, who)
        return {"declined": True, "state": "declined", "application": row["id"]}
    paid = data.get("paid") is True
    with events._issue_lock:
        ppl = events.people(svc, ev)
        if who in ppl.holders:
            if row["state"] != "approved":
                _set_state(svc, row["id"], "approved", caller)
            return {"approved": True, "already": True, "state": "in", "application": row["id"]}
        checkout = False
        if t.priced and not paid:
            from . import ticketsales

            # what the checkout sells to them once approved (the switch, the price's currency)
            checkout = ticketsales.sells(svc, ev, t, who)
        if row["ticket"] != t.d:
            events.store(svc).run(
                "UPDATE applications SET ticket = ? WHERE id = ?", (t.d, row["id"])
            )
        if checkout:
            was = row["state"]
            _set_state(svc, row["id"], "approved", caller)
            if was != "approved":
                _approved_mail(svc, ev, {**row, "ticket": t.d}, t, ppl)
            return {"approved": True, "state": "approved", "application": row["id"]}
        tags = events._ticket_tags(ev, who, t, [["by", caller], ["application", row["id"]]])
        if not events.publish(svc, 9000, tags):
            raise ApiError(503, "relay", "The event could not be reached. Try again.")
        _set_state(svc, row["id"], "approved", caller)
    return {"approved": True, "state": "in", "application": row["id"]}


# ── the thread ──────────────────────────────────────────────────────────────────────────────
def _text(data: dict[str, Any]) -> str:
    text = data.get("text")
    if not isinstance(text, str) or not text.strip() or len(text.strip()) > TEXT_MAX:
        raise ApiError(422, "invalid", f"text: 1 to {TEXT_MAX} characters.")
    return text.strip()


def comment(
    svc: Services, ev: events.Event, row: dict[str, Any], author: str, data: dict[str, Any]
) -> dict[str, Any]:
    text = _text(data)
    if not COMMENTS.allow("c:" + author):
        raise ApiError(429, "too_many", "Too many comments for now. Try again later.")
    cid = _id("c_")
    now = _now()
    events.store(svc).run(
        "INSERT INTO application_comments (id, app, pubkey, text, at) VALUES (?, ?, ?, ?, ?)",
        (cid, row["id"], author, text, now),
    )
    try:
        _comment_mail(svc, ev, row, author, text)
    except Exception as exc:  # noqa: BLE001 — the comment is kept; a mail is a mail
        log.warning("events %s: a comment was not told: %s", ev.d, type(exc).__name__)
    found = _people_named(svc, {author})
    return {
        "id": cid,
        "author": {
            **_person(found, author),
            "role": "applicant" if author == row["pubkey"] else "host",
        },
        "at": now,
        "text": text,
        "mine": True,
        "reactions": [],
    }


def react(svc: Services, row: dict[str, Any], who: str, data: dict[str, Any]) -> dict[str, Any]:
    from .webrequests import emoji_of

    raw = data.get("emoji")
    if raw == "+":
        raw = "👍"
    elif raw == "-":
        raw = "👎"
    emoji = emoji_of(raw, one=True)
    if emoji is None:
        raise ApiError(422, "invalid", "emoji: one emoji.")
    remove = data.get("remove", False)
    if not isinstance(remove, bool):
        raise ApiError(422, "invalid", "remove: true or false.")
    target = data.get("comment") or ""
    if not isinstance(target, str):
        raise ApiError(422, "invalid", "comment: one of this application's comments.")
    if target and not any(c["id"] == target for c in comments_of(svc, row["id"])):
        raise ApiError(422, "invalid", "comment: one of this application's comments.")
    st = events.store(svc)
    key = (row["id"], target, who, emoji)
    have = st.rows(
        "SELECT 1 FROM application_reactions WHERE app = ? AND target = ? AND pubkey = ? "
        "AND emoji = ?",
        key,
    )
    if bool(have) == (not remove):
        pass  # nothing changes: never counted
    elif not REACTIONS.allow("r:" + who):
        raise ApiError(429, "too_many", "Too many reactions for now. Try again later.")
    elif remove:
        st.run(
            "DELETE FROM application_reactions WHERE app = ? AND target = ? AND pubkey = ? "
            "AND emoji = ?",
            key,
        )
    else:
        st.run(
            "INSERT OR IGNORE INTO application_reactions (app, target, pubkey, emoji, at) "
            "VALUES (?, ?, ?, ?, ?)",
            (*key, _now()),
        )
    rows = [r for r in reactions_of(svc, row["id"]) if r["target"] == target]
    return {"reactions": _summary(rows, who)}


# ── the API ─────────────────────────────────────────────────────────────────────────────────
def _event(svc: Services, link: str) -> events.Event:
    ev, _moved = events.resolve(svc, link)
    if ev is None:
        raise ApiError(404, "not_found", "No such event.")
    return ev


def _mine(svc: Services, link: str, who: str) -> tuple[events.Event, dict[str, Any]]:
    ev = _event(svc, link)
    row = find(svc, ev.d, who)
    if row is None:
        raise ApiError(404, "none", "You have no application to this event.")
    return ev, row


def _hosts(svc: Services, link: str, who: str, app_id: str | None) -> tuple[events.Event, Any]:
    ev = _event(svc, link)
    if who not in ev.hosts:
        raise ApiError(403, "not_host", "Only the event's hosts read its applications.")
    if app_id is None:
        return ev, None
    row = get(svc, app_id)
    if row is None or row["d"] != ev.d:
        raise ApiError(404, "unknown", "No such application.")
    return ev, row


def mine_detail(svc: Services, link: str, who: str) -> dict[str, Any]:
    ev, row = _mine(svc, link, who)
    return view(svc, ev, row, who, False, events.people(svc, ev))


def mine_all(svc: Services, who: str) -> dict[str, Any]:
    out = []
    for row in of_person(svc, who):
        ev = events.load(svc, row["d"])
        if ev is None:
            continue  # the event is gone
        out.append(view(svc, ev, row, who, False, events.people(svc, ev), full=False))
    out.sort(key=lambda a: -a["last_activity"])
    return {"applications": out}


def host_list(svc: Services, link: str, who: str, state: str | None) -> dict[str, Any]:
    ev, _ = _hosts(svc, link, who, None)
    ppl = events.people(svc, ev)
    tks = events.tickets(svc, ev)
    rows = [view(svc, ev, r, who, True, ppl, tks, full=False) for r in of_event(svc, ev.d)]
    if state:
        rows = [r for r in rows if r["state"] == state]
    rows.sort(key=lambda a: -a["last_activity"])
    recorded = {r["pubkey"] for r in rows}
    found = _people_named(svc, set(ppl.applications) - recorded)
    earlier = [
        {
            "pubkey": pk,
            "person": _person(found, pk),
            "ticket": events.tag(e, "ticket"),
            "waitlist": events.has(e, "waitlist"),
            "answer": str(e.get("content") or "")[:ANSWER_MAX],
            "created": e.get("created_at"),
        }
        for pk, e in sorted(ppl.applications.items(), key=lambda kv: -kv[1]["created_at"])
        if pk not in recorded
    ]
    return {"applications": rows, "earlier": earlier}


def host_detail(svc: Services, link: str, who: str, app_id: str) -> dict[str, Any]:
    ev, row = _hosts(svc, link, who, app_id)
    return view(svc, ev, row, who, True, events.people(svc, ev))


def _readable(svc: Services, ev: events.Event) -> None:
    """The first version's readable thread is only for events whose applications are not
    encrypted threads (eventthreads.py): 409 ``encrypted`` otherwise."""
    from . import eventthreads

    if eventthreads.threaded(svc, ev):
        raise ApiError(409, "encrypted", "Write in the encrypted thread with the hosts.")


def mine_comment(svc: Services, link: str, who: str, data: dict[str, Any]) -> dict[str, Any]:
    ev, row = _mine(svc, link, who)
    _readable(svc, ev)
    return {"ok": True, "comment": comment(svc, ev, row, who, data)}


def host_comment(
    svc: Services, link: str, who: str, app_id: str, data: dict[str, Any]
) -> dict[str, Any]:
    ev, row = _hosts(svc, link, who, app_id)
    _readable(svc, ev)
    return {"ok": True, "comment": comment(svc, ev, row, who, data)}


def mine_react(svc: Services, link: str, who: str, data: dict[str, Any]) -> dict[str, Any]:
    ev, row = _mine(svc, link, who)
    _readable(svc, ev)
    return react(svc, row, who, data)


def host_react(
    svc: Services, link: str, who: str, app_id: str, data: dict[str, Any]
) -> dict[str, Any]:
    ev, row = _hosts(svc, link, who, app_id)
    _readable(svc, ev)
    return react(svc, row, who, data)


def register(app: FastAPI) -> None:
    from . import sitesessions
    from .holder_invites import authenticate

    async def who(request: Request, body: bytes = b"") -> str:
        s: Services = request.app.state.services
        if not _own(s):
            raise ApiError(409, "unsupported", "Applications need the belfry's own register.")
        auth = request.headers.get("authorization")
        if not auth:
            raise ApiError(401, "unauthorized", "Sign the request (NIP-98).")
        path = request.url.path + ("?" + request.url.query if request.url.query else "")
        key = authenticate(s, request.app.state.api_seen, auth, request.method, path, body)
        # a website session acts as its account
        acting, _acct = await run_in_threadpool(sitesessions.acting, s, key)
        return str(acting or key)

    async def run(fn: Any, *args: Any) -> Any:
        try:
            return await retries.run(fn, *args)
        except ApiError:
            raise
        except Exception as exc:  # noqa: BLE001 — never a trace
            log.warning("eventapps: %s failed: %s", fn.__name__, type(exc).__name__, exc_info=True)
            raise ApiError(503, "unavailable", "That can't be done just now. Try again.") from exc

    def body_of(raw: bytes) -> dict[str, Any]:
        try:
            data = json.loads(raw or b"{}")
        except ValueError:
            data = None
        if not isinstance(data, dict):
            raise ApiError(400, "invalid_json", "Send a JSON object.")
        return data

    @app.get(API + "/{link}/application")
    async def application_mine(request: Request, link: str) -> JSONResponse:
        me = await who(request)
        return JSONResponse(
            await run(mine_detail, request.app.state.services, link, me), headers=NO_STORE
        )

    @app.get(MINE)
    async def applications_mine(request: Request) -> JSONResponse:
        me = await who(request)
        return JSONResponse(await run(mine_all, request.app.state.services, me), headers=NO_STORE)

    @app.get(API + "/{link}/applications")
    async def applications_hosts(request: Request, link: str) -> JSONResponse:
        state = request.query_params.get("state") or None
        if state is not None and state not in STATES:
            raise ApiError(
                422, "invalid", "state: pending, approved, paid, in, declined or withdrawn."
            )
        me = await who(request)
        out = await run(host_list, request.app.state.services, link, me, state)
        return JSONResponse(out, headers=NO_STORE)

    @app.get(API + "/{link}/applications/{app_id}")
    async def application_host(request: Request, link: str, app_id: str) -> JSONResponse:
        me = await who(request)
        out = await run(host_detail, request.app.state.services, link, me, app_id)
        return JSONResponse(out, headers=NO_STORE)

    async def write(request: Request, fn: Any, *args: Any, status: int = 200) -> Any:
        raw = await request.body()
        me = await who(request, raw)
        data = body_of(raw)
        cid = retries.client_id(data)  # a retry is answered, not done twice (retries.py)

        async def make() -> JSONResponse:
            s = request.app.state.services
            out = await run(fn, s, *args[:1], me, *args[1:], data)
            return JSONResponse(out, status_code=status, headers=NO_STORE)

        return await retries.once(request, me, cid, make)

    @app.post(API + "/{link}/application/comments")
    async def application_mine_comment(request: Request, link: str) -> JSONResponse:
        return await write(request, mine_comment, link, status=201)

    @app.post(API + "/{link}/application/react")
    async def application_mine_react(request: Request, link: str) -> JSONResponse:
        return await write(request, mine_react, link)

    @app.post(API + "/{link}/applications/{app_id}/comments")
    async def application_host_comment(request: Request, link: str, app_id: str) -> JSONResponse:
        return await write(request, host_comment, link, app_id, status=201)

    @app.post(API + "/{link}/applications/{app_id}/react")
    async def application_host_react(request: Request, link: str, app_id: str) -> JSONResponse:
        return await write(request, host_react, link, app_id)


__all__ = ["register", "record", "decide", "approved_for", "me_fields", "find"]
