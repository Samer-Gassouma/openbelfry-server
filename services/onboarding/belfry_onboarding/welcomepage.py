"""belfry.<domain>/welcome: where the first admin lands after the first run, and a page any admin
can open again. Built to the canvas "Belfry · Welcome and Agents", boards welcome/* (ONB-101,
docs/belfry-agents.md §10). The owner, 2026-12-15: "Your public profile (with an edit icon to
switch to edit mode to change the name description avatar) then \"done\" or \"save\"".

- ``GET /console/welcome``: "Your public profile" as everyone sees it (logo, name, description)
  with an Edit icon; edit mode in the same panel (logo, name, description, Cancel · Save);
  then Invite: Agent · Steward · Member, each opening its window (agentspages.windows).
  Admins only: signed out → the sign-in, a member → 403, as the other admin pages.
- ``POST /console/welcome`` (multipart, the session's csrf): ``name``, ``description`` (at most
  ``DESCRIPTION_MAX``), ``logo`` (a file) or ``logo_default``. With ``Accept: application/json``
  it answers ``{"ok": true, …}`` or ``{"error", "message"}`` (the page's Save); else the flash
  and a redirect. The picture is a PNG, JPEG or WebP by its first bytes, or an SVG rewritten
  from an allow-list (svgclean.py), at most ``LOGO_BYTES``; it is put on the belfry's Blossom by
  the belfry's own key (``drops.upload``). Saving is ``branding.save`` as the signed-in admin
  (the belfry key's kind 0); a new name is also written as the setting ``BELFRY_NAME``.

Messages are fixed words: nothing from the request is shown.
"""

from __future__ import annotations

import logging
import re
from html import escape as E
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile

from . import branding, console, flash, imagedim, svgclean
from .core import Services

log = logging.getLogger(__name__)

PATH = "/welcome"
LOGO_BYTES = 2 * 1024 * 1024
LOGO_TYPES = ("image/png", "image/jpeg", "image/webp")
DESCRIPTION_MAX = 280  # the board's counter (welcome/edit-text)
NAME_MAX = 60
PLACEHOLDER = "Say in a line or two what your community is and who it is for."

SAVED = "Saved."
NOT_ADMIN = "Only stewards change this. Sign in again if you are one."
BAD_FORM = "That form could not be read. Try again."
TOO_LONG = f"Not saved: the description is too long. At most {DESCRIPTION_MAX} characters."
BAD_NAME = f"Not saved: the name must be 1 to {NAME_MAX} characters, on one line."
NOT_A_PICTURE = "Not saved: that file is not a PNG, JPEG, WebP or SVG picture."
BAD_SVG = "Not saved: that SVG could not be checked. Use a PNG instead."
TOO_BIG = "Not saved: the picture is larger than 2 MB. Choose a smaller one."
NOT_STORED = "Not saved: the picture could not be stored. Try again."
NO_KEY = "Not saved: your account has no key yet. Sign in to the chat once, then try again."
NOT_SAVED = "Not saved. Try again."

