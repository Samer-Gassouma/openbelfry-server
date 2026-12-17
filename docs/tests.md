# The belfry's own tests

Rule SRV-97 (docs/requirements/server.md; owner, 2026-12-17). Code: `selftests.py` (the runner,
the record, the gate), `selftestspage.py` (the console page and the command line's way in),
`mailer.py` (`watch`), `register.selftest_forget`. Built 2026-12-17. Only run against fakes so
far: see §9.

A belfry tests, on itself, what a visitor must be able to do. The tests run

- **by themselves** before an update of the belfry and before a new version of the website
  goes live (§6);
- **by hand**: the console's page `belfry.<domain>/tests` (stewards only), or `belfry tests run`
  on the server.

Each test has a **blocking** option, on by default: a failed blocking test stops the update or
the website version; a failed test that is not blocking only warns.

## 1. The tests that come with every belfry

| name | what it proves | steps |
|---|---|---|
| `follow` | Anyone can subscribe to public updates | the website's form (`POST /follow`) takes an address · a confirmation mail is written · the link in the mail confirms · the apps' way in (`POST /api/v1/follow`) takes an address and writes the mail too · the link to unsubscribe works |
| `apply` | Anyone can apply to join | new accounts can be made (the signer's seed is unlocked) · the questions can be read (the charter's agreements; all are ticked) · the form is taken and a code is mailed (`/apply/start`) · a wrong code is refused · the right code stores the request (`/apply/verify`) · the visitor sees their request waiting (`/apply/status`) · the stewards have it in their list |
| `tickets` | Anyone can buy a ticket or apply to an event | the list of public events answers · an event's page answers (API and page) · someone new can ask for a place: a code is mailed (`/events/<d>/apply`; the code is not entered, so nothing is stored) · a ticket can be bought in the test environment (a tester's order, §3) · the test order is cancelled |

A step is **passed**, **failed** or **skipped**, with plain words and how long it took. A failed
step ends its test (what follows would fail for the same reason). A step is skipped when the
belfry has nothing to try it on or is not set up for it, and says which: "No public event is
coming up", "Not set up: there is no tester…", "Not set up: the test environment. Still to do
in the console: connect Stripe (Plugins → Stripe → Test)…". The belfry's own refusals by rule
(429, and 403 / 409 / 410 with the API's own message) skip a step; any other answer fails it.

A test is **failed** when a step failed, **passed** when none failed and at least one passed
(the run says how many were skipped), **skipped** when every step was.

Tests need the belfry's own register (`REGISTER=belfry`); with Odoo as the register every test
is skipped.

## 2. How a run works

The runner calls the belfry's own endpoints from inside the service: the same routes a browser
reaches, without the proxy, DNS or TLS in front (§9). Each visitor is a new key made for the
run; signed calls carry NIP-98 like an app's. One run at a time.

**Nobody is mailed.**

- A test's people have addresses under `belfry-tests.invalid`. `.invalid` can never receive
  mail (RFC 2606); the mailer never hands an address under it to the mail provider, whoever
  asked.
- A run *watches* the addresses it uses (`mailer.watch`). A mail with a watched address in
  `To` is kept in memory for the run and handed to nobody, its copies (Cc) included; for the
  code that sent it, it counts as sent. The run reads the confirmation link or the 6-digit code
  from the mail it caught: that is how "a mail would be sent" is proven.
- For the ticket test the **tester's** own address is watched for the time of the run, so the
  order's mails (and their Cc) are caught too. A tester's real purchase made at that very
  moment would lose its mail; runs take seconds.

**Members hear nothing.** The request to join that `apply` stores is one of a watched address
under the tests' domain (`selftests.quiet`): it is not posted in "Requests to join", no account
is made in the signer for it, and the admins get no mail and no push
(`joinrequests.post_applicant`, `applyverified.notify`). The test reads it in the stewards'
list in the register instead. What this leaves untested is in §9.

**Nothing stays.** At the end of each test, and at the start of the next run (should the
service have restarted under one): `register.selftest_forget` deletes the codes, the waiting
requests without a message, the follows and the contacts whose address is under the tests'
domain (never a contact that holds a pass, never anything outside `.invalid`); the test order
is cancelled and the mails it still had to send are dropped; every watch ends. When cleaning up
fails, the test fails with a last step "Nothing is left behind".

## 3. The ticket test and money

Buying uses the test environment of docs/sales.md §9 and nothing else. The order is made with
the proven address of an existing **tester**, which alone makes it a test order: Stripe's test
mode, the test Odoo, no place taken, never an account made.

- No tester: skipped, "Not set up: there is no tester". The run never makes one (a tester is a
  member with a signer account; making one would be seen by everyone).
- The test environment can't sell (`ticketsales.missing(…, "test")`): skipped, with that
  sentence.
- No ticket with a price on sale at a public event: skipped.
- Card when the test Stripe key is set (a Checkout session is opened; nobody pays), else
  invoice (made in the test Odoo, or a transfer reference without Odoo).
- The answer must say `"test": true`; if it ever did not, the test fails and the order is
  cancelled at once.
- Then `sales.cancel`: the Stripe session expires, a test invoice gets its credit note.

Each run that reaches this step leaves a cancelled test order in the console's "Test orders"
and, with a test Odoo, an invoice and its credit note there.

## 4. The record: a test is a thread, a run is a message

Existing kinds and tags only.

**The channel.** `tests`, on the groups relay, made by the groups key when the first run is
recorded: kind 9007 and 9002 with `["closed"]`, name "Tests". The belfry's admins are put in as
its stewards (kind 9000, `["p", key, "admin"]`, `["role", "admin"]`), each once, checked at
every recorded run.

**A test's thread**: one kind 9 by the groups key.

```json
{"kind": 9, "content": "**Anyone can subscribe to public updates**\n\n<what it tries>",
 "tags": [["h", "tests"], ["subject", "Anyone can subscribe to public updates"],
          ["L", "belfry/test"], ["l", "follow", "belfry/test"], ["client", "belfry-tests"]]}
```

The NIP-32 self-label `belfry/test` names the test. The belfry keeps the thread's id (register
param `belfry.tests`); a thread lost there is found again by its label, else made anew.

