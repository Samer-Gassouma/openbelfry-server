"""The belfry's own tests (SRV-97, docs/tests.md): end-to-end tests of what a visitor must be
able to do, run against this very belfry: from the console (``belfry.<domain>/tests``), from the
command line (``belfry tests run``), and by themselves before a new version of the website goes
live and before an update (``gate``): a failed test that is *blocking* (each one is, unless a
steward says otherwise) stops it; ``belfry tests allow website|update`` lets the next one through.

A test is a few **steps**, each passed, failed or skipped, with plain words and how long it took.
The three that come with every belfry:

- ``follow``: anyone can subscribe to the public updates (the website's form and the API).
- ``apply``: anyone can apply to join, answering the questions if any.
- ``tickets``: anyone can ask for a place at an event or buy a ticket. Buying goes through the
  TEST environment as a tester's order (docs/sales.md §9): no real money, no real invoice.

**How a run works.** The runner calls the belfry's own endpoints, inside the service (the same
routes a browser reaches, without the proxy in front), signed like a new visitor's browser
(a key made for the run). It never mails anyone:

- its people have addresses under ``belfry-tests.invalid`` (a name that can never get mail),
  and the mailer keeps every mail for a *watched* address instead of sending it (mailer.watch).
  The run reads the confirmation link or the 6-digit code from the mail it caught;
- a tester's address is watched for the time of the run, so the order's mails are caught too;
- the request to join that the test stores is not posted to the members and the admins are not
  told (``quiet``): it is checked in the register, then forgotten;
- at the end (and at the start of the next run, should one have stopped halfway) everything
  at that domain is forgotten (register.selftest_forget) and the test order is cancelled.

**The record.** Every test is a thread, every run a message (docs/tests.md §4): a kind 9 per
test in the stewards' channel ``tests`` (made by the groups key), a kind 1111 reply per run
with its status as a NIP-32 label on the reply itself. The last result of each test is also
kept in the register (param ``belfry.tests``) for the console page.

Needs the belfry's own register (REGISTER=belfry): with Odoo every test is skipped.
"""

from __future__ import annotations

import asyncio
import hashlib
import html
import json
import logging
import re
import secrets
import threading
import time
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from decimal import Decimal
from typing import Any

import httpx
from starlette.concurrency import run_in_threadpool

from . import mailer

log = logging.getLogger(__name__)

DOMAIN = "belfry-tests.invalid"  # the tests' people live here: nobody's, never delivered
GROUP = "tests"
GROUP_NAME = "Tests"
GROUP_ABOUT = "The belfry's own tests: one thread per test, one message per run. For the stewards."
PARAM = "belfry.tests"
LABEL_TEST = "belfry/test"  # on a test's thread: which test it is
LABEL_STATUS = "belfry/test-status"  # on a run's message: passed | failed | skipped
CLIENT = "belfry-tests"
PASSED, FAILED, SKIPPED = "passed", "failed", "skipped"
MAIL_WAIT = 5.0  # seconds a step waits for the mail it expects
RUN_MAX = 600  # a test that has run for longer than this is taken for dead
RUNS_KEPT = 5  # the runs of each test the console's page shows (every run is in the thread)
GHOST = "selftest"  # on the pass of a tester the tests made for one run (register.selftest_forget)
WORDS_MAX = 300
BEFORE = ("website", "update")  # when the tests run by themselves (setting TESTS_BEFORE)
ALLOW_SECONDS = 3600  # how long a steward's "go ahead anyway" waits to be used
BY = {
    "website": "the belfry, before a website update",
    "update": "the belfry, before an update",
    "cli": "the command line",
}


class Skip(Exception):
    """This step can't be tried here (nothing is set up for it): said in plain words."""


class Fail(Exception):
    """This step did not do what a visitor needs: said in plain words."""


class _Stop(Exception):
    pass


@dataclass
class Step:
    title: str
    status: str
    words: str = ""
    seconds: float = 0.0


@dataclass
class Result:
    name: str
    status: str
    steps: list[Step] = field(default_factory=list)
    seconds: float = 0.0
    at: int = 0
    by: str = ""
    thread: str = ""  # the test's thread (a kind 9's id), when it could be posted
    event: str = ""  # this run's message (a kind 1111's id)
    title: str = ""  # the test's name in words, as it was at this run
    agent: str = ""  # who ran it, for a test described in words (testagent.py)
    said: str = ""  # the agent's own words about the run
    shots: list[list[str]] = field(default_factory=list)  # its screenshots: imeta tags
    before: str = ""  # "update" | "website": the run before one
    stopped: bool = False  # … and this failure stopped it

    def public(self) -> dict[str, Any]:
        return asdict(self)


def own(svc: Any) -> bool:
    from . import invite

    return invite.own(svc)


def quiet(email: Any) -> bool:
    """EMAIL is one of a running test's people: what it does stays out of members' sight
    (joinrequests.post_applicant, applyverified.notify)."""
    e = str(email or "").strip().lower()
    return e.endswith("@" + DOMAIN) and mailer.watched(e)


def _clip(text: Any) -> str:
    return " ".join(str(text).split())[:WORDS_MAX]


