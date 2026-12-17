"""The only place that talks to OpenRouter (docs/belfry-agents.md §1a, §4).

``check_key`` asks OpenRouter whether a key works (``GET /api/v1/key``) before an agent is made
with it; ``chat`` asks for one answer with tool calling. The key is a bearer token: it goes in
the Authorization header and nowhere else, never in a log line or an error message.
"""

from __future__ import annotations

import json
import logging
from typing import Any

import httpx

log = logging.getLogger(__name__)

BASE = "https://openrouter.ai/api/v1"
TIMEOUT = 60.0
REFERER = "https://openbelfry.org"

# why an agent stops (its row says it in words, belfryagents.WHY)
REFUSED = {401: "key_refused", 403: "key_refused", 402: "no_credit", 429: "rate_limited"}


class Refused(Exception):
    """OpenRouter answered 401 / 402 / 403 / 429: ``code`` says which (REFUSED)."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class Unreachable(Exception):
    """OpenRouter did not answer, or answered something we can't read."""


def _headers(key: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {key}",
        "HTTP-Referer": REFERER,
        "X-Title": "Belfry",
    }


def check_key(key: str) -> None:
    """Raises :class:`Refused` ("key_refused") when OpenRouter refuses KEY, :class:`Unreachable`
    when it can't be asked. Nothing is spent."""
    try:
        r = httpx.get(f"{BASE}/key", headers=_headers(key), timeout=15.0)
    except httpx.HTTPError as exc:
        raise Unreachable(type(exc).__name__) from None
    if r.status_code in (401, 403):
        raise Refused("key_refused")
    if r.status_code != 200:
        raise Unreachable(f"HTTP {r.status_code}")


def chat(
    key: str,
    model: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    max_tokens: int,
) -> dict[str, Any]:
    """One answer: ``{"text": str, "calls": [{"name", "args"}]}``. Raises :class:`Refused` on
    401 / 402 / 403 / 429 and :class:`Unreachable` otherwise."""
    body = {"model": model, "messages": messages, "max_tokens": int(max_tokens)}
    if tools:
        body["tools"] = tools
    try:
        r = httpx.post(
            f"{BASE}/chat/completions", headers=_headers(key), json=body, timeout=TIMEOUT
        )
    except httpx.HTTPError as exc:
        raise Unreachable(type(exc).__name__) from None
    if r.status_code in REFUSED:
        raise Refused(REFUSED[r.status_code])
    if r.status_code != 200:
        raise Unreachable(f"HTTP {r.status_code}")
    try:
        message = r.json()["choices"][0]["message"]
    except (ValueError, KeyError, IndexError, TypeError):
        raise Unreachable("an answer we could not read") from None
    calls = []
    for c in message.get("tool_calls") or []:
        fn = (c or {}).get("function") or {}
        try:
            args = json.loads(fn.get("arguments") or "{}")
        except ValueError:
            args = {}
        if isinstance(args, dict) and isinstance(fn.get("name"), str):
            calls.append({"name": fn["name"], "args": args})
    text = message.get("content")
    return {"text": text if isinstance(text, str) else "", "calls": calls}


def step(
    key: str,
    model: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    max_tokens: int,
) -> dict[str, Any]:
    """One turn of a conversation that goes on with its tools' results (the test agent,
    testagent.py): ``{"message": the assistant's message as it must be sent back, "text",
    "calls": [{"id", "name", "args"}], "tokens": int, "cost": float | None}``. COST is what
    OpenRouter says the call cost (US dollars), when it says. Raises like :func:`chat`."""
    body = {
        "model": model,
        "messages": messages,
        "max_tokens": int(max_tokens),
        "tools": tools,
        "usage": {"include": True},
    }
    try:
        r = httpx.post(
            f"{BASE}/chat/completions", headers=_headers(key), json=body, timeout=TIMEOUT
        )
    except httpx.HTTPError as exc:
        raise Unreachable(type(exc).__name__) from None
    if r.status_code in REFUSED:
        raise Refused(REFUSED[r.status_code])
    if r.status_code != 200:
        raise Unreachable(f"HTTP {r.status_code}")
    try:
        data = r.json()
        message = data["choices"][0]["message"]
    except (ValueError, KeyError, IndexError, TypeError):
        raise Unreachable("an answer we could not read") from None
    calls, kept = [], []
    for c in message.get("tool_calls") or []:
        fn = (c or {}).get("function") or {}
        try:
            args = json.loads(fn.get("arguments") or "{}")
        except ValueError:
            args = {}
        if isinstance(fn.get("name"), str) and isinstance(c.get("id"), str):
            calls.append(
                {"id": c["id"], "name": fn["name"], "args": args if isinstance(args, dict) else {}}
            )
            kept.append(
                {
                    "id": c["id"],
                    "type": "function",
                    "function": {"name": fn["name"], "arguments": fn.get("arguments") or "{}"},
                }
            )
    text = message.get("content")
    text = text if isinstance(text, str) else ""
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    cost = usage.get("cost")
    back: dict[str, Any] = {"role": "assistant", "content": text}
    if kept:
        back["tool_calls"] = kept
    return {
        "message": back,
        "text": text,
        "calls": calls,
        "tokens": int(usage.get("total_tokens") or 0),
        "cost": float(cost) if isinstance(cost, int | float) else None,
    }


__all__ = ["check_key", "chat", "step", "Refused", "Unreachable"]