**A run**: one kind 1111 (NIP-22) reply in that thread, by whoever ran the test (the groups key
for the belfry's own runs).

```json
{"kind": 1111, "content": "**Failed** in 1.2 s · run by Ada\n\n✓ The website's form takes an address\n✗ A confirmation mail is written: No mail was written for the address.",
 "tags": [["h", "tests"], ["E", "<thread>", "", "<its author>"], ["K", "9"], ["P", "<its author>"],
          ["e", "<thread>", "", "<its author>"], ["k", "9"], ["p", "<its author>"],
          ["L", "belfry/test-status"], ["l", "failed", "belfry/test-status"],
          ["client", "belfry-tests"]]}
```

The status is a NIP-32 self-label on the run itself: `passed`, `failed` or `skipped`. A test's
state is the label of the newest run in its thread. "run by" is a steward's name, "the command
line", or "the belfry, before an update" / "…before a website update".

**Screenshots** (design, not built): `imeta` tags on the run's message, as on any message with
pictures. The belfry's own runner has no browser and takes none; a test agent that drives a
browser (§8) uploads its pictures to Blossom and attaches them to its run.

The last result of each test is also kept in the register (param `belfry.tests`: `last`,
`threads`, `blocking`, `allow`), so the console's page needs no relay; without a groups relay a
run is only kept there.

## 5. The console: `belfry.<domain>/tests`

Stewards (the belfry's admins) only; in the menu under Belfry. Each test: its title (a link to
its thread in the chat, `chat.<domain>/#/c/tests/thread/<id>`), what it tries, the last status
(Passed, Failed, Skipped, Never run, Running…), the steps of the last run in plain words, when
and by whom, **Run**; whether it is blocking, with a button to change that. **Run all** on top.
A run goes on behind the page; reloading shows its result. Forms carry the console's csrf and
answer with fixed messages; nothing from the address is shown. No canvas board exists for this
page yet (§10).

## 6. Before an update and before a website version

Setting `TESTS_BEFORE` (default `website update`; `off`, or empty, for only by hand).

- **A website version** (`website.publish_from`: an approved proposal, the publish button, the
  API; and `belfry homepage publish` on the server): every test runs first, recorded as "run by
  the belfry, before a website update".
- **An update** (`belfry update`, also the console's "Update now"): the same, "before an
  update".

Then (`selftests.gate`):

- a failed **blocking** test stops it. The message (fixed words and the tests' titles): "The
  belfry's tests failed, so the website was not updated: “Anyone can subscribe to public
  updates”. See belfry.<domain>/tests for what failed. To go ahead anyway, a steward runs on the
  server: belfry tests allow website". A stopped website version raises the publish's usual
  error with these words (the proposal's note, the API's answer); a stopped update ends
  `belfry update` with them (the console's Status shows the last lines).
- a failed test that is **not blocking** warns (the log, the run's message) and it goes ahead.
- **Going ahead anyway**: `belfry tests allow website|update` on the server lets the next one
  through, once, within an hour. `BELFRY_SKIP_TESTS=1 belfry update` skips the run altogether.
- When the tests can't run (a run is going on already, the runner itself breaks, the service
  does not answer the command line) nothing is stopped: a belfry that is down must stay
  updatable.

## 7. The command line

- `belfry tests`: the list.
- `belfry tests run [NAME…]`: runs them in the running service and prints each step. Exit 1
  when a test failed, 2 when the service could not be asked.
- `belfry tests run --before update|website`: the gate's run; exit 3 when a blocking test
  failed.
- `belfry tests allow website|update`: §6.

They go through `POST /internal/tests/run` and `/internal/tests/allow` on the service (the
hook token; `/internal/*` is refused by the proxy on every host).

## 8. Tests added by describing them (design, not built)

SRV-97: "More tests are added by describing them to a test agent (one's own agent, or a
belfry-run agent with an OpenRouter key)."

- A steward writes the test as a new message in `tests`: what a visitor should be able to do.
  That message is the test's thread. Its blocking option is asked when it is made.
- The test agent (a steward's own agent, or one the belfry runs) answers in the thread with
  runs: the same kind 1111 with the `belfry/test-status` label, its steps in words, screenshots
  as `imeta`. It must use the tests' people (`…@belfry-tests.invalid`) and a tester for
  anything paid; how an outside agent gets its mails caught (it can't `watch` from outside) is
  open: an endpoint for stewards' agents that opens a watched address and returns what was
  caught.
- Before an update or a website version the belfry asks each such test for a fresh run and
  waits for a run newer than its question, from an author who may answer (a steward's agent,
  the belfry's agent). How it asks (a message in the thread the agent watches) and how long it
  waits are open.
- Open as a wire question (N-0): whether a described test's thread should carry a tag that
  says it is a test and names it (the built-in ones use the `belfry/test` self-label), and
  where its blocking option lives (today: the register).

## 9. What a run does not prove

- **The way in from outside.** The runner is inside the service: the proxy's routes, its rate
  limits, DNS and certificates are not exercised.
- **Real delivery.** The mail is caught before the provider: a paused provider, a wrong key or
  a rejected sender is not seen.
- **The request as a message.** `apply` does not post in "Requests to join", makes no account
  for the applicant and tells no admin; accepting a request is not tried. The signer is only
  asked whether its seed is unlocked.
- **Paying.** Nobody pays the Stripe test session; the webhook, the admission and the receipt
  are not tried. The event application stops at the code.
- **Live relays and providers.** Nothing here has run against a real relay, signer, Stripe or
  Odoo yet: the channel `tests` and its messages on zooid (a closed, non-private channel; who
  can read it), the `#l` lookup, Stripe's test mode, a test Odoo's invoice and credit note.

## 10. Open

1. Who reads `tests`: it is closed (only its stewards write) but not private, since a private
   group's content is encrypted by the apps (docs/encrypted.md) and the belfry's messages here
   are plain. The apps list it for every member (a closed channel they can ask to join) and any
   member can read it on the relay. Stewards-only reading needs
   either the belfry writing format 3 into a private group, or another rule.
2. Whether `apply` should post a real request and delete it (members see it for a moment; a
   signer account stays per run) so that the message path is proven.
3. Whether the ticket test may make its own hidden tester when the belfry has none.
4. The run before every website version adds its time (seconds; more with Stripe and Odoo) and
   three messages in `tests` each time.
5. The console page has no board.
