"""UI-92 / SRV-130: what the set-up wizard shows under "Not received?" on its code step.

``report`` answers, for the person who is waiting for the code: where the mail is sent from and
through which provider, what happened to the last mail for their address (``mailer.last_outcome``:
the provider's own SMTP reply is the most telling line), whether the sender's domain has the DNS
records the provider asks for, and the provider's own word on the domain when its API gives one
with the credential the belfry holds.

Only the records a provider's documentation fixes are checked: a record whose name or value the
provider shows per account (Lettermint's DKIM names) is never guessed, so it never gets a ✗; its
line sends the person to the provider's dashboard instead.

Every line is made of fixed words chosen here. The only outside text is the provider's SMTP reply
(cleaned and cut by ``mailer.clean_reply``) and DNS answers; the page sets both with
``textContent``. Nothing comes from a URL."""

from __future__ import annotations

import logging
import re
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import httpx

from . import mailer

log = logging.getLogger(__name__)

DNS_SECONDS = 3.0
EVERY = 10.0  # seconds between two rounds of DNS and provider questions for one session
KEEP = 200  # sessions remembered for that limit
LAST_LINE = "Check your spam folder. Then 'Send a new code'."

# What each provider asks for in DNS, as far as its documentation fixes it. A check is
# (id, label, record type, name with {d} = the sender's domain, what the answer must hold).
#
# Lettermint — https://lettermint.co/docs/platform/domains/introduction.md and
# https://lettermint.co/docs/platform/domains/spf.md (read 2026-12-18):
#   * Return-Path: CNAME lm-bounces.<domain> → bounces.lmta.net. SPF rides on it ("SPF is
#     handled automatically via the Return-Path CNAME"; no include on the domain's own SPF).
#   * DMARC: any valid policy passes, p=none included; aspf=s is refused ("Needs update").
#   * DKIM: two CNAMEs <selector>1._domainkey / <selector>2._domainkey whose selector is per
#     domain (older domains: lm1 / lm2) and whose targets only the dashboard shows: NOT checked.
# Resend — https://resend.com/docs/api-reference/domains/create-domain (read 2026-12-18), with
# the default return path `send`:
#   * DKIM: TXT resend._domainkey.<domain> holding the key (p=…).
#   * SPF: TXT send.<domain> "v=spf1 include:amazonses.com ~all" and MX send.<domain> →
#     feedback-smtp.<region>.amazonses.com.
#   * DMARC: not needed to verify; shown when there is one.
PROVIDERS: dict[str, dict[str, Any]] = {
    "smtp.lettermint.co": {
        "name": "Lettermint",
        "dashboard": "dash.lettermint.co",
        "checks": [
            ("return", "Return-Path and SPF", "CNAME", "lm-bounces.{d}", "bounces.lmta.net"),
        ],
        "dkim": "",  # per account: see the dashboard
        "dmarc_needed": True,
    },
    "smtp.resend.com": {
        "name": "Resend",
        "dashboard": "resend.com/domains",
        "checks": [
            ("dkim", "DKIM", "TXT", "resend._domainkey.{d}", "p="),
            ("spf", "SPF", "TXT", "send.{d}", "include:amazonses.com"),
            ("return", "Return-Path", "MX", "send.{d}", "amazonses.com"),
        ],
        "dkim": "checked",
        "dmarc_needed": False,
    },
}
FIXED_VALUE = {  # the value to add when it is the same for everyone
    ("smtp.lettermint.co", "return"): "bounces.lmta.net",
    ("smtp.resend.com", "spf"): "v=spf1 include:amazonses.com ~all",
}

# A provider's reply that means something the person would not guess: fixed words, picked by
# what the reply holds. Lettermint's replies: https://lettermint.co/docs/guides/send-email-with-smtp/response-codes.md
HINTS: tuple[tuple[str, str, str], ...] = (
    (
        "smtp.lettermint.co",
        r"unverified teams|not in team",
        "Lettermint has not approved this account yet (it is still under review). Until it "
        "has, it only delivers to the account's own team members: look at dash.lettermint.co.",
    ),
    (
        "smtp.lettermint.co",
        r"sending domain .* is not verified",
        "Lettermint has not verified the sender's domain yet: add the DNS records shown at "
        "dash.lettermint.co, then verify the domain there.",
    ),
    (
        "smtp.lettermint.co",
        r"not available for this project",
        "In Lettermint the sender's domain is limited to other projects: allow it for the "
        "project this token belongs to.",
    ),
    (
        "smtp.resend.com",
        r"domain is not verified|not verified",
        "Resend has not verified the sender's domain yet: add the DNS records shown at "
        "resend.com/domains, then verify the domain there.",
    ),
    (
        "smtp.resend.com",
        r"only send testing emails",
        "Resend only delivers to the account owner's own address until a domain is verified "
        "at resend.com/domains.",
    ),
)


