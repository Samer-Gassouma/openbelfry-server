"""``belfry.<domain>/airtable``: a member connects their own Airtable base (airtable.py,
docs/airtable.md).

The page: the connect form (personal access token + base) or the connected base (token "saved",
its last 4 at most), the events the member hosts with a switch each and each one's last round,
"Sync now" and "Disconnect". Every form carries the console's csrf; every answer is a fixed
sentence chosen here (flash.py), never text from the URL or from Airtable. Buttons lock while
their action runs (busy.js, ``data-busy-label``). The belfry without the Airtable app: 404.
"""

from __future__ import annotations

import datetime as dt
import html
import logging
import secrets as pysecrets
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from starlette.concurrency import run_in_threadpool

from . import airtable, console, consoleui, flash
from .core import Services

log = logging.getLogger(__name__)
E = html.escape
PATH = "/airtable"
TITLE = "Airtable"

MSG = {
    "connected": "Connected. Turn on the events to keep in step.",
    "disconnected": "Disconnected. The tables stay in your base; the belfry no longer writes to them.",
    "on": "Turned on: the next round fills its rows.",
    "off": "Turned off: its rows are removed at the next round.",
    "synced": "Done: your base is in step.",
    "expired": "The form expired; try again.",
    "invalid": "Paste the token and the base (its id, app…, or its address).",
    "no_events": "Connect Airtable once you host an event.",
    "token_refused": "Airtable refused the token or the base: check the token's scopes and that "
    "the base is added to it.",
    "base_not_found": "Airtable has no such base for this token.",
    "airtable_unavailable": "Airtable did not answer. Try again.",
    "not_connected": "Connect an Airtable base first.",
    "unknown_event": "That is not an event you host.",
    "busy": "A round is running. Try again in a moment.",
    "failed": "That did not work. Try again.",
}

STYLE = """<style>
.at .lead{color:var(--fg-muted);max-width:720px}
.at form.inline{display:inline;margin:0}
.at .evs{list-style:none;padding:0;margin:0}
.at .evs li{display:flex;gap:12px;align-items:center;justify-content:space-between;border-top:1px solid var(--border);padding:12px 0}
.at .evs li:first-child{border-top:0}
.at .evs small{display:block;color:var(--fg-muted)}
.at .bad{color:var(--k-err)}
.at input.in{font-size:16px;width:100%;box-sizing:border-box;padding:10px 12px;border-radius:10px;border:1px solid var(--k-fb);background:var(--k-field);color:inherit}
.at .row{display:flex;gap:10px;flex-wrap:wrap;margin-top:14px}
</style>"""


def _when(ts: Any) -> str:
    if not ts:
        return ""
    return dt.datetime.fromtimestamp(int(ts), dt.UTC).strftime("%-d %b %Y, %H:%M UTC")


def _connect_form(csrf: str) -> str:
    return f"""<form method="post" action="{PATH}/connect" autocomplete="off">
<input type="hidden" name="csrf" value="{E(csrf)}">
{consoleui.label("Personal access token", "at-token")}
<input class="in" id="at-token" type="password" name="token" required autocomplete="off" spellcheck="false">
{consoleui.help_("Make one at airtable.com/create/tokens with the scopes data.records:read, data.records:write, schema.bases:read and schema.bases:write, and add your base to it.")}
{consoleui.label("Base", "at-base")}
<input class="in" id="at-base" type="text" name="base" required autocomplete="off" spellcheck="false" placeholder="app… or the base's address">
{consoleui.help_("The base's id (it starts with app) or its address: only the id is kept.")}
<div class="row"><button class="btn" type="submit" data-busy-label="Checking…">Connect</button></div></form>"""


