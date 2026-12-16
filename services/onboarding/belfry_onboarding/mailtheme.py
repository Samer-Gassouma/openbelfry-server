"""The community's look in the mails a belfry sends (SRV-89).

A belfry with a theme folder of its own (``theme.Theme.custom``: infra/data/theme with a
theme.json, ``belfry theme set DIR``) sends its mails in that look and with no Belfry branding:
the colours of ``custom.css``, its logo, the footer line of ``theme.json``. A belfry without one
keeps each mail exactly as before: callers ask ``look(settings).custom`` and only then use
``shell``.

What is taken, and from where:

- colours: the ``:root`` variables of ``custom.css`` (outside any ``@media`` block, so the light
  or only scheme; dark-mode rules are left out: most mail apps don't follow them), laid over the
  base theme's light ones (themes/belfry/theme.css): ``--bg``, ``--fg``, ``--fg-muted``,
  ``--border``, ``--accent``, ``--on-accent``, ``--font-sans``, ``--font-title``. Only
  ``#rgb`` / ``#rrggbb`` (and with alpha, blended onto the page colour) ever reach a style
  attribute; anything else is ignored. Without ``--accent`` in the folder: the branding's primary
  colour (branding.py), else the base one. Without ``--on-accent``: black or white by contrast
  (mailer.text_on). Links take the accent only when it reads on the page, else the text colour.
- the logo: ``logo.png`` / ``logo.jpg`` of the folder, as an ``<img>`` served by the belfry
  (``/theme/custom/…`` on the console's host). SVG is not shown by Gmail or Outlook, so an
  SVG-only folder uses the branding's logo when it is a picture (an https address, not .svg),
  else the community's name in text.
- the footer: ``theme.json``'s ``footer`` (``[words](https://…)`` links as on the pages, paths
  made absolute on the website), else "name · domain".
"""

from __future__ import annotations

import json
import re
import threading
from dataclasses import dataclass
from html import escape as E
from pathlib import Path
from typing import Any

from . import theme as themes

HEXCOLOR = re.compile(r"^#([0-9a-fA-F]{3,4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")
FONT = re.compile(r"^[A-Za-z0-9 ,'\-]{1,200}$")
VAR = re.compile(r"var\(\s*(--[A-Za-z0-9_-]+)\s*(?:,\s*([^()]*))?\)")
DECL = re.compile(r"(--[A-Za-z0-9_-]+)\s*:\s*([^;{}]+)")
LOGOS = ("logo.png", "logo.jpg", "logo.jpeg")
SANS = "-apple-system,'Segoe UI',Helvetica,Arial,sans-serif"


@dataclass(frozen=True)
class Look:
    custom: bool
    name: str
    url: str  # the community's website
    bg: str
    fg: str
    muted: str
    line: str
    accent: str
    on_accent: str
    link: str
    font: str
    title_font: str
    logo: str  # an https address of a picture, or ""
    wordmark: bool
    footer: str  # theme.json's footer line, raw ("" for none)
    domain: str


def _root_vars(css: str) -> dict[str, str]:
    """``--name: value`` of the top-level rules whose selectors include ``:root``, in order
    (later ones win). Rules inside ``@media`` / ``@supports`` and ``:root[data-theme]`` alone
    (the apps' palette) are left out."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    out: dict[str, str] = {}
    i, n = 0, len(css)
    while i < n:
        j = css.find("{", i)
        if j < 0:
            break
        selector = css[i:j].strip().rsplit(";", 1)[-1].strip()
        depth, k = 1, j + 1
        while k < n and depth:
            depth += {"{": 1, "}": -1}.get(css[k], 0)
            k += 1
        block = css[j + 1 : k - 1]
        if not selector.startswith("@") and ":root" in [s.strip() for s in selector.split(",")]:
            for m in DECL.finditer(block):
                out[m.group(1)] = m.group(2).strip()
        i = k
    return out


def _resolve(vars_: dict[str, str], value: str, depth: int = 0) -> str:
    if depth > 6:
        return ""
    m = VAR.fullmatch(value.strip())
    if not m:
        return value.strip()
    got = vars_.get(m.group(1))
    if got is not None:
        return _resolve(vars_, got, depth + 1)
    return _resolve(vars_, m.group(2) or "", depth + 1)


def _rgba(value: str) -> tuple[int, int, int, float] | None:
    v = value.strip()
    if not HEXCOLOR.match(v):
        return None
    h = v[1:]
    if len(h) in (3, 4):
        h = "".join(c * 2 for c in h)
    a = int(h[6:8], 16) / 255 if len(h) == 8 else 1.0
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), a


def _hex(rgb: tuple[float, float, float]) -> str:
    return "#" + "".join(f"{round(c):02x}" for c in rgb)


def color(value: str, under: str = "#ffffff") -> str:
    """VALUE as ``#rrggbb`` (alpha blended onto UNDER), or "" when it is no hex colour."""
    got = _rgba(value or "")
    if got is None:
        return ""
    r, g, b, a = got
    base = _rgba(under) or (255, 255, 255, 1.0)
    return _hex(tuple(a * c + (1 - a) * u for c, u in zip((r, g, b), base[:3], strict=True)))


