"""Tests described in words, and the agents that run them (SRV-97, docs/tests.md §8).

A steward adds a test in the console: a name, what should happen in plain words, whether it
is blocking, and who runs it:

- **the belfry's test agent** (``belfry``): a model asked through OpenRouter with the key the
  steward saved for their agents, acting as a visitor in the tests' browser (testbrowser.py)
  with a small set of tools. Its run is a message by the groups key with the status label and
  its screenshots (uploaded to the belfry's Blossom as the belfry's key);
- **one of the steward's own agents** (its key): the belfry asks it in the test's thread (a
  message that mentions it) and waits for its answer there: a run it wrote itself, with the
  status label and its own pictures (skills/belfry-tests). While it runs it may ask the belfry
  for an address of the tests' and read the mail caught for it (``mailbox``).

Stored: register param ``belfry.tests`` (selftests.stored): ``added[name]`` = ``{name, what,
agent, owner, by, by_key, at}``; the blocking option, the thread and the runs where the
built-in tests keep theirs. The thread itself is the same kind 9 with the ``belfry/test``
label; a change of the words is a kind 1010 by the same key; removing it a kind 9005.

Hard limits on the belfry's agent, each run: turns of the model, seconds, tokens, dollars
(when OpenRouter says the cost), screenshots, addresses. A run that reaches one is skipped, with
the limit in words (SRV-112): only what the agent itself judged false is a failed test. Only
the belfry's own sites open in the browser. An address of the tests' can never order for real
(sales.checkout refuses it): buying is a tester's test order, cancelled at the end.
"""

from __future__ import annotations

import html
import logging
import re
import secrets
import threading
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

from starlette.concurrency import run_in_threadpool

from . import mailer, selftests, testbrowser
from .selftests import FAILED, PASSED, SKIPPED, Result, Step

log = logging.getLogger(__name__)

NAME_MAX = 80
WHAT_MAX = 1500
ADDED_MAX = 20  # tests described in words, per belfry
HEX = re.compile(r"^[0-9a-f]{64}$")
ADDRESS = re.compile(r"[^\s@<>\"']+@[^\s@<>\"']+\.[^\s@<>\"']+")

# the belfry's agent, per run (settings TESTS_AGENT_* change the first four)
STEPS = 25  # turns of the model
SECONDS = 180
TOKENS = 150_000
COST = 0.50  # US dollars, when OpenRouter says what a call cost
MAX_TOKENS = 600  # of one answer
SHOTS = 6
VISITORS = 5
KEPT_VIEWS = 3  # pages the model still sees in full; older ones are cut short
STEPS_KEPT = 40
SAID_MAX = 600

# a steward's own agent
# after the limit's own words: a run that reached a limit says nothing about the feature
LIMIT_WORDS = " The test was not judged, so it counts as skipped."
WAIT = 300  # seconds the belfry waits for its run (setting TESTS_AGENT_WAIT)
POLL = 3.0
MAILBOX_MAILS = 10

MESSAGES = {
    "name": "Give the test a name.",
    "what": "Say what should happen, in a few sentences.",
    "agent": "Pick the belfry's test agent or one of your own agents.",
    "full": "This belfry has as many described tests as it can keep. Remove one first.",
    "unknown": "There is no such test.",
    "default": "The tests that come with the belfry can't be changed or removed.",
    "unsupported": "Tests need the belfry's own register.",
}


class TestError(Exception):
    """A test could not be added or changed: ``code`` picks the fixed words (MESSAGES)."""

    __test__ = False  # not a test class, whatever its name (pytest)

    def __init__(self, code: str):
        super().__init__(MESSAGES.get(code, code))
        self.code = code


# ── who can run a described test ────────────────────────────────────────────────────────────
def tester_name(svc: Any) -> str:
    """What the belfry's test agent is called."""
    community = (getattr(svc.settings, "community_name", "") or "").strip()
    return f"{community} Tester" if community else "Belfry Tester"


def own_agents(svc: Any, partner: int) -> list[dict[str, str]]:
    """The steward's own agents that could run a test: theirs, with a key of their own (not
    the ones the belfry runs: those answer, they don't browse)."""
    from . import belfryagents as ba

    if not selftests.own(svc) or not hasattr(svc.odoo, "agents_of"):
        return []
    out = []
    for a in svc.odoo.agents_of(int(partner)):
        pk = str(a.get("pubkey") or "").lower()
        if HEX.match(pk) and ba.get(svc, pk) is None:
            out.append({"pubkey": pk, "name": str(a.get("name") or "An agent")})
    return out