def _dns(name: str, rtype: str) -> list[str]:
    """The records of NAME as text, [] when there are none. Raises OSError when DNS can't say."""
    import dns.exception
    import dns.resolver

    try:
        answer = dns.resolver.resolve(name, rtype, lifetime=DNS_SECONDS)
    except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer):
        return []
    except dns.exception.DNSException as exc:
        raise OSError(f"DNS: {type(exc).__name__}") from exc
    if rtype == "TXT":
        return [b"".join(r.strings).decode("ascii", "replace") for r in answer]
    return [r.to_text() for r in answer]


RESOLVE: Callable[[str, str], list[str]] = _dns  # tests: a fake DNS

RESEND_API = "https://api.resend.com"
HTTP: Callable[..., Any] = httpx.get  # tests: a fake Resend


def provider_of(settings: Any) -> tuple[str, dict[str, Any] | None]:
    """(the provider's name as shown, its row of PROVIDERS or None for another SMTP server)."""
    host = (getattr(settings, "smtp_host", "") or "").strip().lower()
    row = PROVIDERS.get(host)
    return (row["name"] if row else host), row


def _plain(text: Any) -> str:
    """A DNS answer as one short printable line."""
    return mailer.clean_reply(text)[:160]


def _check(host: str, check: tuple[str, str, str, str, str], domain: str) -> dict[str, Any]:
    cid, label, rtype, name, want = check
    name = name.format(d=domain)
    out: dict[str, Any] = {"id": cid, "label": label, "type": rtype, "name": name}
    try:
        got = RESOLVE(name, rtype)
    except OSError:
        return {**out, "verdict": "unknown"}
    if not got:
        return {**out, "verdict": "missing", "value": FIXED_VALUE.get((host, cid), "")}
    low = [g.lower().rstrip(".").strip('"') for g in got]
    hit = [g for g in low if want.lower() in g]
    if hit:
        return {**out, "verdict": "ok"}
    return {
        **out,
        "verdict": "wrong",
        "found": _plain(got[0]),
        "value": FIXED_VALUE.get((host, cid), ""),
    }


def _dmarc(domain: str) -> dict[str, Any]:
    """The DMARC record of DOMAIN, else of the nearest parent that has one."""
    labels = domain.split(".")
    out: dict[str, Any] = {"id": "dmarc", "label": "DMARC", "type": "TXT"}
    for i in range(0, max(1, len(labels) - 1)):
        at = ".".join(labels[i:])
        name = f"_dmarc.{at}"
        try:
            got = RESOLVE(name, "TXT")
        except OSError:
            return {**out, "name": name, "verdict": "unknown"}
        rec = next(
            (
                g.strip('"')
                for g in got
                if g.strip('"').lower().replace(" ", "").startswith("v=dmarc1")
            ),
            "",
        )
        if not rec:
            continue
        tags = dict(
            (k.strip().lower(), v.strip().lower())
            for k, _, v in (part.partition("=") for part in rec.split(";"))
            if k.strip()
        )
        policy = tags.get("p", "")
        if i and tags.get("sp"):
            policy = tags["sp"]
        if policy not in ("none", "quarantine", "reject"):
            return {**out, "name": name, "verdict": "wrong", "found": _plain(rec)}
        return {
            **out,
            "name": name,
            "verdict": "ok",
            "policy": policy,
            "inherited": bool(i),
            "strict_spf": tags.get("aspf") == "s",
        }
    return {**out, "name": f"_dmarc.{domain}", "verdict": "missing"}


