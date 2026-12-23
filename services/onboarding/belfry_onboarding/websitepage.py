"""The console's Website page for the belfry's admins (WEBSITE_VERSIONS, SRV-143,
docs/website-versions.md): what waits for an approval, "Publish a new version", the version that
is live and the ones before it, each with what it changed, its pictures, an address of its own
and the way back to it. Everybody else, and a belfry with the setting off, has the page as it was
(console.website_html).

Nothing changes by a GET: the confirmation is a page, the answer to it a form with the console's
token. Every form that publishes says which live version (and which files) the person was looking
at, and is refused when that is no longer so.

A third thing "Publish a new version" could take, the address of another website to show under a
path (a proxy), has its place in ``TARGETS`` / ``_checked`` and is not built: on the website's own
origin somebody else's page could read the keys people's browsers keep there
(docs/website-versions.md, "Not built").
"""

from __future__ import annotations

import asyncio
import hashlib
import html
import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

import httpx
from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse
from starlette.concurrency import run_in_threadpool

from . import (
    community,
    consoleui,
    flash,
    homepage,
    membersite,
    sitediff,
    siteshots,
    siteversions,
    website,
)
from .core import Services

log = logging.getLogger(__name__)

E = html.escape
PATH = "/website"
LISTED = 60  # paths written out per place; the rest is counted
PLACES = 8
TARGETS = ("site", "members")
AFTER_PARAM = "belfry.website_after"  # the belfry's tests after the last way back

STYLE = """<style>
.wv .khead h1{margin:0 0 4px;font:700 28px/1.15 var(--font-sans);letter-spacing:-.01em;color:var(--k-ink)}
.wv .lead{margin:0 0 16px;font-size:16px;color:var(--k-mut)} .wv .lead a{color:inherit}
.wv .khead h1:last-child{margin-bottom:18px}
.wv .khead [class^=note-]{margin:0 0 12px}
.wv h2{margin:26px 0 10px;font:600 12px/1.3 var(--font-sans);letter-spacing:.06em;text-transform:uppercase;color:var(--k-lab)}
.wv .lscroll > h2:first-child{margin-top:4px}
.wcard{border:1px solid var(--k-line2);border-radius:14px;background:var(--k-list);padding:18px 20px;margin:0 0 12px}
.wcard.live{border-color:var(--k-ink)}
.wcard h3{margin:0;font:600 17px/1.35 var(--font-sans);color:var(--k-ink);overflow-wrap:anywhere}
.wcard .top{display:flex;gap:12px;align-items:flex-start;justify-content:space-between}
.wcard .meta{margin:3px 0 0;font-size:14px;color:var(--k-mut)}
.wcard .acts{display:flex;gap:10px;flex-wrap:wrap;margin:16px 0 0;align-items:center}
.wcard .acts form{margin:0}
.wplaces{margin:12px 0 0;padding:0;list-style:none;font-size:15px}
.wplaces summary,.wplaces .one{display:flex;flex-wrap:wrap;gap:2px 10px;align-items:baseline;padding:5px 0;cursor:pointer;list-style:none}
.wplaces .one{cursor:default}
.wplaces summary::-webkit-details-marker{display:none}
.wplaces summary::before{content:"";width:6px;height:6px;border-right:1.8px solid var(--k-mut);border-bottom:1.8px solid var(--k-mut);
transform:rotate(-45deg);margin:0 2px 2px 1px;flex:none}
.wplaces details[open] > summary::before{transform:rotate(45deg)}
.wplaces .one::before{content:"";width:10px;flex:none}
.wplaces b{font-weight:600;overflow-wrap:anywhere} .wplaces span{color:var(--k-mut)}
.wsaid{margin:10px 0 0;font-size:15px;color:var(--k-ink)}
.wtech{margin-top:4px}.wtech .wplaces{margin:0 0 4px 21px}
.wfiles .one{padding:1px 0}.wfiles .one::before{display:none}.wfiles b{font-weight:400}
.wfiles{margin:2px 0 8px 21px;padding:0;list-style:none;font:13px/1.65 ui-monospace,Menlo,monospace;color:var(--k-lab);overflow-wrap:anywhere}
.wfiles i{font-style:normal;display:inline-block;width:5.5em;color:var(--k-mut);font-family:var(--font-sans)}
.wshots{display:flex;gap:10px;overflow-x:auto;margin:14px 0 0;padding:0 0 2px}
.wshots a{flex:none;display:block;border:1px solid var(--k-line2);border-radius:10px;overflow:hidden;background:var(--k-soft);line-height:0}
.wshots img{height:132px;width:auto;max-width:260px;object-fit:cover;object-position:top;display:block}
.wgone{margin:12px 0 0;font-size:14px;color:var(--k-wnt)}
.wnew{border:1px solid var(--k-line2);border-radius:14px;background:var(--k-list);margin:0 0 4px}
.wnew > summary{display:flex;align-items:center;gap:10px;padding:16px 20px;font-weight:600;font-size:16px;cursor:pointer;list-style:none;border-radius:14px}
.wnew > summary::-webkit-details-marker{display:none}
.wnew > summary:focus-visible{outline:2px solid var(--k-acc);outline-offset:2px}
.wnew > summary .go{margin-left:auto;color:var(--k-mut);display:inline-grid;transform:rotate(90deg)}
.wnew[open] > summary .go{transform:rotate(-90deg)}
.wnew .in{padding:0 20px 20px;max-width:640px}
.wnew .choice{flex-direction:row;flex-wrap:wrap}.wnew .choice .opt-card{flex:1 1 230px}
.wnew .choice small{overflow-wrap:anywhere}
.wcheck{margin:20px 0 0;padding:18px 20px;border-radius:12px;background:var(--k-col);border:1px solid var(--k-line)}
.wcheck h3{margin:0 0 4px;font:600 16px/1.35 var(--font-sans)}
.wcheck p{margin:6px 0 0;font-size:15px}
.wmore{display:flex;justify-content:center;margin:18px 0 0}
.wv .acts .btn,.wv .wmore .btn{min-height:40px;padding:0 18px}
@media (max-width:899.98px){
.wcard,.wnew > summary{padding-left:16px;padding-right:16px}.wnew .in{padding:0 16px 18px}
.wcard .acts .btn,.wcard .acts form{flex:1 1 auto}.wcard .acts form .btn{width:100%}
.wshots{margin-right:-16px;padding-right:16px}
}
</style>"""


