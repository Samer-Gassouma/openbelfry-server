"""An agent's prompt, read and changed by its owner from the chat (docs/belfry-agents.md §12).

``GET /api/v1/agents/<pubkey>/prompt`` and ``POST`` the same path with ``{"prompt"}`` (0–4000
characters; ``client_id`` accepted and ignored: setting a value twice gives the same result),
NIP-98 by the agent's owner. Only agents this belfry runs have a prompt here; an agent run
elsewhere answers 404 ``not_run_here``. The runner builds its instructions at each answer, so a
new prompt counts from the agent's next answer.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from . import belfryagents as ba
from .core import Services

log = logging.getLogger("belfry.agentprompt")

PATH = "/api/agents/{pubkey}/prompt"
HEX = re.compile(r"^[0-9a-f]{64}$")


def _agent(svc: Services, caller: str, pubkey: str) -> dict[str, Any]:
    from .holder_invites import ApiError

    if not HEX.match(pubkey or ""):
        raise ApiError(422, "invalid", "An agent is named by its key.")
    agent = ba.get(svc, pubkey)
    if agent is None or not agent.get("state"):
        raise ApiError(404, "not_run_here", "This agent is not run by this belfry.")
    if ba.owner_key(svc, agent) != caller:
        raise ApiError(403, "not_owner", "Only the agent's owner changes its prompt.")
    return agent


def read(svc: Services, caller: str, pubkey: str) -> dict[str, Any]:
    agent = _agent(svc, caller, pubkey)
    return {"prompt": agent.get("prompt") or "", "max": ba.PROMPT_MAX, "editable": True}


def save(svc: Services, caller: str, pubkey: str, data: dict[str, Any]) -> dict[str, Any]:
    from .holder_invites import ApiError

    agent = _agent(svc, caller, pubkey)
    try:
        prompt = ba._text(data.get("prompt"), ba.PROMPT_MAX, "prompt")
    except ba.AgentError as exc:
        raise ApiError(
            422, "invalid", f"A prompt is text of at most {ba.PROMPT_MAX} characters."
        ) from exc
    if prompt != (agent.get("prompt") or ""):
        agent["prompt"] = prompt
        ba._put(svc, agent)
        log.info("agents: prompt of %s changed by its owner", pubkey[:12])
    return {"prompt": prompt, "max": ba.PROMPT_MAX, "editable": True}


def register(app: FastAPI) -> None:
    from .holder_invites import ApiError, authenticate

    def caller_of(request: Request, method: str, pubkey: str, body: bytes) -> str:
        s = request.app.state.services
        return authenticate(
            s,
            request.app.state.api_seen,
            request.headers.get("authorization"),
            method,
            PATH.format(pubkey=pubkey),
            body,
        )

    @app.get(PATH)
    async def get_prompt(request: Request, pubkey: str) -> JSONResponse:
        s = request.app.state.services
        caller = caller_of(request, "GET", pubkey, b"")
        out = await run_in_threadpool(read, s, caller, pubkey)
        return JSONResponse(out, headers={"Cache-Control": "no-store"})

    @app.post(PATH)
    async def set_prompt(request: Request, pubkey: str) -> JSONResponse:
        s = request.app.state.services
        body = await request.body()
        caller = caller_of(request, "POST", pubkey, body)
        try:
            data: Any = json.loads(body or b"{}")
        except ValueError:
            data = None
        if not isinstance(data, dict):
            raise ApiError(400, "invalid_json", "Send a JSON object.")
        out = await run_in_threadpool(save, s, caller, pubkey, data)
        return JSONResponse(out, headers={"Cache-Control": "no-store"})


__all__ = ["register", "read", "save"]
