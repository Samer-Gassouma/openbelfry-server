"""The profile of an agent the belfry runs, for the apps (docs/belfry-agents.md §14, MSG-110).

The owner, 2026-12-17: "An agent is like any other user. […] And when opening the agent profile
show its model and prompt with ability to edit if steward".

``GET /api/v1/agents-run/<pubkey hex>``, NIP-98 by anyone holding an active pass (as whois: a
guest too) → ``{"pubkey", "name", "model", "model_name", "provider", "prompt", "may_edit",
"running"}``. ``POST`` the same path with ``{"model"?, "prompt"?, "client_id"?}`` by a belfry
steward → the same shape. Only keys in ``agents_run`` answer; any other is 404 ``unknown``, and
so is a persona for someone who is not a belfry steward (ONB-98).

Never here: the OpenRouter key, which key the agent spends, or any hint of either (PRIV-47).
The owner's own route for the prompt alone stays (agentprompt.py, §12).
"""

from __future__ import annotations

import logging
import re
from typing import Any

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response

from . import belfryagents as ba
from .core import Services

log = logging.getLogger("belfry.agentprofile")

PATH = "/api/agents-run/{pubkey}"
HEX = re.compile(r"^[0-9a-f]{64}$")
WORDS = {
    "model": "Pick one of the belfry's models.",
    "prompt": f"A prompt is text of at most {ba.PROMPT_MAX} characters.",
}


def _steward(svc: Services, caller: str) -> bool:
    from . import membership

    try:
        return bool(caller) and membership.is_admin(svc, caller)
    except Exception:  # noqa: BLE001 — not knowing is not a yes
        return False


def _agent(svc: Services, caller: str, pubkey: str) -> tuple[dict[str, Any], bool]:
    """The agent and whether CALLER may edit it. 403 for a key with no pass here."""
    from . import personas, whois
    from .holder_invites import ApiError

    if caller not in whois.kinds(svc):
        raise ApiError(403, "not_here", "Only people of this belfry can ask.")
    gone = ApiError(404, "unknown", "This belfry runs no agent with that key.")
    if not HEX.match(pubkey or ""):
        raise gone
    agent = ba.get(svc, pubkey)
    if agent is None or not agent.get("state"):
        raise gone
    steward = _steward(svc, caller)
    if not steward and (agent.get("persona") or personas.is_persona(svc, pubkey)):
        raise gone  # a persona is for stewards only
    return agent, steward


def shape(agent: dict[str, Any], may_edit: bool) -> dict[str, Any]:
    return {
        "pubkey": agent["pubkey"],
        "name": agent.get("name") or "",
        **ba.model_of(agent),
        "prompt": agent.get("prompt") or "",
        "may_edit": bool(may_edit),
        "running": agent.get("state") == "running",
    }


def _models(svc: Services, out: dict[str, Any]) -> dict[str, Any]:
    """For a steward: the models to pick from (the belfry's list, and the agent's own)."""
    ids = list(dict.fromkeys([*ba.models(svc.settings), out["model"]]))
    out["models"] = [{"id": m, "name": ba.model_name(m)} for m in ids if m]
    return out


def read(svc: Services, caller: str, pubkey: str) -> dict[str, Any]:
    agent, steward = _agent(svc, caller, pubkey)
    out = shape(agent, steward)
    return _models(svc, out) if steward else out


def save(svc: Services, caller: str, pubkey: str, data: dict[str, Any]) -> dict[str, Any]:
    from .holder_invites import ApiError

    agent, steward = _agent(svc, caller, pubkey)
    if not steward:
        raise ApiError(403, "not_allowed", "Only stewards change an agent the belfry runs.")
    wanted = {k: data[k] for k in ("model", "prompt") if k in data}
    for field, value in wanted.items():
        if not isinstance(value, str):
            err = ApiError(422, "invalid", WORDS[field])
            err.extra = {"field": field}
            raise err
    before = (agent.get("model"), agent.get("prompt"))
    try:
        agent = ba.change(svc, agent, wanted)
    except ba.AgentError as exc:
        err = ApiError(exc.status, exc.code, WORDS.get(exc.field, exc.message))
        if exc.field:
            err.extra = {"field": exc.field}
        raise err from exc
    if before != (agent.get("model"), agent.get("prompt")):
        changed = [f for f, was in zip(("model", "prompt"), before, strict=True) if was != agent[f]]
        log.info("agents: %s of %s changed by a steward", " and ".join(changed), pubkey[:12])
    return _models(svc, shape(agent, True))


def register(app: FastAPI) -> None:
    from . import retries
    from .holder_invites import authenticate

    def caller_of(request: Request, method: str, pubkey: str, body: bytes) -> str:
        return authenticate(
            request.app.state.services,
            request.app.state.api_seen,
            request.headers.get("authorization"),
            method,
            PATH.format(pubkey=pubkey),
            body,
        )

    @app.get(PATH)
    async def agent_profile(request: Request, pubkey: str) -> JSONResponse:
        s = request.app.state.services
        caller = caller_of(request, "GET", pubkey, b"")
        out = await run_in_threadpool(read, s, caller, pubkey)
        return JSONResponse(out, headers={"Cache-Control": "no-store"})

    @app.post(PATH)
    @retries.repeatable
    async def agent_profile_save(request: Request, pubkey: str) -> Response:
        s = request.app.state.services
        body = await request.body()
        caller = caller_of(request, "POST", pubkey, body)
        data = retries.json_body(body)
        await retries.begin(request, caller, data)  # a repeat is answered (docs/retries.md)
        out = await run_in_threadpool(save, s, caller, pubkey, data)
        return JSONResponse(out, headers={"Cache-Control": "no-store"})


__all__ = ["register", "read", "save", "shape"]