# ── one test's run ──────────────────────────────────────────────────────────────────────────
class T:
    """What a test has at hand: the belfry's own app, a browser's client, people and keys."""

    def __init__(self, app: Any, svc: Any, client: httpx.AsyncClient, name: str):
        self.app, self.svc, self.client, self.name = app, svc, client, name
        self.steps: list[Step] = []
        self.watching: list[str] = []
        self.after: list[Callable[[], Awaitable[None]]] = []
        self.base = (svc.settings.public_url or "").rstrip("/")

    def person(self) -> str:
        """A new visitor's address: nobody's, and every mail to it is caught."""
        address = f"visitor-{secrets.token_hex(5)}@{DOMAIN}"
        self.watch(address)
        return address

    def watch(self, address: str) -> None:
        mailer.watch(address)
        self.watching.append(address)

    @staticmethod
    def key() -> Any:
        from coincurve import PrivateKey

        return PrivateKey()

    async def do(self, fn: Callable[..., Any], *args: Any) -> Any:
        return await run_in_threadpool(fn, *args)

    async def step(self, title: str, fn: Callable[[], Awaitable[Any]]) -> Any:
        """One step. A failure ends the test (what follows would only fail for the same
        reason); a skip does not."""
        t0 = time.monotonic()
        status, words, out = PASSED, "", None
        try:
            out = await fn()
            words = out if isinstance(out, str) else ""
        except Skip as exc:
            status, words = SKIPPED, str(exc)
        except Fail as exc:
            status, words = FAILED, str(exc)
        except Exception as exc:  # noqa: BLE001 — a test never takes the service down
            log.exception("tests: %s: step %r stopped", self.name, title)
            status, words = FAILED, f"It stopped with an error ({type(exc).__name__})."
        self.steps.append(Step(title, status, _clip(words), round(time.monotonic() - t0, 2)))
        if status == FAILED:
            raise _Stop
        return out if status == PASSED else None

    async def call(
        self, key: Any, path: str, body: dict[str, Any] | None = None, method: str = "POST"
    ) -> httpx.Response:
        """A request signed by KEY (NIP-98), as an app's or a website's."""
        import base64

        from .groups_members import signed

        url = self.base + path
        raw = b"" if method == "GET" else json.dumps(body or {}).encode()
        tags = [["u", url.split("?")[0] if method != "GET" else url], ["method", method]]
        if raw:
            tags.append(["payload", hashlib.sha256(raw).hexdigest()])
        event = signed(
            key, {"kind": 27235, "created_at": int(time.time()), "tags": tags, "content": ""}
        )
        headers = {
            "Authorization": "Nostr " + base64.b64encode(json.dumps(event).encode()).decode()
        }
        if method == "GET":
            return await self.client.get(url, headers=headers)
        headers["Content-Type"] = "application/json"
        return await self.client.post(url, content=raw, headers=headers)

    async def mail(self, address: str, after: int = 0) -> Any:
        """The mail the belfry wrote for ADDRESS (the one after the first AFTER), or Fail."""
        until = time.monotonic() + MAIL_WAIT
        while True:
            got = mailer.caught(address)
            if len(got) > after:
                return got[-1]
            if time.monotonic() > until:
                raise Fail("No mail was written for the address.")
            await asyncio.sleep(0.1)


def expect(r: httpx.Response, *codes: int) -> dict[str, Any]:
    """The JSON of an answer with one of CODES. The belfry's own refusals by rule (too many
    tries, not for this person) skip the step with the belfry's words; anything else fails."""
    try:
        data = r.json()
    except ValueError:
        data = {}
    data = data if isinstance(data, dict) else {}
    if r.status_code in codes:
        return data
    said = _clip(data.get("message") or data.get("error") or "")
    if r.status_code == 429:
        raise Skip("The belfry's own limit stopped this step (too many tries). Try again later.")
    if r.status_code in (403, 409, 410):
        raise Skip(said or f"The belfry refused ({r.status_code}).")
    raise Fail(f"The belfry answered {r.status_code}" + (f": {said}" if said else "."))


def _html_of(msg: Any) -> str:
    part = msg.get_body(("html",))
    return part.get_content() if part is not None else ""


def link_in(msg: Any, needle: str) -> str:
    for href in re.findall(r'href="([^"]+)"', _html_of(msg)):
        href = html.unescape(href)
        if needle in href:
            return href
    return ""


def code_in(msg: Any) -> str:
    m = re.search(r"\b(\d{6})\b", str(msg.get("Subject", "")))
    return m.group(1) if m else ""


# ── the three tests ─────────────────────────────────────────────────────────────────────────
async def follow(t: T) -> None:
    from . import followers

    svc = t.svc
    site = followers.base_url(svc)
    visitor, other = t.person(), t.person()
    found: dict[str, str] = {}

    async def form() -> None:
        r = await t.client.post(site + "/follow", data={"email": visitor, "frequency": "weekly"})
        if r.status_code != 303 or not r.headers.get("location", "").endswith("/follow/sent"):
            raise Fail(f"The form answered {r.status_code} instead of “Check your inbox”.")

    async def mailed() -> str:
        msg = await t.mail(visitor)
        found["link"] = link_in(msg, "/follow?")
        if not found["link"]:
            raise Fail("The confirmation mail has no link to confirm.")
        return "The mail has a Confirm link."

    async def state(want: str) -> None:
        token = httpx.URL(found["link"]).params.get("t") or ""
        got = await t.do(followers.odoo, svc, "belfry_follow_get", token)
        if got.get("state") != want:
            raise Fail(f"The follow is “{got.get('state')}”, not “{want}”.")
        found["token"] = token

    async def confirm() -> None:
        r = await t.client.get(found["link"])
        if r.status_code != 200:
            raise Fail(f"The link in the mail answered {r.status_code}.")
        await state("active")

    async def api() -> None:
        r = await t.client.post(t.base + "/api/follow", json={"email": other})
        expect(r, 202)
        await t.mail(other)

    async def stop() -> None:
        r = await t.client.post(site + "/follow/set", data={"t": found["token"], "f": "stop"})
        if r.status_code != 303:
            raise Fail(f"Unsubscribing answered {r.status_code}.")
        await state("stopped")

    await t.step("The website's form takes an address", form)
    await t.step("A confirmation mail is written", mailed)
    await t.step("The link in the mail confirms", confirm)
    await t.step("The apps' way in takes an address and writes the mail too", api)
    await t.step("The link to unsubscribe works", stop)


