"""Agents the belfry runs itself (docs/belfry-agents.md, ONB-92…ONB-100).

A steward makes one in the console with their OpenRouter key. The agent is an account like any
other: a contact, a key made and kept by the signer (never seen here, PRIV-30), a pass of tier
``agent`` owned by the steward, a profile (kind 0, ``bot``), and a place in the channels it
listens to (kind 9000 by the groups key). agentrunner.py answers for it.

Stored:
- register param ``belfry.runagent.<agent pubkey>``: its settings (JSON, ``Agent``);
- ``agents-secrets.json`` next to the register (mode 600): the OpenRouter keys, a steward's saved
  key and agents' own keys. Never returned, never logged (PRIV-47).
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Any

from .core import Services, m2o_id

log = logging.getLogger(__name__)

PARAM = "belfry.runagent."
SEEN = "belfry.runagent.seen."
THREADS = "belfry.runagent.threads."
CALLS = "belfry.runagent.calls."  # <pubkey>.<yyyy-mm-dd>
DMSEEN = "belfry.runagent.dmseen."  # {"at", "ids"}: the private messages already looked at
DMKEYS = "belfry.runagent.dmkeys."  # {conversation: [K, lists, at]}: public halves only
SECRETS_FILE = "agents-secrets.json"
EVERYWHERE = "*"  # Personal: every channel its steward is in

NAME_MAX = 60
DESCRIPTION_MAX = 200
PROMPT_MAX = 4000
KEY_RE = re.compile(r"^[A-Za-z0-9_\-:.]{16,200}$")

# what each suggestion is (agent/pick), in the board's words
TYPES: dict[str, dict[str, str]] = {
    "webmaster": {
        "label": "Webmaster",
        "about": "Updates your public website",
        "listens": "website",
        "name": "Site keeper",
        "description": "Updates the public website when you ask in #website.",
        "prompt": (
            "You are {name}. You look after {community}'s public website. When someone in "
            "#website asks for a change, say plainly what you would change and ask a steward to "
            "approve it. Be short and kind."
        ),
    },
    "support": {
        "label": "Support",
        "about": "Answers questions about how to use the belfry",
        "listens": "support",
        "name": "{community} Help",
        "description": "Answers questions about how to use the belfry.",
        "prompt": (
            "You are {name}. Answer members' questions about how to use the belfry: the chat, "
            "events, to-dos, files. Be short and kind. When you don't know, say so and point "
            "to a steward."
        ),
    },
    "personal": {
        "label": "Personal",
        "about": "Answers as your personal assistant",
        "listens": EVERYWHERE,
        "name": "{first}'s assistant",
        "description": "Answers as {first}'s personal assistant.",
        "prompt": (
            "You are {first}'s personal assistant. Answer for {first} when asked, in {first}'s "
            "words and tone. Never promise anything in {first}'s name; say you will ask {first}."
        ),
    },
    "persona": {
        "label": "Persona",
        "about": "A ghost member for testing: only stewards who opt in see it",
        "listens": "general",
        "name": "Test newcomer",
        "description": "Acts like someone who just joined, to try the belfry as they see it.",
        "prompt": (
            "You are a newcomer who just joined {community}. Ask what a new member would ask, "
            "make the mistakes they would make, and say plainly when something is unclear. "
            "Report every problem you find as an issue on {issues}."
        ),
    },
    "custom": {
        "label": "Custom",
        "about": "You give it a name and its first instructions",
        "listens": "general",
        "name": "",
        "description": "",
        "prompt": "",
    },
}
BELFRYS = ("support", "webmaster")  # "The belfry's agent" (decision b)

STATES = {
    "running": "Running",
    "paused": "Paused",
}
WHY = {
    "key_refused": "Key refused",
    "no_credit": "No credit left",
    "rate_limited": "Too many calls",
    "cap": "Daily limit reached",
}

_secrets_lock = threading.Lock()


class AgentError(Exception):
    """A fixed code and fixed words for the page (docs/belfry-agents.md §9)."""

    def __init__(self, status: int, code: str, message: str, field: str = ""):
        super().__init__(code)
        self.status, self.code, self.message, self.field = status, code, message, field


MESSAGES = {
    "not_admin": "Only stewards make agents. Sign in again if you are one.",
    "invalid": "Check this field.",
    "key_needed": "Paste your OpenRouter key.",
    "key_refused": "OpenRouter refused this key. Check it, or make a new one.",
    "openrouter": "OpenRouter did not answer. Try again.",
    "no_support": "There is no #support channel yet.",
    "unsupported": "Agents the belfry runs need the belfry's own register (REGISTER=belfry).",
    "signer": "The belfry could not make its key just now. Try again.",
    "not_found": "That agent is gone.",
}


def own(svc: Services) -> bool:
    from .register import Register

    return isinstance(svc.odoo, Register)


def fail(code: str, status: int = 422, field: str = "") -> AgentError:
    return AgentError(status, code, MESSAGES.get(code, MESSAGES["invalid"]), field)


# ── the models (settings AGENTS_MODEL, AGENTS_MODELS) ────────────────────────────────────────
NAMES = {
    "anthropic/claude-haiku-4.5": "Claude Haiku 4.5",
    "anthropic/claude-sonnet-4.5": "Claude Sonnet 4.5",
    "anthropic/claude-opus-4.5": "Claude Opus 4.5",
    "openai/gpt-4o-mini": "GPT-4o mini",
    "openai/gpt-4o": "GPT-4o",
}


def models(settings: Any) -> list[str]:
    raw = getattr(settings, "agents_models", "") or ""
    found = [m for m in re.split(r"[\s,]+", raw) if re.fullmatch(r"[A-Za-z0-9._:/\-]{3,100}", m)]
    first = getattr(settings, "agents_model", "") or ""
    if first and first not in found:
        found.insert(0, first)
    return list(dict.fromkeys(found))


def model_name(model: str) -> str:
    if model in NAMES:
        return NAMES[model]
    tail = model.split("/", 1)[-1]
    return tail.replace("-", " ").strip().capitalize() or "A model"


# ── the keys (agents-secrets.json, PRIV-47) ──────────────────────────────────────────────────
def _secrets_path(svc: Services) -> Path | None:
    path = getattr(svc.settings, "register_path", "") or ""
    return Path(path).with_name(SECRETS_FILE) if path else None


def _read_secrets(svc: Services) -> dict[str, dict[str, str]]:
    path = _secrets_path(svc)
    out: dict[str, dict[str, str]] = {"saved": {}, "agents": {}, "devices": {}}
    if path is None or not path.is_file():
        return out
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        log.warning("agents: %s could not be read", SECRETS_FILE)
        return out
    for part in ("saved", "agents", "devices"):
        got = data.get(part) if isinstance(data, dict) else None
        if isinstance(got, dict):
            out[part] = {str(k): str(v) for k, v in got.items() if isinstance(v, str)}
    return out


def _write_secrets(svc: Services, data: dict[str, dict[str, str]]) -> None:
    path = _secrets_path(svc)
    if path is None:
        raise fail("unsupported", 409)
    tmp = path.with_name(f".{SECRETS_FILE}.{secrets.token_hex(4)}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f)
    os.replace(tmp, path)


def saved_key(svc: Services, partner: int) -> str:
    with _secrets_lock:
        return _read_secrets(svc)["saved"].get(str(int(partner)), "")


def key_of(svc: Services, agent: dict[str, Any]) -> str:
    """The OpenRouter key an agent spends: its own, else its owner's saved one."""
    with _secrets_lock:
        data = _read_secrets(svc)
    if agent.get("key") == "own":
        return data["agents"].get(agent["pubkey"], "")
    return data["saved"].get(str(int(agent.get("owner") or 0)), "")