def page_html(svc: Services, who: dict[str, Any], owner: str, msg: str, err: str) -> str:
    head = (
        '<h1>Airtable</h1><p class="lead">Keep an Airtable base of your own in step with the '
        "events you host: who applied, their status and their answers. Change a status to "
        "Approved or Declined in Airtable and the belfry decides for you, as "
        f"“{E(who.get('name') or 'you')} via Airtable”.</p>"
    )
    note = consoleui.notes(msg, err)
    if not airtable.own(svc):
        body = f"<p>{E('Airtable needs the belfry’s own register.')}</p>"
        return console.frame(TITLE, PATH, who, f'{STYLE}<div class="at">{head}{body}</div>')
    if not owner:
        body = "<p>Airtable is for the belfry’s members.</p>"
        return console.frame(TITLE, PATH, who, f'{STYLE}<div class="at">{head}{body}</div>')
    st = airtable.status(svc, owner)
    csrf = who["csrf"]
    hidden = f'<input type="hidden" name="csrf" value="{E(csrf)}">'
    if not st["connected"]:
        if not st["events"]:
            body = "<p>You host no event yet. Once you do, connect a base here.</p>"
        else:
            body = _connect_form(csrf)
        return console.frame(TITLE, PATH, who, f'{STYLE}<div class="at">{head}{note}{body}</div>')
    base = st["base"] or {}
    tok = st["token"] or {}
    shown = f"Token saved, ending in {tok['last4']}" if tok.get("last4") else "Token saved"
    state = (
        f'<p class="bad">{E(airtable.RESULT["refused"])}</p>{_connect_form(csrf)}'
        if st["refused"]
        else ""
    )
    last = f"Last round: {E(_when(st['round_at']))}." if st["round_at"] else "No round yet."
    conn = f"""<h2>Your base</h2><p><b>{E(base.get("name") or "Your Airtable base")}</b> · {E(shown)}<br><small>{last}</small></p>{state}
<div class="row"><form class="inline" method="post" action="{PATH}/sync">{hidden}<button class="btn" type="submit" data-busy-label="Syncing…"{" disabled" if st["refused"] else ""}>Sync now</button></form>
<form class="inline" method="post" action="{PATH}/disconnect" onsubmit="return confirm('Disconnect this base? Its tables stay in Airtable; the belfry stops writing to them.')">{hidden}<button type="submit" data-busy-label="Disconnecting…">Disconnect</button></form></div>"""
    items = ""
    for ev in st["events"]:
        r = ev["last"]
        sub = ""
        if r:
            text = r["text"]
            if r["ok"] and r.get("people") is not None:
                text += f" · {int(r['people'])} {'person' if r['people'] == 1 else 'people'}"
            sub = f"{_when(r['at'])} · {text}"
        on = ev["on"]
        items += (
            f"<li><span><b>{E(ev['title'])}</b><small>{E(sub or ('Not in Airtable' if not on else 'Waiting for the next round'))}</small></span>"
            f'<form class="inline" method="post" action="{PATH}/event">{hidden}'
            f'<input type="hidden" name="d" value="{E(ev["d"])}"><input type="hidden" name="on" value="{"0" if on else "1"}">'
            f'<button type="submit" data-busy-label="Saving…">{"Turn off" if on else "Turn on"}</button></form></li>'
        )
    evs = (
        f'<h2>Events you host</h2><ul class="evs">{items}</ul>'
        if items
        else "<p>You host no event now.</p>"
    )
    body = f'{STYLE}<div class="at">{head}{note}{conn}{evs}</div>'
    return console.frame(TITLE, PATH, who, body)


def register(app: FastAPI) -> None:
    from .holder_invites import ApiError

    def svc(request: Request) -> Services:
        return request.app.state.services

    async def who(request: Request) -> dict[str, Any] | None:
        s = svc(request)
        sess = console.read_session(s, request.cookies.get(console.COOKIE))
        return await run_in_threadpool(console.viewer, s, sess) if sess else None

    def back(request: Request, msg: str = "", err: str = "") -> RedirectResponse:
        return flash.redirect(svc(request), PATH, MSG.get(msg, ""), MSG.get(err, ""))

    def missing(me: dict[str, Any] | None) -> HTMLResponse:
        body = "<h1>Not found</h1><p>There is no such page here.</p>"
        return HTMLResponse(console.frame("Not found", PATH, me, body), status_code=404)

    @app.get("/console/airtable", response_class=HTMLResponse)
    async def airtable_page(request: Request):
        s = svc(request)
        me = await who(request)
        if not await run_in_threadpool(airtable.available, s):
            return missing(me)
        if me is None:
            return RedirectResponse(f"/login?to={PATH}", status_code=303)
        owner = await run_in_threadpool(airtable.key_of_partner, s, int(me["partner"]))
        msg, err = flash.peek(request, s)
        out = await run_in_threadpool(page_html, s, me, owner, msg, err)
        return flash.clear(HTMLResponse(out, headers={"Cache-Control": "no-store"}), request)

    async def member_form(request: Request) -> tuple[str, Any, Any]:
        """(the member's key or "", the form, a 404 when the app is off)."""
        s = svc(request)
        if not await run_in_threadpool(airtable.available, s):
            return "", None, missing(await who(request))
        form = await request.form()
        me = await who(request)
        if me is None or not pysecrets.compare_digest(
            str(form.get("csrf") or ""), me["csrf"] or "x"
        ):
            return "", form, None
        owner = await run_in_threadpool(airtable.key_of_partner, s, int(me["partner"]))
        return owner, form, None

    async def act(request: Request, fn: Any, done: str, *args: Any) -> Any:
        owner, form, off = await member_form(request)
        if off is not None:
            return off
        if not owner:
            return back(request, err="expired")
        s = svc(request)
        try:
            await run_in_threadpool(airtable.check, s, owner)
            await run_in_threadpool(fn, s, owner, *[a(form) for a in args])
        except ApiError as exc:
            return back(request, err=exc.error if exc.error in MSG else "failed")
        return back(request, msg=done(form) if callable(done) else done)

    @app.post("/console/airtable/connect")
    async def airtable_connect(request: Request):
        return await act(
            request,
            airtable.connect,
            "connected",
            lambda f: str(f.get("token") or ""),
            lambda f: str(f.get("base") or ""),
        )

    @app.post("/console/airtable/disconnect")
    async def airtable_disconnect(request: Request):
        return await act(request, airtable.disconnect, "disconnected")

    @app.post("/console/airtable/event")
    async def airtable_event(request: Request):
        return await act(
            request,
            airtable.switch,
            lambda f: "on" if f.get("on") == "1" else "off",
            lambda f: str(f.get("d") or ""),
            lambda f: f.get("on") == "1",
        )

    @app.post("/console/airtable/sync")
    async def airtable_sync(request: Request):
        return await act(request, airtable.sync_now, "synced")


__all__ = ["register", "page_html"]
