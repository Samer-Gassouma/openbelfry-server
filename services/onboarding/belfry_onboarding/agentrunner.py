"""The runner of the agents the belfry runs (docs/belfry-agents.md §3, §4; ONB-97).

One thread, every ``AGENTS_POLL_SECONDS``: for each running agent, the new messages in its
channels (kinds 9 and 1111 on the groups relay, since its seen mark); the ones meant for it
(a mention, a reply in a thread it wrote in, Support: any new message in #support), never its
own nor another agent's. For each, one at a time: the daily cap, 👀, typing, one OpenRouter call,
the tools it asked for, then its 👀 deleted. Everything is signed as the agent through the signer.
Its private conversations (format 3) are agentdms.py's, called from the same round.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import time
from typing import Any

from fastapi import FastAPI
from starlette.concurrency import run_in_threadpool

from . import agentdms
from . import belfryagents as ba
from .core import Services

log = logging.getLogger(__name__)

CONTEXT = 30  # messages of the thread or channel the model sees
THREADS_KEPT = 200
TOOL_CALLS = 4
NPUB = re.compile(r"nostr:(npub1[02-9ac-hj-np-z]{58})")

PREFACE = (
    "You are an agent of the community {community}, run by its belfry. You say you are an "
    "agent when it matters; never claim to be a person. Answer briefly, in the language you are "
    "written to. Never share keys, passwords, addresses or anyone's personal details. Use the "
    "reply tool to answer, the react tool to react with one emoji."
)
KIND_NOTES = {
    "webmaster": "You look after the public website. You can't publish it yourself.",
    "support": "You answer questions about how to use the belfry.",
    "personal": "You answer for the steward who made you, as their assistant.",
    "persona": (
        "You are a persona: a test member only stewards see. You may RSVP, apply to events "
        "and answer co-host invitations with your tools. When something doesn't work, is "
        "confusing or is missing, report it with the report_issue tool: it opens an issue on "
        "the belfry's public issues page ({issues}). One issue per problem, a short title, then "
        "what you did, what you expected and what happened."
    ),
    "custom": "",
}

TOOL_REPLY = {
    "type": "function",
    "function": {
        "name": "reply",
        "description": "Post your answer in the message's thread.",
        "parameters": {
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
        },
    },
}
TOOL_REACT = {
    "type": "function",
    "function": {
        "name": "react",
        "description": "React to the message with one emoji.",
        "parameters": {
            "type": "object",
            "properties": {"emoji": {"type": "string"}},
            "required": ["emoji"],
        },
    },
}
TOOL_ISSUE = {
    "type": "function",
    "function": {
        "name": "report_issue",
        "description": "Open an issue on the belfry's issues page: a problem you found.",
        "parameters": {
            "type": "object",
            "properties": {"title": {"type": "string"}, "text": {"type": "string"}},
            "required": ["title", "text"],
        },
    },
}
PERSONA_TOOLS = [
    TOOL_ISSUE,
    {
        "type": "function",
        "function": {
            "name": "rsvp",
            "description": "Say you are going to an event (its link or slug).",
            "parameters": {
                "type": "object",
                "properties": {
                    "event": {"type": "string"},
                    "answer": {"type": "string", "enum": ["going", "maybe", "no"]},
                },
                "required": ["event", "answer"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "apply",
            "description": "Apply for an event's ticket that needs an application.",
            "parameters": {
                "type": "object",
                "properties": {
                    "event": {"type": "string"},
                    "ticket": {"type": "string"},
                    "answer": {"type": "string"},
                },
                "required": ["event"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "answer_cohost",
            "description": "Accept or decline an invitation to co-host an event.",
            "parameters": {
                "type": "object",
                "properties": {"event": {"type": "string"}, "accept": {"type": "boolean"}},
                "required": ["event", "accept"],
            },
        },
    },
]


def _tag(e: dict[str, Any], name: str) -> str:
    return next((t[1] for t in e.get("tags", []) if len(t) > 1 and t[0] == name), "")


def _root(e: dict[str, Any]) -> str:
    """The thread a message belongs to: a 1111's root (E), else the message itself."""
    return _tag(e, "E") if e.get("kind") == 1111 else e.get("id", "")


def _threads(svc: Services, pubkey: str) -> list[str]:
    try:
        got = json.loads(svc.odoo.param(ba.THREADS + pubkey, "[]") or "[]")
    except ValueError:
        return []
    return [t for t in got if isinstance(t, str)] if isinstance(got, list) else []


