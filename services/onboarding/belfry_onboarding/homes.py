"""Where a page of the belfry lives: the address the website's own host (the apex) sends a
browser to when it is asked for a page that is not the website's.

A belfry's pages are on hosts named for what they do: ``belfry.<domain>`` (the console, the
sign-in, the API, the changelog, invitations and the pages mails link to), ``chat.<domain>``,
``dropbox.<domain>`` (drops.py, which redirects its own links before this is asked). What is left
on ``pass.<domain>`` (PUBLIC_URL) is the pass itself and the pages of the first deployment's
set-up (Authentik, the wallet's certificates, the door, the steward's page). pass.<domain> is
being retired to redirects (docs/pass-sign-in.md): nothing here points at it unless the page
truly lives there.

A belfry on Authentik (console.signs_in_here is false) is not touched: every page of the service
is on pass.<domain> there, as before.
"""

from __future__ import annotations

from typing import Any

# on belfry.<domain> under the same path (console.map_host passes or maps each of them)
SAME = (
    "/me/login",
    "/changelog",
    "/changelog.json",
    "/monitor",
    "/feedback",
    "/avatar/",
    "/skills/",
    "/skill.md",
    "/invite/",
    "/mentions/",
    "/notifications/",
    "/mail-forward/",
    "/o/",
)
# end on the chat on a belfry with its own sign-in (signin.py): old mails' links
CHAT = ("/signin/", "/welcome/")


def _is(path: str, prefix: str) -> bool:
    """PATH is PREFIX, or under it (a prefix ending in ``/`` names a folder)."""
    if prefix.endswith("/"):
        return path.startswith(prefix)
    return path == prefix or path.startswith(prefix + "/")


def home(settings: Any, path: str, query: str = "") -> str:
    """The address of the page PATH (a path of the service, as the apex was asked for it), with
    QUERY kept. Never the apex itself."""
    from . import console

    q = f"?{query}" if query else ""
    old = (settings.public_url or "").rstrip("/") + path + q
    if not console.signs_in_here(settings):
        return old
    base = console.console_url(settings)
    if path == "/me/console":  # the older start of a sign-in: belfry.<domain>/login?to=…
        return f"{base}/login{q}"
    if _is(path, "/console"):
        return base + (path.removeprefix("/console") or "/") + q
    if path.startswith("/api/") and not path.startswith("/api/v1/"):
        return f"{base}/api/v1/{path.removeprefix('/api/')}{q}"  # the API's address
    if any(_is(path, p) for p in SAME) or path.startswith("/api/v1/"):
        return base + path + q
    domain = settings.nip05_domain
    if any(path.startswith(p) for p in CHAT):
        if domain and not settings.osv_apps:
            return f"https://chat.{domain}/"
    if path == "/apply" and domain and not settings.osv_apps:
        # asking to join happens in the chat (name, e-mail, 6 digits); the website may have
        # its own /apply page, which the apex serves before it asks here (app.py)
        return f"https://chat.{domain}/apply{q}"
    return old  # the pass and the first deployment's pages: they live on pass.<domain>


__all__ = ["home"]
