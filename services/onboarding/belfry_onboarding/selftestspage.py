"""``belfry.<domain>/tests``: the belfry's own tests, for its stewards (SRV-97, docs/tests.md
§5; canvas "Belfry · Console", boards console/tests, tests-running, tests-add, tests-blocked).

A list column: the tests that come with the belfry ("Defaults") and the ones described in
words ("Added"), each with its last result; **Run all**; **Add a test**. A test opens in the
column to its right: what it checks, its **Blocking** switch, its runs as messages (who ran
it, when, the status, the words, the screenshots), **Open in chat** and **Run**. When a
blocking test stopped an update or a website version, a red box says so: **Run it again**, or
a steward goes ahead anyway (it asks first). While a run goes on the page shows itself again
as tests end (static/tests.js).

``POST /internal/tests/run`` and ``/internal/tests/allow`` (the service's hook token; never
reachable from outside): the same for the command line. ``POST /api/tests/mailbox`` (NIP-98 by
the agent that owes a run): the mail caught for an agent's test (testagent.mailbox).

Every form carries the console's csrf and answers with a fixed message (flash.py); nothing from
the address is shown: a test's name in a path only picks a test.
"""

from __future__ import annotations

import datetime as dt
import hmac
import html
import json
import logging
import secrets as pysecrets
import time
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.concurrency import run_in_threadpool

from . import console, flash, selftests, testagent
from . import consoleui as ui
from .core import Services

log = logging.getLogger(__name__)
E = html.escape
PATH = "/tests"
TITLE = "Tests"
LEAD = "Run by themselves before the belfry is updated or the website published, and by hand."

MSG = {
    "busy": "A run is going on already.",
    "unknown": "There is no such test.",
    "expired": "The form expired; try again.",
    "added": "The test is added. It runs once now.",
    "added_idle": "The test is added.",
    "changed": "Saved.",
    "removed": "The test is removed.",
    "updating": "Updating… The update starts within a few seconds; the tests will not stop it.",
    "allowed_update": "The next update goes ahead whatever the tests say (within the hour, "
    "once). Start it on the server: belfry update.",
    "allowed_website": "The next version of the website goes live whatever the tests say "
    "(within the hour, once): approve it again.",
    "not_stopped": "Nothing is waiting for the tests.",
}
SAID = {"passed": "Passed", "failed": "Failed", "skipped": "Skipped"}
CHIP = {"passed": "ok", "failed": "bad", "skipped": ""}
MARK = selftests.MARK
WHAT = {"update": "Update", "website": "Website update"}

FLASK = '<path d="M9 3h6M10 3v6l-5 9a2 2 0 0 0 1.8 3h10.4a2 2 0 0 0 1.8-3l-5-9V3M7.5 15h9"/>'
LOCK = '<rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/>'
CHAT = '<path d="M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12z"/>'

STYLE = """<style>
.ts-meta{margin:14px 0 0;font-size:13px;color:var(--k-mut)}
.ts-row .tx small svg{width:12px;height:12px;vertical-align:-1px;margin-right:2px}
.ts-row .tx small b{display:inline;font-size:13px;font-weight:600;color:var(--k-lab)}
.ts-row .ago{flex:none;font-size:13px;color:var(--k-mut);min-width:4.2em;text-align:right}
.ts-stop{margin:16px 0 0;padding:14px 16px;border-radius:12px;background:var(--k-errb);
color:var(--k-ink)}
.ts-stop h2{margin:0 0 4px;font:700 15px/1.3 var(--font-sans);color:var(--k-err)}
.ts-stop p{margin:0 0 12px;font-size:14px;line-height:1.45}
.ts-stop .acts{display:flex;gap:10px;flex-wrap:wrap}
.ts-stop form{margin:0}
.ts-add{margin:18px 0 0}
.ts-what{margin:0 0 8px;font-size:15px;line-height:1.5;color:var(--k-ink);white-space:pre-line}
.ts-runs{list-style:none;margin:0;padding:0}
.ts-run{display:flex;gap:12px;padding:14px 0;border-bottom:1px solid var(--k-line)}
.ts-run:last-child{border-bottom:0}
.ts-run .who{display:flex;flex-wrap:wrap;gap:4px 8px;align-items:baseline}
.ts-run .who b{font-size:15px}
.ts-run .who span.t{font-size:13px;color:var(--k-mut)}
.ts-run .body{flex:1;min-width:0}
.ts-run p{margin:4px 0 0;font-size:15px;line-height:1.45}
.ts-run ul{list-style:none;margin:8px 0 0;padding:0;font-size:14px}
.ts-run li{padding:2px 0;display:flex;gap:8px}
.ts-run li i{flex:none;width:1em;text-align:center;font-style:normal;font-weight:700}
.ts-run li.failed{color:var(--k-err)}
.ts-run li.skipped{color:var(--k-mut)}
.ts-shots{display:flex;flex-wrap:wrap;gap:10px;margin:10px 0 0}
.ts-shots a{display:block;width:150px;font-size:13px;color:var(--k-mut);text-decoration:none}
.ts-shots img{display:block;width:150px;height:96px;object-fit:cover;object-position:top;
border-radius:8px;
border:1px solid var(--k-line2);background:var(--k-field);margin:0 0 4px}
.ts-form{margin:0}
.ts-links{margin:18px 0 0;font-size:14px}
.ts-links a{color:var(--k-acc);font-weight:600;text-decoration:none}
.cfoot form{margin:0}
</style>"""