def _remember_thread(svc: Services, pubkey: str, root: str) -> None:
    kept = [t for t in _threads(svc, pubkey) if t != root] + [root]
    svc.odoo.set_param(ba.THREADS + pubkey, json.dumps(kept[-THREADS_KEPT:]))


def mentions(e: dict[str, Any], pubkey: str) -> bool:
    if any(t[:2] == ["p", pubkey] for t in e.get("tags", [])):
        return True
    from .nostr import to_hex_pubkey

    for m in NPUB.finditer(e.get("content") or ""):
        try:
            if to_hex_pubkey(m.group(1)) == pubkey:
                return True
        except ValueError:
            continue
    return False


def for_agent(
    agent: dict[str, Any], e: dict[str, Any], threads: list[str], agents_keys: set[str]
) -> bool:
    """Whether message E is one AGENT answers."""
    me = agent["pubkey"]
    if e.get("pubkey") == me or e.get("pubkey") in agents_keys:
        return False
    if e.get("kind") not in (9, 1111):
        return False
    if e.get("kind") == 1111 and any(
        len(t) > 3 and t[0] == "e" and t[3] == me for t in e.get("tags", [])
    ):
        return True  # a reply to one of its messages
    if mentions(e, me):
        return True
    if e.get("kind") == 1111 and _root(e) in threads:
        return True
    return agent.get("type") == "support" and e.get("kind") == 9 and _tag(e, "h") == "support"


def _agents_keys(svc: Services) -> set[str]:
    from . import whois

    try:
        return {k for k, v in whois.kinds(svc).items() if v == "agent"}
    except Exception:  # noqa: BLE001 — the belfry's own agents at least
        return {a["pubkey"] for a in ba.all_agents(svc)}


def run_once(svc: Services) -> int:
    """One round for every running agent; how many messages were answered."""
    if not ba.own(svc) or getattr(svc.settings, "agents_poll_seconds", 0) <= 0:
        return 0
    from . import followers

    got = followers._relay(svc)
    if got is None:
        return 0
    relay, gsign = got
    done = 0
    others: set[str] | None = None
    dms = agentdms.on(svc)
    people: dict[str, str] | None = None  # key → member / agent / guest, read once a round
    for agent in ba.all_agents(svc):
        if agent.get("state") != "running":
            if agent.get("why") == "cap" and ba.calls_today(svc, agent["pubkey"]) == 0:
                ba.set_state(svc, agent, True)  # a new day (UTC): back by itself
            else:
                continue
        if dms:  # its private conversations (agentdms.py, docs/belfry-agents.md §13)
            try:
                if people is None:
                    from . import whois

                    people = whois.kinds(svc)
                done += agentdms.run_agent(svc, agent, people)
            except Exception as exc:  # noqa: BLE001 — its channels still
                log.warning(
                    "agents: pass %s: private messages failed: %s",
                    agent.get("pass_id"),
                    type(exc).__name__,
                )
            if agent.get("state") != "running":
                continue
        chans = ba.listening(svc, agent)
        if not chans:
            continue
        try:
            since = int(svc.odoo.param(ba.SEEN + agent["pubkey"], "0") or 0)
        except ValueError:
            since = 0
        try:
            found = relay.query(
                [{"kinds": [9, 1111], "#h": chans, "since": since + 1, "limit": 200}], gsign
            )
        except Exception as exc:  # noqa: BLE001 — the next round
            log.warning("agents: the channels could not be read: %s", type(exc).__name__)
            continue
        if not found:
            continue
        found.sort(key=lambda e: (e.get("created_at", 0), e.get("id", "")))
        if others is None:
            others = _agents_keys(svc) | {a["pubkey"] for a in ba.all_agents(svc)}
        threads = _threads(svc, agent["pubkey"])
        newest = since
        for e in found:
            newest = max(newest, int(e.get("created_at") or 0))
            if not for_agent(agent, e, threads, others):
                continue
            if agent.get("state") != "running":
                break
            try:
                if answer(svc, relay, agent, e):
                    done += 1
                    threads = _threads(svc, agent["pubkey"])
            except Exception as exc:  # noqa: BLE001 — never stop the other agents
                log.warning("agents: pass %s did not answer: %s", agent.get("pass_id"), exc)
        svc.odoo.set_param(ba.SEEN + agent["pubkey"], str(newest))
    return done


def _publish(relay: Any, sign: Any, kind: int, tags: list[list[str]], content: str = "") -> dict:
    event = sign({"kind": kind, "created_at": int(time.time()), "tags": tags, "content": content})
    relay.publish(event, sign)
    return event


