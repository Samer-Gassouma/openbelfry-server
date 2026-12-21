"""The client's address for per-IP limits and audit logs, behind trusted proxies.

``TRUSTED_PROXIES`` lists the proxies (comma-separated IPs or CIDRs) whose ``X-Forwarded-For``
may be believed. A TCP peer that is not on the list is the client, whatever header it sends.
Behind a trusted proxy the header is walked from the right, skipping trusted hops: the first
untrusted address is the client (a client's own leading entries are ignored).

The default trusts loopback and Docker's private networks (the Compose proxy connects over one
of them); a public deployment must keep the onboarding service reachable only through Caddy.
An empty value trusts no proxy at all.
"""

from __future__ import annotations

import ipaddress
import logging
import os
from functools import lru_cache
from typing import Any

log = logging.getLogger(__name__)

DEFAULT_TRUSTED_PROXIES = "127.0.0.0/8,::1,172.16.0.0/12,10.0.0.0/8"
IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
IPNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network


@lru_cache(maxsize=16)
def parse_trusted_proxies(spec: str) -> tuple[IPNetwork, ...]:
    """The CIDRs of TRUSTED_PROXIES; an entry that is not an IP or CIDR is ignored."""
    nets: list[IPNetwork] = []
    for part in (spec or "").split(","):
        text = part.strip()
        if not text:
            continue
        try:
            nets.append(ipaddress.ip_network(text, strict=False))
        except ValueError:
            log.warning("TRUSTED_PROXIES: %r is not an IP address or CIDR; ignored", text)
    return tuple(nets)


def _parse_ip(text: str | None) -> IPAddress | None:
    if not text:
        return None
    raw = text.strip()
    if raw.startswith("[") and "]" in raw:
        raw = raw[1 : raw.index("]")]
    if "%" in raw:
        raw = raw.split("%", 1)[0]
    try:
        addr = ipaddress.ip_address(raw)
    except ValueError:
        return None
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        return addr.ipv4_mapped
    return addr


def _is_trusted(addr: IPAddress, nets: tuple[IPNetwork, ...]) -> bool:
    return any(addr.version == net.version and addr in net for net in nets)


def _trusted_networks(request: Any) -> tuple[IPNetwork, ...]:
    spec: str | None = None
    app = getattr(request, "app", None)
    state = getattr(app, "state", None)
    services = getattr(state, "services", None)
    settings = getattr(services, "settings", None)
    if settings is not None:
        spec = getattr(settings, "trusted_proxies", None)
    if spec is None:
        spec = os.environ.get("TRUSTED_PROXIES", DEFAULT_TRUSTED_PROXIES)
    return parse_trusted_proxies(spec)


def client_ip(request: Any) -> str:
    """The client's address; X-Forwarded-For is read only from a trusted proxy's peer."""
    client = getattr(request, "client", None)
    peer_raw = (getattr(client, "host", None) or "").strip()
    peer = _parse_ip(peer_raw)
    if peer is None:
        # a test client or an odd transport: no header may speak for it
        return peer_raw or "?"
    if not _is_trusted(peer, _trusted_networks(request)):
        return str(peer)
    headers = getattr(request, "headers", None)
    header = headers.get("x-forwarded-for", "") if headers is not None else ""
    if not header:
        return str(peer)
    for part in reversed(header.split(",")):
        addr = _parse_ip(part)
        if addr is None:
            return str(peer)  # garbage in the chain: do not guess
        if not _is_trusted(addr, _trusted_networks(request)):
            return str(addr)
    return str(peer)