def agent_name(svc: Any, agent: str) -> str:
    """The runner's name: the belfry's test agent, or the agent's own (while it is one here)."""
    if agent == selftests.BELFRY_AGENT:
        return tester_name(svc)
    rows = svc.odoo.search_read(
        "belfry.pass",
        [["keycast_pubkey", "=", agent], ["state", "=", "active"], ["tier", "=", "agent"]],
        ["partner_id"],
        limit=1,
    )
    if not rows:
        return ""
    from .core import m2o_id

    row = svc.odoo.read_one("res.partner", m2o_id(rows[0].get("partner_id")), ["name"]) or {}
    return str(row.get("name") or "An agent")


# ── add, change, remove ─────────────────────────────────────────────────────────────────────
def _clean(svc: Any, partner: int, name: Any, what: Any, agent: Any) -> tuple[str, str, str]:
    name = " ".join(str(name or "").split())[:NAME_MAX]
    what = "\n".join(line.rstrip() for line in str(what or "").strip().splitlines())[:WHAT_MAX]
    agent = str(agent or selftests.BELFRY_AGENT).strip().lower()
    if not name:
        raise TestError("name")
    if len(what) < 10:
        raise TestError("what")
    if agent != selftests.BELFRY_AGENT and agent not in {
        a["pubkey"] for a in own_agents(svc, partner)
    }:
        raise TestError("agent")
    return name, what, agent


def _relay(svc: Any) -> tuple[Any, Any] | None:
    from . import followers

    return followers._relay(svc)


def _post_thread(svc: Any, name: str) -> None:
    """The test's thread, now (else the first run makes it): the channel, its runner let in."""
    got = _relay(svc)
    if got is None:
        return
    relay, sign = got
    data = selftests.stored(svc)
    spec = selftests.specs(svc, data)[name]
    agent = spec["agent"] if HEX.match(spec["agent"]) else ""
    selftests.ensure_group(svc, relay, sign, [agent] if agent else None)
    root = selftests.find_thread(svc, relay, sign, name, data, spec)
    selftests.change(svc, lambda d: d["threads"].__setitem__(name, root["id"]))


def add(
    svc: Any,
    *,
    name: Any,
    what: Any,
    blocking: bool,
    agent: Any,
    partner: int,
    by: str,
    by_key: str = "",
) -> str:
    """A steward (PARTNER, called BY) adds a test described in words. → its name (``d-…``)."""
    if not selftests.own(svc):
        raise TestError("unsupported")
    name, what, agent = _clean(svc, partner, name, what, agent)
    tid = "d-" + secrets.token_hex(3)

    def do(data: dict[str, Any]) -> None:
        if len(selftests.added(svc, data)) >= ADDED_MAX:
            raise TestError("full")
        data["added"][tid] = {
            "name": name,
            "what": what,
            "agent": agent,
            "owner": int(partner),
            "by": " ".join(str(by or "").split())[:60],
            "by_key": by_key if HEX.match(by_key or "") else "",
            "at": int(time.time()),
        }
        data["blocking"][tid] = bool(blocking)

    selftests.change(svc, do)
    try:
        _post_thread(svc, tid)
    except Exception as exc:  # noqa: BLE001 — the first run makes the thread then
        log.warning("tests: %s: its thread was not posted: %r", tid, exc)
    log.info("tests: %s added by partner %s (runner: %s)", tid, partner, _runner_word(agent))
    return tid


def _runner_word(agent: str) -> str:
    return "the belfry's agent" if agent == selftests.BELFRY_AGENT else "an agent of the steward"


def edit(
    svc: Any, tid: str, *, name: Any, what: Any, blocking: bool, agent: Any, partner: int
) -> None:
    """Change a described test: its words go in its thread as an edit (kind 1010) by the key
    that wrote the thread."""
    if tid in selftests.TESTS:
        raise TestError("default")
    name, what, agent = _clean(svc, partner, name, what, agent)

    def do(data: dict[str, Any]) -> bool:
        row = selftests.added(svc, data).get(tid)
        if row is None:
            raise TestError("unknown")
        same = (row.get("name"), row.get("what"), row.get("agent")) == (name, what, agent)
        row.update(name=name, what=what, agent=agent)
        data["blocking"][tid] = bool(blocking)
        return not same

    if not selftests.change(svc, do):
        return
    try:
        got = _relay(svc)
        data = selftests.stored(svc)
        thread = data["threads"].get(tid)
        if got is not None and thread:
            relay, sign = got
            spec = selftests.specs(svc, data)[tid]
            if HEX.match(spec["agent"]):
                selftests.ensure_group(svc, relay, sign, [spec["agent"]])
            t = selftests.thread_template(tid, spec)
            tags = [["h", selftests.GROUP], ["e", thread], ["k", "9"], *t["tags"][1:]]
            relay.publish(
                sign(
                    {
                        "kind": 1010,
                        "created_at": int(time.time()),
                        "content": t["content"],
                        "tags": tags,
                    }
                ),
                sign,
            )
    except Exception as exc:  # noqa: BLE001 — the register has the new words
        log.warning("tests: %s: the change was not posted: %r", tid, exc)
    log.info("tests: %s changed by partner %s", tid, partner)