def _css_vars(folder: Path | None) -> tuple[dict[str, str], dict[str, str]]:
    base = _root_vars((themes.BUILTIN / "belfry" / "theme.css").read_text())
    own: dict[str, str] = {}
    css = folder / "custom.css" if folder else None
    if css and css.is_file():
        try:
            own = _root_vars(css.read_text(errors="replace"))
        except OSError:
            own = {}
    return base, own


def _host(settings: Any) -> str:
    return (
        getattr(settings, "console_url", "") or getattr(settings, "public_url", "") or ""
    ).rstrip("/")


def _logo(settings: Any, folder: Path | None) -> str:
    host = _host(settings)
    if folder is not None and host.startswith("https://"):
        for n in LOGOS:
            p = folder / n
            if p.is_file():
                return f"{host}/theme/custom/{n}?v={int(p.stat().st_mtime)}"
    try:
        from . import branding

        logo = str(branding.cached().get("logo") or "")
    except Exception:  # noqa: BLE001 — no branding read yet
        logo = ""
    if logo.startswith("https://") and not logo.lower().split("?")[0].endswith(".svg"):
        return logo
    return ""


_cache: dict[str, Any] = {"key": None, "look": None}
_lock = threading.Lock()


def _key(settings: Any, folder: Path | None) -> tuple:
    stamps = []
    if folder is not None:
        for n in ("theme.json", "custom.css", *LOGOS):
            p = folder / n
            stamps.append((n, p.stat().st_mtime) if p.is_file() else (n, 0))
    try:
        from . import branding

        b = branding.cached()
        brand = (b.get("primary"), b.get("logo"))
    except Exception:  # noqa: BLE001
        brand = (None, None)
    return (
        str(folder),
        tuple(stamps),
        brand,
        getattr(settings, "community_name", ""),
        getattr(settings, "site_url", ""),
        getattr(settings, "nip05_domain", ""),
        _host(settings),
    )


def look(settings: Any) -> Look:
    """The look of this belfry's mails (read again when a file of the folder changes)."""
    folder = themes.custom_dir(settings)
    key = _key(settings, folder)
    with _lock:
        if _cache["key"] == key:
            return _cache["look"]
    got = _build(settings, folder)
    with _lock:
        _cache.update(key=key, look=got)
    return got


def _build(settings: Any, folder: Path | None) -> Look:
    from . import mailer

    custom = folder is not None and (folder / "theme.json").is_file()
    meta: dict[str, Any] = {}
    if custom:
        try:
            data = json.loads((folder / "theme.json").read_text())
            meta = data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            meta = {}
    domain = getattr(settings, "nip05_domain", "") or ""
    name = (
        str(meta.get("name") or "").strip()
        or (getattr(settings, "community_name", "") or "").strip()
        or domain
    )
    site = (getattr(settings, "site_url", "") or "").rstrip("/") or (
        f"https://{domain}" if domain else ""
    )
    url = str(meta.get("url") or "")
    url = url if url.startswith("https://") and not any(c in url for c in ' "<>') else site
    base, own = _css_vars(folder if custom else None)
    every = {**base, **own}

    def pick(name_: str, under: str, fallback: str) -> str:
        return color(_resolve(every, every.get(name_, "")), under) or fallback

    bg = pick("--bg", "#ffffff", "#fafafa")
    fg = pick("--fg", bg, "#09090b")
    muted = pick("--fg-muted", bg, fg)
    line = pick("--border", bg, "#e4e4e7")
    accent = color(_resolve(every, own.get("--accent", "")), bg) if "--accent" in own else ""
    if not accent:
        try:
            from . import branding

            accent = color(branding.cached().get("primary") or "")
        except Exception:  # noqa: BLE001
            accent = ""
    accent = accent or pick("--accent", bg, "#18181b")
    on = color(_resolve(every, own["--on-accent"]), accent) if "--on-accent" in own else ""
    on = on or color(mailer.text_on(accent))
    link = accent if themes.contrast(accent, bg) >= 3 else fg

    def font(name_: str, fallback: str) -> str:
        v = _resolve(every, every.get(name_, ""))
        return v if FONT.match(v or "") else fallback

    sans = font("--font-sans", SANS)
    return Look(
        custom=custom,
        name=name,
        url=url,
        bg=bg,
        fg=fg,
        muted=muted,
        line=line,
        accent=accent,
        on_accent=on,
        link=link,
        font=sans,
        title_font=font("--font-title", sans),
        logo=_logo(settings, folder) if custom else "",
        wordmark=meta.get("wordmark") is True,
        footer=str(meta.get("footer") or "").strip()[:500],
        domain=domain,
    )