# ── the parts ───────────────────────────────────────────────────────────────────────────────
def places_html(change: website.Change | None) -> str:
    """What changed, by place: "/tickets/ : 3 files changed", unfolding to the files."""
    if change is None:
        return '<p class="meta">The version before it isn’t known, so what it changed isn’t either.</p>'
    if change.none:
        return '<p class="meta">No file is different.</p>'
    groups: dict[str, list[tuple[str, str]]] = {}
    for word, paths in (
        ("Changed", change.changed),
        ("Added", change.added),
        ("Removed", change.removed),
    ):
        for p in paths:
            top = p.split("/", 2)[1] if p.count("/") > 1 else ""
            groups.setdefault(f"/{top}/" if top else "/", []).append((p, word))
    rows = []
    names = sorted(groups, key=lambda g: (g != "/", g))
    for g in names[:PLACES]:
        files = sorted(groups[g])
        n = {w: [p for p, x in files if x == w] for w in ("Changed", "Added", "Removed")}
        said = siteversions.change_words(website.Change(n["Added"], n["Changed"], n["Removed"], {}))
        li = "".join(f"<li><i>{w}</i> {E(p)}</li>" for p, w in files[:LISTED])
        if len(files) > LISTED:
            li += f"<li>and {len(files) - LISTED} more</li>"
        label = "/ (front page)" if g == "/" else g
        rows.append(
            f"<li><details><summary><b>{E(label)}</b><span>{E(said)}</span></summary>"
            f'<ul class="wfiles">{li}</ul></details></li>'
        )
    if len(names) > PLACES:
        n_ = sum(len(groups[g]) for g in names[PLACES:])
        rows.append(
            f'<li class="one"><b>{len(names) - PLACES} more places</b>'
            f"<span>{E(website._files(n_))}</span></li>"
        )
    return f'<ul class="wplaces">{"".join(rows)}</ul>'


def changes_html(change: website.Change | None, seen: sitediff.Seen | None) -> str:
    """What a visitor sees differently, the other files folded under it; only the files, by
    place, as long as that isn't known."""
    if change is None or change.none or seen is None:
        return places_html(change)
    told = {*seen.changed, *seen.added, *seen.removed}
    rest = website.Change(
        *([p for p in some if p not in told] for some in (change.added, change.changed)),
        [p for p in change.removed if p not in told],
        {},
    )
    n = len(rest.added) + len(rest.changed) + len(rest.removed)
    files = ""
    if n:
        files = (
            f'<ul class="wplaces wtech"><li><details><summary><span>{n} technical '
            f"file{'' if n == 1 else 's'}</span></summary>{places_html(rest)}</details></li></ul>"
        )
    return sitediff.items_html(seen) + files


def shots_html(shots: list[dict[str, str]]) -> str:
    """The pictures; one that does not load goes away, so there is never an empty frame."""
    out = "".join(
        f'<a href="{E(s["url"])}" target="_blank" rel="noopener">'
        f'<img src="{E(s["url"])}" alt="{E(s.get("alt") or website.DEFAULT_ALT)}" loading="lazy" '
        "onerror=\"this.closest('a').remove()\"></a>"
        for s in shots[: website.MAX_SHOTS]
        if str(s.get("url") or "").startswith("https://")
    )
    return f'<div class="wshots">{out}</div>' if out else ""


def _open(url: str, words: str) -> str:
    return f'<a class="btn ghost" href="{E(url)}" target="_blank" rel="noopener">{E(words)} ↗</a>'


def _hidden(**values: str) -> str:
    return "".join(f'<input type="hidden" name="{k}" value="{E(v)}">' for k, v in values.items())


def _pictures(d: siteversions.Details) -> list[dict[str, str]]:
    if d.shots:
        return d.shots
    return [{"url": d.shot}] if d.shot.startswith("https://") else []