# ── small words ─────────────────────────────────────────────────────────────────────────────
def ago(at: Any, now: float | None = None) -> str:
    try:
        d = int((time.time() if now is None else now) - int(at))
    except (TypeError, ValueError):
        return ""
    if d < 60:
        return "just now"
    if d < 3600:
        return f"{d // 60} min ago"
    if d < 86400:
        return f"{d // 3600} h ago"
    if d < 7 * 86400:
        return f"{d // 86400} d ago"
    return _day(at)


def _day(at: Any) -> str:
    try:
        t = dt.datetime.fromtimestamp(int(at), dt.UTC)
    except (TypeError, ValueError, OSError, OverflowError):
        return ""
    return t.strftime("%a %-d %b")


def _when(at: Any) -> str:
    """Today 14:02 · Mon 15 Dec, 09:10 (UTC)."""
    try:
        t = dt.datetime.fromtimestamp(int(at), dt.UTC)
    except (TypeError, ValueError, OSError, OverflowError):
        return ""
    today = dt.datetime.now(dt.UTC).date()
    day = "Today" if t.date() == today else t.strftime("%a %-d %b")
    return f"{day} {t.strftime('%H:%M')} UTC"


def _took(seconds: Any) -> str:
    try:
        s = float(seconds or 0)
    except (TypeError, ValueError):
        return ""
    return f"{s:.1f} s" if s < 60 else f"{int(s // 60)} min {int(s % 60)} s"


def _csrf(who: dict[str, Any]) -> str:
    return f'<input type="hidden" name="csrf" value="{E(who["csrf"])}">'


def _href(name: str = "", tail: str = "") -> str:
    return f"{PATH}/t/{name}{tail}" if name else PATH


# ── the list column ─────────────────────────────────────────────────────────────────────────
def _row(
    name: str,
    spec: dict[str, Any],
    row: dict[str, Any] | None,
    state: str,
    blocks: bool,
    current: bool,
) -> str:
    """One test: its short name, Blocking and its line, the last status, when."""
    status = str((row or {}).get("status") or "")
    if state == "running":
        chip, when = ui.chip("Running", "wait"), "now"
    elif state == "waiting":
        chip, when = ui.chip("Waiting"), ""
    elif status in SAID:
        chip, when = ui.chip(SAID[status], CHIP[status]), ago((row or {}).get("at"))
    else:
        chip, when = ui.chip("Never run", "dash"), ""
    lock = f"{ui.svg(LOCK, 12)}<b>Blocking</b> · " if blocks else ""
    cur = ' aria-current="page"' if current else ""
    return (
        f'<a class="lrow ts-row" href="{E(_href(name))}"{cur}><span class="tx">'
        f"<b>{E(spec['short'])}</b><small>{lock}{E(spec['line'])}</small></span>{chip}"
        f'<span class="ago">{E(when)}</span><span class="go">{ui.svg(ui.CHEV, 18)}</span></a>'
    )


def _titles(sp: dict[str, dict[str, Any]], names: list[str]) -> str:
    return ", ".join(sp[n]["short"] for n in names if n in sp)


def _stop_box(
    svc: Services,
    who: dict[str, Any],
    sp: dict[str, dict[str, Any]],
    stops: dict[str, dict[str, Any]],
    asking: str,
    busy: bool,
) -> str:
    """A blocking test stopped an update or a website version (board console/tests-blocked):
    which test, Run it again, or a steward goes ahead anyway: asked first (ASKING)."""
    out = ""
    for what in selftests.BEFORE:
        stop = stops.get(what)
        names = [n for n in (stop or {}).get("names") or [] if n in sp]
        if not names:
            continue
        failed = _titles(sp, names)
        many = len(names) != 1
        update = what == "update"
        if asking == what:
            these = "these tests" if many else "this test"
            text = (
                f"Update anyway? The belfry updates although {these} failed: {failed}."
                if update
                else "Publish anyway? The next version of the website goes live although "
                f"{these} failed: {failed}."
            )
            acts = (
                f'<form method="post" action="{PATH}/anyway">{_csrf(who)}'
                f'<input type="hidden" name="what" value="{what}">'
                f'<button class="btn" type="submit" data-busy-label="'
                f'{"Updating…" if update else "Saving…"}">'
                f"{'Update anyway' if update else 'Publish anyway'}</button></form>"
                f'<a class="btn ghost" href="{PATH}">Cancel</a>'
            )
        else:
            text = (
                f"{'Blocking tests' if many else 'A blocking test'} failed: {failed}. Fix it and "
                f"run it again, or a steward can {'update' if update else 'publish'} anyway."
            )
            again = (
                '<button class="btn" type="submit" disabled>Running…</button>'
                if busy
                else f'<button class="btn" type="submit" data-busy-label="Running…">'
                f"{ui.svg(FLASK, 18)}Run it again</button>"
            )
            acts = (
                f'<form method="post" action="{PATH}/run">{_csrf(who)}'
                f'<input type="hidden" name="again" value="{what}">{again}</form>'
                f'<a class="btn ghost" href="{PATH}/anyway/{what}">'
                f"{'Update anyway' if update else 'Publish anyway'}</a>"
            )
        out += (
            f'<div class="ts-stop" role="alert"><h2>{WHAT[what]} stopped</h2><p>{E(text)}</p>'
            f'<div class="acts">{acts}</div></div>'
        )
    return out