STYLE = """<style>
.wl{max-width:920px;display:flex;flex-direction:column;gap:22px}
.wl-top{display:flex;gap:16px;justify-content:space-between;align-items:flex-start;flex-wrap:wrap}
.wl-top h1{margin:0 0 4px}.wl-top p{margin:0;color:var(--fg-muted)}
.wl-top .r{display:flex;gap:12px;align-items:center}
.sv{display:inline-flex;align-items:center;gap:6px;font-size:.9rem;font-weight:600;color:var(--accent)}
.sv[hidden]{display:none}
.wl-cap{font-size:.78rem;letter-spacing:.06em;text-transform:uppercase;color:var(--fg-muted);font-weight:600}
.pf{background:var(--surface);border:1px solid var(--border);border-radius:20px;padding:52px 48px 36px;
text-align:center;position:relative}
.pf .cap{position:absolute;left:18px;top:14px}
.pf .pfe{position:absolute;right:14px;top:10px;height:32px;padding:0 12px;border-radius:16px;
border:1px solid var(--border);background:var(--surface);color:var(--fg);display:flex;align-items:center;
gap:6px;font:inherit;font-size:.85rem;font-weight:600;cursor:pointer}
.pf .logo{width:104px;height:104px;margin:0 auto 18px;position:relative;display:flex;align-items:center;
justify-content:center}
.pf .logo img{max-width:104px;max-height:104px;object-fit:contain;border-radius:22px}
.pf .logo .chg{position:absolute;right:-34px;bottom:-8px;background:var(--surface);border:1px solid var(--border);
border-radius:99px;height:30px;padding:0 10px;display:flex;align-items:center;gap:6px;font-size:.82rem;
font-weight:600;color:var(--fg);cursor:pointer;white-space:nowrap}
.pf .nm{font-size:2.2rem;line-height:1.15;font-weight:800;margin:0}
.pf .ds{font-size:1.15rem;line-height:1.5;max-width:620px;margin:12px auto 0;white-space:pre-line}
.pf .ds.phd{color:var(--fg-muted);font-style:italic}
.pf.ed{text-align:left}
.pf .fl{display:block;max-width:620px;margin:14px auto 6px;font-size:.82rem;font-weight:600;color:var(--fg-muted)}
.pf .in{display:block;max-width:620px;margin:0 auto;width:100%;box-sizing:border-box}
.pf input.in{font-size:1.2rem;font-weight:700}
.pf textarea.in{min-height:84px;font-size:1.05rem}
.pf .edb{display:flex;justify-content:space-between;align-items:center;max-width:620px;margin:10px auto 0;
font-size:.85rem;color:var(--fg-muted);gap:10px;flex-wrap:wrap}
.pf .edb .bts{display:flex;gap:8px}
.pf .err{max-width:620px;margin:12px auto 0;min-height:22px;font-size:.92rem;color:#c62828;font-weight:600}
.pf .def{max-width:620px;margin:8px auto 0;font-size:.88rem}
.pf [hidden]{display:none!important}
.iv h2{margin:0 0 4px;font-size:1.15rem}.iv>p{margin:0 0 12px;color:var(--fg-muted)}
.ivb{display:grid;grid-template-columns:repeat(3,1fr);gap:12px}
.ivb .b{border:1px solid var(--border);border-radius:14px;padding:16px;display:flex;gap:12px;align-items:center;
background:var(--surface);text-align:left;color:var(--fg);cursor:pointer;font:inherit}
.ivb .b:hover{border-color:var(--fg)}
.ivb .bi{width:40px;height:40px;border-radius:12px;background:var(--surface-deep);display:flex;
align-items:center;justify-content:center;flex:none}
.ivb b{display:block;font-size:1rem}.ivb .s{display:block;font-size:.85rem;color:var(--fg-muted)}
.ivb .ar{margin-left:auto;color:var(--fg-muted)}
@media (max-width:700px){.ivb{grid-template-columns:1fr;gap:8px}.pf{padding:52px 18px 24px}
.pf .nm{font-size:1.7rem}.pf .ds{font-size:1rem}}
</style>"""

SCRIPT = """<script>
(function(){
var pf=document.getElementById('pf');if(!pf)return;
var f=document.getElementById('pf-form'),view=pf.querySelectorAll('[data-view]'),edit=pf.querySelectorAll('[data-edit]'),
err=document.getElementById('pf-err'),save=document.getElementById('pf-save'),cancel=document.getElementById('pf-cancel'),
desc=f.description,count=document.getElementById('pf-count'),file=f.logo,img=document.getElementById('pf-img'),
saved=document.getElementById('pf-saved'),orig={};
function mode(on){pf.classList.toggle('ed',on);view.forEach(function(x){x.hidden=on;});edit.forEach(function(x){x.hidden=!on;});}
function counter(){count.textContent=desc.value.length+'/'+desc.maxLength;}
document.getElementById('pf-edit').addEventListener('click',function(){orig={n:f.name.value,d:desc.value,s:img.src};
err.textContent='';saved.hidden=true;mode(true);counter();f.name.focus();});
cancel.addEventListener('click',function(){f.name.value=orig.n;desc.value=orig.d;img.src=orig.s;file.value='';
if(f.logo_default)f.logo_default.checked=false;err.textContent='';mode(false);});
desc.addEventListener('input',counter);
document.getElementById('pf-change').addEventListener('click',function(){file.click();});
file.addEventListener('change',function(){if(file.files[0])img.src=URL.createObjectURL(file.files[0]);});
f.addEventListener('submit',function(e){e.preventDefault();if(save.disabled)return;
save.disabled=true;cancel.disabled=true;save.textContent='Saving\\u2026';err.textContent='';
fetch(f.action,{method:'POST',body:new FormData(f),headers:{'Accept':'application/json'}})
.then(function(r){return r.json().catch(function(){return {};});})
.then(function(j){if(j.ok){document.getElementById('pf-name').textContent=f.name.value.trim();
var d=document.getElementById('pf-desc');d.textContent=desc.value.trim()||d.getAttribute('data-ph');
d.classList.toggle('phd',!desc.value.trim());if(j.logo!==undefined&&j.logo)img.src=j.logo;
file.value='';mode(false);saved.hidden=false;}
else{err.textContent=j.message||'Not saved. Try again.';}})
.catch(function(){err.textContent='Not saved: no connection. Try again.';})
.finally(function(){save.disabled=false;cancel.disabled=false;save.textContent='Save';});});
})();
</script>"""


