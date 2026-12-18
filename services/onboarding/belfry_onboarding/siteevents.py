"""A host edits their event from the community's website (docs/website-accounts.md §6d, EV-92).

Two writes, NIP-98 by a site session (acting as its account) or by the account's own key, for
the event's hosts only (its creator and co-hosts by role, EV-14: a belfry admin who is no host is
refused like anyone else):

- ``POST /api/events/<link>/edit`` ``{"title"?, "description"?}``: a new version of the event
  (same kind, same ``d``), signed as the caller through the signer, on the community relay. Built
  as the chat builds one: the title is the ``title`` tag, the description the content, every
  other tag of the current version kept, except ``notify`` and ``changed`` (they belong to one
  save: the website has no "tell the people going", so nobody is mailed, docs/checkin.md). The
  event's chat takes the new title as its name, as the chat does it.
- ``PUT /api/events/<link>/questions`` ``{"fields": [...]}``: the event's form (NIP-101 kind
  30168, ``d`` = the event's id), signed as the caller, in the tag shape the chat writes and
  ``groupkeys.parse_field`` reads. No "New question from the hosts" line is posted in the
  threads: that is the chat's own (a host's app knows the threads' keys; the belfry doesn't).

Nothing a request carries is logged or shown back but through the event itself.
"""

from __future__ import annotations

import json
import logging
import secrets
import time
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from . import retries
from .core import Services
from .holder_invites import ApiError, authenticate

log = logging.getLogger(__name__)

API = "/api/events"
NO_STORE = {"Cache-Control": "no-store"}
TITLE_MAX = 120
DESCRIPTION_MAX = 10000
FIELDS_MAX = 30
OPTIONS_MAX = 20
LABEL_MAX = 200
TICKETS_MAX = 30
OPTION_ID_MAX = 64
EDITS_PER_HOUR = 30  # per account, both writes together
ONE_SAVE = ("notify", "changed")  # tags of one save, never carried into the next version
FIELD_CHARS = "abcdefghijklmnopqrstuvwxyz0123456789"  # the chat's own (newFieldId)
TEXT_RENDERS = ("shortText", "paragraph")
OPTION_RENDERS = ("radioButton", "checkboxes")
AGAIN = {"Retry-After": retries.RETRY_AFTER}


def _invalid(field: str, what: str) -> ApiError:
    exc = ApiError(422, "invalid", f"{field}: {what}")
    exc.extra = {"field": field}
    return exc


def _again(error: str, message: str) -> ApiError:
    exc = ApiError(503, error, message)
    exc.headers = AGAIN  # type: ignore[attr-defined] — read by the handler, as RelayDown's
    return exc


def _controls(text: str, allowed: str = "") -> bool:
    return any((ord(c) < 32 or ord(c) == 127) and c not in allowed for c in text)


# ── who asks ────────────────────────────────────────────────────────────────────────────────
def caller_account(svc: Services, key: str) -> dict[str, Any]:
    """The account KEY acts as: a site session's account, or the account whose own key KEY is;
    401 ``no_session`` for any other key."""
    from . import sitesessions, villagers

    acted, acct = sitesessions.acting(svc, key)
    if acct is None:
        acct = villagers._account_of_key(svc, str(acted))
    if acct is None:
        raise ApiError(401, "no_session", "Log in on the website first.")
    return acct


def hosted(svc: Services, acct: dict[str, Any], link: str) -> Any:
    """The event behind LINK, for one of its hosts: 404 ``unknown``, 403 ``not_host``, 409
    ``cancelled`` / ``archived``."""
    from . import checkin, events

    ev, _moved = events.resolve(svc, link)
    if ev is None:
        raise ApiError(404, "unknown", "No such event.")
    if acct["pubkey"] not in ev.hosts:
        raise ApiError(403, "not_host", "Only the event's hosts change it.")
    if ev.status == "cancelled":
        raise ApiError(409, "cancelled", "This event is cancelled.")
    if checkin.is_archived(svc, ev.group):
        raise ApiError(409, "archived", "This event is archived: nothing in it changes.")
    return ev


def _limited(acct: dict[str, Any]) -> None:
    from . import mail

    if mail._limited(f"event-edit:{acct['partner']}", EDITS_PER_HOUR, 3600):
        raise ApiError(429, "too_many", "Too many changes in a short time.")


def _signer(svc: Services, acct: dict[str, Any]) -> Any:
    from . import sitesessions

    try:
        return sitesessions.signer(svc, acct)  # 409 own_key, 503 signer
    except ApiError as exc:
        if exc.status == 503:
            raise _again("signer", exc.message) from exc
        raise