def _capital(text: str) -> str:
    return text[:1].upper() + text[1:]


def version_html(
    svc: Services,
    v: siteversions.Version,
    d: siteversions.Details,
    gone: bool,
    same: bool,
    back: bool,
) -> str:
    named = siteversions.words(v)
    if v.change and v.paths and len(v.change.added) == len(v.paths):
        named = "The first version"
    elif d.seen:
        named = sitediff.title(d.seen)
    title = _capital(d.summary or named)
    who = f"Published by {E(d.by)}"
    if d.author and d.author != d.by:
        who += f", {E(d.author)}’s version"
    chip = consoleui.chip("On the website now", "ok") if v.current else ""
    if same:
        chip = consoleui.chip("Same as now")
    acts = _open(siteversions.url(svc, v), "Open this version")
    note = ""
    if gone:
        note = '<p class="wgone">Some files of this version are gone.</p>'
    elif back and not v.current and not same:
        acts += f'<a class="btn ghost" href="{PATH}/back/{v.code}">Go back to this version</a>'
    return f"""<article class="wcard{" live" if v.current else ""}">
<div class="top"><h3>{E(title)}</h3>{chip}</div><p class="meta">{E(community.when(v.at))} · {who}</p>
{changes_html(v.change, d.seen)}{shots_html(_pictures(d))}{note}
<div class="acts">{acts}</div></article>"""


# ── proposals waiting ───────────────────────────────────────────────────────────────────────
def waiting(svc: Services, live: dict[str, str]) -> list[dict[str, Any]]:
    """The proposals nobody approved yet (console.website_data), with what each would change."""
    from . import console

    site = console.website_data(svc)
    out = []
    for e in site["proposals"]:
        if e["id"] in (site.get("approved") or {}):
            continue
        kind, pubkey, d = console.site_ref(e)
        flt: dict[str, Any] = {"kinds": [int(kind)], "authors": [pubkey]}
        if kind == "35128":
            flt["#d"] = [d]
        found = [m for m in community.query(svc, [flt]) if m["pubkey"] == pubkey]
        paths = (
            homepage.manifest_paths(max(found, key=lambda m: m["created_at"])) if found else None
        )
        out.append(
            {
                "event": e,
                "by": site["names"].get(e["pubkey"], community.UNKNOWN),
                "change": website.diff(live, paths, None) if paths is not None else None,
                "shots": website.screenshots_of(svc, e),
                "url": website.long_preview_url(svc, pubkey, d if kind == "35128" else ""),
                "files": homepage.aggregate_hash(paths) if paths is not None else "",
            }
        )
    return out


def proposal_html(p: dict[str, Any], csrf: str) -> str:
    e, change = p["event"], p["change"]
    what = (
        places_html(change)
        if change is not None
        else '<p class="wgone">Its files are not on this belfry’s relay, so it can’t be shown or published.</p>'
    )
    acts = ""
    if change is not None:
        acts = f"""<div class="acts"><form method="post" action="{PATH}/{E(e["id"])}/approve">{_hidden(csrf=csrf, files=p["files"])}
<button class="btn" type="submit" data-busy-label="Publishing…">Approve and publish</button></form>{_open(p["url"], "Open")}</div>"""
    return f"""<article class="wcard"><h3>{E(community.subject(e))}</h3>
<p class="meta">Proposed by {E(p["by"])} · {E(community.when(e["created_at"]))} · it would replace the whole website</p>
{what}{shots_html(p["shots"])}{acts}</article>"""


# ── "Publish a new version" ─────────────────────────────────────────────────────────────────
@dataclass
class Draft:
    """What the form holds, and what the check found."""

    where: str = "site"
    path: str = ""
    ref: str = ""
    summary: str = ""
    error: str = ""
    checked: bool = False
    site: tuple[str, str] | None = None
    scope: list[str] | None = None
    change: website.Change | None = None
    seen: sitediff.Seen | None = None
    words: str = ""
    shots: list[dict[str, str]] = field(default_factory=list)
    url: str = ""
    author: str = ""
    live: str = ""  # what is live now (its hash, or the members' version's name)
    files: str = ""  # the hash of the files that would go in


def _members_on(settings: Any) -> bool:
    return bool(membersite.home(settings)) and membersite.folder(settings) is not None


