"""belfry.<domain>/welcome: where the first admin lands after the first run, and a page any admin
can open again (Xavier, 2026-12-14: "After logging in for the very first time after setting the
resend/lettermint key, go to a page where you can see the default logo and the name set and
placeholder description and with an invitation to edit the description and logo (which should
update the kind0 profile of the newly created nostr identity for the belfry) and an easy way to
invite your agent, or a steward or a member (by getting a link to copy)").

- ``GET /console/welcome``: the logo (the branding's, else the default mark), the community's
  name and its description (the branding's, else the default line, said to be the placeholder);
  "Make it yours" (description, logo); "Invite" (your agent: a prompt to copy; a steward, a
  member: a link from ``POST /console/members/link``, the route of the Add people modal).
  Admins only: signed out → the sign-in, a member → 403, as the other admin pages.
- ``POST /console/welcome`` (a form with the session's csrf): ``description`` (plain text, at
  most 500 characters, empty = the default line again), ``logo`` (a file) or ``logo_default``
  (back to the default mark). The picture is a PNG, JPEG or WebP by its first bytes (never by
  its name or the type the browser sent), at most ``LOGO_BYTES``; it is put on the belfry's
  Blossom by the belfry's own key (``drops.upload``) and its address saved. Saving is
  ``branding.save`` as the signed-in admin: the belfry key's kind 0 is republished.

Messages ride in the flash cookie (flash.py) and are fixed words: nothing from the request is
shown.
"""

from __future__ import annotations

import logging
from html import escape as E
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, Response
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile

from . import branding, console, flash, imagedim
from .core import Services

log = logging.getLogger(__name__)

PATH = "/welcome"
LOGO_BYTES = 2 * 1024 * 1024
LOGO_TYPES = ("image/png", "image/jpeg", "image/webp")
DESCRIPTION_MAX = 500  # branding._clean's limit

SAVED = "Saved."
NOT_ADMIN = "Only stewards change this. Sign in again if you are one."
BAD_FORM = "That form could not be read. Try again."
TOO_LONG = f"The description is too long: at most {DESCRIPTION_MAX} characters."
NOT_A_PICTURE = "That file is not a PNG, JPEG or WebP picture."
TOO_BIG = "That picture is too big: at most 2 MB."
NOT_STORED = "The picture could not be stored. Try again."
NO_KEY = "Your account has no key yet: sign in to the chat once, then try again."
NOT_SAVED = "That could not be saved. Try again."

STYLE = """<style>
.wl{max-width:680px;display:flex;flex-direction:column;gap:20px}
.wl .panel h2{margin:0 0 6px;font-size:1.15rem}
.wl-hero{display:flex;gap:20px;align-items:center;flex-wrap:wrap}
.wl-hero img{width:96px;height:96px;object-fit:contain;border-radius:20px;flex:none}
.wl-hero div{flex:1 1 260px;min-width:0}
.wl-hero h1{margin:0 0 6px;font-size:2rem;line-height:1.1}
.wl-hero p{margin:0}
.wl .lead{font-size:1.05rem;color:var(--fg-muted);white-space:pre-line}
.wl .small{font-size:.88rem}
.wl label{display:block;font-weight:600;margin:16px 0 6px}
.wl textarea{min-height:96px}
.wl .check{display:flex;gap:8px;align-items:center;font-weight:400;margin:8px 0 0}
.wl .actions{margin:18px 0 0}
.wl-row{padding:16px 0;border-top:1px solid var(--border)}
.wl-row:first-of-type{margin-top:12px}
.wl-row:last-child{padding-bottom:0}
.wl-row h3{margin:0 0 4px;font-size:1rem}
.wl-row p{margin:0 0 10px}
.wl-row form{margin:0}
.wl-out{display:flex;gap:8px;margin:0 0 6px}
.wl-out input{flex:1;min-width:0}
.wl [hidden]{display:none}
.wl blockquote{margin:0 0 10px;padding:12px 14px;border-left:3px solid var(--accent);
background:var(--surface-deep);border-radius:0 8px 8px 0;word-break:break-word}
.wl .links{display:flex;gap:20px;flex-wrap:wrap}
</style>"""