def pending_name(svc: Services) -> str:
    """The name a steward saved here that the host unit has not applied yet (pending.env)."""
    from . import setup

    folder = setup.setup_dir(svc.settings)
    if folder is None:
        return ""
    try:
        text = (folder / "pending.env").read_text()
    except OSError:
        return ""
    m = re.search(r"^BELFRY_NAME=(['\"])(.*)\1$", text, re.M)
    return m.group(2) if m else ""


def page_html(
    svc: Services, who: dict[str, Any], brand: dict[str, Any], msg: str = "", err: str = ""
) -> str:
    """The page's body (inside console.frame). Fixed text, the settings, the branding and the
    viewer's csrf: nothing from the request."""
    from . import agentspages, theme

    s = svc.settings
    name = (
        pending_name(svc)
        or (s.community_name or "").strip()
        or brand.get("name")
        or theme.current().name
    )
    mark = theme.current().logo
    logo = brand.get("logo") or mark
    fallback = (
        f" onerror=\"this.onerror=null;this.src='{E(mark)}'\""
        if logo != mark and "'" not in mark
        else ""
    )
    own = brand.get("description") or ""
    csrf = str(who.get("csrf") or "")
    site = (s.site_url or "").rstrip("/") or (f"https://{s.nip05_domain}" if s.nip05_domain else "")
    home = f'<a class="btn ghost" href="{E(site)}/">Open the homepage</a>' if site else ""
    default_logo = (
        '<label class="def" data-edit hidden><input type="checkbox" name="logo_default" value="1"> '
        "Go back to the default logo</label>"
        if brand.get("logo")
        else ""
    )
    shown = (f'<p class="ok" role="status">{E(msg)}</p>' if msg else "") + (
        f'<p class="bad" role="alert">{E(err)}</p>' if err else ""
    )
    pencil = agentspages.icon("pencil", 14)

    def btn(win: str, ic: str, title: str, sub: str) -> str:
        return (
            f'<button type="button" class="b" data-open="{win}"><span '
            f'class="bi">{agentspages.icon(ic, 20)}</span><span><b>{title}</b><span class="s">{sub}'
            f'</span></span><span class="ar">{agentspages.icon("chev", 16)}</span></button>'
        )

    return f"""{STYLE}<div class="wl">
<div class="wl-top"><div><h1>Welcome</h1><p>This is how {E(name)} looks to everyone: on its
homepage, in the chat and in its e-mails.</p></div><div class="r">
<span class="sv" id="pf-saved"{"" if msg == SAVED else " hidden"}>{agentspages.icon("check", 16)}
Saved</span>{home}</div></div>
{shown if msg != SAVED else ""}
<div class="pf" id="pf"><span class="wl-cap cap">Your public profile</span>
<button type="button" class="pfe" id="pf-edit" data-view aria-label="Edit">{pencil} Edit</button>
<form id="pf-form" method="post" action="{PATH}" enctype="multipart/form-data">
<input type="hidden" name="csrf" value="{E(csrf)}">
<div class="logo"><img id="pf-img" src="{E(logo)}" alt=""{fallback}>
<button type="button" class="chg" id="pf-change" data-edit hidden>{pencil} Change</button></div>
<input type="file" name="logo" hidden accept="image/png,image/jpeg,image/webp,image/svg+xml">
{default_logo}
<h2 class="nm" id="pf-name" data-view>{E(name)}</h2>
<p class="ds{"" if own else " phd"}" id="pf-desc" data-view data-ph="{E(PLACEHOLDER)}">{E(own or PLACEHOLDER)}</p>
<label class="fl" for="pf-n" data-edit hidden>Name</label>
<input class="in" id="pf-n" name="name" maxlength="{NAME_MAX}" value="{E(name)}" data-edit hidden>
<label class="fl" for="pf-d" data-edit hidden>Description</label>
<textarea class="in" id="pf-d" name="description" maxlength="{DESCRIPTION_MAX}" data-edit hidden
placeholder="{E(PLACEHOLDER)}">{E(own)}</textarea>
<div class="edb" data-edit hidden><span>Shown on the homepage, in the chat and in e-mails ·
<span id="pf-count">{len(own)}/{DESCRIPTION_MAX}</span></span><span class="bts">
<button type="button" class="btn ghost" id="pf-cancel">Cancel</button>
<button type="submit" class="btn" id="pf-save">Save</button></span></div>
<p class="err" id="pf-err" role="alert" data-edit hidden>{E(err)}</p>
</form></div>
<div class="iv"><h2>Invite</h2><p>Each choice opens a window: a link to send, or an agent to set
up.</p><div class="ivb">
{btn("agent-win", "bot", "Agent", "A helper that answers in your channels")}
{btn("admin-win", "shield", "Steward", "Someone who runs the belfry with you")}
{btn("member-win", "person", "Member", "Someone who joins the community")}
</div></div></div>
{agentspages.windows(svc, who, ("agent", "admin", "member"))}{SCRIPT}"""