def publish_html(svc: Services, draft: Draft | None, csrf: str) -> str:
    s, d = svc.settings, draft or Draft()
    domain = website.domain(svc)

    def card(value: str, title: str, small: str, disabled: bool = False) -> str:
        on = " checked" if d.where == value else ""
        return (
            f'<label class="opt-card"><input type="radio" name="where" value="{value}"{on}'
            f'{" disabled" if disabled else ""}><span class="dot"></span>'
            f"<span><b>{E(title)}</b><small>{E(small)}</small></span></label>"
        )

    where = card("site", "The website", domain)
    if _members_on(s):
        where += card("members", "Members only", urlsplit(membersite.home(s)).netloc)
    err = consoleui.error(d.error, "wp-err") if d.error else ""
    return f"""<details class="wnew" id="new"{" open" if draft else ""}><summary>{consoleui.svg(consoleui.PLUS, 18)}Publish a new version<span class="go">{consoleui.svg(consoleui.CHEV, 18)}</span></summary>
<div class="in cform"><form method="post" action="{PATH}/check#new">{_hidden(csrf=csrf)}
{consoleui.label("Where")}<div class="choice">{where}</div>
{consoleui.label("Path", "wp-path", optional=True)}<input type="text" id="wp-path" name="path" value="{E(d.path)}" maxlength="200" placeholder="/tickets/" autocapitalize="none" autocorrect="off" spellcheck="false">
{consoleui.help_("Empty: the whole site. Or one folder (/tickets/) or one file (/tickets/index.html): the rest stays as it is.")}
{consoleui.label("The new version", "wp-ref")}<input type="text" id="wp-ref" name="ref" value="{E(d.ref)}" maxlength="400" required placeholder="A preview link, or npub1…/name" autocapitalize="none" autocorrect="off" spellcheck="false">
{consoleui.help_("The preview link from #website, or the nsite it was published as.")}
{consoleui.label("What changes", "wp-sum", optional=True)}<input type="text" id="wp-sum" name="summary" value="{E(d.summary)}" maxlength="{website.MAX_SUMMARY}" placeholder="New prices on the tickets page">
{err}<div class="acts" style="margin-top:18px"><button class="btn{" ghost" if d.checked else ""}" type="submit" data-busy-label="Checking…">{"Check again" if d.checked else "Check"}</button></div></form>
{_checked_html(svc, d, csrf)}</div></details>"""


def _checked_html(svc: Services, d: Draft, csrf: str) -> str:
    if not d.checked or d.site is None:
        return ""
    form = _hidden(
        csrf=csrf,
        where=d.where,
        path=d.path,
        ref=d.ref,
        summary=d.summary,
        live=d.live,
        files=d.files,
    )
    place = (
        website.domain(svc) if d.where == "site" else urlsplit(membersite.home(svc.settings)).netloc
    )
    nothing = d.change is not None and d.change.none
    go = (
        ""
        if nothing
        else f"""<form method="post" action="{PATH}/publish">{form}
<button class="btn" type="submit" data-busy-label="Publishing…">Publish on {E(place)}</button></form>"""
    )
    members = (
        '<p class="help">Members’ pages are a copy kept on this server. Scripts written inside a '
        "page don’t run there; script files do.</p>"
        if d.where == "members"
        else ""
    )
    return f"""<div class="wcheck" role="status"><h3>{E(d.words)}</h3>
<p class="meta">{E(d.author)}’s version</p>{changes_html(d.change, d.seen) if not nothing else ""}{shots_html(d.shots)}{members}
<div class="acts" style="display:flex;gap:10px;flex-wrap:wrap;margin-top:16px">{go}{_open(d.url, "Open")}</div></div>"""


NO_REF = (
    "That is not a version this belfry can read. Give a preview link from #website, or npub1…/name."
)
EARLIER = "That is an earlier version of this website: go back to it from the list below."
NO_TARGET = "Pick where the new version goes."
NOT_OWN = "The website isn't served from the belfry's own site, so nothing can be published there."


def read_ref(svc: Services, text: str) -> tuple[str, str]:
    """(pubkey, site name) of what was typed; ValueError with fixed words."""
    text = (text or "").strip()
    if re.fullmatch(rf"{website.NPUB}(?:/{website.NAME})?", text):
        text = "nsite:" + text
    if not text or len(text) > 400 or re.search(r"\s", text):
        raise ValueError(NO_REF)
    got = website.parse_ref(text, website.domain(svc), svc)
    if got is None:
        code = website.host_code(svc, urlsplit(text).hostname or "") if "://" in text else None
        raise ValueError(EARLIER if code and siteversions.by_code(svc, code) else NO_REF)
    return got


def _messages_shots(svc: Services, site: tuple[str, str]) -> tuple[str, list[dict[str, str]]]:
    """(summary, pictures) of the newest message in #website that offers that site."""
    from . import actions, followers

    try:
        got = followers._relay(svc)
        if got is None:
            return "", []
        relay, sign = got
        found = relay.query([{"kinds": [9], "#h": [website.CHANNEL], "limit": 200}], sign) or []
        for e in sorted(found, key=lambda e: e["created_at"], reverse=True):
            if actions.website_target(svc, e) == site:
                shots = website.screenshots_of(svc, e)
                if shots:
                    return website.summary_of(e, svc, site[1]) or "", shots
    except Exception as exc:  # noqa: BLE001 — checked without pictures
        log.info("website page: #website not readable: %s", type(exc).__name__)
    return "", []