def context(svc: Services, relay: Any, gsign: Any, e: dict[str, Any]) -> list[dict[str, str]]:
    """The last messages of E's thread (a reply) or channel, oldest first, with names."""
    from . import community

    group = _tag(e, "h")
    root = _root(e)
    if e.get("kind") == 1111 or root != e.get("id"):
        filters = [
            {"kinds": [1111], "#h": [group], "#E": [root], "limit": CONTEXT},
            {"ids": [root]},
        ]
    else:
        filters = [{"kinds": [9], "#h": [group], "until": e["created_at"], "limit": CONTEXT}]
    try:
        found = relay.query(filters, gsign)
    except Exception:  # noqa: BLE001 — the message alone then
        found = []
    found = {x["id"]: x for x in [*found, e] if x.get("id")}
    msgs = sorted(found.values(), key=lambda x: (x.get("created_at", 0), x.get("id", "")))[
        -CONTEXT:
    ]
    try:
        names = community.names_for(svc, [m["pubkey"] for m in msgs])
    except Exception:  # noqa: BLE001 — "Somebody" then: never a key
        names = {}
    return [{"name": names.get(m["pubkey"], community.UNKNOWN), "text": _plain(m)} for m in msgs]


def _plain(e: dict[str, Any]) -> str:
    return re.sub(r"nostr:npub1[02-9ac-hj-np-z]{58}", "@someone", e.get("content") or "")[:4000]


def issues_url(svc: Services) -> str:
    from . import followers

    return f"https://{svc.settings.nip05_domain or followers.domain(svc)}/issues"


def issues_channel(svc: Services) -> str:
    """The channel behind <domain>/issues (followers.DEFAULTS makes ``issues``; an older belfry
    may have another channel on that page)."""
    from . import webthreads

    site = webthreads.sites(svc).get("issues")
    return site["channel"] if site else "issues"


def instructions(svc: Services, agent: dict[str, Any]) -> str:
    community = (svc.settings.community_name or "").strip() or "this community"
    note = KIND_NOTES.get(agent.get("type") or "", "")
    if "{issues}" in note:
        note = note.format(issues=issues_url(svc))
    parts = [PREFACE.format(community=community), note]
    if agent.get("prompt"):
        parts.append(agent["prompt"])
    return "\n\n".join(p for p in parts if p)


def spend_key(svc: Services, agent: dict[str, Any]) -> str:
    """The OpenRouter key for one more answer, "" when the agent may not answer now: the daily
    cap reached or no key (it pauses itself and its row says why). One guard for channel answers
    and private conversations."""
    cap = int(getattr(svc.settings, "agents_daily_calls", 200) or 0)
    if cap and ba.calls_today(svc, agent["pubkey"]) >= cap:
        ba.set_state(svc, agent, False, "cap")
        return ""
    key = ba.key_of(svc, agent)
    if not key:
        ba.set_state(svc, agent, False, "key_refused")
    return key


def answer(svc: Services, relay: Any, agent: dict[str, Any], e: dict[str, Any]) -> bool:
    """👀, typing, one call, its tools, then the 👀 deleted. False when nothing was posted."""
    from . import community, followers, openrouter

    key = spend_key(svc, agent)
    if not key:
        return False
    got = community.member_signer(svc, int(agent["partner_id"]))
    if got is None:
        return False
    _me, sign = got
    group, kind, author = _tag(e, "h"), str(e.get("kind")), e["pubkey"]
    seen = _publish(
        relay, sign, 7, [["e", e["id"]], ["p", author], ["k", kind], ["h", group]], "👀"
    )
    typing = [["h", group], ["expiration", str(int(time.time()) + 6)]]
    if kind == "1111":
        typing.append(["e", _root(e)])
    with contextlib.suppress(Exception):
        _publish(relay, sign, 20100, typing)
    gs = followers._relay(svc)
    lines = context(svc, relay, gs[1] if gs else None, e)
    talk = "\n".join(f"{x['name']}: {x['text']}" for x in lines[:-1])
    asked = lines[-1] if lines else {"name": "Somebody", "text": _plain(e)}
    messages = [
        {"role": "system", "content": instructions(svc, agent)},
        {
            "role": "user",
            "content": (f"The conversation so far:\n{talk}\n\n" if talk else "")
            + f"Answer this message from {asked['name']}:\n{asked['text']}",
        },
    ]
    tools = [TOOL_REPLY, TOOL_REACT] + (PERSONA_TOOLS if agent.get("persona") else [])
    ba.count_call(svc, agent["pubkey"])
    try:
        out = openrouter.chat(
            key,
            agent.get("model") or svc.settings.agents_model,
            messages,
            tools,
            int(getattr(svc.settings, "agents_max_tokens", 800) or 800),
        )
    except openrouter.Refused as exc:
        ba.set_state(svc, agent, False, exc.code)
        log.info("agents: pass %s paused (%s)", agent.get("pass_id"), exc.code)
        return False
    except openrouter.Unreachable as exc:
        log.warning("agents: OpenRouter did not answer: %s", exc)
        return False
    calls = out["calls"][:TOOL_CALLS]
    if not calls and out["text"].strip():
        calls = [{"name": "reply", "args": {"text": out["text"]}}]
    posted = False
    for call in calls:
        try:
            posted |= tool(svc, relay, sign, agent, e, call["name"], call["args"])
        except Exception as exc:  # noqa: BLE001 — the next tool
            log.warning("agents: tool %s failed: %s", call.get("name"), type(exc).__name__)
    with contextlib.suppress(Exception):
        _publish(relay, sign, 5, [["e", seen["id"]], ["k", "7"], ["h", group]])
    return posted