def remove(svc: Any, tid: str, partner: int) -> None:
    """Take a described test away: out of the register, its thread deleted (kind 9005)."""
    if tid in selftests.TESTS:
        raise TestError("default")

    def do(data: dict[str, Any]) -> str:
        if tid not in selftests.added(svc, data):
            raise TestError("unknown")
        for part in ("added", "blocking", "last", "runs"):
            data[part].pop(tid, None)
        for what in list(data["stopped"]):
            row = data["stopped"][what]
            if isinstance(row, dict) and isinstance(row.get("names"), list):
                row["names"] = [n for n in row["names"] if n != tid]
                if not row["names"]:
                    data["stopped"].pop(what)
        return str(data["threads"].pop(tid, "") or "")

    thread = selftests.change(svc, do)
    try:
        got = _relay(svc)
        if got is not None and thread:
            from . import followers

            followers._publish(got[0], got[1], 9005, [["h", selftests.GROUP], ["e", thread]])
    except Exception as exc:  # noqa: BLE001
        log.warning("tests: %s: its thread was not deleted: %r", tid, exc)
    log.info("tests: %s removed by partner %s", tid, partner)


# ── a run ───────────────────────────────────────────────────────────────────────────────────
async def run(app: Any, svc: Any, name: str, spec: dict[str, Any], by: str) -> Result:
    if not selftests.own(svc):
        step = Step("The belfry's own register", SKIPPED, MESSAGES["unsupported"])
        return Result(name, SKIPPED, [step], 0, int(time.time()), by)
    if spec["agent"] == selftests.BELFRY_AGENT:
        return await run_in_threadpool(run_belfry, svc, name, spec, by)
    return await run_in_threadpool(ask_own, svc, name, spec, by)


def _skipped(name: str, by: str, title: str, words: str, at: int, agent: str = "") -> Result:
    return Result(name, SKIPPED, [Step(title, SKIPPED, words)], 0, at, by, agent=agent)


def _limit(svc: Any, setting: str, default: float) -> float:
    try:
        got = float(getattr(svc.settings, setting, default) or 0)
    except (TypeError, ValueError):
        return default
    return got if got > 0 else default


# ── the belfry's test agent ─────────────────────────────────────────────────────────────────
_make: dict[str, Any] = {"browser": None}  # tests put a fake browser's maker here

PROMPT = """You are {tester}, the test agent of the community {community}. You check that \
something works on its belfry by doing it yourself in a browser, as a visitor would, and you \
say honestly what happened.

The test "{name}":
{what}

How you work:
- Use the tools. open, click, type and press_enter answer with the page as it is then: its \
address, title, words, fields and what can be clicked.
- Only this belfry's own sites open: the website {site}, the chat {chat}, the events \
{site}/events. Nothing else on the internet.
- You are nobody here: you can't sign in as a member. When a form asks for an e-mail address, \
ask for one with new_address and use only such addresses; read_mail shows what the belfry wrote \
to it (a link to confirm, a 6-digit code). Nobody else is mailed.
- Never pay for real. To buy something, use a "tester" address from new_address: its orders \
are test orders. A payment provider's page does not open here; an order that reaches it has \
passed.
- Take a screenshot of what proves the result (at most {shots}).
- Be quick: you have {steps} turns and {seconds} seconds.
- End with done: "passed" when what should happen did happen, "failed" when it did not (say \
which step and what you saw instead), "skipped" when this test can't be tried by a visitor in \
a browser or the belfry has nothing to try it on (say why). One or two plain sentences; no \
addresses, no codes, no keys."""


def _fn(name: str, description: str, props: dict[str, Any], need: list[str]) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {"type": "object", "properties": props, "required": need},
        },
    }