def _seen(
    svc: Services, d: Draft, live: dict[str, str], proposed: dict[str, str], servers: list[str]
) -> sitediff.Seen | None:
    """What a visitor would see differently once D is published."""
    after = {p: h for p, h in live.items() if not website.in_scope(p, d.scope)}
    after |= {p: h for p, h in proposed.items() if website.in_scope(p, d.scope)}
    if d.where == "site":
        return siteversions.see(svc, live, after, servers)
    here = membersite.files(svc.settings)  # the members' pages are files of this server

    def get(side: str, path: str, sha: str) -> bytes | None:
        if side == "before":
            f = here.get(path)
            return f.read_bytes() if f and f.stat().st_size <= sitediff.MAX_PAGE else None
        return theirs(side, path, sha)

    try:
        with httpx.Client(timeout=10.0, follow_redirects=False) as http:
            theirs = siteversions.reader(svc, http, servers)
            return sitediff.compare(live, after, get)
    except Exception as exc:  # noqa: BLE001 — only the files are said then
        log.info("website page: what changes can't be told: %s", type(exc).__name__)
        return None


async def check(svc: Services, d: Draft, look: bool = True) -> Draft:
    """Fill in what publishing D would do; ``error`` when it can't be published. From the lists
    of files, and (LOOK) the pages that differ. Nothing is written but the preview's short
    address."""
    try:
        d.site = await run_in_threadpool(read_ref, svc, d.ref)
        if d.where not in TARGETS or (d.where == "members" and not _members_on(svc.settings)):
            raise ValueError(NO_TARGET)
        d.summary = website.clean_summary(d.summary) or ""
        paths = [d.path.strip()] if d.path.strip() else None
        if d.where == "site":
            if not siteversions.can_go_back(svc):
                raise ValueError(NOT_OWN)
            d.scope = website.parse_paths(paths)
        else:
            d.scope = membersite.clean_scope(paths)
        proposed, servers = await website.source_of(svc, *d.site)
        live = await _checked(svc, d, proposed)
        if look:
            d.seen = await run_in_threadpool(_seen, svc, d, live, proposed, servers)
            if d.seen and d.change and not d.change.none and d.where == "site":
                only = f"only {website.scope_words(d.scope)}" if d.scope else ""
                d.words = f"This changes {only}." if only else "This replaces the whole website."
        d.author = (await run_in_threadpool(community.names_for, svc, [d.site[0]])).get(
            d.site[0]
        ) or community.UNKNOWN
        d.url = await run_in_threadpool(website.preview_url, svc, *d.site)
        said, d.shots = await run_in_threadpool(_messages_shots, svc, d.site)
        d.summary = d.summary or said
        d.checked = True
    except website.PathsError:
        d.error = (
            "The path starts with /, and names a folder ending with / (like /tickets/) or one "
            "file (like /tickets/index.html)."
        )
    except membersite.PublishError as exc:
        d.error = exc.message
    except homepage.HomepageError:
        d.error = "That version could not be read. Is it published?"
    except ValueError as exc:  # SummaryError included
        d.error = _capital(str(exc))
    return d


async def _checked(svc: Services, d: Draft, proposed: dict[str, str]) -> dict[str, str]:
    """What the files PROPOSED would do where D goes (one branch per TARGETS); the files there
    now."""
    going = {p: h for p, h in proposed.items() if website.in_scope(p, d.scope)}
    if len(going) > website.MAX_FILES:
        raise ValueError(f"That version has more than {website.MAX_FILES} files.")
    if d.where == "site":
        live = await website.live_paths(svc)
        head, body = website.outcome(proposed, live, d.scope)
        if head.startswith(website.CANT):
            raise ValueError(body)
        d.live = homepage.aggregate_hash(live) if live else ""
    else:
        for p in going:  # the members' pages take fewer kinds of files: said before, not after
            membersite.clean_path(p.lstrip("/"))
        if not going:
            raise ValueError(
                f"This version has no files in {website.scope_words(d.scope or ['/'])}."
            )
        live = await run_in_threadpool(membersite.hashes, svc.settings)
        d.live = await run_in_threadpool(membersite.live_id, svc.settings)
        change = website.diff(live, proposed, d.scope)
        what = f"only {website.scope_words(d.scope)}" if d.scope else "all of the members’ pages"
        body = (
            "This changes nothing: the files are the same as on the members’ pages now."
            if change.none
            else f"This changes {what}: {siteversions.change_words(change)}."
        )
    d.change = website.diff(live or {}, proposed, d.scope)
    d.files = homepage.aggregate_hash(going)
    d.words = body
    return live or {}


async def publish(svc: Services, d: Draft, by: str) -> str:
    """Publish what was checked; the words for the page. Raises like ``check``."""
    if d.site is None:  # pragma: no cover — check() found it
        raise ValueError(NO_REF)
    if d.where == "site":
        out = await website.publish_from(
            svc,
            d.site[0],
            d.site[1],
            by,
            d.scope,
            summary=d.summary,
            screenshots=[{k: x for k, x in shot.items() if x} for shot in d.shots] or None,
            expect=d.files,
            expect_live=d.live,
        )
        return f"Published: {website._files(out['files'])}."
    # a scope of "/" is the whole site without the rule that it has an /index.html: the
    # members' front page may be an index.md
    files, _ = await website.files_of(svc, d.site[0], d.site[1], d.scope or ["/"])
    if any(len(b) > membersite.MAX_FILE for b in files.values()):
        raise homepage.HomepageError("A file of that version is too big.")
    got = {p: hashlib.sha256(b).hexdigest() for p, b in files.items()}
    if homepage.aggregate_hash(got) != d.files:
        raise homepage.HomepageError(website.VERSION_MOVED)
    out = await run_in_threadpool(membersite.publish, svc.settings, files, d.scope, d.live)
    return f"Published on the members' pages: {website._files(out['files'])} there now."