def _meta(
    sp: dict[str, dict[str, Any]],
    last: dict[str, dict[str, Any]],
    stops: dict[str, dict[str, Any]],
    run: dict[str, Any],
) -> str:
    """The line under the lead: the run going on, else the last one and how many passed."""
    if run:
        by = f"Started by {run['by']}" if run.get("by") else "Started"
        return f"{by}, {ago(run.get('started'))}"
    done = [r for r in last.values() if r.get("status") in SAID]
    if not done:
        return "Never run yet."
    newest = max(done, key=lambda r: int(r.get("at") or 0))
    passed = sum(1 for r in done if r["status"] == "passed")
    count = f"{passed} of {len(sp)} passed"
    before = str(newest.get("before") or "")
    if before in selftests.BEFORE:
        thing = "the update" if before == "update" else "a website update"
        return f"Before {thing}, {ago(newest.get('at'))} · {count}"
    by = str(newest.get("by") or "")
    return f"Last run {ago(newest.get('at'))}{', by ' + by if by else ''} · {count}"


def list_html(
    svc: Services,
    who: dict[str, Any],
    view: dict[str, Any],
    msg: str,
    err: str,
    current: str = "",
    asking: str = "",
) -> str:
    sp, last, hard, run = view["specs"], view["last"], view["blocking"], view["run"]
    left = list(run.get("left") or [])
    total = len(run.get("all") or []) or len(left)
    busy = bool(left)
    if busy:
        n = min(total, total - len(left) + 1)
        words = f"Running {n} of {total}…" if all(x in sp for x in left) else "Running…"
        action = f'<button class="btn" type="button" disabled aria-live="polite">{words}</button>'

    else:
        action = (
            f'<form method="post" action="{PATH}/run" class="ts-form">{_csrf(who)}'
            f'<button class="btn" type="submit" data-busy-label="Running…">'
            f"{ui.svg(FLASK, 18)}Run all</button></form>"
        )

    def state(name: str) -> str:
        if name not in left:
            return ""
        return "running" if left[0] == name else "waiting"

    def rows(kind: str) -> str:
        return "".join(
            _row(n, s, last.get(n), state(n), hard.get(n) is not False, n == current)
            for n, s in sp.items()
            if s["kind"] == kind
        )

    defaults = sum(1 for s in sp.values() if s["kind"] == "default")
    more = len(sp) - defaults
    added = (
        f'<h3 class="lcap">Added · {more}</h3><div class="lrows">{rows("added")}</div>'
        if more
        else ""
    )
    own = (
        ""
        if selftests.own(svc)
        else '<p class="note-soft">Tests need the belfry\'s own register: with Odoo as the '
        "register they are skipped.</p>"
    )
    live = f' data-tests-run="{E(view["key"])}"' if busy else ""
    return (
        f'{STYLE}<div{live}>{ui.list_head(TITLE, "", action)}<p class="lsub">{LEAD}</p>'
        f"{ui.notes(msg, err)}{own}"
        f"{_stop_box(svc, who, sp, view['stopped'], asking, busy)}"
        f'<p class="ts-meta">{E(_meta(sp, last, view["stopped"], run))}</p>'
        f'<h3 class="lcap">Defaults · {defaults}</h3><div class="lrows">{rows("default")}</div>'
        f'{added}<p class="ts-add"><a class="btn ghost" href="{PATH}/add">{ui.svg(ui.PLUS, 18)}'
        f"Add a test</a></p></div>"
        + ('<script src="/static/tests.js" defer></script>' if busy else "")
    )


# ── a test, opened ──────────────────────────────────────────────────────────────────────────
def _shots(tags: Any) -> str:
    out = ""
    for t in tags if isinstance(tags, list) else []:
        if not isinstance(t, list) or t[:1] != ["imeta"]:
            continue
        parts = {
            p.split(" ", 1)[0]: p.split(" ", 1)[1] for p in t[1:] if isinstance(p, str) and " " in p
        }
        url = parts.get("url", "")
        if not url.startswith("https://"):
            continue
        alt = parts.get("alt", "") or "Screenshot"
        out += (
            f'<a href="{E(url)}" target="_blank" rel="noopener"><img src="{E(url)}" alt="" '
            f'loading="lazy">{E(alt)}</a>'
        )
    return f'<div class="ts-shots">{out}</div>' if out else ""