_S = {"type": "string"}
TOOLS = [
    _fn("open", "Open an address of this belfry's own sites.", {"url": _S}, ["url"]),
    _fn(
        "click",
        "Click a button, a link, a tab or a label, by its words.",
        {"text": _S},
        ["text"],
    ),
    _fn(
        "type",
        "Type in a field (found by its label or its placeholder); what was there is replaced. "
        "For a list, the choice's words.",
        {"field": _S, "text": _S},
        ["field", "text"],
    ),
    _fn("press_enter", "Press Enter in the field you typed in last.", {}, []),
    _fn("read", "The page as it is now.", {}, []),
    _fn(
        "wait",
        "Wait some seconds (10 at most) for the page to change.",
        {"seconds": {"type": "number"}},
        ["seconds"],
    ),
    _fn(
        "screenshot",
        "Keep a picture of the page for the run's message.",
        {"caption": _S},
        ["caption"],
    ),
    _fn(
        "new_address",
        'An e-mail address of the tests\' own: "visitor" (someone new) or "tester" (its orders '
        "are test orders, never real money).",
        {"kind": {"type": "string", "enum": ["visitor", "tester"]}},
        ["kind"],
    ),
    _fn(
        "read_mail",
        "The mails the belfry wrote to one of your addresses.",
        {"address": _S},
        ["address"],
    ),
    _fn(
        "done",
        "End the test and say how it went.",
        {"status": {"type": "string", "enum": [PASSED, FAILED, SKIPPED]}, "words": _S},
        ["status", "words"],
    ),
]


def _short(text: Any, n: int = 60) -> str:
    return " ".join(str(text or "").split())[:n]


def mail_view(msg: Any, own_link: Callable[[str], bool]) -> dict[str, Any]:
    """A caught mail, as an agent may read it: subject, words, the links to the belfry's own
    sites, the 6-digit code if it has one."""
    text = ""
    part = msg.get_body(("plain",))
    if part is not None:
        text = str(part.get_content())
    page = selftests._html_of(msg)
    if not text and page:
        text = html.unescape(re.sub(r"<[^>]+>", " ", page))
    links = []
    for href in re.findall(r'href="([^"]+)"', page) + re.findall(r"https?://\S+", text):
        href = html.unescape(href).rstrip(").,")
        if own_link(href) and href not in links:
            links.append(href)
    code = re.search(r"(?<!\d)(\d{6})(?!\d)", text)
    return {
        "subject": _short(msg.get("Subject", ""), 200),
        "text": " ".join(text.split())[:1500],
        "links": links[:10],
        "code": selftests.code_in(msg) or (code.group(1) if code else ""),
    }


def own_host(svc: Any, host: str) -> bool:
    """HOST is one of the belfry's own names, or under one."""
    from . import domains

    return bool(host) and bool(domains.own_name(svc.settings, host))


def own_link(svc: Any, url: str) -> bool:
    try:
        u = urlsplit(url)
    except ValueError:
        return False
    return u.scheme == "https" and own_host(svc, u.hostname or "")