# ── the members' pages ──────────────────────────────────────────────────────────────────────
def members_html(svc: Services) -> str:
    if not _members_on(svc.settings):
        return ""
    home = membersite.home(svc.settings)
    kept = membersite.kept_versions(svc.settings)
    if not kept:
        rows = '<p class="meta" style="margin:0">Nothing published yet.</p>'
    else:
        rows = ""
        for k in kept:
            when = community.when(k["at"]) if k["at"] else "Earlier"
            end = (
                f'<a class="btn ghost small" href="{PATH}/members-back">Go back</a>'
                if k["previous"]
                else consoleui.chip("Now", "ok")
            )
            rows += consoleui.swrow(when, website._files(k["files"]), end)
    return f"""<h2>Members’ pages</h2><div class="wcard">{rows}
<div class="acts">{_open(home, "Open the members’ pages")}</div></div>"""


# ── the tests after going back ──────────────────────────────────────────────────────────────
def _after(svc: Services) -> dict[str, Any]:
    from .webthreads import _param

    try:
        got = json.loads(_param(svc, AFTER_PARAM) or "{}")
    except (ValueError, TypeError):
        return {}
    return got if isinstance(got, dict) else {}


def after_html(svc: Services, current: siteversions.Version | None) -> str:
    """How the belfry's tests went after the last way back, while that version is live."""
    got = _after(svc)
    if not current or got.get("version") != current.id:
        return ""
    state, link = got.get("state"), '<a href="/tests">Tests</a>'
    if state == "running":
        return f'<p class="note-soft">The belfry’s tests are running on this version. The result comes here and in {link}.</p>'
    if state == "passed":
        return f'<p class="note-ok">The belfry’s tests passed after going back. {link}</p>'
    if state == "failed":
        names = ", ".join(str(n) for n in got.get("failed") or [])
        return f'<p class="note-bad">{consoleui.ERR_ICON}<span>After going back, the belfry’s tests failed: {E(names)}. {link}</span></p>'
    return ""


async def test_after(app: Any, version: str) -> None:
    """Run the belfry's tests on the version just gone back to and keep how they went. Never
    undoes anything. Not where the tests don't run before a website version either."""
    from . import selftests
    from .webthreads import _set_param

    svc = app.state.services
    if not version or not selftests.wanted_before(svc, "website"):
        return

    def keep(**what: Any) -> None:
        _set_param(svc, AFTER_PARAM, json.dumps({"version": version, **what}))

    try:
        await run_in_threadpool(keep, state="running")
        got = await selftests.run(app, None, "the belfry, after going back to an earlier website")
        failed = [r.title or r.name for r in got if r.status == selftests.FAILED]
        state = "failed" if failed else ("passed" if got else "")
        await run_in_threadpool(keep, state=state, failed=failed)
    except Exception:  # noqa: BLE001 — a broken runner is not a failed test
        log.exception("website page: the tests after going back stopped")
        await run_in_threadpool(keep, state="")


# ── the pages ───────────────────────────────────────────────────────────────────────────────
def page_html(
    svc: Services, me: dict[str, Any], msg: str, err: str, most: int, draft: Draft | None = None
) -> str:
    from . import console

    s, csrf = svc.settings, me["csrf"]
    domain = website.domain(svc)
    trouble = ""
    vs: list[siteversions.Version] = []
    more, root, proposals = False, None, []
    try:
        vs, more = siteversions.versions(svc, most)
        root = siteversions.live_root(svc)
        proposals = waiting(svc, homepage.manifest_paths(root) if root else {})
    except Exception as exc:  # noqa: BLE001 — the relay is away: said, never a broken page
        log.warning("website page: not readable: %s", type(exc).__name__)
        trouble = "The versions could not be read just now. Reload in a minute."
    known = siteversions.details(svc, vs) if vs else {}
    gone = siteversions.missing(svc, {h for v in vs for h in v.paths.values()}) if vs else set()
    siteversions.want(svc, vs, known)
    siteshots.want(svc, vs, known)
    back = siteversions.can_go_back(svc)
    live = homepage.manifest_paths(root) if root else {}
    current = next((v for v in vs if v.current), None)

    def one(v: siteversions.Version) -> str:
        lost = bool(gone.intersection(v.paths.values()))
        same = not v.current and bool(live) and v.paths == live
        return version_html(svc, v, known[v.id], lost, same, back)

    if not back:
        mode = homepage.parse_config(s).mode
        lead = {
            "start": "The address shows the join page.",
            "proxy": "The address shows another website.",
        }
        now = f'<p class="meta">{lead.get(mode, "The address shows a site published with another key.")}</p>'
    elif current:
        now = one(current)
    elif root is not None:
        now = f"""<article class="wcard live"><h3>{E(website._files(len(live)))}</h3>
<p class="meta">{E(community.when(root["created_at"]))} · Published by {siteversions.SOMEBODY}</p></article>"""
    else:
        now = (
            ""
            if trouble
            else '<p class="meta">Nothing published yet: the address shows a placeholder.</p>'
        )
    earlier = "".join(one(v) for v in vs if v is not current)
    if more and most < siteversions.MOST:
        n = min(siteversions.MOST, most + siteversions.PAGE)
        earlier += f'<p class="wmore"><a class="btn ghost" href="{PATH}?n={n}">Show more</a></p>'
    from . import followers

    ask = "".join(proposal_html(p, csrf) for p in proposals)
    ask = f"<h2>Waiting for approval</h2>{ask}" if ask else ""
    chat = followers.chat_link(svc, website.CHANNEL)
    body = f"""{STYLE}<div class="wv"><div class="khead"><h1>Website</h1>
<p class="lead"><a href="https://{E(domain)}" target="_blank" rel="noopener">{E(domain)}</a> · new versions are proposed and approved in <a href="{E(chat)}" target="_blank" rel="noopener">#website</a></p>
{consoleui.notes(msg, err or trouble)}</div><div class="lscroll">
{ask}{publish_html(svc, draft, csrf)}
<h2>Current version</h2>{after_html(svc, current)}{now}
{f"<h2>Earlier versions</h2>{earlier}" if earlier else ""}{members_html(svc)}</div></div>"""
    return console.frame("Website", PATH, me, body, panels=True)