def logo_type(body: bytes) -> str:
    """The picture's type by its first bytes when it is one we take as a logo, else ""."""
    kind = imagedim.kind(body)
    if kind in LOGO_TYPES and imagedim.size(body):
        return kind
    return "image/svg+xml" if svgclean.looks_like_svg(body) else ""


def store_logo(svc: Services, body: bytes) -> str:
    """BODY on the belfry's Blossom, put there by the belfry's own key; its https address. An
    SVG is rewritten first (svgclean.clean) and only the rewritten one is stored."""
    from . import drops

    ctype = logo_type(body)
    if not ctype:
        raise ValueError(NOT_A_PICTURE)
    if ctype == "image/svg+xml":
        body = svgclean.clean(body)
    [tag] = drops.upload(svc, [("", ctype, body)])
    url = next((v[4:] for v in tag if isinstance(v, str) and v.startswith("url ")), "")
    if not url.startswith("https://"):
        raise RuntimeError("Blossom has no public https address")
    return url


def save(svc: Services, partner: int, data: dict[str, str], name: str | None = None) -> None:
    """``branding.save`` as PARTNER (an admin): the belfry key's kind 0 is republished."""
    from . import apps
    from .holder_invites import ApiError

    pubkey = console.partner_pubkey(svc, partner)
    if not pubkey:
        raise ValueError(NO_KEY)
    try:
        branding.save(svc, pubkey, data, name)
    except ApiError as exc:
        if exc.error != "not_admin":
            raise
        # the list of admins' keys is kept for some seconds: a brand-new admin may not be on
        # it yet. Read it again, once; the check itself is unchanged.
        apps.forget()
        branding.save(svc, pubkey, data, name)


def save_name(svc: Services, name: str, by: str) -> None:
    """The community's name as the setting BELFRY_NAME (applied by the host unit)."""
    from . import setup

    try:
        setup.write_pending(svc.settings, {"BELFRY_NAME": name}, by)
    except ValueError:
        log.info("welcome: no setup folder; the name is in the profile only")