def dns_checks(settings: Any) -> list[dict[str, Any]]:
    """The checks for the sender's domain, each ``ok`` / ``missing`` / ``wrong`` / ``unknown``
    (DNS did not answer in time). For a provider not in the table: DMARC only."""
    host = (getattr(settings, "smtp_host", "") or "").strip().lower()
    domain = mailer.from_address(settings).rpartition("@")[2].lower().strip(".")
    if not re.fullmatch(r"(?:[a-z0-9_-]{1,63}\.)+[a-z0-9-]{2,63}", domain):
        return []
    row = PROVIDERS.get(host) or {"checks": []}
    jobs: list[Callable[[], dict[str, Any]]] = [
        (lambda c=c: _check(host, c, domain)) for c in row["checks"]
    ]
    jobs.append(lambda: _dmarc(domain))
    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        return [f.result() for f in [pool.submit(j) for j in jobs]]


def provider_status(settings: Any) -> dict[str, Any] | None:
    """The provider's own word on the sender's domain, when its API gives one to the credential
    the belfry holds, else None.

    * Resend: ``GET /domains`` with the API key (which is also the SMTP password) lists each
      domain with its ``status``. A sending-only key is refused there (``restricted_api_key``):
      then nothing.
    * Lettermint: the belfry holds a *project* token (SMTP password, ``x-lettermint-token``).
      Its API gives that token ``/send``, ``/send/batch`` and ``/ping`` only; domains, their DNS
      records and a message's events are Team API endpoints, for a team token (``lm_team_…``)
      the belfry does not have. Nothing is asked."""
    host = (getattr(settings, "smtp_host", "") or "").strip().lower()
    key = str(getattr(settings, "smtp_password", "") or "")
    if host != "smtp.resend.com" or not key.startswith("re_"):
        return None
    domain = mailer.from_address(settings).rpartition("@")[2].lower()
    try:
        r = HTTP(
            f"{RESEND_API}/domains",
            params={"limit": 100},
            headers={"Authorization": f"Bearer {key}"},
            timeout=5,
        )
        if r.status_code != 200:
            return None
        rows = r.json().get("data") or []
    except (httpx.HTTPError, ValueError, AttributeError):
        return None
    for d in rows:
        if isinstance(d, dict) and str(d.get("name", "")).lower() == domain:
            state = str(d.get("status", ""))
            if state not in RESEND_STATES:
                return None
            return {"provider": "Resend", "domain": domain, "state": state}
    return {"provider": "Resend", "domain": domain, "state": "absent"}


RESEND_STATES = {
    "verified": ("✓", "Resend says the domain {d} is verified."),
    "pending": ("✗", "Resend is still checking the DNS records of {d}."),
    "not_started": ("✗", "Resend has not checked {d} yet: press Verify at resend.com/domains."),
    "failed": ("✗", "Resend could not verify {d}: its DNS records are not right yet."),
    "temporary_failure": ("✗", "Resend could not check {d} for now: it will try again."),
    "partially_verified": ("✗", "Resend has verified only part of the DNS records of {d}."),
    "partially_failed": ("✗", "Resend has verified only part of the DNS records of {d}."),
    "absent": (
        "✗",
        "This Resend account does not have the domain {d}: add it at resend.com/domains.",
    ),
}


# ── the lines ───────────────────────────────────────────────────────────────────────────────
def _line(text: str, mark: str = "", at: int = 0) -> dict[str, Any]:
    return {"mark": mark, "at": int(at), "text": text}


def attempt_lines(provider: str, host: str, last: dict[str, Any] | None) -> list[dict[str, Any]]:
    """The last mail for this person: the page puts the time (``at``) in front of the words."""
    if last is None:
        return [_line("No mail has been sent yet.")]
    text = str(last.get("text") or "")
    code = int(last.get("code") or 0)
    if last["result"] == "sent":
        reply = " ".join(x for x in (str(code) if code else "", text) if x)
        words = f"accepted by {provider}" + (f" ({reply})" if reply else "")
        return [_line(words, "✓", last["at"])]
    if last["result"] == "refused":
        stage = mailer.STAGE_WORDS.get(str(last.get("stage")), "")
        reply = " ".join(x for x in (str(code) if code else "", text) if x)
        lines = [
            _line(
                f"refused by {provider}" + (f" {stage}" if stage else "") + f": {reply}",
                "✗",
                last["at"],
            )
        ]
        for h, pattern, hint in HINTS:
            if h == host and re.search(pattern, text, re.IGNORECASE):
                lines.append(_line(hint))
                break
        return lines
    if text == mailer.NO_PROVIDER:
        return [_line("not sent: this belfry had no mail provider yet", "✗", last["at"])]
    return [_line(f"could not reach {provider} ({text})", "✗", last["at"])]


