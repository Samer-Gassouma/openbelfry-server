"""``belfry.<domain>/tests``: the belfry's own tests, for its stewards (SRV-97, docs/tests.md).

The list of tests with the last result of each (its steps, in plain words), **Run** on each and
**Run all**; a test's name opens its thread in the chat, where every run is a message. A run
goes on behind the page: reload to see its result. Each test says whether it is **blocking**
(its failure stops an update or a new website version; on unless a steward turns it off).

``POST /internal/tests/run`` (the service's hook token; never reachable from outside): the same
run for the command line (``belfry tests run``), answered when it is done.

Every form carries the console's csrf and answers with a fixed message (flash.py); nothing from
the address is shown.
"""

from __future__ import annotations

import datetime as dt
import hmac
import html
import json
import logging
import secrets as pysecrets
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.concurrency import run_in_threadpool

from . import console, flash, selftests
from .core import Services

log = logging.getLogger(__name__)
E = html.escape
PATH = "/tests"
TITLE = "Tests"

MSG = {
    "started": "The tests are running. Reload this page in a moment to see the result.",
    "busy": "A run is going on already. Reload this page in a moment.",
    "blocking": "Saved: a failure of this test stops an update or a new website version.",
    "warns": "Saved: a failure of this test only warns.",
    "unknown": "There is no such test.",
    "expired": "The form expired; try again.",
}
SAID = {"passed": "Passed", "failed": "Failed", "skipped": "Skipped"}
CHIP = {"passed": "ok", "failed": "bad", "skipped": ""}
MARK = selftests.MARK
BLOCKS = "Blocking: when it fails, an update or a new website version is stopped."
WARNS = "Not blocking: when it fails, an update or a new website version goes ahead with a warning."

STYLE = """<style>
.ts .lead{color:var(--fg-muted);max-width:720px;margin:0 0 18px}
.ts .one{border:1px solid var(--border);border-radius:14px;padding:16px 18px;margin:0 0 14px}
.ts .head{display:flex;gap:12px;align-items:flex-start;flex-wrap:wrap}
.ts .head>div{flex:1;min-width:220px}
.ts h2{font-size:17px;margin:0 0 4px}
.ts h2 a{color:inherit}
.ts .about{color:var(--fg-muted);margin:0;font-size:14px}
.ts .when{color:var(--fg-faint);font-size:13px;margin:8px 0 0}
.ts form{margin:0}
.ts ul{list-style:none;padding:0;margin:10px 0 0;font-size:14px}
.ts li{padding:3px 0;display:flex;gap:8px}
.ts li b{flex:none;width:1em;text-align:center}
.ts li.failed{color:var(--k-err,#b91c1c)}
.ts li.skipped{color:var(--fg-muted)}
.ts .blk{display:flex;gap:10px;flex-wrap:wrap;font-size:13px;color:var(--fg-faint);margin-top:10px}
.ts .tlk{color:inherit;font:inherit;text-decoration:underline;background:none;border:0;padding:0;
margin:0;cursor:pointer;box-shadow:none;min-height:0}
.ts .top{display:flex;justify-content:flex-end;margin:0 0 14px}
</style>"""


def _when(at: Any) -> str:
    try:
        t = dt.datetime.fromtimestamp(int(at), dt.UTC)
    except (TypeError, ValueError, OSError, OverflowError):
        return ""
    return t.strftime("%-d %B %Y, %H:%M UTC")


def _one(
    svc: Services, name: str, row: dict[str, Any] | None, busy: bool, csrf: str, blocks: bool
) -> str:
    spec = selftests.TESTS[name]
    title = E(spec["title"])
    status = str((row or {}).get("status") or "")
    url = selftests.thread_url(svc, str((row or {}).get("thread") or ""))
    if url:
        title = f'<a href="{E(url)}">{title}</a>'
    if busy:
        chip = '<span class="chip-s">Running…</span>'
    elif status in SAID:
        chip = f'<span class="chip-s {CHIP[status]}">{SAID[status]}</span>'
    else:
        chip = '<span class="chip-s">Never run</span>'
    steps = ""
    for s in (row or {}).get("steps") or []:
        st = str(s.get("status") or "")
        if st not in SAID:
            continue
        words = f": {E(str(s.get('words') or ''))}" if s.get("words") else ""
        what = E(str(s.get("title") or ""))
        steps += f'<li class="{st}"><b>{MARK[st]}</b><span>{what}{words}</span></li>'
    when = ""
    if row and status in SAID:
        when = f"{_when(row.get('at'))} · {float(row.get('seconds') or 0):.1f} s"
        if row.get("by"):
            when += f" · run by {E(str(row['by']))}"
        if url:
            when += f' · <a href="{E(url)}">Every run, in the chat</a>'
        when = f'<p class="when">{when}</p>'
    button = (
        ""
        if busy
        else f'<form method="post" action="{PATH}/run"><input type="hidden" name="csrf" '
        f'value="{csrf}"><input type="hidden" name="test" value="{E(name)}">'
        '<button class="btn ghost small" type="submit">Run</button></form>'
    )
    block = (
        f'<form class="blk" method="post" action="{PATH}/blocking"><input type="hidden" '
        f'name="csrf" value="{csrf}"><input type="hidden" name="test" value="{E(name)}">'
        f'<input type="hidden" name="blocking" value="{"0" if blocks else "1"}">'
        f"<span>{BLOCKS if blocks else WARNS}</span>"
        f'<button class="tlk" type="submit">{"Only warn" if blocks else "Make it blocking"}'
        "</button></form>"
    )
    return (
        f'<div class="one"><div class="head"><div><h2>{title}</h2>'
        f'<p class="about">{E(spec["about"])}</p></div>{chip}{button}</div>'
        f"{f'<ul>{steps}</ul>' if steps else ''}{when}{block}</div>"
    )