def register(app: FastAPI) -> None:
    def svc(request: Request) -> Services:
        return request.app.state.services

    async def viewer(request: Request) -> dict[str, Any] | None:
        s = svc(request)
        sess = console.read_session(s, request.cookies.get(console.COOKIE))
        return await run_in_threadpool(console.viewer, s, sess) if sess else None

    @app.get("/console/welcome", response_class=HTMLResponse)
    async def welcome_page(request: Request) -> Response:
        s = svc(request)
        who = await viewer(request)
        if who is None:
            return flash.redirect(s, f"/login?to={PATH}")
        if not who["admin"]:
            body = "<h1>Welcome</h1><p>This page is for the belfry's stewards.</p>"
            return HTMLResponse(console.frame("Welcome", PATH, who, body), status_code=403)
        msg, err = flash.peek(request, s)
        brand = await run_in_threadpool(branding.current, s)
        body = await run_in_threadpool(page_html, s, who, brand, msg, err)
        return flash.clear(
            HTMLResponse(
                console.frame("Welcome", PATH, who, body, True),
                headers={"Cache-Control": "no-store"},
            ),
            request,
        )

    @app.post("/console/welcome")
    async def welcome_save(request: Request) -> Response:
        import secrets

        from .holder_invites import ApiError

        s = svc(request)
        wants_json = "application/json" in (request.headers.get("accept") or "")

        def back(msg: str = "", err: str = "", status: int = 422, **more: Any) -> Response:
            if wants_json:
                if err:
                    return JSONResponse({"error": "refused", "message": err}, status_code=status)
                return JSONResponse({"ok": True, "message": msg, **more})
            return flash.redirect(s, PATH, msg, err)

        try:
            length = int(request.headers.get("content-length") or 0)
        except ValueError:
            length = 0
        if length > LOGO_BYTES + 64 * 1024:
            return back(err=TOO_BIG, status=413)
        # who is asking comes first: nobody else's upload is read at all
        who = await viewer(request)
        if who is None or not who["admin"]:
            return back(err=NOT_ADMIN, status=403)
        try:
            form = await request.form(max_files=1, max_fields=8)
        except Exception:  # noqa: BLE001 — not a form we made
            return back(err=BAD_FORM, status=400)
        csrf = form.get("csrf")
        if not isinstance(csrf, str) or not secrets.compare_digest(csrf, who["csrf"]):
            return back(err=NOT_ADMIN, status=403)
        data: dict[str, str] = {}
        name: str | None = None
        raw_name = form.get("name")
        if isinstance(raw_name, str):
            raw_name = raw_name.strip()
            if not raw_name or len(raw_name) > NAME_MAX or "\n" in raw_name or "\r" in raw_name:
                return back(err=BAD_NAME)
            current = pending_name(s) or (s.settings.community_name or "").strip()
            if raw_name != current:
                name = raw_name
        description = form.get("description")
        if isinstance(description, str):
            description = description.replace("\r", "").strip()
            if len(description) > DESCRIPTION_MAX:
                return back(err=TOO_LONG)
            data["description"] = description
        upload = form.get("logo")
        if isinstance(upload, UploadFile) and upload.filename:
            body = await upload.read(LOGO_BYTES + 1)
            if len(body) > LOGO_BYTES:
                return back(err=TOO_BIG, status=413)
            ctype = logo_type(body)
            if not ctype:
                return back(err=NOT_A_PICTURE)
            if ctype == "image/svg+xml":
                try:
                    svgclean.clean(body)
                except svgclean.Refused:
                    return back(err=BAD_SVG)
            try:
                data["logo"] = await run_in_threadpool(store_logo, s, body)
            except Exception as exc:  # noqa: BLE001 — fixed words for the page
                log.warning("welcome: the logo was not stored: %s", exc)
                return back(err=NOT_STORED, status=503)
        elif form.get("logo_default") == "1":
            data["logo"] = ""
        if not data and name is None:
            return back(msg=SAVED)  # nothing changed
        try:
            await run_in_threadpool(save, s, who["partner"], data, name)
        except ValueError as exc:
            return back(err=NO_KEY if str(exc) == NO_KEY else NOT_SAVED)
        except ApiError as exc:
            log.warning("welcome: branding not saved: %s", exc.error)
            if exc.error == "not_admin":
                return back(err=NOT_ADMIN, status=403)
            return back(err=NOT_SAVED, status=503)
        except Exception as exc:  # noqa: BLE001 — the relay or the signer did not answer
            log.warning("welcome: branding not saved: %s", exc)
            return back(err=NOT_SAVED, status=503)
        if name is not None:
            await run_in_threadpool(save_name, s, name, who.get("email") or "the welcome page")
        log.info(
            "welcome: an admin changed %s", ", ".join(sorted([*data, *(["name"] if name else [])]))
        )
        return back(msg=SAVED, logo=data.get("logo"))


__all__ = ["register", "page_html", "store_logo", "save", "logo_type"]