def _run_html(row: dict[str, Any], runner: str = "") -> str:
    """A run, as its message: who ran it, when, the status, its words, steps and pictures."""
    status = str(row.get("status") or "")
    if status not in SAID:
        return ""
    name = str(row.get("agent") or "") or runner or "The belfry"
    when = _when(row.get("at"))
    before = str(row.get("before") or "")
    if before in selftests.BEFORE:
        when += " · before " + ("the update" if before == "update" else "a website update")
        when += ", stopped it" if row.get("stopped") else ""
    elif row.get("by"):
        when += f" · started by {row['by']}"
    said = str(row.get("said") or "")
    skipped = sum(1 for s in row.get("steps") or [] if s.get("status") == "skipped")
    head = f"{SAID[status]} in {_took(row.get('seconds'))}."
    if status == "passed" and skipped:
        head += f" {skipped} step{'s' if skipped != 1 else ''} skipped."
    steps = ""
    for s in row.get("steps") or []:
        st = str(s.get("status") or "")
        if st not in SAID:
            continue
        words = f": {E(str(s.get('words') or ''))}" if s.get("words") else ""
        steps += (
            f'<li class="{st}"><i>{MARK[st]}</i><span>{E(str(s.get("title") or ""))}{words}'
            "</span></li>"
        )
    return (
        f'<li class="ts-run"><span class="ltile soft">{ui.svg(FLASK, 18)}</span><div class="body">'
        f'<div class="who"><b>{E(name)}</b><span class="t">{E(when)}</span>'
        f"{ui.chip(SAID[status], CHIP[status])}</div>"
        f"<p>{E(head)}{' ' + E(said) if said else ''}</p>"
        f"{f'<ul>{steps}</ul>' if steps else ''}{_shots(row.get('shots'))}</div></li>"
    )


def test_column(svc: Services, who: dict[str, Any], view: dict[str, Any], name: str) -> str:
    spec = view["specs"][name]
    left = list(view["run"].get("left") or [])
    blocks = view["blocking"].get(name) is not False
    added = spec["kind"] == "added"
    runner = testagent.agent_name(svc, spec["agent"]) if added else ""
    if added:
        sub = f"Added by {spec['by'] or 'a steward'} · a thread in #tests (closed)"
        note = (
            f"Described to {runner}." if runner else "Its agent is no longer an agent here."
        ) + " Change it here; the next run follows the new words."
    else:
        sub = "Default test · a thread in #tests (closed)"
        note = "Written by Belfry."
    switch = (
        f'<form method="post" action="{PATH}/blocking" class="ts-form">{_csrf(who)}'
        f'<input type="hidden" name="test" value="{E(name)}">'
        f'<input type="hidden" name="blocking" value="{"0" if blocks else "1"}">'
        f'<button class="sw" type="submit" role="switch" aria-checked="{str(blocks).lower()}"'
        f' aria-label="Blocking"><span class="tr"></span></button></form>'
    )
    running = ""
    if name in left:
        word = "Running" if left[0] == name else "Waiting"
        running = (
            f'<li class="ts-run"><span class="ltile soft">{ui.svg(FLASK, 18)}</span>'
            f'<div class="body"><div class="who"><b>{E(runner or testagent.tester_name(svc))}</b>'
            f'<span class="t">just now</span>{ui.chip(word, "wait" if word == "Running" else "")}'
            f"</div><p>{'Running…' if word == 'Running' else 'Waiting for its turn.'}</p>"
            "</div></li>"
        )
    tester = testagent.tester_name(svc)  # the built-in tests' runs are the belfry's too
    runs = running + "".join(_run_html(r, tester) for r in view["runs"].get(name) or [])
    if not runs:
        runs = '<li class="ts-run"><div class="body"><p class="help">Never run yet.</p></div></li>'
    links = (
        f'<p class="ts-links"><a href="{E(_href(name, "/edit"))}">Change this test</a> · '
        f'<a href="{E(_href(name, "/remove"))}">Remove it</a></p>'
        if added
        else ""
    )
    body = (
        f'{ui.cap("What it checks")}<p class="ts-what">{E(spec["about"])}</p>'
        f"{ui.help_(note)}"
        f"{ui.swrow('Blocking', 'If it fails, the update or the publish waits', switch)}"
        f'{ui.cap("Runs")}<ul class="ts-runs">{runs}</ul>{links}'
    )
    url = selftests.thread_url(svc, str(view["threads"].get(name) or ""))
    chat = (
        f'<a class="btn ghost" href="{E(url)}">{ui.svg(CHAT, 18)}Open in chat</a>'
        if url
        else "<span></span>"
    )
    if left:
        go = '<button class="btn" type="button" disabled>Running…</button>'
    else:
        go = (
            f'<form method="post" action="{PATH}/run">{_csrf(who)}'
            f'<input type="hidden" name="test" value="{E(name)}">'
            f'<button class="btn" type="submit" data-busy-label="Running…">{ui.svg(FLASK, 18)}Run'
            "</button></form>"
        )
    foot = f'{chat}<span class="end">{go}</span>'
    return ui.column(spec["short"], sub, body, close=PATH, foot=foot)