class AgentRun:
    """One run of the belfry's test agent: the browser, the tools, the limits, what is left
    to clean up."""

    def __init__(self, svc: Any, name: str, spec: dict[str, Any], browser: Any, key: str):
        self.svc, self.name, self.spec, self.browser, self.key = svc, name, spec, browser, key
        self.steps: list[Step] = []
        self.shots: list[tuple[str, bytes]] = []
        self.watching: list[str] = []
        self.tester = ""
        self.tokens = 0
        self.cost = 0.0
        self.t0 = time.monotonic()
        self.max_steps = int(_limit(svc, "tests_agent_steps", STEPS))
        self.max_seconds = _limit(svc, "tests_agent_seconds", SECONDS)
        self.max_tokens = int(_limit(svc, "tests_agent_tokens", TOKENS))
        self.max_cost = _limit(svc, "tests_agent_cost", COST)
        self.limit = ""  # the limit this run reached, in words

    # ── where it may go ─────────────────────────────────────────────────────────────────────
    def own_link(self, url: str) -> bool:
        return own_link(self.svc, url)

    def domain(self) -> str:
        from . import domains

        return domains.primary(self.svc.settings) or self.svc.settings.nip05_domain or ""

    # ── what the model sees of a page ───────────────────────────────────────────────────────
    @staticmethod
    def page(view: dict[str, Any]) -> str:
        lines = [
            f"Address: {_short(view.get('url'), 300)}",
            f"Title: {_short(view.get('title'), 120)}",
        ]
        if view.get("fields"):
            lines.append("Fields: " + "; ".join(_short(f, 110) for f in view["fields"][:30]))
        if view.get("buttons"):
            lines.append("Can be clicked: " + "; ".join(_short(b) for b in view["buttons"][:60]))
        lines.append("Words on the page:\n" + str(view.get("text") or "")[: testbrowser.TEXT_MAX])
        return "\n".join(lines)

    def note(self, title: str, status: str = PASSED, words: str = "") -> None:
        if len(self.steps) < STEPS_KEPT:
            self.steps.append(
                Step(_short(title, 120), status, selftests._clip(words), round(self.took(), 1))
            )

    def took(self) -> float:
        return time.monotonic() - self.t0

    # ── the tools ───────────────────────────────────────────────────────────────────────────
    def tool(self, name: str, args: dict[str, Any]) -> str:
        """What the model gets back. A thing that could not be done is said in words (the
        model may try otherwise); it is not a failed test by itself."""
        try:
            return self._tool(name, args)
        except testbrowser.BrowserError as exc:
            self.note(self._title(name, args), SKIPPED, str(exc))
            return f"That did not work: {exc}"

    @staticmethod
    def _title(name: str, args: dict[str, Any]) -> str:
        if name == "open":
            u = urlsplit(str(args.get("url") or ""))
            return (
                f"Opened {u.hostname or ''}{u.path or '/'}"  # never the query: it may hold a token
            )
        if name == "click":
            return f"Clicked “{_short(args.get('text'), 40)}”"
        if name == "type":
            return f"Typed in “{_short(args.get('field'), 40)}”"
        if name == "press_enter":
            return "Pressed Enter"
        if name == "screenshot":
            return f"Took a picture: {_short(args.get('caption'), 60)}"
        return name

    def _tool(self, name: str, args: dict[str, Any]) -> str:
        b = self.browser
        if name == "open":
            url = str(args.get("url") or "").strip()
            if not self.own_link(url):
                raise testbrowser.BrowserError(
                    "Only https addresses of this belfry's own sites open here."
                )
            view = b.open(url)
        elif name == "click":
            view = b.click(str(args.get("text") or ""))
        elif name == "type":
            text = str(args.get("text") or "")[:2000]
            for address in ADDRESS.findall(text):
                if address.lower() not in self.watching:
                    # whatever the test's words or a page say: nobody real is ever written to
                    raise testbrowser.BrowserError(
                        "Only addresses from new_address may be typed: nobody else is mailed."
                    )
            view = b.type(str(args.get("field") or ""), text)
        elif name == "press_enter":
            view = b.press_enter()
        elif name == "read":
            return self.page(b.view())
        elif name == "wait":
            try:
                seconds = max(0.0, min(float(args.get("seconds") or 1), 10.0))
            except (TypeError, ValueError):
                seconds = 1.0
            b.wait(seconds)
            return self.page(b.view())
        elif name == "screenshot":
            if len(self.shots) >= SHOTS:
                return f"You have your {SHOTS} pictures already."
            self.shots.append((_short(args.get("caption"), 80) or "The page", b.screenshot()))
            self.note(self._title(name, args))
            return "Kept."
        elif name == "new_address":
            return self.new_address(str(args.get("kind") or "visitor"))
        elif name == "read_mail":
            return self.read_mail(str(args.get("address") or ""))
        else:
            return "There is no such tool."
        self.note(self._title(name, args))
        return self.page(view)

    def new_address(self, kind: str) -> str:
        if kind == "tester":
            if not self.tester:
                tester = selftests.ghost_tester(self.svc)
                self.tester = tester["email"]
                mailer.watch(self.tester)
                self.watching.append(self.tester)
                self.note("Got a tester's address")
            return (
                f"{self.tester} (name: Test Buyer). What it orders is a test order: Stripe's "
                "test mode, never real money."
            )
        visitors = [a for a in self.watching if a != self.tester]
        if len(visitors) >= VISITORS:
            return f"You have {VISITORS} addresses already: " + ", ".join(visitors)
        address = f"visitor-{secrets.token_hex(5)}@{selftests.DOMAIN}"
        mailer.watch(address)
        self.watching.append(address)
        self.note("Got a visitor's address")
        return f"{address} (name: Test Visitor). Mail to it reaches nobody: read it with read_mail."

    def read_mail(self, address: str) -> str:
        address = address.strip().lower()
        if address not in self.watching:
            return "That is not one of your addresses: ask for one with new_address."
        got = mailer.caught(address)
        until = time.monotonic() + selftests.MAIL_WAIT
        while not got and time.monotonic() < until:
            time.sleep(0.2)
            got = mailer.caught(address)
        self.note("Read the mail", PASSED, f"{len(got)} mail{'s' if len(got) != 1 else ''}.")
        if not got:
            return "No mail was written for this address (yet)."
        out = []
        for i, msg in enumerate(got[-MAILBOX_MAILS:], 1):
            m = mail_view(msg, self.own_link)
            out.append(
                f"Mail {i}: {m['subject']}\n{m['text']}"
                + (f"\nCode: {m['code']}" if m["code"] else "")
                + ("\nLinks: " + " ".join(m["links"]) if m["links"] else "")
            )
        return "\n\n".join(out)

    # ── the conversation ────────────────────────────────────────────────────────────────────
    def over(self) -> str:
        """Which limit is reached, in words; "" while none is."""
        if self.took() > self.max_seconds:
            return f"The agent did not finish in {int(self.max_seconds)} seconds."
        if self.tokens > self.max_tokens:
            return "The agent read and wrote more than a run may (its limit of tokens)."
        if self.cost > self.max_cost:
            return "The run cost more than a run may (its limit at OpenRouter)."
        return ""

    def loop(self) -> tuple[str, str]:
        """→ (status, the agent's words). Only what the agent itself judged is passed or failed
        (its ``done``). Everything else is skipped, with the reason, and so never stops an
        update (SRV-112): OpenRouter refusing or not answering, a limit reached (steps, time,
        tokens, cost: ``self.limit`` says so), an answer that names no status."""
        from . import openrouter

        svc = self.svc
        domain = self.domain()
        community = (svc.settings.community_name or "").strip() or "this community"
        model = (
            str(getattr(svc.settings, "tests_agent_model", "") or "") or svc.settings.agents_model
        )
        messages: list[dict[str, Any]] = [
            {
                "role": "system",
                "content": PROMPT.format(
                    tester=tester_name(svc),
                    community=community,
                    name=self.spec["title"],
                    what=self.spec["about"],
                    site=f"https://{domain}",
                    chat=f"https://chat.{domain}",
                    shots=SHOTS,
                    steps=self.max_steps,
                    seconds=int(self.max_seconds),
                ),
            },
            {"role": "user", "content": "Run the test now."},
        ]
        views: list[dict[str, Any]] = []  # the tool answers that hold a page, oldest first
        for _turn in range(self.max_steps):
            why = self.over()
            if why:
                self.limit = why
                return SKIPPED, why + LIMIT_WORDS
            try:
                out = openrouter.step(self.key, model, messages, TOOLS, MAX_TOKENS)
            except openrouter.Refused as exc:
                words = {
                    "no_credit": "OpenRouter says the key has no credit left.",
                    "rate_limited": "OpenRouter says the key is used too fast just now.",
                }.get(exc.code, "OpenRouter refused the saved key.")
                return SKIPPED, words
            except openrouter.Unreachable:
                return SKIPPED, "OpenRouter did not answer."
            self.tokens += int(out.get("tokens") or 0)
            self.cost += float(out.get("cost") or 0.0)
            messages.append(out["message"])
            calls = out["calls"]
            if not calls:
                messages.append({"role": "user", "content": "Use a tool; end with the done tool."})
                continue
            verdict: tuple[str, str] | None = None
            for call in calls:
                if call["name"] == "done":
                    status = str(call["args"].get("status") or "")
                    words = selftests._clip(call["args"].get("words") or "")[:SAID_MAX]
                    if status not in (PASSED, FAILED, SKIPPED):
                        # no judgement of its own: not a failed test
                        status, words = SKIPPED, "The agent ended without saying how it went."
                    verdict = (status, words)
                    answer = "Noted."
                elif verdict is not None:
                    answer = "The test has ended."
                else:
                    answer = self.tool(call["name"], call["args"])
                msg = {"role": "tool", "tool_call_id": call["id"], "content": answer}
                messages.append(msg)
                if answer.startswith("Address: "):
                    views.append(msg)
            if verdict is not None:
                return verdict
            for old in views[:-KEPT_VIEWS]:  # what it read long ago costs tokens at every turn
                if len(old["content"]) > 400:
                    old["content"] = (
                        old["content"][:300] + "\n(the rest of this older page was cut)"
                    )
        self.limit = f"The agent did not finish in {self.max_steps} steps."
        return SKIPPED, self.limit + LIMIT_WORDS

    # ── nothing stays ───────────────────────────────────────────────────────────────────────
    def clean(self) -> None:
        try:
            if self.tester:
                from . import sales

                for o in sales.store(self.svc).orders():
                    if str(o.get("email") or "").lower() == self.tester and o.get("state") not in (
                        "cancelled",
                        "expired",
                    ):
                        selftests._forget_order(self.svc, o["id"])
            selftests.forget(self.svc)
        except Exception as exc:  # noqa: BLE001
            log.exception("tests: %s: cleaning up failed", self.name)
            self.steps.append(
                Step(
                    "Nothing is left behind",
                    FAILED,
                    f"Cleaning up stopped with an error ({type(exc).__name__}): look at the "
                    "stewards' requests, the followers and the test orders.",
                )
            )
        finally:
            for address in self.watching:
                mailer.unwatch(address)