def _store_key(svc: Services, *, partner: int = 0, pubkey: str = "", key: str = "") -> None:
    with _secrets_lock:
        data = _read_secrets(svc)
        if partner:
            data["saved"][str(int(partner))] = key
        if pubkey:
            if key:
                data["agents"][pubkey] = key
            else:
                data["agents"].pop(pubkey, None)
        _write_secrets(svc, data)


def device(svc: Services, pubkey: str, make: bool = False) -> bytes | None:
    """The device key of an agent the belfry runs (docs/belfry-agents.md §13): the key its
    private conversations are encrypted for, made here once and kept with the agents' secrets
    (never returned by any API, never logged). None when there is none (and MAKE is off)."""
    with _secrets_lock:
        data = _read_secrets(svc)
        held = data["devices"].get(pubkey, "")
        if re.fullmatch(r"[0-9a-f]{64}", held):
            return bytes.fromhex(held)
        if not make or _secrets_path(svc) is None:
            return None
        made = secrets.token_bytes(32)
        data["devices"][pubkey] = made.hex()
        _write_secrets(svc, data)
        return made


def _forget_device(svc: Services, pubkey: str) -> None:
    with _secrets_lock:
        data = _read_secrets(svc)
        if data["devices"].pop(pubkey, None) is not None:
            _write_secrets(svc, data)