async def apply(t: T) -> None:
    from . import apply as form_rules
    from . import seedcheck

    svc = t.svc
    visitor, key = t.person(), t.key()
    words = "A request made by the belfry's own tests. It is removed right away."
    form: dict[str, Any] = {}

    async def accounts() -> str:
        seed = await t.do(seedcheck.read, svc)
        if seed is None:
            raise Skip("This belfry's signer does not say whether it can make accounts.")
        if seed != "unlocked":
            raise Fail(
                f"The signer's seed is {seed}: nobody new can get an account until that is fixed."
            )
        return "The signer can make accounts."

    async def questions() -> str:
        rules = await t.do(form_rules._agreements, svc)
        form.update(
            email=visitor,
            name="Test Visitor",
            motivation=words,
            agreed=[r["id"] for r in rules],
        )
        n = len(rules)
        return "Nothing to agree to." if not n else f"{n} agreement{'s' if n != 1 else ''} to tick."

    async def start() -> str:
        expect(await t.call(key, "/api/apply/start", form), 202)
        form["code"] = code_in(await t.mail(visitor))
        if not form["code"]:
            raise Fail("The mail has no 6-digit code.")
        return "A 6-digit code was mailed."

    async def wrong() -> None:
        bad = "000000" if form["code"] != "000000" else "111111"
        r = await t.call(key, "/api/apply/verify", {"email": visitor, "code": bad})
        if r.status_code != 422:
            raise Fail(f"A wrong code was answered {r.status_code}, not refused.")

    async def verify() -> None:
        r = await t.call(key, "/api/apply/verify", {"email": visitor, "code": form["code"]})
        got = expect(r, 200)
        if got.get("state") != "pending":
            raise Fail(f"The request is “{got.get('state')}”, not waiting.")

    async def status() -> None:
        got = expect(await t.call(key, "/api/apply/status", {}), 200)
        if got.get("state") != "pending" or got.get("motivation") != words:
            raise Fail("The visitor does not get their own waiting request back.")

    async def listed() -> None:
        rows = await t.do(
            svc.odoo.search_read,
            "belfry.application",
            [["state", "=", "new"]],
            ["email", "verified"],
        )
        mine = [r for r in rows if (r.get("email") or "").lower() == visitor]
        if not mine or not mine[0].get("verified"):
            raise Fail("The request is not in the stewards' list.")

    await t.step("New accounts can be made", accounts)
    await t.step("The questions can be read", questions)
    await t.step("The form is taken and a code is mailed", start)
    await t.step("A wrong code is refused", wrong)
    await t.step("The right code stores the request", verify)
    await t.step("The visitor sees their request waiting", status)
    await t.step("The stewards have it in their list", listed)


def _tester(svc: Any) -> dict[str, Any] | None:
    from . import testers

    for pid in sorted(testers.tester_partners(svc)):
        row = svc.odoo.read_one("res.partner", pid, ["name", "email"]) or {}
        email = (row.get("email") or "").strip().lower()
        if email and testers.tester_by_email(svc, email) == pid:
            return {"name": row.get("name") or "Tester", "email": email}
    return None


def ghost_tester(svc: Any) -> dict[str, Any]:
    """A tester for the time of one run, when the belfry has none (SRV-97, second answers): a
    contact at the tests' domain with the tester's flag and a pass that says it is the tests'
    (GHOST). No account in the signer, no key, no mail, no welcome: nobody is told and it is in
    no channel. ``forget_ghosts`` takes it away at the end of the test."""
    from . import testers

    email = f"tester-{secrets.token_hex(5)}@{DOMAIN}"
    name = "Test Buyer"
    pid = svc.odoo.create("res.partner", {"name": name, "email": email, testers.FIELD: True})
    today = time.strftime("%Y-%m-%d", time.gmtime())
    svc.odoo.create(
        "belfry.pass",
        {
            "partner_id": pid,
            "tier": "guest",
            "state": "active",
            GHOST: True,
            "date_start": today,
            "date_end": today,
        },
    )
    return {"name": name, "email": email, "ghost": True}


def _forget_order(svc: Any, oid: str) -> str:
    """Cancel the test's order (Stripe's session expires, a test invoice is credited) and drop
    the mails it still had to send. Returns the order's state."""
    from . import sales

    st = sales.store(svc)
    o = sales.cancel(svc, oid, "The belfry's own test", by="tests")
    for m in st.due_mails():
        if str(m.get("ref") or "").split(":")[0] == oid:
            st.mail_done(m["id"], "dropped", tried=False)
    return str(o.get("state") or "")