def run_belfry(svc: Any, name: str, spec: dict[str, Any], by: str) -> Result:
    """The belfry's test agent runs a described test. Not set up (no saved key, no browser):
    skipped, said in plain words."""
    from . import belfryagents as ba
    from . import drops

    at, t0 = int(time.time()), time.monotonic()
    who = tester_name(svc)
    key = ba.saved_key(svc, int(spec.get("owner") or 0)) if spec.get("owner") else ""
    if not key:
        return _skipped(
            name,
            by,
            "The test agent's key",
            "Not set up: the steward who added this test has no OpenRouter key saved "
            "(console → Agents).",
            at,
            who,
        )
    try:
        make = _make["browser"] or testbrowser.connect
        browser = make(svc.settings, lambda host: own_host(svc, host))
    except testbrowser.NotSetUp:
        return _skipped(
            name,
            by,
            "The tests' browser",
            "Not set up: the tests' browser. On the server: BELFRY_TESTS_BROWSER=1 belfry "
            "config, then belfry apply.",
            at,
            who,
        )
    except testbrowser.Unreachable:
        return _skipped(
            name, by, "The tests' browser", "The tests' browser did not answer.", at, who
        )
    run = AgentRun(svc, name, spec, browser, key)
    try:
        try:
            status, said = run.loop()
        except Exception as exc:  # noqa: BLE001 — the browser broke under it: not the feature
            log.exception("tests: %s: the test agent's run stopped", name)
            status, said = SKIPPED, f"The run stopped with an error ({type(exc).__name__})."
        if (status != SKIPPED or run.limit) and len(run.shots) < SHOTS:
            try:  # how it ended, whatever the agent kept
                run.shots.append(("How it ended", browser.screenshot()))
            except Exception:  # noqa: BLE001
                pass
    finally:
        try:
            browser.close()
        except Exception:  # noqa: BLE001
            pass
        run.clean()
    # what could not be cleaned up stays a failed step in the run's message and in the log; it
    # is the belfry's trouble, not the agent's judgement, so it never makes the test "failed"
    if status == PASSED and any(s.title == "Nothing is left behind" for s in run.steps):
        status = SKIPPED
        said = "The test went as described, but the belfry could not clean up after it."
    shots: list[list[str]] = []
    files = [(caption, "image/jpeg", body) for caption, body in run.shots if body]
    if files:
        try:
            shots = drops.upload(svc, files)
        except Exception as exc:  # noqa: BLE001 — the run is told without its pictures
            log.warning("tests: %s: the pictures were not uploaded: %s", name, type(exc).__name__)
            run.note("The pictures are attached", SKIPPED, "They could not be uploaded.")
    log.info(
        "tests: %s: the agent took %d tokens%s",
        name,
        run.tokens,
        f", ${run.cost:.3f}" if run.cost else "",
    )
    return Result(
        name,
        status,
        run.steps,
        round(time.monotonic() - t0, 2),
        at,
        by,
        agent=who,
        said=said,
        shots=shots,
    )