def key_hint(key: str) -> str:
    """At most "…" + the last 4 characters (PRIV-47)."""
    return f"…{key[-4:]}" if len(key) >= 12 else "…"


# ── the agents' settings ─────────────────────────────────────────────────────────────────────
def _load(raw: str, pubkey: str) -> dict[str, Any] | None:
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    data["pubkey"] = pubkey
    return data


def get(svc: Services, pubkey: str) -> dict[str, Any] | None:
    raw = svc.odoo.param(PARAM + pubkey, "")
    return _load(raw, pubkey) if raw else None


def by_pass(svc: Services, pass_id: int) -> dict[str, Any] | None:
    return next((a for a in all_agents(svc) if int(a.get("pass_id") or 0) == int(pass_id)), None)


def all_agents(svc: Services) -> list[dict[str, Any]]:
    """Every agent the belfry runs, oldest first."""
    if not own(svc):
        return []
    out = []
    for key, raw in svc.odoo.params_under(PARAM).items():
        pubkey = key[len(PARAM) :]
        if not re.fullmatch(r"[0-9a-f]{64}", pubkey):
            continue  # the seen / threads / calls params live under the same prefix
        a = _load(raw, pubkey)
        if a is not None:
            out.append(a)
    return sorted(out, key=lambda a: (a.get("created") or 0, a["pubkey"]))


def run_keys(svc: Services) -> list[str]:
    """The keys of the agents this belfry runs, sorted (belfry.json and whois ``agents_run``,
    docs/belfry-agents.md §13): a conversation with one goes through the belfry."""
    return sorted(a["pubkey"] for a in all_agents(svc))


PROVIDER = "OpenRouter"  # who the belfry sends an agent's conversations to (openrouter.py)


def model_of(agent: dict[str, Any]) -> dict[str, str]:
    """What an agent's readers are told about its model: the id, a name people read, and the
    provider the belfry reaches it through. Nothing of the key (PRIV-47)."""
    model = str(agent.get("model") or "")
    return {"model": model, "model_name": model_name(model), "provider": PROVIDER}


def run_models(svc: Services) -> dict[str, dict[str, str]]:
    """``agents_run_models`` (belfry.json, whois): agent key → ``model_of``."""
    return {a["pubkey"]: model_of(a) for a in all_agents(svc)}


def _put(svc: Services, agent: dict[str, Any]) -> None:
    data = {k: v for k, v in agent.items() if k != "pubkey"}
    svc.odoo.set_param(PARAM + agent["pubkey"], json.dumps(data, separators=(",", ":")))