def tool(
    svc: Services,
    relay: Any,
    sign: Any,
    agent: dict[str, Any],
    e: dict[str, Any],
    name: str,
    args: dict[str, Any],
) -> bool:
    group, author = _tag(e, "h"), e["pubkey"]
    if name == "reply":
        text = str(args.get("text") or "").strip()[:4000]
        if not text:
            return False
        root, root_kind, root_by = e["id"], str(e.get("kind")), author
        if e.get("kind") == 1111 and _tag(e, "E"):
            root, root_kind = _tag(e, "E"), _tag(e, "K") or "9"
            root_by = _tag(e, "P") or author
        tags = [
            ["h", group],
            ["E", root, "", root_by],
            ["K", root_kind],
            ["P", root_by],
            ["e", e["id"], "", author],
            ["k", str(e.get("kind"))],
            ["p", author],
        ]
        _publish(relay, sign, 1111, tags, text)
        _remember_thread(svc, agent["pubkey"], root)
        return True
    if name == "react":
        emoji = str(args.get("emoji") or "").strip()[:8]
        if not emoji:
            return False
        tags = [["e", e["id"]], ["p", author], ["k", str(e.get("kind"))], ["h", group]]
        _publish(relay, sign, 7, tags, emoji)
        return True
    if agent.get("persona") and name == "report_issue":
        title = " ".join(str(args.get("title") or "").split())[:120]
        text = str(args.get("text") or "").strip()[:4000]
        if not title:
            return False
        # a root message in the issues channel: the page's title is its bold first line
        _publish(relay, sign, 9, [["h", issues_channel(svc)]], f"**{title}**\n\n{text}".strip())
        return True
    if agent.get("persona") and name in ("rsvp", "apply", "answer_cohost"):
        return persona_tool(svc, agent, name, args)
    return False


def persona_tool(svc: Services, agent: dict[str, Any], name: str, args: dict[str, Any]) -> bool:
    """What a persona does as a member would, through the server's own functions."""
    from . import cohost, events
    from .holder_invites import ApiError

    link = str(args.get("event") or "").strip().rstrip("/").rsplit("/", 1)[-1][:80]
    ev, _moved = events.resolve(svc, link)
    if ev is None:
        return False
    me = agent["pubkey"]
    try:
        if name == "rsvp":
            if args.get("answer") != "going":
                return False  # maybe / no: a NIP-52 RSVP the server doesn't write (contract §4)
            events.join(svc, ev, me, {})
        elif name == "apply":
            data = {"answer": str(args.get("answer") or "")[:1000]}
            if args.get("ticket"):
                data["ticket"] = str(args["ticket"])[:80]
            events.apply(svc, ev, me, data)
        else:
            cohost.answer(svc, ev, me, {"accept": bool(args.get("accept"))})
    except ApiError as exc:
        log.info("agents: a persona's %s was refused: %s", name, exc.error)
        return False
    return True


@contextlib.asynccontextmanager
async def running(app: FastAPI):
    async def loop() -> None:
        while True:
            every = int(getattr(app.state.services.settings, "agents_poll_seconds", 15) or 0)
            await asyncio.sleep(max(every, 5) if every else 60)
            if every <= 0:
                continue
            try:
                await run_in_threadpool(run_once, app.state.services)
            except Exception as exc:  # noqa: BLE001
                log.warning("agents: a round failed: %r", exc)

    task = asyncio.create_task(loop())
    try:
        yield
    finally:
        task.cancel()


__all__ = ["run_once", "running", "for_agent", "answer"]