# The link rows work as the Add people modal does (console.ADD_SCRIPT): the form posts to
# /members/link and the answer's link is shown next to a Copy button.
SCRIPT = """<script>
(function(){
function copier(b,text){b.addEventListener('click',function(){
navigator.clipboard.writeText(text()).then(function(){var t=b.textContent;b.textContent='Copied';
setTimeout(function(){b.textContent=t;},1500);});});}
var p=document.getElementById('wl-prompt'),pc=document.getElementById('wl-prompt-copy');
if(p&&pc)copier(pc,function(){return p.textContent;});
document.querySelectorAll('form.wl-link').forEach(function(f){
var out=f.querySelector('.wl-out'),inp=out.querySelector('input'),err=f.querySelector('.bad'),
btn=f.querySelector('button[type=submit]'),note=f.querySelector('.wl-note');
copier(out.querySelector('button'),function(){return inp.value;});
f.addEventListener('submit',function(e){e.preventDefault();if(btn.disabled)return;btn.disabled=true;
btn.setAttribute('aria-busy','true');err.hidden=true;
fetch(f.action,{method:'POST',body:new FormData(f),headers:{'Accept':'application/json'}})
.then(function(r){return r.json().catch(function(){return {};});})
.then(function(j){if(j.url){inp.value=j.url;out.hidden=false;note.hidden=false;inp.select();
btn.textContent='Get another link';}
else{err.textContent=j.message||'The link could not be made. Try again.';err.hidden=false;}})
.catch(function(){err.textContent='No connection. Try again.';err.hidden=false;})
.finally(function(){btn.disabled=false;btn.removeAttribute('aria-busy');});});});
})();
</script>"""


def _link_row(csrf: str, kind: str, title: str, about: str) -> str:
    return f"""<div class="wl-row"><h3>{title}</h3><p class="muted">{about}</p>
<form class="wl-link" method="post" action="/members/link">
<input type="hidden" name="csrf" value="{E(csrf)}"><input type="hidden" name="as" value="{kind}">
<div class="wl-out" hidden><input type="text" readonly aria-label="The link">
<button type="button" class="btn">Copy</button></div>
<p class="muted small wl-note" hidden>For one person. It can be opened for a week.</p>
<p class="bad" role="alert" hidden></p>
<button type="submit" class="btn">Get a link</button></form></div>"""


def page_html(
    svc: Services, who: dict[str, Any], brand: dict[str, Any], msg: str = "", err: str = ""
) -> str:
    """The page's body (inside console.frame). Fixed text, the settings, the branding and the
    viewer's csrf: nothing from the request."""
    from . import appshome, theme

    s = svc.settings
    name = (s.community_name or "").strip() or brand.get("name") or theme.current().name
    mark = theme.current().logo
    logo = brand.get("logo") or mark
    fallback = (
        f" onerror=\"this.onerror=null;this.src='{E(mark)}'\""
        if logo != mark and "'" not in mark
        else ""
    )
    own = brand.get("description") or ""
    about = own or branding.DEFAULT_DESCRIPTION
    placeholder = (
        ""
        if own
        else '<p class="muted small">This line is a placeholder. Write your own below.</p>'
    )
    note = (f'<p class="ok" role="status">{E(msg)}</p>' if msg else "") + (
        f'<p class="bad" role="alert">{E(err)}</p>' if err else ""
    )
    csrf = str(who.get("csrf") or "")
    default_logo = (
        '<label class="check"><input type="checkbox" name="logo_default" value="1"> '
        "Go back to the default logo</label>"
        if brand.get("logo")
        else ""
    )
    chat = appshome.app_url(s, "chat")
    chat_link = f'<a href="{E(chat)}">Open the chat</a>' if chat else ""
    return f"""{STYLE}<div class="wl">
<div class="panel wl-hero"><img src="{E(logo)}" alt=""{fallback}>
<div><h1>{E(name)}</h1><p class="lead">{E(about)}</p>{placeholder}</div></div>
{note}
<div class="panel"><h2>Make it yours</h2>
<p class="muted">The description and the logo are your belfry's public profile: they show on its
homepage, in the chat and in its e-mails.</p>
<form method="post" action="{PATH}" enctype="multipart/form-data">
<input type="hidden" name="csrf" value="{E(csrf)}">
<label for="wl-description">Description</label>
<textarea id="wl-description" name="description" maxlength="{DESCRIPTION_MAX}"
placeholder="{E(branding.DEFAULT_DESCRIPTION)}">{E(own)}</textarea>
<label for="wl-logo">Logo</label>
<input id="wl-logo" type="file" name="logo" accept="image/png,image/jpeg,image/webp">
<p class="muted small">A square PNG, JPEG or WebP picture, at most 2 MB.</p>{default_logo}
<div class="actions"><button type="submit" class="btn">Save</button></div></form></div>
<div class="panel"><h2>Invite</h2>
<p class="muted">Bring in the first ones. Each gets a link or a prompt you copy and send
yourself.</p>
<div class="wl-row"><h3>Your agent</h3>
<p class="muted">Give your agent this prompt. It asks to join; you let it in under Agents.</p>
<blockquote id="wl-prompt">{E(console.agent_prompt(s))}</blockquote>
<button type="button" class="btn" id="wl-prompt-copy">Copy</button></div>
{_link_row(csrf, "admin", "A steward", "Someone who runs the belfry with you.")}
{_link_row(csrf, "member", "A member", "Someone who joins the community.")}
</div>
<p class="links">{chat_link}<a href="/setup">More settings</a></p>
</div>{SCRIPT}"""