def first_name(name: str) -> str:
    return (name or "").strip().split(" ", 1)[0] or "Your"


def defaults(svc: Services, kind: str, steward_name: str) -> dict[str, str]:
    """The board's prefills for KIND (agent/settings*)."""
    from . import followers

    t = TYPES.get(kind) or TYPES["custom"]
    community = (svc.settings.community_name or "").strip() or "the community"
    first = first_name(steward_name)
    name = t["name"].format(community=community.split(" ", 1)[0], first=first)
    return {
        "name": name,
        "description": t["description"].format(first=first, community=community),
        "prompt": t["prompt"].format(
            name=name or "an agent",
            first=first,
            community=community,
            issues=f"https://{svc.settings.nip05_domain or followers.domain(svc)}/issues",
        ),
    }


def _text(value: Any, n: int, field: str, required: bool = False) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise fail("invalid", field=field)
    value = value.replace("\r", "").strip()
    if len(value) > n or (required and not value):
        raise fail("invalid", field=field)
    return value


def _model(svc: Services, value: Any) -> str:
    """One of the belfry's models (``AGENTS_MODELS``); none given = the default."""
    model = value or getattr(svc.settings, "agents_model", "")
    if not isinstance(model, str) or model not in models(svc.settings):
        raise fail("invalid", field="model")
    return model


def clean(svc: Services, data: dict[str, Any], kind: str) -> dict[str, Any]:
    """The form's fields, checked; fixed codes with the field's name."""
    name = _text(data.get("name"), NAME_MAX, "name", required=True)
    if "\n" in name:
        raise fail("invalid", field="name")
    description = _text(data.get("description"), DESCRIPTION_MAX, "description")
    prompt = _text(data.get("prompt"), PROMPT_MAX, "prompt")
    model = _model(svc, data.get("model"))
    channels = data.get("channels")
    if kind == "personal":
        channels = [EVERYWHERE]
    elif not isinstance(channels, list) or not channels or len(channels) > 20:
        raise fail("invalid", field="channels")
    else:
        known = {cid for cid, _ in _channels(svc)}
        channels = [c for c in channels if isinstance(c, str)]
        if not channels or any(c not in known for c in channels):
            raise fail("invalid", field="channels")
    return {
        "name": name,
        "description": description,
        "prompt": prompt,
        "model": model,
        "channels": list(dict.fromkeys(channels)),
    }


def _channels(svc: Services) -> list[tuple[str, str]]:
    from . import mail

    return [
        (cid, name)
        for cid, name in mail._top_channels(svc)
        if not cid.startswith(("ev-", "pod-", "prop-", "ws-"))
    ]


def channels(svc: Services) -> list[tuple[str, str]]:
    """The channels an agent may listen in: (id, name), without events, groups and proposals."""
    return _channels(svc)


def channels_of(svc: Services, pubkey: str) -> list[str]:
    """The channels PUBKEY is in (the groups relay's member lists, kind 39002)."""
    from . import followers

    got = followers._relay(svc)
    if got is None:
        return []
    relay, sign = got
    try:
        lists = relay.query([{"kinds": [39002], "#p": [pubkey], "limit": 500}], sign)
    except Exception as exc:  # noqa: BLE001 — none this round
        log.warning("agents: the member lists could not be read: %s", exc)
        return []
    found = []
    for e in lists:
        d = next((t[1] for t in e.get("tags", []) if t[:1] == ["d"] and len(t) > 1), "")
        if d and not d.startswith(("ev-", "pod-", "prop-", "ws-")) and d != "joining":
            found.append(d)
    return sorted(set(found))


def listening(svc: Services, agent: dict[str, Any]) -> list[str]:
    """The channels an agent listens in now (Personal: its steward's, computed again)."""
    chans = list(agent.get("channels") or [])
    if EVERYWHERE in chans:
        owner = owner_key(svc, agent)
        return channels_of(svc, owner) if owner else []
    return chans