def form_column(
    svc: Services,
    who: dict[str, Any],
    view: dict[str, Any],
    name: str = "",
    data: dict[str, Any] | None = None,
    error: str = "",
) -> str:
    """Add a test (board console/tests-add), or change one: a name, what should happen in
    plain words, the test agent, Blocking."""
    from . import belfryagents as ba

    spec = view["specs"].get(name) if name else None
    d = data or (
        {
            "name": spec["title"],
            "what": spec["about"],
            "agent": spec["agent"],
            "blocking": view["blocking"].get(name) is not False,
        }
        if spec
        else {"name": "", "what": "", "agent": selftests.BELFRY_AGENT, "blocking": True}
    )
    partner = int(who["partner"])
    saved = bool(ba.own(svc) and ba.saved_key(svc, int(spec["owner"]) if spec else partner))
    browser = bool((getattr(svc.settings, "tests_browser_url", "") or "").strip())
    options = (
        f'<option value="{selftests.BELFRY_AGENT}"'
        f"{' selected' if d['agent'] == selftests.BELFRY_AGENT else ''}>"
        f"{E(testagent.tester_name(svc))} · run by the belfry</option>"
    )
    mine = testagent.own_agents(svc, partner)
    known = {a["pubkey"] for a in mine}
    if spec and spec["agent"] not in known and spec["agent"] != selftests.BELFRY_AGENT:
        other = testagent.agent_name(svc, spec["agent"])
        if other:  # another steward's agent runs it: kept unless changed
            mine = [{"pubkey": spec["agent"], "name": other}, *mine]
    for a in mine:
        sel = " selected" if d["agent"] == a["pubkey"] else ""
        options += f'<option value="{E(a["pubkey"])}"{sel}>{E(a["name"])} · your own agent</option>'
    key_help = (
        "Uses your saved OpenRouter key. Or pick one of your own agents."
        if saved
        else "The belfry's test agent needs an OpenRouter key: save one where you add an agent "
        "(Agents). Or pick one of your own agents."
    )
    no_browser = (
        ""
        if browser
        else '<p class="note-soft">This belfry has no tests\' browser yet, so its own test agent '
        "skips its tests. On the server: BELFRY_TESTS_BROWSER=1 belfry config, then belfry "
        "apply.</p>"
    )
    action = _href(name, "/edit") if name else f"{PATH}/add"
    fid = "ts-form"
    body = (
        f'<form id="{fid}" method="post" action="{E(action)}" class="cform">{_csrf(who)}'
        f"{ui.notes('', error)}"
        f"{ui.label('Name', 'ts-name')}"
        f'<input type="text" id="ts-name" name="name" maxlength="{testagent.NAME_MAX}" required '
        f'value="{E(str(d["name"]))}">'
        f"{ui.label('What should happen', 'ts-what')}"
        f'<textarea id="ts-what" name="what" rows="4" maxlength="{testagent.WHAT_MAX}" required>'
        f"{E(str(d['what']))}</textarea>"
        f"{ui.help_('Say it as you would to a person: who does what, and what should happen.')}"
        f"{ui.label('Test agent', 'ts-agent')}"
        f'<select id="ts-agent" name="agent">{options}</select>{ui.help_(key_help)}{no_browser}'
        + ui.swrow(
            "Blocking",
            "If it fails, the update or the publish waits",
            ui.toggle("blocking", bool(d["blocking"]), "Blocking"),
        )
        + ui.help_("On by default. Off: a failure is reported, nothing waits.")
        + (
            ""
            if name
            else ui.help_(
                "It runs once now. Every run is a message in the test's thread, with its "
                "status and its screenshots."
            )
        )
        + "</form>"
    )
    close = _href(name) if name else PATH
    label, busy = ("Save", "Saving…") if name else ("Add the test", "Adding…")
    foot = (
        f'<a class="btn ghost" href="{E(close)}">Cancel</a><span class="end">'
        f'<button class="btn" type="submit" form="{fid}" data-busy-label="{busy}">{label}</button>'
        "</span>"
    )
    title = "Change the test" if name else "Add a test"
    return ui.column(title, "Described to a test agent", body, close=close, foot=foot)


def remove_column(who: dict[str, Any], view: dict[str, Any], name: str) -> str:
    spec = view["specs"][name]
    body = (
        f'<p class="intro">Remove “{E(spec["short"])}”? Its thread in #tests is deleted and it '
        "no longer runs before an update or a website version.</p>"
    )
    foot = (
        f'<a class="btn ghost" href="{E(_href(name))}">Cancel</a><span class="end">'
        f'<form method="post" action="{E(_href(name, "/remove"))}">{_csrf(who)}'
        '<button class="btn danger" type="submit" data-busy-label="Removing…">Remove the test'
        "</button></form></span>"
    )
    return ui.column("Remove the test", spec["short"], body, close=_href(name), foot=foot)