def check_lines(host: str, checks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    row = PROVIDERS.get(host)
    lines: list[dict[str, Any]] = []
    for c in checks:
        label, name, rtype, verdict = c["label"], c["name"], c["type"], c["verdict"]
        if verdict == "unknown":
            lines.append(_line(f"{label}: {name} could not be checked just now.", "?"))
        elif verdict == "ok" and c["id"] == "dmarc":
            where = f" (from {name})" if c.get("inherited") else ""
            words = f"DMARC: found, policy {c['policy']}{where}."
            if c.get("strict_spf") and row and row["name"] == "Lettermint":
                lines.append(
                    _line(f"{words} Lettermint asks to change aspf=s to aspf=r in it.", "✗")
                )
            else:
                lines.append(_line(words, "✓"))
        elif verdict == "ok":
            lines.append(_line(f"{label}: {name} is in place.", "✓"))
        elif c["id"] == "dmarc" and verdict == "missing":
            needed = not row or row["dmarc_needed"]
            lines.append(
                _line(
                    f"DMARC: no record. Add a TXT record named {name}, for example "
                    "v=DMARC1; p=none",
                    "✗" if needed else "",
                )
            )
        else:
            value = f" with the value {c['value']}" if c.get("value") else ""
            what = (
                f"no record. Add a {rtype} record named {name}{value}"
                if verdict == "missing"
                else f"{name} holds something else ({c.get('found', '')}). It should be a "
                f"{rtype} record{value}"
            )
            lines.append(_line(f"{label}: {what}", "✗"))
    if row and not row["dkim"]:
        lines.append(
            _line(
                f"DKIM: its record names are your {row['name']} account's own. See the "
                f"domain's DNS records at {row['dashboard']}."
            )
        )
    return lines


def status_lines(status: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not status:
        return []
    mark, words = RESEND_STATES[status["state"]]
    return [_line(words.format(d=status["domain"]), mark)]


# ── one answer per session every EVERY seconds ──────────────────────────────────────────────
_lock = threading.Lock()
_asked: dict[str, tuple[float, list[dict[str, Any]], dict[str, Any] | None]] = {}


def _looked_up(settings: Any, session: str) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """DNS and the provider are asked at most once per EVERY seconds per SESSION: in between,
    the answers of the last time."""
    now = time.monotonic()
    with _lock:
        had = _asked.get(session)
        if had and now - had[0] < EVERY:
            return had[1], had[2]
        # the place is taken before asking, so two calls at once don't both ask
        _asked[session] = (now, had[1] if had else [], had[2] if had else None)
        for key in list(_asked)[:-KEEP]:
            del _asked[key]
    checks = dns_checks(settings)
    status = provider_status(settings)
    with _lock:
        _asked[session] = (now, checks, status)
    return checks, status


def report(settings: Any, recipient: str, session: str) -> dict[str, Any]:
    """What "Not received?" shows to the person whose code went to RECIPIENT. ``lines`` is the
    list as shown: ``{"mark": "✓"|"✗"|"?"|"", "at": unix time or 0, "text"}``."""
    if not mailer.ready(settings):
        return {
            "ready": False,
            "lines": [_line("This belfry has no mail provider yet."), _line(LAST_LINE)],
        }
    host = (settings.smtp_host or "").strip().lower()
    provider, _ = provider_of(settings)
    sender = mailer.from_address(settings)
    last = mailer.last_outcome(recipient) if recipient else None
    checks, status = _looked_up(settings, session)
    lines = [_line(f"Sent from {sender} through {provider}.")]
    lines += attempt_lines(provider, host, last)
    lines += check_lines(host, checks)
    lines += status_lines(status)
    lines.append(_line(LAST_LINE))
    return {
        "ready": True,
        "sender": sender,
        "provider": provider,
        "attempt": (
            {k: last[k] for k in ("at", "kind", "result", "stage", "code", "text")}
            if last
            else None
        ),
        "checks": checks,
        "status": status,
        "lines": lines,
    }