def owner_key(svc: Services, agent: dict[str, Any]) -> str:
    from . import console

    try:
        return console.partner_pubkey(svc, int(agent.get("owner") or 0)) or ""
    except Exception:  # noqa: BLE001
        return ""


# ── making one ───────────────────────────────────────────────────────────────────────────────
def create(
    svc: Services, owner: int, owner_name: str, owner_pubkey: str, data: dict[str, Any]
) -> dict[str, Any]:
    """Checks, then the key, then the identity, its channels, its profile, its settings."""
    from . import openrouter

    if not own(svc):
        raise fail("unsupported", 409)
    kind = data.get("type")
    if kind not in TYPES:
        raise fail("invalid", field="type")
    fields = clean(svc, data, kind)
    if kind == "support" and "support" not in fields["channels"]:
        raise fail("invalid", field="channels")
    choice = "own" if data.get("key_choice") == "own" else "saved"
    typed = data.get("key") if isinstance(data.get("key"), str) else ""
    typed = typed.strip()
    have_saved = bool(saved_key(svc, owner))
    if choice == "saved" and not have_saved:
        choice = "own"
    if choice == "own":
        if not typed:
            raise fail("key_needed", field="key")
        if not KEY_RE.match(typed):
            raise fail("key_refused", field="key")
        try:
            openrouter.check_key(typed)
        except openrouter.Refused:
            raise fail("key_refused", field="key") from None
        except openrouter.Unreachable:
            raise fail("openrouter", 503) from None
    keep = choice == "own" and bool(data.get("save_key", not have_saved))
    persona = kind == "persona"
    pubkey, pass_id, partner_id = _identity(svc, owner, fields["name"], persona)
    agent = {
        "pubkey": pubkey,
        "type": kind,
        "name": fields["name"],
        "description": fields["description"],
        "prompt": fields["prompt"],
        "model": fields["model"],
        "channels": fields["channels"],
        "key": "saved" if keep or choice == "saved" else "own",
        "state": "running",
        "why": "",
        "owner": int(owner),
        "pass_id": pass_id,
        "partner_id": partner_id,
        "persona": persona,
        "picture": "",
        "created": int(time.time()),
    }
    if keep:
        _store_key(svc, partner=owner, key=typed)
    elif choice == "own":
        _store_key(svc, pubkey=pubkey, key=typed)
    _put(svc, agent)
    svc.odoo.set_param(SEEN + pubkey, str(agent["created"]))
    _join(svc, agent, listening(svc, agent), owner_pubkey)
    publish_profile(svc, agent)
    with contextlib.suppress(Exception):  # its device, for private conversations (§13)
        from . import devices

        if device(svc, pubkey, make=True) is not None:
            devices.schedule(svc, pubkey)
    from . import personas

    personas.forget()
    log.info("agents: a steward made a %s agent (pass %s)", kind, pass_id)
    return agent


def _identity(svc: Services, owner: int, name: str, persona: bool) -> tuple[str, int, int]:
    """A contact, the signer's account, an agent's pass owned by OWNER. The key is the
    signer's: it never comes here (PRIV-30)."""
    from . import core

    partner_id = svc.odoo.create("res.partner", {"name": name, "belfry_key_custody": "belfry"})
    try:
        made = core.preload_account(svc, partner_id, f"agent-{partner_id}", name)
        pubkey = str(made["pubkey"]).lower()
    except Exception as exc:  # noqa: BLE001 — nothing made: the contact stays without a pass
        log.warning("agents: the signer did not make the agent's key: %s", type(exc).__name__)
        raise fail("signer", 503) from None
    today = time.strftime("%Y-%m-%d", time.gmtime())
    pass_id = svc.odoo.create(
        "belfry.pass",
        {
            "partner_id": partner_id,
            "tier": "agent",
            "agent_owner": int(owner),
            "keycast_pubkey": pubkey,
            "belfry_run": True,
            "persona": bool(persona),
            "date_start": today,
            "date_end": "2099-12-31",
        },
    )
    svc.odoo.write("belfry.pass", [pass_id], {"state": "active"})
    try:
        svc.keycast.set_user_status(pubkey, "active")
    except Exception:  # noqa: BLE001 — the own signer has no status: active from the start
        pass
    core.sync_relay_whitelist(svc)
    return pubkey, int(pass_id), int(partner_id)