def logo_type(body: bytes) -> str:
    """The picture's type by its first bytes when it is one we take as a logo, else ""."""
    kind = imagedim.kind(body)
    return kind if kind in LOGO_TYPES and imagedim.size(body) else ""


def store_logo(svc: Services, body: bytes) -> str:
    """BODY on the belfry's Blossom, put there by the belfry's own key; its https address."""
    from . import drops

    ctype = logo_type(body)
    if not ctype:
        raise ValueError(NOT_A_PICTURE)
    [tag] = drops.upload(svc, [("", ctype, body)])
    url = next((v[4:] for v in tag if isinstance(v, str) and v.startswith("url ")), "")
    if not url.startswith("https://"):
        raise RuntimeError("Blossom has no public https address")
    return url


def save(svc: Services, partner: int, data: dict[str, str]) -> None:
    """``branding.save`` as PARTNER (an admin): the belfry key's kind 0 is republished."""
    from . import apps
    from .holder_invites import ApiError

    pubkey = console.partner_pubkey(svc, partner)
    if not pubkey:
        raise ValueError(NO_KEY)
    try:
        branding.save(svc, pubkey, data)
    except ApiError as exc:
        if exc.error != "not_admin":
            raise
        # the list of admins' keys is kept for some seconds: a brand-new admin may not be on
        # it yet. Read it again, once; the check itself is unchanged.
        apps.forget()
        branding.save(svc, pubkey, data)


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
        return flash.clear(
            HTMLResponse(
                console.frame("Welcome", PATH, who, page_html(s, who, brand, msg, err), True),
                headers={"Cache-Control": "no-store"},
            ),
            request,
        )

    @app.post("/console/welcome")
    async def welcome_save(request: Request) -> Response:
        import secrets

        from .holder_invites import ApiError

        s = svc(request)

        def back(msg: str = "", err: str = "") -> Response:
            return flash.redirect(s, PATH, msg, err)

        try:
            length = int(request.headers.get("content-length") or 0)
        except ValueError:
            length = 0
        if length > LOGO_BYTES + 64 * 1024:
            return back(err=TOO_BIG)
        # who is asking comes first: nobody else's upload is read at all
        who = await viewer(request)
        if who is None or not who["admin"]:
            return back(err=NOT_ADMIN)
        try:
            form = await request.form(max_files=1, max_fields=8)
        except Exception:  # noqa: BLE001 — not a form we made
            return back(err=BAD_FORM)
        csrf = form.get("csrf")
        if (
            not isinstance(csrf, str)
            or not secrets.compare_digest(csrf, who["csrf"])
        ):
            return back(err=NOT_ADMIN)
        data: dict[str, str] = {}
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
                return back(err=TOO_BIG)
            if not logo_type(body):
                return back(err=NOT_A_PICTURE)
            try:
                data["logo"] = await run_in_threadpool(store_logo, s, body)
            except Exception as exc:  # noqa: BLE001 — fixed words for the page
                log.warning("welcome: the logo was not stored: %s", exc)
                return back(err=NOT_STORED)
        elif form.get("logo_default") == "1":
            data["logo"] = ""
        if not data:
            return back(err=BAD_FORM)
        try:
            await run_in_threadpool(save, s, who["partner"], data)
        except ValueError as exc:
            return back(err=NO_KEY if str(exc) == NO_KEY else NOT_SAVED)
        except ApiError as exc:
            log.warning("welcome: branding not saved: %s", exc.error)
            return back(err=NOT_ADMIN if exc.error == "not_admin" else NOT_SAVED)
        except Exception as exc:  # noqa: BLE001 — the relay or the signer did not answer
            log.warning("welcome: branding not saved: %s", exc)
            return back(err=NOT_SAVED)
        log.info("welcome: an admin changed %s", ", ".join(sorted(data)))
        return back(msg=SAVED)


__all__ = ["register", "page_html", "store_logo", "save", "logo_type"]