def _publish(svc: Services, acct: dict[str, Any], sign: Any, unsigned: dict[str, Any]) -> dict:
    """UNSIGNED signed as the account and on the community relay: 503 ``signer`` / ``relay``."""
    from . import events

    if svc.relay is None:
        raise retries.RelayDown()
    try:
        event = sign(unsigned)
    except Exception as exc:  # noqa: BLE001 — the signer
        log.warning("siteevents: kind %s not signed: %s", unsigned["kind"], type(exc).__name__)
        raise _again("signer", "The signer isn't answering: try again in a moment.") from exc
    if event.get("pubkey") != acct["pubkey"]:
        raise _again("signer", "The signer isn't answering: try again in a moment.")
    try:
        svc.relay.publish(event, sign)
    except Exception as exc:  # noqa: BLE001 — the relay, or its refusal
        log.warning("siteevents: kind %s not published: %s", unsigned["kind"], type(exc).__name__)
        raise retries.RelayDown() from exc
    events.forget_reads()  # the next read sees it
    return event


# ── the event's title and description ───────────────────────────────────────────────────────
def _clean_edit(data: dict[str, Any]) -> dict[str, str]:
    unknown = sorted(set(data) - {"title", "description"})
    if unknown:
        raise _invalid("body", "title and description only.")
    want: dict[str, str] = {}
    if "title" in data:
        title = data["title"]
        if not isinstance(title, str) or _controls(title):
            raise _invalid("title", f"one line of 1 to {TITLE_MAX} characters.")
        title = " ".join(title.split())
        if not 1 <= len(title) <= TITLE_MAX:
            raise _invalid("title", f"one line of 1 to {TITLE_MAX} characters.")
        want["title"] = title
    if "description" in data:
        text = data["description"]
        if not isinstance(text, str) or len(text) > DESCRIPTION_MAX or _controls(text, "\n\r\t"):
            raise _invalid("description", f"a text of at most {DESCRIPTION_MAX} characters.")
        want["description"] = text
    if not want:
        raise _invalid("body", "a title, a description, or both.")
    return want


def version_tags(tags: list[Any], title: str | None) -> list[list[str]]:
    """The next version's tags: TAGS as they are, without those of one save, the title (when
    there is a new one) in the tag ``events.load`` reads it from."""
    kept = [list(t) for t in tags if isinstance(t, list) and t[:1] and t[0] not in ONE_SAVE]
    if title is None:
        return kept
    for name in ("title", "name"):
        at = next((i for i, t in enumerate(kept) if t[0] == name and len(t) > 1), None)
        if at is not None and (name == "title" or kept[at][1]):
            kept[at] = [name, title, *kept[at][2:]]
            return kept
    return [*kept, ["title", title]]


def edit(svc: Services, acct: dict[str, Any], link: str, data: dict[str, Any]) -> dict[str, Any]:
    from . import checkin, events

    want = _clean_edit(data)
    ev = hosted(svc, acct, link)
    cur = ev.version
    had_title = events.tag(cur, "title") or events.tag(cur, "name") or ""
    had_text = cur.get("content") or ""
    title = want.get("title")
    if title is not None and title == had_title:
        title = None
    text = want.get("description")
    if text is not None and text == had_text:
        text = None
    if title is None and text is None:  # as it is already: nothing is published
        return events.public_json(svc, ev, acct["pubkey"])
    sign = _signer(svc, acct)
    _limited(acct)
    tags = version_tags(cur.get("tags", []), title)
    tags += [["changed", name] for name, new in (("title", title), ("description", text)) if new]
    _publish(
        svc,
        acct,
        sign,
        {
            "kind": cur["kind"],
            "created_at": max(int(time.time()), int(cur.get("created_at") or 0) + 1),
            "tags": tags,
            "content": had_text if text is None else text,
        },
    )
    if title is not None:
        # the event's chat carries the event's title, as the chat renames it on a save
        try:
            checkin.set_meta(svc, acct["pubkey"], {"channel": ev.group, "name": title})
        except Exception as exc:  # noqa: BLE001 — the event is saved; the chat keeps its name
            log.info("siteevents %s: the chat's name not changed: %s", ev.d, type(exc).__name__)
        events.forget_reads()
    now = events.load(svc, ev.d) or ev
    return events.public_json(svc, now, acct["pubkey"])


# ── the event's questions ───────────────────────────────────────────────────────────────────
def _new_id(taken: set[str]) -> str:
    from .groupkeys import PROMPT

    while True:
        fid = "".join(secrets.choice(FIELD_CHARS) for _ in range(6))
        if fid not in taken and fid != PROMPT:
            return fid