def _confirm(me: dict[str, Any], title: str, inner: str, action: str, hidden: str, go: str) -> str:
    from . import console

    body = f"""{STYLE}<div class="wv"><div class="khead"><h1>{E(title)}</h1></div><div class="lscroll">
<article class="wcard" style="max-width:640px">{inner}
<div class="acts"><form method="post" action="{E(action)}">{_hidden(csrf=me["csrf"])}{hidden}
<button class="btn" type="submit" data-busy-label="Going back…">{E(go)}</button></form><a class="btn ghost" href="{PATH}">Cancel</a></div>
</article></div></div>"""
    return console.frame("Website", PATH, me, body, panels=True)


def confirm_html(svc: Services, me: dict[str, Any], code: str) -> str | None:
    """The question before going back; None when that can't be done."""
    v = siteversions.by_code(svc, code)
    root = siteversions.live_root(svc)
    if v is None or v.current or not siteversions.can_go_back(svc):
        return None
    if siteversions.missing(svc, set(v.paths.values())):
        return None
    d = siteversions.details(svc, [v])[v.id]
    live = homepage.manifest_paths(root) if root else {}
    change = website.diff(live, v.paths, None)
    now = community.when(root["created_at"]) if root else "nothing"
    what = f'<p class="meta">{E(_capital(d.summary))}</p>' if d.summary else ""
    return _confirm(
        me,
        "Go back to this version?",
        f"""<h3>Now: {E(now)} → then: {E(community.when(v.at))}</h3>{what}
<p class="meta" style="margin-top:12px">What changes on the website:</p>
{changes_html(change, siteversions.see(svc, live, v.paths))}{shots_html(_pictures(d))}
<p class="meta" style="margin-top:12px">Everybody sees it at once. The version shown now stays in the list, so this can be undone.</p>""",
        f"{PATH}/back/{v.code}",
        _hidden(live=(root or {}).get("id", "")),
        "Go back to this version",
    )


async def page(
    request: Request, me: dict[str, Any], draft: Draft | None = None, err: str = ""
) -> HTMLResponse:
    svc: Services = request.app.state.services
    msg, said = flash.peek(request, svc)
    raw = request.query_params.get("n", "") if request.method == "GET" else ""
    most = int(raw) if re.fullmatch(r"[0-9]{1,3}", raw) else siteversions.PAGE
    most = max(siteversions.PAGE, min(siteversions.MOST, most))
    out = await run_in_threadpool(page_html, svc, me, msg, err or said, most, draft)
    return flash.clear(HTMLResponse(out, headers={"Cache-Control": "no-store"}), request)


ADMINS = "Only admins can change the website."
_tasks: set[Any] = set()