def snapshot(svc: Services) -> dict[str, Any]:
    """Everything the page shows, read once."""
    data = selftests.stored(svc)
    run = selftests.progress()
    last = selftests.last(svc, data)
    stamp = ",".join(f"{n}:{r.get('at')}:{r.get('status')}" for n, r in sorted(last.items()))
    return {
        "specs": selftests.specs(svc, data),
        "last": last,
        "blocking": data["blocking"],
        "threads": data["threads"],
        "runs": {n: selftests.runs(svc, n, data) for n in data["runs"]},
        "stopped": selftests.stopped(svc, data),
        "run": run,
        "key": "|".join(run.get("left") or []) + "#" + stamp,
    }


def page_html(
    svc: Services,
    who: dict[str, Any],
    msg: str,
    err: str,
    *,
    open_: str = "",
    mode: str = "",
    asking: str = "",
    data: dict[str, Any] | None = None,
    error: str = "",
) -> str:
    """The list, and the column MODE opens: ``test`` / ``edit`` / ``remove`` (of OPEN_),
    ``add``. Unknown test: the list alone."""
    view = snapshot(svc)
    column = ""
    if mode == "add":
        column = form_column(svc, who, view, data=data, error=error)
    elif open_ in view["specs"]:
        added = view["specs"][open_]["kind"] == "added"
        if mode == "edit" and added:
            column = form_column(svc, who, view, open_, data=data, error=error)
        elif mode == "remove" and added:
            column = remove_column(who, view, open_)
        else:
            column = test_column(svc, who, view, open_)
    else:
        open_ = ""
    lst = list_html(svc, who, view, msg, err, current=open_, asking=asking)
    return ui.cols(lst, column)