# ── a steward's own agent ───────────────────────────────────────────────────────────────────
_asks: dict[str, dict[str, Any]] = {}  # test → the run the belfry waits for
_asks_lock = threading.Lock()


def ask_template(root: dict[str, Any], agent: str) -> dict[str, Any]:
    """The belfry asks an agent for a run: a reply in the test's thread, by the key that wrote
    the thread, that mentions the agent. No label: a run is told by its status label."""
    from . import nostr

    return {
        "kind": 1111,
        "content": f"Run this test now, please: nostr:{nostr.hex_to_npub(agent)}",
        "tags": [*selftests.reply_tags(root), ["p", agent], ["client", selftests.CLIENT]],
    }


def run_of(event: dict[str, Any]) -> str:
    """The status a run's message carries (its ``belfry/test-status`` label), or ""."""
    for t in event.get("tags") or []:
        if len(t) > 2 and t[0] == "l" and t[2] == selftests.LABEL_STATUS:
            return t[1] if t[1] in (PASSED, FAILED, SKIPPED) else ""
    return ""


def _pictures(event: dict[str, Any]) -> list[list[str]]:
    out = []
    for t in event.get("tags") or []:
        if t[:1] == ["imeta"] and all(isinstance(p, str) and len(p) < 500 for p in t):
            if any(p.startswith("url https://") for p in t[1:]):
                out.append(t[:12])
    return out[:SHOTS]