async def tickets(t: T) -> None:
    from . import sales, ticketsales

    svc = t.svc
    seen: dict[str, Any] = {"events": []}

    async def listing() -> str:
        r = await t.client.get(t.base + "/api/events", params={"from": str(int(time.time()))})
        evs = [e for e in expect(r, 200).get("events") or [] if e.get("status") != "cancelled"]
        seen["events"] = evs
        n = len(evs)
        return "No public event is coming up." if not n else f"{n} coming up."

    async def page() -> str:
        if not seen["events"]:
            raise Skip("No public event is coming up.")
        ev = seen["events"][0]
        expect(await t.client.get(f"{t.base}/api/events/{ev['link']}"), 200)
        r = await t.client.get(str(ev.get("url") or ""))
        if r.status_code != 200:
            raise Fail(f"The event's page answered {r.status_code}.")
        return _clip(ev.get("title") or "")

    def pick(
        want: Callable[[dict[str, Any]], bool],
    ) -> tuple[dict[str, Any], dict[str, Any]] | None:
        for ev in seen["events"]:
            for tk in ev.get("tickets") or []:
                if not tk.get("members") and ev.get("visibility") == "public" and want(tk):
                    return ev, tk
        return None

    async def ask() -> str:
        got = pick(lambda tk: bool(tk.get("closed")) or tk.get("left") == 0)
        if got is None:
            raise Skip("No public event takes applications or has a waitlist just now.")
        ev, tk = got
        visitor = t.person()
        body = {"ticket": tk["d"], "name": "Test Visitor", "email": visitor}
        out = expect(await t.call(t.key(), f"/api/events/{ev['d']}/apply", body), 202)
        if out.get("state") != "code_sent" or not code_in(await t.mail(visitor)):
            raise Fail("No 6-digit code was mailed to the person who applies.")
        # the code is not entered: nothing is stored for the event, its hosts hear nothing
        return _clip(f"A code was mailed for {ev.get('title') or 'the event'}.")

    async def buy() -> str:
        got = pick(
            lambda tk: (
                bool(tk.get("price"))
                and tk.get("on_sale")
                and not tk.get("closed")
                and tk.get("left") != 0
            )
        )
        if got is None:
            raise Skip("No ticket with a price is on sale just now.")
        ev, tk = got
        vat = bool(Decimal(str((tk.get("price") or {}).get("vat") or "0")))
        missing = await t.do(ticketsales.missing, svc, "test", vat)
        if missing:
            raise Skip("Not set up: the test environment. " + missing)
        tester = await t.do(_tester, svc)
        if tester is None:
            # no tester here: one of the tests' own, for this run only (it is forgotten with
            # the tests' other people when the test ends)
            tester = await t.do(ghost_tester, svc)
        card = await t.do(sales.stripe_ready, svc, "test")
        t.watch(tester["email"])  # the order's mails are caught for the time of this run
        body = {
            "ticket": tk["d"],
            "name": tester["name"],
            "email": tester["email"],
            "pay": "card" if card else "invoice",
        }
        r = await t.call(t.key(), "/api/checkout", body)
        try:
            out = r.json()
        except ValueError:
            out = {}
        oid = str(out.get("order") or "") if isinstance(out, dict) else ""
        if oid:
            seen["order"] = oid
        out = expect(r, 200, 201)
        if out.get("test") is not True:
            raise Fail("The order was not a test order. It is cancelled.")
        if card and not out.get("card_url"):
            raise Fail("Stripe's test mode gave no page to pay on.")
        if not card and not (out.get("invoice") or out.get("reference")):
            raise Fail("The order has no invoice and no reference to pay with.")
        how = (
            "Stripe's test mode made the page to pay on"
            if card
            else (
                "the test Odoo made the invoice"
                if out.get("invoice")
                else "it got a reference for a transfer"
            )
        )
        who = " The buyer was a tester made for this run." if tester.get("ghost") else ""
        return _clip(
            f"A test order for {tk.get('title') or 'a ticket'}: {how}. Nothing is paid.{who}"
        )

    async def cancel() -> str:
        if not seen.get("order"):
            raise Skip("No order was made.")
        state = await t.do(_forget_order, svc, seen.pop("order"))
        if state != "cancelled":
            raise Fail(f"The test order is “{state}”, not cancelled.")
        return "Cancelled; its payment page is closed."

    async def tidy() -> None:  # whatever happened above, no test order stays open
        if seen.get("order"):
            await t.do(_forget_order, svc, seen.pop("order"))

    t.after.append(tidy)
    await t.step("The list of public events answers", listing)
    await t.step("An event's page answers", page)
    await t.step("Someone new can ask for a place (a code is mailed)", ask)
    await t.step("A ticket can be bought in the test environment", buy)
    await t.step("The test order is cancelled", cancel)


TESTS: dict[str, dict[str, Any]] = {
    "follow": {
        "title": "Anyone can subscribe to public updates",
        "short": "Subscribe to updates",
        "line": "A stranger subscribes to public updates",
        "about": "The form on the website and the apps' way in: an address, a confirmation "
        "mail, the link that confirms, the link that unsubscribes.",
        "run": follow,
    },
    "apply": {
        "title": "Anyone can apply to join",
        "short": "Apply to join",
        "line": "A stranger applies, with the questions if any",
        "about": "The questions, the 6-digit code by mail, the request waiting for the "
        "stewards. Members are not told and nothing is posted.",
        "run": apply,
    },
    "tickets": {
        "title": "Anyone can buy a ticket or apply to an event",
        "short": "Buy a ticket",
        "line": "A public event: asking for a place, a test order",
        "about": "The public events, asking for a place, and a tester's order through the "
        "test environment (Stripe's test mode, the test Odoo): no real money.",
        "run": tickets,
    },
}


# ── which tests there are ───────────────────────────────────────────────────────────────────
ADDED = re.compile(r"^d-[0-9a-f]{6}$")  # the name of a test described in words (its label)
BELFRY_AGENT = "belfry"  # who runs a described test: the belfry's test agent, or an agent's key
_param_lock = threading.Lock()


def stored(svc: Any) -> dict[str, Any]:
    try:
        data = json.loads(svc.odoo.param(PARAM, "{}") or "{}")
    except Exception:  # noqa: BLE001 — unreadable: as if nothing ran yet
        data = {}
    data = data if isinstance(data, dict) else {}
    for part in ("threads", "last", "blocking", "allow", "added", "runs", "stopped"):
        if not isinstance(data.get(part), dict):
            data[part] = {}
    return data


