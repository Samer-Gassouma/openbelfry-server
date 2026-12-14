"""Relay whitelist: render the rnostr config from its template with the pubkeys of active passes.

Odoo is the source of truth (plan: "the relay whitelist ... derived from it"). The template
(``infra/relay/rnostr.toml``) marks the lists to fill with a trailing ``# belfry:whitelist``
comment; the ``[private_kinds]`` readers (keys served every event of those kinds: the belfry's
own key) are marked ``# belfry:readers``; the relay's own hosts (``[auth_hosts]``: a NIP-42 AUTH
is accepted only when its ``relay`` tag names one of them) are marked ``# belfry:relay-hosts``.
Everything else is copied verbatim. The rendered file is rewritten *in place* because rnostr's
``--watch`` only reacts to data modifications of the config path, not to a rename.
"""

from __future__ import annotations

import ipaddress
import logging
import os
import re
import urllib.parse
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

MARKER = "belfry:whitelist"
_LINE = re.compile(
    r"^(?P<prefix>\s*pubkey_whitelist\s*=\s*)\[[^\]]*\](?P<suffix>\s*#\s*" + MARKER + r".*)$",
    re.MULTILINE,
)
READERS_MARKER = "belfry:readers"
_READERS = re.compile(
    r"^(?P<prefix>\s*readers\s*=\s*)\[[^\]]*\](?P<suffix>\s*#\s*" + READERS_MARKER + r".*)$",
    re.MULTILINE,
)
HOSTS_MARKER = "belfry:relay-hosts"
_HOSTS = re.compile(
    r"^(?P<prefix>\s*hosts\s*=\s*)\[[^\]]*\](?P<suffix>\s*#\s*" + HOSTS_MARKER + r".*)$",
    re.MULTILINE,
)
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
# a plain host name, as the relay's [auth_hosts] takes it (anything else there makes the whole
# config invalid, and the relay then keeps its previous one: whitelist changes would stop)
_HOST = re.compile(r"^[a-z0-9](?:[a-z0-9._-]{0,251}[a-z0-9])?$")


class WhitelistTemplateError(ValueError):
    pass


def normalize_pubkeys(pubkeys: Any) -> list[str]:
    """Lower-cased, de-duplicated, sorted 64-hex pubkeys; anything else is dropped with a log."""
    out: set[str] = set()
    for raw in pubkeys or ():
        if not raw:
            continue
        key = str(raw).strip().lower()
        if _HEX64.match(key):
            out.add(key)
        else:
            log.warning("relay whitelist: ignoring value that is not a hex pubkey: %r", raw)
    return sorted(out)


def host_of(value: Any) -> str:
    """The host of a relay address (ws://relay:8080, wss://relay.example.org/) or of a bare
    host[:port]: lower case, no final dot; "" when there is none or it is not a plain host name
    (an IPv6 literal, user info)."""
    text = str(value or "").strip().lower()
    if not text or "@" in text:
        return ""
    if "://" not in text:
        text = "x://" + text
    try:
        host = (urllib.parse.urlsplit(text).hostname or "").removesuffix(".")
    except ValueError:
        return ""
    return host if _HOST.match(host) else ""


def normalize_hosts(values: Any) -> list[str]:
    """De-duplicated, sorted host names out of addresses or hosts; anything else is dropped with
    a log line."""
    out: set[str] = set()
    for raw in values or ():
        if not raw or not str(raw).strip():
            continue
        host = host_of(raw)
        if host:
            out.add(host)
        else:
            log.warning("relay hosts: ignoring value that names no plain host: %r", raw)
    return sorted(out)


MEMBERS_RELAY = "relay.members"  # relay.members.<domain>: the members-only relay (SRV-78)


def relay_hosts(settings: Any) -> list[str]:
    """Every host a client or a service names when it signs in (NIP-42) to the community relay:

    - RELAY_URL's host: the relay as this service and the other Compose services reach it
      (``ws://relay:8080``: they put that address in their AUTH event);
    - COMMUNITY_RELAY_URL's host: the relay as apps, phones and agents reach it
      (``wss://relay.<domain>``, handed out in ``/.well-known/belfry.json``; ``localhost`` on a
      development machine);
    - ``relay.<name>`` for every domain that also answers (ALSO_DOMAINS, docs/domains.md): a
      belfry that moved keeps serving its relay under the old name, and devices signed in
      there keep naming it. Domains that only redirect serve no relay and are left out.
    - ``relay.members.<domain>``: the name the members-only relay is moving to (SRV-78).

    Each of them is one of the belfry's own relay hosts for the two signers (remoteapps.own_hosts,
    SIGNER_OWN_RELAY_HOSTS), which never sign an AUTH for them for an outside app: a host listed
    here that an outside app could get an AUTH for would reopen the door this list closes.
    """
    from . import domainrules

    g = lambda name: str(getattr(settings, name, "") or "")  # noqa: E731
    values = [g("relay_url"), g("community_relay_public_url")]
    primary = domainrules.normal(g("nip05_domain"))
    also = (
        domainrules.plan(primary, g("also_domains"), "")[0]
        if primary
        else domainrules.parse(g("also_domains"))
    )
    values += [f"relay.{d}" for d in also]
    # the members-only relay's own name (SRV-78): it answers there next to relay.<domain>, which
    # is to become the open relay; a sign-in made for either name counts while both answer
    # (only where the relay is reached under the domain: not on a development machine, and
    # never as the only entry, which would turn the check on where there was none)
    if primary and any(h.endswith("." + primary) for h in normalize_hosts(values)):
        values.append(f"{MEMBERS_RELAY}.{primary}")
    hosts = normalize_hosts(values)
    for host in hosts:
        try:
            ipaddress.ip_address(host)
        except ValueError:
            continue
        log.warning("relay hosts: %s is an address, not a name; sign-ins must name it as is", host)
    return hosts


