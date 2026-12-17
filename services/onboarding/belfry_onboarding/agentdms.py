"""Private conversations with the agents the belfry runs (docs/belfry-agents.md §13,
docs/encrypted.md §31).

An agent the belfry runs is an ordinary person of a format-3 conversation. Its identity key
stays in the signer and has no part in encryption (docs/encrypted.md §2); its **device** is a
key the runner holds (``belfryagents.device``, kept with the agents' secrets), listed on the
agent's 8570 list like any device (``devices.entries_for``). Nothing here is a new kind, tag
or format: 8571 envelopes, 8572 copies, 28572 typing and 8576 receipts as an app writes them.

Each round of the runner, per running agent:

1. The 8572s addressed to the agent (``["p", agent]``) since its mark, read on the community
   relay **as the belfry key**: the relay serves the private kinds only to the AUTHed ``p``
   account or to its configured ``readers``, and the belfry key is one (infra/relay). The
   belfry key reads the events; only the agent's device key opens them.
2. Each is opened with the device key and judged as an app judges it (``enc.open_for``). Kept:
   a kind 14 from a **member** (never a guest, never an agent), in a conversation of exactly
   the two of them. A persona answers only belfry stewards.
3. One answer per person per round, to their newest message: the daily cap and the OpenRouter
   key as for a channel answer; a receipt (delivered + read) and a typing event every 4 s
   while the model works, both only with a key the agent already made for the current lists;
   the last messages of the conversation as context; the reply as a kind 14 (in the thread
   of the message when it has one), one copy for the person and one for the agent itself.

Never logged: a message's text, a key, a secret.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from typing import Any

from . import belfryagents as ba
from . import enc
from .core import Services
from .sealed import is_key, pubkey_of

log = logging.getLogger(__name__)

CONTEXT = 30  # messages of the conversation the model sees
PAGE = 300  # the community relay's cap on one answer
WAIT = 900  # how long a message whose key or lists aren't there yet is tried again
TYPING_EVERY = 4.0
RECEIPT_GAP = 10.0  # docs/receipts.md §3: at most one receipt per conversation per 10 s
KEYS_KEPT = 200

_last_receipt: dict[tuple[str, str], float] = {}


class Held(RuntimeError):
    """Nothing can be sent now (a list missing, a fork, the agent's device not listed yet)."""


# ── whether, and the agent's device ──────────────────────────────────────────────────────────
def on(svc: Services) -> bool:
    """Private conversations need format 3, device lists, the belfry key and its relay."""
    from . import devices

    return bool(
        enc.format3(svc)
        and devices.enabled(svc)
        and svc.relay is not None
        and enc.belfry_secret(svc) is not None
    )


def _reader(svc: Services):
    """Signs the relay's AUTH as the belfry key: a reader of the private kinds."""
    secret = enc.belfry_secret(svc)
    assert secret is not None
    return enc._as(secret)


def ready(svc: Services, agent: dict[str, Any]) -> bytes | None:
    """The agent's device key once its list names it; the list is brought up to date when it
    doesn't yet (an agent made before private conversations, a new one). None: not this round."""
    from . import devices

    me = agent["pubkey"]
    dev = ba.device(svc, me, make=True)
    if dev is None:
        return None
    latest = devices.store(svc).latest(me)
    if latest is not None and (pubkey_of(dev),) in [tuple(d) for d in latest["devices"]]:
        return dev
    if devices.refresh(svc, me) not in ("published", "same"):
        return None
    return dev


# ── the marks ────────────────────────────────────────────────────────────────────────────────
def _mark(svc: Services, me: str) -> dict[str, Any]:
    raw = svc.odoo.param(ba.DMSEEN + me, "")
    try:
        got = json.loads(raw) if raw else None
    except ValueError:
        got = None
    if isinstance(got, dict) and isinstance(got.get("at"), int):
        ids = got.get("ids")
        return {"at": got["at"], "ids": [i for i in ids if isinstance(i, str)] if ids else []}
    # the first look: from now on, never the past
    fresh = {"at": int(time.time()), "ids": []}
    svc.odoo.set_param(ba.DMSEEN + me, json.dumps(fresh))
    return fresh


def _kept_keys(svc: Services, me: str) -> dict[str, list[Any]]:
    try:
        got = json.loads(svc.odoo.param(ba.DMKEYS + me, "") or "{}")
    except ValueError:
        return {}
    return got if isinstance(got, dict) else {}


def _held_key(svc: Services, me: str, conv: str, lists: str) -> str | None:
    """The public half of the key the agent made for this conversation and these lists, while
    it is under 30 days old (docs/encrypted.md §5). Only public halves are kept."""
    got = _kept_keys(svc, me).get(conv)
    if (
        isinstance(got, list)
        and len(got) == 3
        and is_key(got[0])
        and got[1] == lists
        and isinstance(got[2], int)
        and time.time() - got[2] < enc.KEY_AGE
    ):
        return got[0]
    return None


def _keep_key(svc: Services, me: str, conv: str, lists: str, K: str) -> None:
    kept = _kept_keys(svc, me)
    kept.pop(conv, None)
    kept[conv] = [K, lists, int(time.time())]
    for old in list(kept)[:-KEYS_KEPT]:
        del kept[old]
    svc.odoo.set_param(ba.DMKEYS + me, json.dumps(kept, separators=(",", ":")))


# ── sending as the agent ─────────────────────────────────────────────────────────────────────
class Conv:
    """The conversation of the agent ME (device DEV) and OTHER, by the lists read now."""

    def __init__(self, svc: Services, me: str, dev: bytes, other: str):
        try:
            devices = enc.devices_for(svc, [me, other])
        except Exception as exc:  # noqa: BLE001
            raise Held(f"lists not read: {type(exc).__name__}") from exc
        self.svc, self.me, self.dev, self.other = svc, me, dev, other
        self.per: list[tuple[str, str, list[str]]] = []
        for a in sorted({me, other}):
            c = devices(a)
            if not isinstance(c, enc.Chain):
                raise Held("no list")
            if c.fork or c.invalid_above:
                raise Held("fork")
            devs = enc.receivers(enc.current(c))
            if not devs:
                raise Held("no device")
            self.per.append((a, enc.current(c).id, devs))
        mine = next(devs for a, _, devs in self.per if a == me)
        if pubkey_of(dev) not in mine:
            raise Held("the agent's device is not on its list")
        if sum(len(d) for _, _, d in self.per) > enc.MAX_PEOPLE_DEVICES:
            raise Held("too many devices")
        self.id = enc.people_id([me, other])
        self.lists = enc.people_lists([(a, x) for a, x, _ in self.per])
        self.K = _held_key(svc, me, self.id, self.lists)

    def _publish(self, events: list[dict[str, Any]]) -> None:
        sign = _reader(self.svc)
        for e in events:
            self.svc.relay.publish(e, sign)

    def make_key(self) -> None:
        """A new conversation key by the agent's device: one envelope per person, the agent
        included (it opens its own copies with it after a restart). ``k`` is not kept."""
        k, K = enc.new_key()
        named = [(a, x) for a, x, _ in self.per]
        r = enc.key_rumor(pubkey_of(self.dev), k, named, int(time.time()))
        del k
        self._publish(enc.people_envelopes(self.dev, r, [(a, devs) for a, _, devs in self.per]))
        _keep_key(self.svc, self.me, self.id, self.lists, K)
        self.K = K

    def send(self, rumor: dict[str, Any]) -> dict[str, Any]:
        """RUMOR as a message: a key when there is none, then one copy per person (the agent's
        own is silent). The rumor with its id."""
        if self.K is None:
            self.make_key()
        assert self.K
        r = enc.with_id({**rumor, "pubkey": self.me})
        self._publish(enc.people_message(self.dev, r, self.K, [a for a, _, _ in self.per], self.me))
        return r

    def receipt(self, at: int) -> bool:
        """Delivered and read up to AT (docs/receipts.md §3). Never makes a key; at most one
        per conversation per 10 s; a failure is silent."""
        if self.K is None:
            return False
        last = _last_receipt.get((self.me, self.id), 0.0)
        if time.monotonic() - last < RECEIPT_GAP:
            return False
        rumor = {
            "kind": enc.RECEIPT_RUMOR,
            "pubkey": self.me,
            "created_at": int(time.time()),
            "content": "",
            "tags": [["p", self.other], ["delivered", str(at)], ["read", str(at)]],
        }
        try:
            people = [a for a, _, _ in self.per]
            self._publish(enc.people_receipt(self.dev, rumor, self.K, people, self.me))
        except Exception as exc:  # noqa: BLE001
            log.info("agents: a receipt was not sent: %s", type(exc).__name__)
            return False
        if len(_last_receipt) > 5000:
            _last_receipt.clear()
        _last_receipt[(self.me, self.id)] = time.monotonic()
        return True

    def typing(self, stop: bool = False) -> bool:
        """One typing event (docs/typing.md §7), only with a key already held."""
        if self.K is None:
            return False
        rumor = {
            "kind": enc.TYPING_RUMOR,
            "pubkey": self.me,
            "created_at": int(time.time()),
            "content": "",
            "tags": [["p", self.other], *([["status", "stop"]] if stop else [])],
        }
        try:
            self._publish(enc.people_typing(self.dev, rumor, self.K, [self.other], self.me))
        except Exception:  # noqa: BLE001 — best effort, never retried
            return False
        return True


class Typing:
    """Typing every 4 s while the model works; the first one at once."""

    def __init__(self, conv: Conv):
        self.conv = conv
        self._done = threading.Event()
        self._thread: threading.Thread | None = None

    def __enter__(self) -> Typing:
        if self.conv.typing():
            self._thread = threading.Thread(target=self._loop, name="agent-typing", daemon=True)
            self._thread.start()
        return self

    def _loop(self) -> None:
        while not self._done.wait(TYPING_EVERY):
            self.conv.typing()

    def __exit__(self, *exc: Any) -> None:
        self._done.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
            if exc[0] is not None:  # nothing follows: the bubble is taken away
                self.conv.typing(stop=True)


# ── reading ──────────────────────────────────────────────────────────────────────────────────
def _open(svc: Services, me: str, dev: bytes, e: dict[str, Any]) -> dict[str, Any]:
    return enc.open_for(svc, dev, e, account=me, reader=_reader(svc))


def _one_to_one(rumor: dict[str, Any], me: str) -> str | None:
    """The other person of a rumor whose people are exactly the agent and one other."""
    people = {rumor["pubkey"], *enc._values(rumor, "p")}
    if me not in people or len(people) != 2:
        return None
    return next(p for p in people if p != me)


def _root(rumor: dict[str, Any]) -> str | None:
    """The thread a private message sits in (the marked root, docs/one-shape.md)."""
    for t in rumor.get("tags", []):
        if len(t) > 3 and t[0] == "e" and t[3] == "root" and is_key(t[1]):
            return t[1]
    return None


def may_write(svc: Services, agent: dict[str, Any], author: str, kinds: dict[str, str]) -> bool:
    """Members only: never a guest, never an agent. A persona: belfry stewards only."""
    if kinds.get(author) != "member":
        return False
    if agent.get("persona"):
        from . import apps

        try:
            return author in apps.admin_pubkeys(svc)
        except Exception:  # noqa: BLE001
            return False
    return True


def context(svc: Services, me: str, dev: bytes, other: str, upto: dict[str, Any]) -> list[dict]:
    """The last messages of the conversation with OTHER, oldest first, then the rumor UPTO."""
    from . import community

    try:
        found = svc.relay.query([{"kinds": [enc.MSG], "#p": [me], "limit": PAGE}], _reader(svc))
    except Exception:  # noqa: BLE001 — the message alone then
        found = []
    rumors: dict[str, dict[str, Any]] = {}
    for e in found or []:
        try:
            r = _open(svc, me, dev, e)
        except Exception:  # noqa: BLE001 — not ours, refused, or not there yet
            continue
        if r.get("kind") == 14 and _one_to_one(r, me) == other:
            rumors[r["id"]] = r
    rumors.pop(upto["id"], None)
    # the message to answer is always last, whatever the two clocks say
    msgs = sorted(rumors.values(), key=lambda r: (r.get("created_at", 0), r["id"]))
    msgs = [*msgs[-(CONTEXT - 1) :], upto]
    try:
        names = community.names_for(svc, [r["pubkey"] for r in msgs])
    except Exception:  # noqa: BLE001 — "Somebody" then: never a key
        names = {}
    return [
        {"name": names.get(r["pubkey"], community.UNKNOWN), "text": (r.get("content") or "")[:4000]}
        for r in msgs
    ]


# ── a round ──────────────────────────────────────────────────────────────────────────────────
def run_agent(svc: Services, agent: dict[str, Any], kinds: dict[str, str]) -> int:
    """The agent's new private messages; how many it answered."""
    me = agent["pubkey"]
    dev = ready(svc, agent)
    if dev is None:
        return 0
    mark = _mark(svc, me)
    try:
        found = svc.relay.query(
            [{"kinds": [enc.MSG], "#p": [me], "since": mark["at"], "limit": PAGE}], _reader(svc)
        )
    except Exception as exc:  # noqa: BLE001 — the next round
        log.warning("agents: the private messages could not be read: %s", type(exc).__name__)
        return 0
    found = [e for e in found or [] if e.get("id") not in mark["ids"]]
    if not found:
        return 0
    found.sort(key=lambda e: (e.get("created_at", 0), e.get("id", "")))
    newest: dict[str, dict[str, Any]] = {}  # person → their newest message
    at, ids = mark["at"], list(mark["ids"])
    now = int(time.time())
    for e in found:
        t = int(e.get("created_at") or 0)
        try:
            rumor = _open(svc, me, dev, e)
        except enc.Later:
            if now - t < WAIT:  # its key or a list isn't there yet: from here again next round
                if t > at:
                    at, ids = t, []
                break
            rumor = None
        except Exception:  # noqa: BLE001 — not for the agent, or refused
            rumor = None
        if t > at:
            at, ids = t, []
        ids.append(e["id"])
        if rumor is None or rumor["pubkey"] == me or rumor.get("kind") != 14:
            continue
        other = _one_to_one(rumor, me)
        if other is None or other != rumor["pubkey"] or not may_write(svc, agent, other, kinds):
            continue
        if other not in newest or rumor["created_at"] >= newest[other]["created_at"]:
            newest[other] = rumor
    svc.odoo.set_param(ba.DMSEEN + me, json.dumps({"at": at, "ids": ids[-PAGE:]}))
    done = 0
    for other, rumor in newest.items():
        if agent.get("state") != "running":
            break
        try:
            done += 1 if answer(svc, agent, dev, other, rumor) else 0
        except Exception as exc:  # noqa: BLE001 — never stop the others
            log.warning(
                "agents: pass %s did not answer a private message: %s",
                agent.get("pass_id"),
                type(exc).__name__,
            )
    return done


def answer(svc: Services, agent: dict[str, Any], dev: bytes, other: str, rumor: dict) -> bool:
    """Receipt, typing, one call, the reply. False when nothing was sent."""
    from . import agentrunner, openrouter

    key = agentrunner.spend_key(svc, agent)
    if not key:
        return False
    me = agent["pubkey"]
    conv = Conv(svc, me, dev, other)
    told = conv.receipt(int(rumor["created_at"]))
    lines = context(svc, me, dev, other, rumor)
    talk = "\n".join(f"{x['name']}: {x['text']}" for x in lines[:-1])
    asked = lines[-1]
    messages = [
        {
            "role": "system",
            "content": agentrunner.instructions(svc, agent)
            + "\n\nThis is a private conversation between you and one member.",
        },
        {
            "role": "user",
            "content": (f"The conversation so far:\n{talk}\n\n" if talk else "")
            + f"Answer this message from {asked['name']}:\n{asked['text']}",
        },
    ]
    ba.count_call(svc, me)
    with Typing(conv):
        try:
            out = openrouter.chat(
                key,
                agent.get("model") or svc.settings.agents_model,
                messages,
                [agentrunner.TOOL_REPLY, agentrunner.TOOL_REACT],
                int(getattr(svc.settings, "agents_max_tokens", 800) or 800),
            )
        except openrouter.Refused as exc:
            ba.set_state(svc, agent, False, exc.code)
            log.info("agents: pass %s paused (%s)", agent.get("pass_id"), exc.code)
            conv.typing(stop=True)
            return False
        except openrouter.Unreachable as exc:
            log.warning("agents: OpenRouter did not answer: %s", exc)
            conv.typing(stop=True)
            return False
    calls = out["calls"][: agentrunner.TOOL_CALLS]
    if not calls and out["text"].strip():
        calls = [{"name": "reply", "args": {"text": out["text"]}}]
    # the lists as they are now, for what is sent (docs/encrypted.md §18)
    conv = Conv(svc, me, dev, other)
    posted = False
    for call in calls:
        try:
            posted |= _tool(conv, rumor, call["name"], call["args"])
        except Exception as exc:  # noqa: BLE001 — the next tool
            log.warning("agents: tool %s failed: %s", call.get("name"), type(exc).__name__)
    if not told:  # the first exchange: the key exists only now
        conv.receipt(int(rumor["created_at"]))
    return posted


def _tool(conv: Conv, rumor: dict[str, Any], name: str, args: dict[str, Any]) -> bool:
    now = int(time.time())
    if name == "reply":
        text = str(args.get("text") or "").strip()[:4000]
        if not text:
            return False
        root = _root(rumor)
        tags = [["p", conv.other], *([["e", root, "", "root"]] if root else [])]
        conv.send({"kind": 14, "created_at": now, "content": text, "tags": tags})
        return True
    if name == "react":
        emoji = str(args.get("emoji") or "").strip()[:8]
        if not emoji:
            return False
        tags = [
            ["e", rumor["id"], "", rumor["pubkey"]],
            ["p", rumor["pubkey"]],
            ["k", str(rumor.get("kind"))],
        ]
        conv.send({"kind": 7, "created_at": now, "content": emoji, "tags": tags})
        return True
    return False


def forget() -> None:
    """Tests: the receipt pacing forgotten."""
    _last_receipt.clear()


__all__ = ["on", "run_agent", "answer", "may_write", "Conv"]