def page_html(svc: Services, who: dict[str, Any], msg: str, err: str) -> str:
    csrf = E(who["csrf"])
    note = (f'<p class="ok">{E(msg)}</p>' if msg else "") + (
        f'<p class="bad">{E(err)}</p>' if err else ""
    )
    busy = set(selftests.running())
    last = selftests.last(svc)
    hard = selftests.stored(svc)["blocking"]
    rows = "".join(
        _one(svc, n, last.get(n), n in busy, csrf, hard.get(n) is not False)
        for n in selftests.TESTS
    )
    run_all = (
        ""
        if busy
        else f'<div class="top"><form method="post" action="{PATH}/run"><input type="hidden" '
        f'name="csrf" value="{csrf}"><button class="btn" type="submit">Run all</button>'
        "</form></div>"
    )
    own = (
        ""
        if selftests.own(svc)
        else "<p>Tests need the belfry's own register: with Odoo as the register they are "
        "skipped.</p>"
    )
    body = f"""{STYLE}<div class="ts"><h1>{TITLE}</h1>
<p class="lead">What a visitor must be able to do here, tried on this belfry itself: a test
visitor nobody else sees, no mail to anyone, no real money. They run by themselves before an
update and before a new version of the website goes live, and here whenever you ask.</p>
{note}{own}{run_all}{rows}</div>"""
    return console.frame(TITLE, PATH, who, body)


def register(app: FastAPI) -> None:
    selftests._home["app"] = app

    def svc(request: Request) -> Services:
        return request.app.state.services

    async def who(request: Request) -> dict[str, Any] | None:
        s = svc(request)
        sess = console.read_session(s, request.cookies.get(console.COOKIE))
        return await run_in_threadpool(console.viewer, s, sess) if sess else None

    def back(request: Request, msg: str = "", err: str = "") -> RedirectResponse:
        return flash.redirect(svc(request), PATH, MSG.get(msg, ""), MSG.get(err, ""))

    @app.get("/console/tests", response_class=HTMLResponse)
    async def tests_page(request: Request):
        s = svc(request)
        me = await who(request)
        if me is None:
            return RedirectResponse(f"/login?to={PATH}", status_code=303)
        if not me["admin"]:
            body = f"<h1>{TITLE}</h1><p>Only the belfry's admins see this page.</p>"
            return HTMLResponse(console.frame(TITLE, PATH, me, body), status_code=403)
        msg, err = flash.peek(request, s)
        out = await run_in_threadpool(page_html, s, me, msg, err)
        return flash.clear(HTMLResponse(out, headers={"Cache-Control": "no-store"}), request)

    @app.post("/console/tests/blocking")
    async def tests_blocking(request: Request):
        form = await request.form()
        me = await who(request)
        ok = (
            me is not None
            and me["admin"]
            and pysecrets.compare_digest(str(form.get("csrf") or ""), me["csrf"] or "x")
        )
        if not ok:
            return back(request, err="expired")
        name, on = str(form.get("test") or ""), str(form.get("blocking") or "") == "1"
        if name not in selftests.TESTS:
            return back(request, err="unknown")
        await run_in_threadpool(selftests.set_blocking, svc(request), name, on)
        return back(request, msg="blocking" if on else "warns")

    @app.post("/console/tests/run")
    async def tests_run(request: Request):
        form = await request.form()
        me = await who(request)
        ok = (
            me is not None
            and me["admin"]
            and pysecrets.compare_digest(str(form.get("csrf") or ""), me["csrf"] or "x")
        )
        if not ok:
            return back(request, err="expired")
        name = str(form.get("test") or "")
        if name and name not in selftests.TESTS:
            return back(request, err="unknown")
        by = " ".join(str(me.get("name") or "").split())[:60] or "a steward"
        if not selftests.start(request.app, [name] if name else None, by):
            return back(request, err="busy")
        log.info("tests: run of %s started by partner %s", name or "all", me["partner"])
        return back(request, msg="started")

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
        names = [str(n) for n in data.get("tests") or [] if isinstance(n, str)]
        if any(n not in selftests.TESTS for n in names):
            return JSONResponse({"error": "unknown_test"}, status_code=404)
        what = str(data.get("before") or "")
        if what in selftests.BEFORE:
            out = await selftests.gate(request.app, what)
            s = svc(request)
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
        if what not in selftests.BEFORE:
            return JSONResponse({"error": "invalid"}, status_code=422)
        until = await run_in_threadpool(selftests.allow, svc(request), what)
        return JSONResponse({"allowed": what, "until": until})


__all__ = ["register", "page_html"]