def _option_id(taken: set[str]) -> str:
    n = len(taken) + 1
    while f"a{n}" in taken:
        n += 1
    return f"a{n}"


def _label(raw: Any, field: str) -> str:
    if not isinstance(raw, str) or _controls(raw, "\n"):
        raise _invalid(field, f"1 to {LABEL_MAX} characters.")
    label = raw.strip()
    if not 1 <= len(label) <= LABEL_MAX:
        raise _invalid(field, f"1 to {LABEL_MAX} characters.")
    return label


def _options(raw: Any, field: str) -> list[list[str]]:
    if not isinstance(raw, list) or not 1 <= len(raw) <= OPTIONS_MAX:
        raise _invalid(field, f"1 to {OPTIONS_MAX} choices.")
    pairs: list[tuple[Any, Any]] = []
    for o in raw:
        if isinstance(o, list) and len(o) == 2:
            pairs.append((o[0], o[1]))
        elif isinstance(o, dict) and set(o) <= {"id", "label"}:
            pairs.append((o.get("id"), o.get("label")))
        else:
            raise _invalid(field, 'each choice is [id, label] or {"id"?, "label"}.')
    taken: set[str] = set()
    for oid, _ in pairs:
        if oid in (None, ""):
            continue
        if (
            not isinstance(oid, str)
            or len(oid) > OPTION_ID_MAX
            or ";" in oid
            or _controls(oid)
            or oid != oid.strip()
            or oid in taken
        ):
            raise _invalid(field, "a choice's id: short, without ; and not used twice.")
        taken.add(oid)
    out: list[list[str]] = []
    for oid, label in pairs:
        if oid in (None, ""):
            oid = _option_id(taken)
            taken.add(oid)
        out.append([oid, _label(label, field)])
    return out


def clean_fields(raw: Any, ticket_ds: set[str]) -> list[dict[str, Any]]:
    """The body's ``fields`` checked: each ``{"id", "render", "label", "options", "required",
    "tickets"}`` (``options`` as ``[id, label]`` pairs), ids kept when given and made when not."""
    from .groupkeys import _FIELD_ID, PROMPT

    if not isinstance(raw, list) or len(raw) > FIELDS_MAX:
        raise _invalid("fields", f"a list of at most {FIELDS_MAX} questions.")
    given: set[str] = set()
    for i, f in enumerate(raw):
        if not isinstance(f, dict):
            raise _invalid(f"fields[{i}]", "an object.")
        if set(f) - {"id", "type", "render", "label", "options", "required", "tickets"}:
            raise _invalid(f"fields[{i}]", "id, type, label, options, required and tickets only.")
        fid = f.get("id")
        if fid in (None, ""):
            continue
        # "prompt" is the ticket's own question (the chat never writes it in the form either)
        bad = not isinstance(fid, str) or not _FIELD_ID.match(fid) or fid == PROMPT
        if bad or fid in given:
            raise _invalid(f"fields[{i}].id", "4 to 8 of a-z and 0-9, not used twice.")
        given.add(fid)
    out: list[dict[str, Any]] = []
    for i, f in enumerate(raw):
        at = f"fields[{i}]"
        render = f.get("type", f.get("render"))
        if "type" in f and "render" in f and f["type"] != f["render"]:
            render = None
        if render not in TEXT_RENDERS + OPTION_RENDERS:
            raise _invalid(f"{at}.type", "shortText, paragraph, radioButton or checkboxes.")
        required = f.get("required", False)
        if not isinstance(required, bool):
            raise _invalid(f"{at}.required", "true or false.")
        options: list[list[str]] = []
        if render in OPTION_RENDERS:
            options = _options(f.get("options"), f"{at}.options")
        elif f.get("options") not in (None, []):
            raise _invalid(f"{at}.options", "only a question with choices has them.")
        tickets = f.get("tickets")
        if tickets is None:
            tickets = []
        if (
            not isinstance(tickets, list)
            or len(tickets) > TICKETS_MAX
            or any(not isinstance(t, str) or t not in ticket_ds for t in tickets)
        ):
            raise _invalid(f"{at}.tickets", "tickets of this event, by their d.")
        fid = f.get("id")
        if fid in (None, ""):
            fid = _new_id(given)
            given.add(fid)
        out.append(
            {
                "id": fid,
                "render": render,
                "label": _label(f.get("label"), f"{at}.label"),
                "options": options,
                "required": required,
                "tickets": list(dict.fromkeys(tickets)),
            }
        )
    return out