def register(app: FastAPI) -> None:
    selftests._home["app"] = app

    def svc(request: Request) -> Services:
        return request.app.state.services

    async def who(request: Request) -> dict[str, Any] | None:
        s = svc(request)
        sess = console.read_session(s, request.cookies.get(console.COOKIE))
        return await run_in_threadpool(console.viewer, s, sess) if sess else None

    def back(request: Request, msg: str = "", err: str = "", to: str = PATH) -> RedirectResponse:
        return flash.redirect(svc(request), to, MSG.get(msg, ""), MSG.get(err, ""))

    async def show(request: Request, status: int = 200, **kw: Any):
        """The page for a steward; anyone else is sent to sign in or told it is not theirs."""
        s = svc(request)
        me = await who(request)
        if me is None:
            return RedirectResponse(f"/login?to={PATH}", status_code=303)
        if not me["admin"]:
            body = f"<h1>{TITLE}</h1><p>Only the belfry's admins see this page.</p>"
            return HTMLResponse(console.frame(TITLE, PATH, me, body), status_code=403)
        msg, err = flash.peek(request, s)
        out = await run_in_threadpool(lambda: page_html(s, me, msg, err, **kw))
        return flash.clear(
            HTMLResponse(
                console.frame(TITLE, PATH, me, out, layout="cols"),
                status_code=status,
                headers={"Cache-Control": "no-store"},
            ),
            request,
        )

    async def steward(request: Request) -> tuple[dict[str, Any] | None, Any]:
        """(the steward, the form) when the form carries their csrf; (None, form) otherwise."""
        form = await request.form()
        me = await who(request)
        ok = (
            me is not None
            and me["admin"]
            and pysecrets.compare_digest(str(form.get("csrf") or ""), me["csrf"] or "x")
        )
        return (me if ok else None), form

    def known(request: Request, name: str) -> bool:
        return name in selftests.specs(svc(request))

    @app.get("/console/tests", response_class=HTMLResponse)
    async def tests_page(request: Request):
        return await show(request)

    @app.get("/console/tests/state.json", include_in_schema=False)
    async def tests_state(request: Request) -> JSONResponse:
        me = await who(request)
        if me is None or not me["admin"]:
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        view = await run_in_threadpool(snapshot, svc(request))
        return JSONResponse(
            {"key": view["key"], "running": len(view["run"].get("left") or [])},
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/console/tests/add", response_class=HTMLResponse)
    async def tests_add_page(request: Request):
        return await show(request, mode="add")

    @app.get("/console/tests/anyway/{what}", response_class=HTMLResponse)
    async def tests_anyway_page(request: Request, what: str):
        return await show(request, asking=what if what in selftests.BEFORE else "")

    @app.get("/console/tests/t/{name}", response_class=HTMLResponse)
    async def tests_one_page(request: Request, name: str):
        return await show(request, open_=name, mode="test")

    @app.get("/console/tests/t/{name}/edit", response_class=HTMLResponse)
    async def tests_edit_page(request: Request, name: str):
        return await show(request, open_=name, mode="edit")

    @app.get("/console/tests/t/{name}/remove", response_class=HTMLResponse)
    async def tests_remove_page(request: Request, name: str):
        return await show(request, open_=name, mode="remove")

    @app.post("/console/tests/blocking")
    async def tests_blocking(request: Request):
        me, form = await steward(request)
        if me is None:
            return back(request, err="expired")
        name, on = str(form.get("test") or ""), str(form.get("blocking") or "") == "1"
        if not await run_in_threadpool(known, request, name):
            return back(request, err="unknown")
        await run_in_threadpool(selftests.set_blocking, svc(request), name, on)
        log.info(
            "tests: partner %s set %s %s", me["partner"], name, "blocking" if on else "to warn"
        )
        return back(request, to=_href(name))

    @app.post("/console/tests/run")
    async def tests_run(request: Request):
        me, form = await steward(request)
        if me is None:
            return back(request, err="expired")
        s = svc(request)
        name, again = str(form.get("test") or ""), str(form.get("again") or "")
        names: list[str] | None = None
        to = PATH
        if again:
            stops = await run_in_threadpool(selftests.stopped, s)
            names = [str(n) for n in (stops.get(again) or {}).get("names") or []]
            if not names:
                return back(request, err="not_stopped")
        elif name:
            if not await run_in_threadpool(known, request, name):
                return back(request, err="unknown")
            names, to = [name], _href(name)
        by = " ".join(str(me.get("name") or "").split())[:60] or "a steward"
        if not selftests.start(request.app, names, by):
            return back(request, err="busy", to=to)
        log.info(
            "tests: run of %s started by partner %s", ", ".join(names or ["all"]), me["partner"]
        )
        return back(request, to=to)

    @app.post("/console/tests/anyway")
    async def tests_anyway(request: Request):
        """A steward lets the stopped update (or website version) go ahead although a blocking
        test failed: what ``belfry tests allow`` does, said with who did it; an update is asked
        for at once (the console's own "Update now")."""
        me, form = await steward(request)
        if me is None:
            return back(request, err="expired")
        s = svc(request)
        what = str(form.get("what") or "")
        stops = await run_in_threadpool(selftests.stopped, s)
        if what not in selftests.BEFORE or what not in stops:
            return back(request, err="not_stopped")
        failed = ", ".join(str(n) for n in stops[what].get("names") or [])
        await run_in_threadpool(lambda: selftests.allow(s, what, by=f"partner {me['partner']}"))
        log.warning(
            "tests: partner %s lets the %s go ahead although a blocking test failed (%s)",
            me["partner"],
            what,
            failed,
        )
        if what == "website":
            return back(request, msg="allowed_website")
        asked = await run_in_threadpool(console.request_update, s.settings, me.get("email", ""))
        return back(request, msg="updating" if asked else "allowed_update")

    def filled(form: Any) -> dict[str, Any]:
        return {
            "name": str(form.get("name") or ""),
            "what": str(form.get("what") or ""),
            "agent": str(form.get("agent") or selftests.BELFRY_AGENT),
            "blocking": str(form.get("blocking") or "") == "1",
        }

    def steward_key(s: Services, me: dict[str, Any]) -> str:
        from . import apps

        m = apps.member_by_email(s, me.get("email") or "") or {}
        return str(m.get("pubkey") or "")

    @app.post("/console/tests/add", response_class=HTMLResponse)
    async def tests_add(request: Request):
        me, form = await steward(request)
        if me is None:
            return back(request, err="expired", to=f"{PATH}/add")
        s, d = svc(request), filled(form)
        by = " ".join(str(me.get("name") or "").split())[:60] or "a steward"
        try:
            tid = await run_in_threadpool(
                lambda: testagent.add(
                    s,
                    name=d["name"],
                    what=d["what"],
                    blocking=d["blocking"],
                    agent=d["agent"],
                    partner=int(me["partner"]),
                    by=by,
                    by_key=steward_key(s, me),
                )
            )
        except testagent.TestError as exc:
            return await show(request, status=422, mode="add", data=d, error=str(exc))
        ran = selftests.start(request.app, [tid], by)
        return back(request, msg="added" if ran else "added_idle", to=_href(tid))

    @app.post("/console/tests/t/{name}/edit", response_class=HTMLResponse)
    async def tests_edit(request: Request, name: str):
        me, form = await steward(request)
        if me is None:
            return back(request, err="expired")
        s, d = svc(request), filled(form)
        try:
            await run_in_threadpool(
                lambda: testagent.edit(
                    s,
                    name,
                    name=d["name"],
                    what=d["what"],
                    blocking=d["blocking"],
                    agent=d["agent"],
                    partner=int(me["partner"]),
                )
            )
        except testagent.TestError as exc:
            if exc.code in ("unknown", "default"):
                return back(request, err="unknown")
            return await show(request, status=422, open_=name, mode="edit", data=d, error=str(exc))
        return back(request, msg="changed", to=_href(name))

    @app.post("/console/tests/t/{name}/remove")
    async def tests_remove(request: Request, name: str):
        me, _form = await steward(request)
        if me is None:
            return back(request, err="expired")
        try:
            await run_in_threadpool(testagent.remove, svc(request), name, int(me["partner"]))
        except testagent.TestError:
            return back(request, err="unknown")
        return back(request, msg="removed")

    # ── the command line's way in ───────────────────────────────────────────────────────────
    def internal(request: Request) -> bool:
        expected = svc(request).settings.hook_token
        got = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
        return bool(expected and got) and hmac.compare_digest(got, expected)

    async def body_of(request: Request) -> dict[str, Any]:
        try:
            data = json.loads(await request.body() or b"{}")
        except ValueError:
            data = {}
        return data if isinstance(data, dict) else {}

    @app.post("/internal/tests/run", include_in_schema=False)
    async def tests_run_internal(request: Request) -> JSONResponse:
        """``{"tests": [names]?}`` → ``{"results"}`` when done. ``{"before": "update" |
        "website"}``: the run before one (selftests.gate), with ``blocked``, ``warned``,
        ``allowed`` and the ``message`` to print."""
        if not internal(request):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        data = await body_of(request)
        s = svc(request)
        names = [str(n) for n in data.get("tests") or [] if isinstance(n, str)]
        sp = await run_in_threadpool(selftests.specs, s)
        if any(n not in sp for n in names):
            return JSONResponse({"error": "unknown_test"}, status_code=404)
        what = str(data.get("before") or "")
        if str(data.get("after") or "") == selftests.DEPLOY:
            # right after a deploy (SRV-114): nothing is stopped, the stewards are told
            return JSONResponse(await selftests.after(request.app))
        if what in selftests.GATES:
            out = await selftests.gate(request.app, what)
            if "results" in out:  # around a deploy: only what this run ran
                return JSONResponse(out)
            last = await run_in_threadpool(selftests.last, s) if out["ran"] else {}
            return JSONResponse({**out, "results": list(last.values())})
        if selftests.running():
            return JSONResponse({"error": "running"}, status_code=409)
        results = await selftests.run(request.app, names or None, selftests.BY["cli"])
        return JSONResponse({"results": [r.public() for r in results]})

    @app.post("/internal/tests/allow", include_in_schema=False)
    async def tests_allow_internal(request: Request) -> JSONResponse:
        """``{"what": "website" | "update"}``: the next one goes ahead whatever the tests say."""
        if not internal(request):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        what = str((await body_of(request)).get("what") or "")
        if what not in selftests.GATES:
            return JSONResponse({"error": "invalid"}, status_code=422)
        until = await run_in_threadpool(selftests.allow, svc(request), what)
        return JSONResponse({"allowed": what, "until": until})

    @app.post("/internal/tests/ghosts", include_in_schema=False)
    async def tests_ghosts_internal(request: Request) -> JSONResponse:
        """The tests' ghost people (SRV-111): ``{}`` → ``{"ghosts": [{"role", "name"}]}``;
        ``{"remove": true}`` → ``{"removed": n}``. Never a key or an address."""
        if not internal(request):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        s = svc(request)
        if (await body_of(request)).get("remove") is True:
            if selftests.running():
                return JSONResponse({"error": "running"}, status_code=409)
            gone = await run_in_threadpool(selftests.ghosts_remove, s)
            return JSONResponse({"removed": gone})
        rows = await run_in_threadpool(selftests.ghosts, s)
        return JSONResponse(
            {"ghosts": [{"role": g["role"], "name": selftests.GHOSTS[g["role"]]} for g in rows]}
        )

    # ── for the agent that owes a run (docs/tests.md §8) ────────────────────────────────────
    from .holder_invites import ApiError, authenticate

    @app.post(MAILBOX)
    async def tests_mailbox(request: Request) -> JSONResponse:
        """``{"test": "d-…"}`` signed (NIP-98) by the agent the belfry asked for a run of that
        test → ``{"address", "until", "mails": [{"subject", "text", "links", "code"}]}``: an
        address of the tests' own to use as the visitor's, and the mail caught for it so far.
        409 ``no_run`` when the belfry is not waiting for this agent's run."""
        s = svc(request)
        body = await request.body()
        caller = authenticate(
            s,
            request.app.state.api_seen,
            request.headers.get("authorization"),
            "POST",
            MAILBOX,
            body,
        )
        try:
            data: Any = json.loads(body or b"{}")
        except ValueError:
            data = None
        if not isinstance(data, dict):
            raise ApiError(400, "invalid_json", "Send a JSON object.")
        out = await run_in_threadpool(testagent.mailbox, s, caller, str(data.get("test") or ""))
        return JSONResponse(out, headers={"Cache-Control": "no-store"})


MAILBOX = "/api/tests/mailbox"

__all__ = ["register", "page_html", "snapshot"]