_INFO = re.compile(
    r'^(?P<key>\s*(?P<field>name|description)\s*=\s*)"[^"\n]*"(?P<suffix>\s*#\s*belfry:info.*)$',
    re.MULTILINE,
)


def _toml_str(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")[:200]


def _toml_list(keys: list[str]) -> str:
    return "[" + ", ".join(f'"{k}"' for k in keys) + "]"


def render(
    template: str,
    pubkeys: list[str],
    community: str = "",
    readers: list[str] | None = None,
    hosts: list[str] | None = None,
) -> str:
    """Replace every marked ``pubkey_whitelist`` list in ``template`` with ``pubkeys``, every
    ``readers`` list marked ``# belfry:readers`` with ``readers``, every ``hosts`` list marked
    ``# belfry:relay-hosts`` with ``hosts`` (none: the relay does not check an AUTH's relay tag),
    and the relay's NIP-11 name and description (lines marked ``# belfry:info``) with the
    community's."""
    if not _LINE.search(template):
        raise WhitelistTemplateError(f"template has no line marked '# {MARKER}'")
    rendered = _toml_list(pubkeys)
    out = _LINE.sub(lambda m: f"{m.group('prefix')}{rendered}{m.group('suffix')}", template)
    listed = _toml_list(normalize_pubkeys(readers))
    out = _READERS.sub(lambda m: f"{m.group('prefix')}{listed}{m.group('suffix')}", out)
    named = _toml_list(normalize_hosts(hosts))
    out = _HOSTS.sub(lambda m: f"{m.group('prefix')}{named}{m.group('suffix')}", out)
    if community.strip():
        name = _toml_str(community.strip())
        values = {
            "name": name,
            "description": f"{name} community relay. Members only (NIP-42).",
        }
        out = _INFO.sub(
            lambda m: f'{m.group("key")}"{values[m.group("field")]}"{m.group("suffix")}', out
        )
    return out


def write_in_place(path: Path, content: str) -> bool:
    """Write ``content`` to ``path`` without a rename. Returns False if the file was unchanged."""
    try:
        if path.read_text(encoding="utf-8") == content:
            return False
    except FileNotFoundError:
        pass
    data = content.encode("utf-8")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT, 0o644)
    try:
        os.write(fd, data)
        os.ftruncate(fd, len(data))
        os.fsync(fd)
    finally:
        os.close(fd)
    return True


class RelayWhitelist:
    """Renders ``template_path`` into ``config_path``. Both are regular files."""

    def __init__(
        self,
        template_path: str,
        config_path: str,
        extra_pubkeys: str = "",
        community: str = "",
        readers: str = "",
        hosts: str = "",
    ):
        self.template_path = Path(template_path)
        self.config_path = Path(config_path)
        self.extra_pubkeys = normalize_pubkeys(extra_pubkeys.split(","))
        self.community = community
        # served every event of the private kinds; also put on the whitelist so they can AUTH
        self.readers = normalize_pubkeys(readers.split(","))
        # the relay's own hosts (addresses or names, separated by blanks or commas): an AUTH
        # event must name one of them (infra/relay/README.md, patch 0004)
        self.hosts = normalize_hosts(re.split(r"[\s,]+", hosts))

    def sync(self, pubkeys: list[str]) -> dict[str, Any]:
        keys = normalize_pubkeys([*pubkeys, *self.extra_pubkeys, *self.readers])
        template = self.template_path.read_text(encoding="utf-8")
        changed = write_in_place(
            self.config_path, render(template, keys, self.community, self.readers, self.hosts)
        )
        if changed:
            log.info("relay whitelist: %s rewritten with %d pubkeys", self.config_path, len(keys))
        return {"pubkeys": len(keys), "changed": changed, "path": str(self.config_path)}