# ── the parts ──────────────────────────────────────────────────────────────────────────────
def _absolute(lk: Look, href: str) -> str:
    return href if href.startswith("https://") else f"{lk.url}{href}"


def footer_html(lk: Look) -> str:
    """theme.json's footer line (``[words](https://…)`` links, the rest escaped), else
    "name · domain"."""
    if not lk.footer:
        return E(f"{lk.name} · {lk.domain}" if lk.domain else lk.name)
    out, at = [], 0
    for m in themes.FOOTER_LINK.finditer(lk.footer):
        out.append(E(lk.footer[at : m.start()]))
        out.append(
            f'<a href="{E(_absolute(lk, m.group(2)))}" style="color:{lk.muted}">{E(m.group(1))}</a>'
        )
        at = m.end()
    out.append(E(lk.footer[at:]))
    return "".join(out)


def footer_text(lk: Look) -> str:
    if not lk.footer:
        return f"{lk.name} · {lk.domain}" if lk.domain else lk.name
    return themes.FOOTER_LINK.sub(
        lambda m: f"{m.group(1)} ({_absolute(lk, m.group(2))})", lk.footer
    )


def header(lk: Look, href: str = "") -> str:
    """The logo (and the name, unless the logo is a wordmark), or the name alone."""
    href = href or lk.url
    title = f"font:600 20px/1.2 {lk.title_font};color:{lk.fg};text-decoration:none"
    if lk.logo:
        img = (
            f'<img src="{E(lk.logo)}" alt="{E(lk.name)}" height="32" '
            'style="height:32px;width:auto;border:0;vertical-align:middle">'
        )
        span = f'<span style="vertical-align:middle;margin-left:10px;{title}">{E(lk.name)}</span>'
        inner = img if lk.wordmark else img + span
    else:
        inner = f'<span style="{title}">{E(lk.name)}</span>'
    return (
        f'<p style="margin:0 0 20px"><a href="{E(href)}" style="text-decoration:none;'
        f'color:{lk.fg}">{inner}</a></p>'
    )


def button(lk: Look, url: str, label: str) -> str:
    return (
        f'<p style="margin:20px 0"><a href="{E(url)}" style="display:inline-block;'
        f"background:{lk.accent};color:{lk.on_accent};font-weight:600;padding:11px 20px;"
        f'border-radius:8px;text-decoration:none">{E(label)}</a></p>'
    )


def shell(lk: Look, body: str, footer: str = "", href: str = "") -> str:
    """The whole mail in the community's look: header, BODY (HTML), FOOTER (HTML: the mail's own
    lines, e.g. unsubscribe links) and the theme's footer line under it."""
    own = f"{footer}<br>" if footer else ""
    return (
        f'<div style="margin:0;padding:28px 18px;background:{lk.bg};font-family:{lk.font};'
        f'font-size:15px;line-height:1.55;color:{lk.fg}">'
        f'<div style="max-width:560px;margin:0 auto">{header(lk, href)}{body}'
        f'<p style="margin:28px 0 0;padding-top:14px;border-top:1px solid {lk.line};'
        f'font-size:12px;color:{lk.muted}">{own}{footer_html(lk)}</p></div></div>'
    )