def field_tag(f: dict[str, Any]) -> list[str]:
    """One question as the chat writes it (its ``fieldTag``): ``["field", id, "text" |
    "option", label, options JSON, settings JSON]``, JSON without spaces."""
    typ = "text" if f["render"] in TEXT_RENDERS else "option"
    settings: dict[str, Any] = {"renderElement": f["render"], "required": f["required"]}
    if f["tickets"]:
        settings["tickets"] = f["tickets"]

    def compact(x: Any) -> str:
        return json.dumps(x, ensure_ascii=False, separators=(",", ":"))

    return ["field", f["id"], typ, f["label"], compact(f["options"]), compact(settings)]


def set_questions(
    svc: Services, acct: dict[str, Any], link: str, data: dict[str, Any]
) -> dict[str, Any]:
    from . import events, eventthreads

    if set(data) - {"fields"} or "fields" not in data:
        raise _invalid("fields", f"a list of at most {FIELDS_MAX} questions.")
    if not eventthreads.possible(svc):
        raise ApiError(409, "unsupported", "This belfry asks no questions of an event's people.")
    ev = hosted(svc, acct, link)
    fields = clean_fields(data["fields"], {t.d for t in events.tickets(svc, ev)})
    tags = [["d", ev.d], ["name", ev.title[:200]], *map(field_tag, fields)]
    found = events.community(svc, [{"kinds": [eventthreads.FORM_KIND], "#d": [ev.d]}])
    mine = [
        e
        for e in found
        if e.get("kind") == eventthreads.FORM_KIND
        and e.get("pubkey") in ev.hosts
        and events.tag(e, "d") == ev.d
    ]
    cur = max(mine, key=lambda e: (e["created_at"], e.get("id", "")), default=None)
    # the same questions as now (the name apart): nothing is published
    same = cur is not None and [t for t in cur.get("tags", []) if t[:1] == ["field"]] == tags[2:]
    if not same:
        sign = _signer(svc, acct)
        _limited(acct)
        _publish(
            svc,
            acct,
            sign,
            {
                "kind": eventthreads.FORM_KIND,
                "created_at": max(int(time.time()), int((cur or {}).get("created_at") or 0) + 1),
                "tags": tags,
                "content": "",
            },
        )
    return {"questions": eventthreads.questions(svc, ev)}


# ── the API ─────────────────────────────────────────────────────────────────────────────────
def register(app: FastAPI) -> None:
    from . import events, sitesessions

    async def run(fn: Any, *args: Any) -> Any:
        try:
            # a relay that can't be read or written: 503 relay (retries.py)
            return await retries.run(fn, *args)
        except ApiError:
            raise
        except Exception as exc:  # noqa: BLE001 — the signer, the register: never a trace
            log.warning("siteevents: %s failed: %s", fn.__name__, type(exc).__name__)
            raise ApiError(503, "unavailable", "That did not work just now. Try again.") from exc

    async def host_call(request: Request, method: str) -> tuple[Services, dict, dict]:
        """(services, the account that asks, the JSON body) of a signed write."""
        s: Services = request.app.state.services
        body = await request.body()
        key = authenticate(
            s,
            request.app.state.api_seen,
            request.headers.get("authorization"),
            method,
            request.url.path,
            body,
        )
        if not sitesessions.own(s):
            raise ApiError(409, "unsupported", "This needs the belfry's own register.")
        data = retries.json_body(body)
        acct = await run(caller_account, s, key)
        # a retry is answered, not done twice (retries.py)
        await retries.begin(request, acct["pubkey"], data)
        return s, acct, data

    @app.post(API + "/{link}/edit")
    @retries.repeatable
    async def event_edit(request: Request, link: str) -> JSONResponse:
        """``{"title"?, "description"?, "client_id"?}`` by a host → the event, as ``GET``."""
        s, acct, data = await host_call(request, "POST")
        events._limit(request, link.lower()[:40])
        return JSONResponse(await run(edit, s, acct, link, data), headers=NO_STORE)

    @app.put(API + "/{link}/questions")
    @retries.repeatable
    async def event_questions(request: Request, link: str) -> JSONResponse:
        """``{"fields": [...], "client_id"?}`` by a host → ``{"questions"}``, as ``GET``."""
        s, acct, data = await host_call(request, "PUT")
        events._limit(request, link.lower()[:40])
        return JSONResponse(await run(set_questions, s, acct, link, data), headers=NO_STORE)


__all__ = ["register", "edit", "set_questions", "version_tags", "field_tag", "clean_fields"]