def register(app: FastAPI, admin_form: Any, who: Any, back: Any) -> None:
    """The routes, under the console (belfry.<domain>/website/…). ADMIN_FORM checks the
    person and the form's token, like every form of the console."""

    def svc(request: Request) -> Services:
        return request.app.state.services

    def off(request: Request) -> bool:
        return not siteversions.on(svc(request).settings)

    async def admin_page(request: Request) -> dict[str, Any] | None:
        me = await who(request)
        return me if me and me["admin"] and not off(request) else None

    async def admin_posts(request: Request, csrf: str) -> dict[str, Any] | None:
        return None if off(request) else await admin_form(request, csrf)

    def fresh(request: Request) -> None:
        hp = getattr(request.app.state, "homepage", None)
        if hp is not None:
            hp._site = None  # shown now, not after the manifest cache expires

    @app.get("/console/website/back/{code}", response_class=HTMLResponse)
    async def back_ask(code: str, request: Request):
        me = await admin_page(request)
        if me is None:
            return back(PATH, err=ADMINS)
        try:
            out = await run_in_threadpool(confirm_html, svc(request), me, code)
        except Exception as exc:  # noqa: BLE001
            log.warning("website page: not readable: %s", type(exc).__name__)
            return back(PATH, err="The versions could not be read just now.")
        if out is None:
            return back(PATH, err="The website can't go back to that version.")
        return HTMLResponse(out, headers={"Cache-Control": "no-store"})

    @app.post("/console/website/back/{code}")
    async def back_do(code: str, request: Request, csrf: str = Form(""), live: str = Form("")):
        me = await admin_posts(request, csrf)
        if me is None:
            return back(PATH, err=ADMINS)
        s = svc(request)

        def work() -> dict[str, Any]:
            v = siteversions.by_code(s, code)
            if v is None:
                raise homepage.HomepageError("No such version of the website.")
            return siteversions.roll_back(s, v.id, me["name"] or "an admin", live)

        try:
            out = await run_in_threadpool(work)
        except homepage.HomepageError as exc:
            return back(PATH, err=str(exc))
        except Exception as exc:  # noqa: BLE001 — the relay or the file server is away
            log.warning("website page: going back failed: %r", exc)
            return back(PATH, err="That did not work: the website is as it was. Try again.")
        fresh(request)
        log.info("console: %s went back to website version %s", me["email"], code)
        task = asyncio.get_running_loop().create_task(test_after(request.app, out["snapshot"]))
        _tasks.add(task)
        task.add_done_callback(_tasks.discard)
        return back(PATH, msg="Done: the website is that version again.")

    @app.get("/console/website/members-back", response_class=HTMLResponse)
    async def members_ask(request: Request):
        me = await admin_page(request)
        if me is None:
            return back(PATH, err=ADMINS)
        s = svc(request).settings
        kept = await run_in_threadpool(membersite.kept_versions, s) if _members_on(s) else []
        if len(kept) < 2:
            return back(PATH, err="There is no version kept from before.")
        whens = [community.when(k["at"]) if k["at"] else "Earlier" for k in kept]
        inner = f"""<h3>Now: {E(whens[0])} → then: {E(whens[1])}</h3>
<p class="meta">{website._files(kept[0]["files"])} now → {website._files(kept[1]["files"])} after going back. The version shown now is kept, so this can be undone.</p>"""
        return HTMLResponse(
            _confirm(
                me,
                "Go back on the members’ pages?",
                inner,
                f"{PATH}/members-back",
                _hidden(live=membersite.live_id(s)),
                "Go back to this version",
            ),
            headers={"Cache-Control": "no-store"},
        )

    @app.post("/console/website/members-back")
    async def members_do(request: Request, csrf: str = Form(""), live: str = Form("")):
        me = await admin_posts(request, csrf)
        s = svc(request).settings
        if me is None or not _members_on(s):
            return back(PATH, err=ADMINS)
        try:
            await run_in_threadpool(membersite.go_back, s, live)
        except membersite.PublishError as exc:
            return back(PATH, err=exc.message)
        log.info("console: %s went back on the members' pages", me["email"])
        return back(PATH, msg="Done: the members' pages are that version again.")

    @app.post("/console/website/check", response_class=HTMLResponse)
    async def check_form(
        request: Request,
        csrf: str = Form(""),
        where: str = Form("site"),
        path: str = Form(""),
        ref: str = Form(""),
        summary: str = Form(""),
    ):
        me = await admin_posts(request, csrf)
        if me is None:
            return back(PATH, err=ADMINS)
        draft = Draft(where, path.strip()[:250], ref.strip()[:400], summary.strip()[:250])
        return await page(request, me, await check(svc(request), draft))

    @app.post("/console/website/publish")
    async def publish_form(
        request: Request,
        csrf: str = Form(""),
        where: str = Form(""),
        path: str = Form(""),
        ref: str = Form(""),
        summary: str = Form(""),
        live: str = Form(""),
        files: str = Form(""),
    ):
        me = await admin_posts(request, csrf)
        if me is None:
            return back(PATH, err=ADMINS)
        s = svc(request)
        # checked again from what the form names, then held to what the person was shown
        d = await check(
            s, Draft(where, path.strip()[:250], ref.strip()[:400], summary[:250]), look=False
        )
        if d.error:
            return back(PATH, err=d.error)
        d.live, d.files = live, files
        try:
            words = await publish(s, d, me["name"] or "an admin")
        except membersite.PublishError as exc:
            return back(PATH, err=exc.message)
        except (homepage.HomepageError, website.ScreenshotsError) as exc:
            return back(PATH, err=str(exc))
        except httpx.HTTPError as exc:
            log.warning("website page: publish failed: %r", exc)
            return back(PATH, err="The file server did not answer: nothing was published.")
        fresh(request)
        log.info("console: %s published a version (%s)", me["email"], d.where)
        return back(PATH, msg=words)