def change(svc: Any, fn: Callable[[dict[str, Any]], Any]) -> Any:
    """Read what is kept, let FN change it, write it: one at a time (a run's result and a
    steward's click must not lose each other)."""
    with _param_lock:
        data = stored(svc)
        out = fn(data)
        svc.odoo.set_param(PARAM, json.dumps(data, sort_keys=True))
    return out


def added(svc: Any, data: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
    """The tests a steward described in words (docs/tests.md §8), by name."""
    got = (data or stored(svc))["added"]
    return {k: v for k, v in got.items() if ADDED.match(str(k)) and isinstance(v, dict)}


def specs(svc: Any, data: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
    """Every test of this belfry: the ones that come with it, then the described ones."""
    out: dict[str, dict[str, Any]] = {n: {**s, "kind": "default"} for n, s in TESTS.items()}
    for name, row in sorted(added(svc, data).items(), key=lambda kv: int(kv[1].get("at") or 0)):
        title = _clip(row.get("name") or "A test")[:80]
        what = str(row.get("what") or "")
        out[name] = {
            "title": title,
            "short": title,
            "about": what,
            "line": f"Added by {_clip(row.get('by') or 'a steward')[:60]}: {_clip(what)}",
            "kind": "added",
            "agent": str(row.get("agent") or BELFRY_AGENT),
            "owner": int(row.get("owner") or 0),
            "by": str(row.get("by") or ""),
            "by_key": str(row.get("by_key") or ""),
            "at": int(row.get("at") or 0),
        }
    return out


# ── running ─────────────────────────────────────────────────────────────────────────────────
_running: dict[str, Any] = {"at": 0.0, "names": [], "all": [], "by": "", "started": 0}
_home: dict[str, Any] = {"app": None, "tasks": set()}


def running() -> list[str]:
    if _running["names"] and time.time() - _running["at"] < RUN_MAX:
        return list(_running["names"])
    return []


def progress() -> dict[str, Any]:
    """The run going on, for the console: every test of it, the ones still to end, who started
    it and when. Empty when none."""
    left = running()
    if not left:
        return {}
    return {
        "all": list(_running.get("all") or left),
        "left": left,
        "by": str(_running.get("by") or ""),
        "started": int(_running.get("started") or 0),
    }


def _status(steps: list[Step]) -> str:
    if any(s.status == FAILED for s in steps):
        return FAILED
    return PASSED if any(s.status == PASSED for s in steps) else SKIPPED


async def _one(app: Any, svc: Any, name: str, by: str) -> Result:
    t0, at = time.monotonic(), int(time.time())
    transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 0))
    async with httpx.AsyncClient(transport=transport, timeout=60) as client:
        t = T(app, svc, client, name)
        try:
            if not own(svc):
                t.steps.append(
                    Step(
                        "The belfry's own register",
                        SKIPPED,
                        "Tests need the belfry's own register.",
                    )
                )
            else:
                await TESTS[name]["run"](t)
        except _Stop:
            pass
        finally:
            await _clean(t)
    return Result(name, _status(t.steps), t.steps, round(time.monotonic() - t0, 2), at, by)


def forget(svc: Any) -> None:
    """Everything at the tests' domain goes (register.selftest_forget): codes, waiting
    requests, follows, contacts, and a tester the tests made."""
    if own(svc) and hasattr(svc.odoo, "selftest_forget"):
        svc.odoo.selftest_forget(DOMAIN)


async def _clean(t: T) -> None:
    """Nothing of a test stays: its order, its people, its watches. Said as a last step only
    when it could not be done."""
    try:
        for fn in t.after:
            await fn()
        await t.do(forget, t.svc)
    except Exception as exc:  # noqa: BLE001
        log.exception("tests: %s: cleaning up failed", t.name)
        t.steps.append(
            Step(
                "Nothing is left behind",
                FAILED,
                f"Cleaning up stopped with an error ({type(exc).__name__}): look at the "
                "stewards' requests, the followers and the test orders.",
            )
        )
    finally:
        for address in t.watching:
            mailer.unwatch(address)


async def _described(app: Any, svc: Any, name: str, spec: dict[str, Any], by: str) -> Result:
    """A test described in words: its agent runs it (testagent.py). A runner that breaks is
    not a failed test: skipped, said in plain words."""
    from . import testagent

    at = int(time.time())
    try:
        return await testagent.run(app, svc, name, spec, by)
    except Exception as exc:  # noqa: BLE001
        log.exception("tests: %s: the test agent stopped", name)
        words = f"The test agent stopped with an error ({type(exc).__name__})."
        return Result(name, SKIPPED, [Step("The test agent runs it", SKIPPED, words)], 0, at, by)


async def run(
    app: Any, names: list[str] | None = None, by: str = "", before: str = ""
) -> list[Result]:
    """Run the tests NAMES (all of them when none), one after the other; each result is kept
    and posted as a message in its thread. One run at a time: [] when one is going on."""
    if running():
        return []
    svc = app.state.services
    _running.update(at=time.time(), names=["…"], all=[], by=by, started=int(time.time()))
    out: list[Result] = []
    try:
        sp = await run_in_threadpool(specs, svc)
        names = [n for n in (names or list(sp)) if n in sp]
        if not names:
            return []
        _running.update(names=list(names), all=list(names))
        # what a run that stopped halfway left (the service restarted under it)
        await run_in_threadpool(forget, svc)
        for name in names:
            _running["at"] = time.time()
            if sp[name]["kind"] == "default":
                res = await _one(app, svc, name, by or "the belfry")
            else:
                res = await _described(app, svc, name, sp[name], by or "the belfry")
            res.title, res.before = sp[name]["title"], before if before in BEFORE else ""
            try:
                await run_in_threadpool(record, svc, res, sp[name])
            except Exception:  # noqa: BLE001 — the result is returned whatever the record
                log.exception("tests: %s: the result could not be recorded", name)
            log.info("tests: %s %s in %.1f s (by %s)", name, res.status, res.seconds, res.by)
            out.append(res)
            _running["names"] = [n for n in _running["names"] if n != name]
    finally:
        _running.update(at=0.0, names=[], all=[])
    return out