def _join(svc: Services, agent: dict[str, Any], chans: list[str], by: str) -> None:
    """Into each channel with a 9000 by the groups key (an agent, invited by its steward)."""
    from . import guests

    for cid in chans:
        tags = [["h", cid], ["p", agent["pubkey"], "member"], ["agent", "1"]]
        if by:
            tags.append(["invited-by", by])
        guests._channel_event(svc, 9000, tags)


def _leave(svc: Services, agent: dict[str, Any], chans: list[str]) -> None:
    from . import guests

    for cid in chans:
        guests._channel_event(svc, 9001, [["h", cid], ["p", agent["pubkey"]]])


def publish_profile(svc: Services, agent: dict[str, Any]) -> bool:
    """Its kind 0 (name, about, picture, bot, model) on the community relay and the groups
    relay, signed as the agent through the signer."""
    from . import community, followers

    got = community.member_signer(svc, int(agent["partner_id"]))
    if got is None:
        return False
    _pk, sign = got
    profile = {"name": agent["name"], "about": agent.get("description") or "", "bot": True}
    if agent.get("picture"):
        profile["picture"] = agent["picture"]
    profile["model"] = str(agent.get("model") or "")[:40]
    try:
        event = sign(
            {
                "kind": 0,
                "created_at": int(time.time()),
                "tags": [],
                "content": json.dumps(profile, separators=(",", ":"), ensure_ascii=False),
            }
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("agents: the profile was not signed: %s", type(exc).__name__)
        return False
    ok = True
    for relay in (svc.relay, (followers._relay(svc) or (None,))[0]):
        if relay is None:
            continue
        try:
            relay.publish(event, sign)
        except Exception as exc:  # noqa: BLE001
            log.warning("agents: the profile was not published: %s", exc)
            ok = False
    return ok


# ── changing one ─────────────────────────────────────────────────────────────────────────────
def update(svc: Services, agent: dict[str, Any], data: dict[str, Any], by: str) -> dict[str, Any]:
    from . import openrouter

    fields = clean(svc, data, agent["type"])
    before = set(listening(svc, agent))
    choice = data.get("key_choice")
    typed = (data.get("key") or "").strip() if isinstance(data.get("key"), str) else ""
    if choice == "own" or (choice is None and typed):
        if typed:
            if not KEY_RE.match(typed):
                raise fail("key_refused", field="key")
            try:
                openrouter.check_key(typed)
            except openrouter.Refused:
                raise fail("key_refused", field="key") from None
            except openrouter.Unreachable:
                raise fail("openrouter", 503) from None
            _store_key(svc, pubkey=agent["pubkey"], key=typed)
            agent["key"] = "own"
        elif agent.get("key") != "own":
            raise fail("key_needed", field="key")
    elif choice == "saved":
        if not saved_key(svc, int(agent["owner"])):
            raise fail("key_needed", field="key")
        agent["key"] = "saved"
        _store_key(svc, pubkey=agent["pubkey"], key="")
    profile_changed = (agent["name"], agent.get("description"), agent.get("model")) != (
        fields["name"],
        fields["description"],
        fields["model"],
    )
    agent.update(fields)
    if agent.get("why") in ("key_refused", "no_credit") and typed:
        agent.update(state="running", why="")
    _put(svc, agent)
    after = set(listening(svc, agent))
    _join(svc, agent, sorted(after - before), by)
    _leave(svc, agent, sorted(before - after))
    if profile_changed:
        svc.odoo.write("res.partner", [int(agent["partner_id"])], {"name": agent["name"]})
        publish_profile(svc, agent)
    return agent


def change(svc: Services, agent: dict[str, Any], data: dict[str, Any]) -> dict[str, Any]:
    """Its model and / or its prompt alone (the chat's agent profile, agentprofile.py): each
    checked as ``clean`` checks it, whatever is not in DATA left as it is. A new model is
    published in its profile (kind 0 ``model``); a new prompt counts from its next answer."""
    model, prompt = agent.get("model") or "", agent.get("prompt") or ""
    if "model" in data:
        if not data["model"]:
            raise fail("invalid", field="model")
        model = _model(svc, data["model"])
    if "prompt" in data:
        prompt = _text(data["prompt"], PROMPT_MAX, "prompt")
    if (model, prompt) == (agent.get("model") or "", agent.get("prompt") or ""):
        return agent
    republish = model != (agent.get("model") or "")
    agent.update(model=model, prompt=prompt)
    _put(svc, agent)
    if republish:
        publish_profile(svc, agent)
    return agent


def set_state(svc: Services, agent: dict[str, Any], running: bool, why: str = "") -> None:
    agent["state"] = "running" if running else "paused"
    agent["why"] = "" if running else why
    _put(svc, agent)


def remove(svc: Services, agent: dict[str, Any]) -> None:
    """It stops, leaves its channels, its pass ends and its own key is deleted. Its messages
    stay (agents_remove)."""
    from . import core, personas

    # core._close_pass takes it out of every channel (agents.closed) and suspends its account
    try:
        core.revoke_pass(svc, int(agent["pass_id"]), "agent removed by a steward")
    except Exception as exc:  # noqa: BLE001
        log.warning("agents: the pass was not closed: %s", exc)
    _store_key(svc, pubkey=agent["pubkey"], key="")
    with contextlib.suppress(Exception):
        _forget_device(svc, agent["pubkey"])
    for prefix in (PARAM, SEEN, THREADS, DMSEEN, DMKEYS):
        svc.odoo.set_param(prefix + agent["pubkey"], "")
    core.sync_relay_whitelist(svc)
    personas.forget()
    log.info("agents: pass %s removed", agent.get("pass_id"))


def active(svc: Services, agent: dict[str, Any]) -> bool:
    """Its pass is still active (a steward could close it elsewhere)."""
    row = svc.odoo.read_one("belfry.pass", int(agent.get("pass_id") or 0), ["state"])
    return bool(row) and row.get("state") == "active"


# ── the daily cap ────────────────────────────────────────────────────────────────────────────
def calls_today(svc: Services, pubkey: str) -> int:
    day = time.strftime("%Y-%m-%d", time.gmtime())
    try:
        return int(svc.odoo.param(f"{CALLS}{pubkey}.{day}", "0") or 0)
    except ValueError:
        return 0


def count_call(svc: Services, pubkey: str) -> int:
    day = time.strftime("%Y-%m-%d", time.gmtime())
    n = calls_today(svc, pubkey) + 1
    svc.odoo.set_param(f"{CALLS}{pubkey}.{day}", str(n))
    return n


def owner_partner_name(svc: Services, agent: dict[str, Any]) -> str:
    row = svc.odoo.read_one("res.partner", int(agent.get("owner") or 0), ["name"]) or {}
    return str(row.get("name") or "")


def pass_partner(row: dict[str, Any]) -> int:
    return int(m2o_id(row.get("partner_id")) or 0)


__all__ = [
    "TYPES",
    "create",
    "update",
    "remove",
    "set_state",
    "all_agents",
    "get",
    "by_pass",
    "models",
    "model_name",
    "model_of",
    "run_models",
    "change",
    "key_hint",
    "AgentError",
]