def ask_own(svc: Any, name: str, spec: dict[str, Any], by: str) -> Result:
    """Ask the steward's agent for a run and wait for its answer in the thread. No answer in
    time: skipped (a test that was not tried stops nothing)."""
    at, t0 = int(time.time()), time.monotonic()
    agent = spec["agent"]
    who = agent_name(svc, agent)
    if not who:
        return _skipped(
            name,
            by,
            "The agent that runs it",
            "Its agent is no longer an agent here: pick another one for this test.",
            at,
        )
    got = _relay(svc)
    if got is None:
        return _skipped(
            name, by, "The tests' channel", "An agent's test needs the groups relay.", at, who
        )
    relay, sign = got
    wait = _limit(svc, "tests_agent_wait", WAIT)
    data = selftests.stored(svc)
    selftests.ensure_group(svc, relay, sign, [agent])
    root = selftests.find_thread(svc, relay, sign, name, data, spec)
    asked = sign({**ask_template(root, agent), "created_at": int(time.time())})
    with _asks_lock:
        _asks[name] = {"agent": agent, "address": "", "until": time.time() + wait}
    steps = [Step(f"Asked {who} to run it", PASSED)]
    answer: dict[str, Any] | None = None
    try:
        relay.publish(asked, sign)
        until = time.monotonic() + wait
        while answer is None and time.monotonic() < until:
            found = relay.query(
                [
                    {
                        "kinds": [1111],
                        "#e": [root["id"]],
                        "authors": [agent],
                        "since": asked["created_at"],
                    }
                ],
                sign,
            )
            runs = [
                e
                for e in found
                if e.get("pubkey") == agent
                and e.get("kind") == 1111
                and int(e.get("created_at") or 0) >= asked["created_at"]
                and run_of(e)
            ]
            if runs:
                answer = max(runs, key=lambda e: int(e.get("created_at") or 0))
                break
            time.sleep(min(POLL, max(0.0, until - time.monotonic())))
    finally:
        with _asks_lock:
            ask = _asks.pop(name, {})
        if ask.get("address"):
            mailer.unwatch(ask["address"])
        try:
            selftests.forget(svc)
        except Exception:  # noqa: BLE001
            log.exception("tests: %s: cleaning up failed", name)
    took = round(time.monotonic() - t0, 2)
    if answer is None:
        minutes = max(1, round(wait / 60))
        steps.append(
            Step(
                "The agent answers with a run",
                SKIPPED,
                f"{who} did not answer within {minutes} minute{'s' if minutes != 1 else ''}.",
            )
        )
        return Result(name, SKIPPED, steps, took, at, by, thread=root["id"], agent=who)
    said = " ".join(str(answer.get("content") or "").split())
    said = re.sub(r"https?://\S+", "", said).strip()[:SAID_MAX]
    return Result(
        name,
        run_of(answer),
        steps,
        took,
        at,
        by,
        thread=root["id"],
        event=answer["id"],
        agent=who,
        said=said,
        shots=_pictures(answer),
    )


def mailbox(svc: Any, caller: str, test: str) -> dict[str, Any]:
    """For the agent that owes a run of TEST just now (``POST /api/v1/tests/mailbox``): an
    address of the tests' own, watched until the run ends, and the mails caught for it.
    ApiError 404 ``unknown`` / 409 ``no_run``."""
    from .holder_invites import ApiError

    if not selftests.ADDED.match(test or ""):
        raise ApiError(404, "unknown", "There is no such test.")
    with _asks_lock:
        ask = _asks.get(test)
        if ask is None or ask["agent"] != caller or ask["until"] < time.time():
            raise ApiError(
                409, "no_run", "The belfry is not waiting for a run of this test from you."
            )
        if not ask["address"]:
            ask["address"] = f"visitor-{secrets.token_hex(5)}@{selftests.DOMAIN}"
            mailer.watch(ask["address"])
        address, until = ask["address"], int(ask["until"])
    mails = [
        mail_view(m, lambda url: own_link(svc, url))
        for m in mailer.caught(address)[-MAILBOX_MAILS:]
    ]
    return {"address": address, "until": until, "mails": mails}


__all__ = [
    "MESSAGES",
    "TestError",
    "add",
    "edit",
    "remove",
    "run",
    "run_belfry",
    "ask_own",
    "mailbox",
    "own_agents",
    "agent_name",
    "tester_name",
]