def start(app: Any, names: list[str] | None, by: str) -> bool:
    """Start a run behind the answer (the console's buttons). False: one is going on."""
    if running():
        return False
    _running.update(at=time.time(), names=list(names or ["…"]), all=list(names or []), by=by)
    task = asyncio.get_running_loop().create_task(_started(app, names, by))
    _home["tasks"].add(task)
    task.add_done_callback(_home["tasks"].discard)
    return True


async def _started(app: Any, names: list[str] | None, by: str) -> None:
    _running.update(at=0.0, names=[])  # run() takes it from here
    await run(app, names, by)


def wanted_before(svc: Any, what: str) -> bool:
    """Whether the tests run before WHAT (TESTS_BEFORE: both unless the belfry says otherwise;
    ``off`` for none)."""
    raw = str(getattr(svc.settings, "tests_before", "") or "")
    return what in BEFORE and what in {w.strip() for w in raw.replace(",", " ").split()}


def blocking(svc: Any, name: str) -> bool:
    """A test's "blocking" option: its failure stops an update or a new website version. On
    unless a steward turned it off (the console's page)."""
    return stored(svc)["blocking"].get(name) is not False


def set_blocking(svc: Any, name: str, on: bool) -> None:
    def do(data: dict[str, Any]) -> None:
        if name not in specs(svc, data):
            raise ValueError("unknown")
        data["blocking"][name] = bool(on)

    change(svc, do)
    log.info("tests: %s is %s", name, "blocking" if on else "not blocking")


def allow(svc: Any, what: str, now: float | None = None, by: str = "") -> int:
    """A steward goes ahead anyway (``belfry tests allow website|update``, or the console's
    "Update anyway"): the next WHAT, within ALLOW_SECONDS, is not stopped by a failed test.
    Used once. Returns until when. BY (a partner's id, or "the server") is logged."""
    if what not in BEFORE:
        raise ValueError("unknown")
    until = int(time.time() if now is None else now) + ALLOW_SECONDS

    def do(data: dict[str, Any]) -> None:
        data["allow"][what] = until
        data["stopped"].pop(what, None)

    change(svc, do)
    log.warning(
        "tests: the next %s may go ahead whatever the tests say (asked by %s)",
        what,
        by or "the server",
    )
    return until


def _allowed(svc: Any, what: str) -> bool:
    until = change(svc, lambda data: data["allow"].pop(what, 0))  # used, or too old: gone
    return bool(until) and int(until) >= time.time()


def stopped(svc: Any, data: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
    """What the tests stopped and nobody let through since: ``{"update" | "website":
    {"names": [tests], "at"}}`` (the console's red box)."""
    got = (data or stored(svc))["stopped"]
    return {
        w: v
        for w, v in got.items()
        if w in BEFORE and isinstance(v, dict) and isinstance(v.get("names"), list)
    }


def blocked_words(svc: Any, what: str, names: list[str]) -> str:
    """What a stopped update or website version says (fixed words and the tests' own titles)."""
    thing = "the website was not updated" if what == "website" else "the update did not start"
    sp = specs(svc)
    titles = "; ".join(f"“{sp[n]['title']}”" for n in names if n in sp)
    host = httpx.URL(getattr(svc.settings, "console_url", "") or "").host or "belfry.<domain>"
    return (
        f"The belfry's tests failed, so {thing}: {titles}. See {host}/tests for what failed. "
        f"To go ahead anyway, a steward runs on the server: belfry tests allow {what}"
    )


def _note_gate(svc: Any, what: str, hard: list[str]) -> None:
    def do(data: dict[str, Any]) -> None:
        if not hard:
            data["stopped"].pop(what, None)
            return
        data["stopped"][what] = {"names": list(hard), "at": int(time.time())}
        for n in hard:
            for row in (data["last"].get(n), (data["runs"].get(n) or [None])[0]):
                if isinstance(row, dict):
                    row["stopped"] = True

    change(svc, do)


async def gate(app: Any, what: str) -> dict[str, Any]:
    """Before a new version of the website goes live (``website``) or an update (``update``):
    every test runs and is recorded. → ``{"ran", "blocked": [names], "warned": [names],
    "allowed", "message"}``: BLOCKED are the failed blocking tests (the caller stops), WARNED
    the failed ones that only warn. A skipped test never blocks and never warns. A steward's
    ``allow`` empties BLOCKED once. When the tests can't run at all (a run is going on, or they
    stop with an error) nothing is blocked."""
    out: dict[str, Any] = {"ran": False, "blocked": [], "warned": [], "allowed": False}
    svc = app.state.services
    if not wanted_before(svc, what):
        return out
    try:
        got = await run(app, None, BY[what], before=what)
    except Exception:  # noqa: BLE001 — a broken runner is not a failed test
        log.exception("tests: the run before %s stopped", what)
        return out
    failed = [r.name for r in got if r.status == FAILED]
    out["ran"] = bool(got)
    if not got:
        return out
    hard = [n for n in failed if await run_in_threadpool(blocking, svc, n)]
    out["warned"] = [n for n in failed if n not in hard]
    if out["warned"]:
        log.warning("tests: before %s: failed, not blocking: %s", what, ", ".join(out["warned"]))
    if hard and await run_in_threadpool(_allowed, svc, what):
        log.warning("tests: before %s: failed: %s; a steward allowed it", what, ", ".join(hard))
        out["allowed"], out["warned"], hard = True, out["warned"] + hard, []
    await run_in_threadpool(_note_gate, svc, what, hard)
    if hard:
        out["blocked"] = hard
        out["message"] = await run_in_threadpool(blocked_words, svc, what, hard)
        log.warning("tests: before %s: stopped by %s", what, ", ".join(hard))
    return out


async def before(svc: Any, what: str) -> dict[str, Any] | None:
    """``gate`` for code that has no app at hand (website.publish_from). None: no service."""
    app = _home["app"]
    if app is None or getattr(app.state, "services", None) is not svc:
        return None  # not the running service's own (a command, a test's bare services)
    return await gate(app, what)


# ── the record: a thread per test, a message per run ────────────────────────────────────────
def last(svc: Any, data: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
    data = data or stored(svc)
    sp = specs(svc, data)
    return {k: v for k, v in data["last"].items() if k in sp and isinstance(v, dict)}


def runs(svc: Any, name: str, data: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """The newest runs of a test (RUNS_KEPT of them; all are in its thread)."""
    got = (data or stored(svc))["runs"].get(name)
    return [r for r in got if isinstance(r, dict)] if isinstance(got, list) else []


def thread_template(name: str, spec: dict[str, Any] | None = None) -> dict[str, Any]:
    """A test's thread: a kind 9 in the tests' group, labelled with the test it is (NIP-32).
    A described test (docs/tests.md §8) says who added it (``by``) and, when a steward's own
    agent runs it, which agent (``p``: the agent is mentioned, so it hears of it)."""
    spec = spec or {**TESTS[name], "kind": "default"}
    tags = [
        ["h", GROUP],
        ["subject", spec["title"]],
        ["L", LABEL_TEST],
        ["l", name, LABEL_TEST],
        ["client", CLIENT],
    ]
    if re.fullmatch(r"[0-9a-f]{64}", str(spec.get("by_key") or "")):
        tags.append(["by", spec["by_key"]])
    if re.fullmatch(r"[0-9a-f]{64}", str(spec.get("agent") or "")):
        tags.append(["p", spec["agent"]])
    return {"kind": 9, "content": f"**{spec['title']}**\n\n{spec['about']}", "tags": tags}


MARK = {PASSED: "✓", FAILED: "✗", SKIPPED: "–"}
SAID = {PASSED: "Passed", FAILED: "Failed", SKIPPED: "Skipped"}


def report(res: Result) -> str:
    """A run in plain words (the message's text)."""
    skipped = sum(1 for s in res.steps if s.status == SKIPPED)
    head = f"**{SAID[res.status]}** in {res.seconds:.1f} s · run by {res.by}"
    if res.status == PASSED and skipped:
        head += f" · {skipped} step{'s' if skipped != 1 else ''} skipped"
    lines = [head, ""]
    if res.said:
        lines += [res.said, ""]
    for s in res.steps:
        line = f"{MARK[s.status]} {s.title}"
        if s.words:
            line += (": " if s.status != SKIPPED else " (skipped: ") + s.words
            line += ")" if s.status == SKIPPED else ""
        lines.append(line)
    return "\n".join(lines).rstrip()


def reply_tags(root: dict[str, Any]) -> list[list[str]]:
    """A reply in a test's thread (NIP-22)."""
    author = root["pubkey"]
    return [
        ["h", GROUP],
        ["E", root["id"], "", author],
        ["K", "9"],
        ["P", author],
        ["e", root["id"], "", author],
        ["k", "9"],
        ["p", author],
    ]


def run_template(res: Result, root: dict[str, Any]) -> dict[str, Any]:
    """A run: a kind 1111 reply (NIP-22) in the test's thread, its status a NIP-32 label on
    the reply itself. Screenshots, when a runner has some, ride as ``imeta`` tags (NIP-92),
    their addresses at the end of the text as on any message with pictures."""
    shots = [t for t in res.shots if isinstance(t, list) and t[:1] == ["imeta"]]
    urls = [p[4:] for t in shots for p in t[1:] if isinstance(p, str) and p.startswith("url ")]
    content = report(res) + ("\n\n" + "\n".join(urls) if urls else "")
    return {
        "kind": 1111,
        "content": content,
        "tags": [
            *reply_tags(root),
            ["L", LABEL_STATUS],
            ["l", res.status, LABEL_STATUS],
            *shots,
            ["client", CLIENT],
        ],
    }


def _tag(e: dict[str, Any], k: str) -> str:
    return next((t[1] for t in e.get("tags") or [] if len(t) > 1 and t[0] == k), "")


def ensure_group(svc: Any, relay: Any, sign: Any, also: list[str] | None = None) -> None:
    """``tests``: a closed channel of the stewards, made by the groups key; every admin of
    the belfry is put in (as one of its stewards), once. ALSO: agents that run a described
    test, put in as plain members (they read the thread and answer in it)."""
    from . import agentrequests, followers

    made = relay.query(
        [
            {"kinds": [39000], "#d": [GROUP], "limit": 1},
            {"kinds": [9007], "#h": [GROUP], "limit": 1},
        ],
        sign,
    )
    if not made:
        followers._publish(relay, sign, 9007, [["h", GROUP], ["closed"]])
        followers._publish(
            relay,
            sign,
            9002,
            [["h", GROUP], ["name", GROUP_NAME], ["about", GROUP_ABOUT], ["closed"]],
        )
        log.info("tests: made the group %s", GROUP)
    lists = relay.query([{"kinds": [39002], "#d": [GROUP], "limit": 1}], sign)
    inside = {t[1] for e in lists for t in e.get("tags") or [] if len(t) > 1 and t[0] == "p"}
    for a in agentrequests.admins(svc):
        pk = a.get("pubkey")
        if pk and pk not in inside:
            followers._publish(
                relay, sign, 9000, [["h", GROUP], ["p", pk, "admin"], ["role", "admin"]]
            )
            inside.add(pk)
    for pk in also or []:
        if re.fullmatch(r"[0-9a-f]{64}", pk or "") and pk not in inside:
            followers._publish(relay, sign, 9000, [["h", GROUP], ["p", pk]])


def find_thread(
    svc: Any,
    relay: Any,
    sign: Any,
    name: str,
    data: dict[str, Any],
    spec: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The test's thread (id and author), made when the relay has none."""
    want = data["threads"].get(name)
    found = relay.query(
        [{"kinds": [9], "ids": [want]}]
        if want
        else [{"kinds": [9], "#h": [GROUP], "#l": [name], "limit": 20}],
        sign,
    )
    for e in found:
        if e.get("kind") == 9 and _tag(e, "h") == GROUP and _tag(e, "l") == name:
            return e
    event = sign({**thread_template(name, spec), "created_at": int(time.time())})
    relay.publish(event, sign)
    return event


def record(svc: Any, res: Result, spec: dict[str, Any] | None = None) -> Result:
    """Keep the result (the console's page) and post it as a message in the test's thread.
    Without a groups relay only the first happens. A run that is a message already (an agent
    of a steward's answered in the thread itself, testagent.py) is not posted twice."""
    from . import followers

    data = stored(svc)
    try:
        got = followers._relay(svc)
        if got is not None:
            relay, sign = got
            ensure_group(svc, relay, sign)
            root = find_thread(svc, relay, sign, res.name, data, spec)
            res.thread = root["id"]
            if not res.event:
                event = sign({**run_template(res, root), "created_at": int(time.time())})
                relay.publish(event, sign)
                res.event = event["id"]
    except Exception as exc:  # noqa: BLE001 — the relay is down: the result is still kept
        log.warning("tests: %s: the run was not posted: %r", res.name, exc)

    def keep(data: dict[str, Any]) -> None:
        row = res.public()
        if res.thread:
            data["threads"][res.name] = res.thread
        data["last"][res.name] = row
        data["runs"][res.name] = [row, *runs(svc, res.name, data)][:RUNS_KEPT]

    change(svc, keep)
    return res


def thread_url(svc: Any, thread: str) -> str:
    """The test's thread in the chat."""
    domain = svc.settings.nip05_domain
    if not thread or not re.fullmatch(r"[0-9a-f]{64}", thread) or not domain:
        return ""
    return f"https://chat.{domain}/#/c/{GROUP}/thread/{thread}"


# ── the command line ────────────────────────────────────────────────────────────────────────
SERVICE = "http://127.0.0.1:8100"  # the running service, from inside its own container
CLI_WAIT = 3600  # a run with agents' tests takes minutes


def _ask(settings: Any, path: str, body: dict[str, Any]) -> httpx.Response | None:
    try:
        return httpx.post(
            SERVICE + path,
            json=body,
            headers={"Authorization": f"Bearer {settings.hook_token}"},
            timeout=CLI_WAIT,
        )
    except httpx.HTTPError as exc:
        print(f"the service did not answer: {type(exc).__name__}")
        return None


def cli(settings: Any, action: str, names: list[str], why: str = "") -> int:
    """``belfry tests`` / ``belfry tests run [NAME…]`` / ``belfry tests allow website|update``:
    everything happens in the running service (its mails are caught there); this only asks and
    prints. Exit 1: a test failed; 2: could not be asked; 3 (with ``--before``): a blocking test
    failed, the caller stops."""
    if action == "allow":
        if len(names) != 1 or names[0] not in BEFORE:
            print("usage: belfry tests allow website|update")
            return 2
        r = _ask(settings, "/internal/tests/allow", {"what": names[0]})
        if r is None or r.status_code != 200:
            return 2
        print(f"The next {names[0]} goes ahead whatever the tests say (within the hour, once).")
        return 0
    if action != "run":
        for name, spec in TESTS.items():
            print(f"{name:8} {spec['title']}")
        print("Tests described in words are listed in the console.")
        print("Run them: belfry tests run [NAME…]. Results: belfry.<domain>/tests")
        return 0
    r = _ask(settings, "/internal/tests/run", {"tests": names, "before": why})
    if r is None:
        return 2
    if r.status_code != 200:
        said = {404: "no such test", 409: "a run is going on already"}
        print(said.get(r.status_code, f"the service answered {r.status_code}"))
        return 2
    got = r.json()
    results = got.get("results") or []
    for res in results:
        title = res.get("title") or (TESTS.get(res["name"]) or {}).get("title") or res["name"]
        print(f"{SAID.get(res['status'], '?'):8} {title} ({res['seconds']:.1f} s)")
        if res.get("said"):
            print(f"  {res['said']}")
        for s in res.get("steps") or []:
            words = f": {s['words']}" if s.get("words") else ""
            print(f"  {MARK.get(s['status'], '?')} {s['title']}{words}")
    if why:
        if got.get("allowed"):
            print("A steward allowed it: going ahead although tests failed.")
        if got.get("blocked"):
            print(got.get("message") or "A blocking test failed.")
            return 3
        return 0
    return 1 if any(res["status"] == FAILED for res in results) else 0


__all__ = [
    "TESTS",
    "DOMAIN",
    "GROUP",
    "Result",
    "Step",
    "run",
    "start",
    "running",
    "progress",
    "before",
    "gate",
    "allow",
    "stopped",
    "blocking",
    "set_blocking",
    "record",
    "last",
    "runs",
    "specs",
    "added",
    "change",
    "quiet",
    "thread_url",
    "ghost_tester",
]
