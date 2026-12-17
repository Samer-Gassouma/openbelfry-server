# The belfry's own tests

Rule SRV-97 (docs/requirements/server.md; owner, 2026-12-17). Code: `selftests.py` (the runner,
the record, the gate), `selftestspage.py` (the console page and the command line's way in),
`mailer.py` (`watch`), `register.selftest_forget`; `testagent.py` and `testbrowser.py` (tests
described in words, §8). Built 2026-12-17. Only run against fakes so far: see §9 and §10.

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
| `mail` | Outside e-mail reaches a group and the reply goes out | a group with its own address is made for the test · the belfry takes mail for the group's address (`/internal/mail/rcpt`) · an e-mail from outside is taken (`/internal/mail/data`) · it shows in the group as an e-mail (a card by the belfry) · a reply as the group leaves for the sender (From the group's address, To the sender, In-Reply-To and References name their e-mail) · what went out shows in the group · the sender's answer lands in the same thread · the test's group is removed |

`apply` has two more steps since 2026-12-17, done signed in as the tests' ghost people (§11):
a steward who is signed in sees the request (with the address); a member sees it without the
address and cannot answer it (403).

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
the proven address of a **tester**, which alone makes it a test order: Stripe's test mode, the
test Odoo, no place taken, never an account made.

- No tester on this belfry: the test makes its own for the run (`selftests.ghost_tester`): a
  contact at the tests' domain with the tester's flag and a guest pass marked `selftest`, for
  today only. No account in the signer, no key, no mail, no welcome, no channel: nobody sees
  it. It goes with the tests' other people when the test ends (`register.selftest_forget`).
  The step says "The buyer was a tester made for this run."
- An address under the tests' domain that is **not** a tester's can never order: `POST
  /checkout` answers 409 `test_only`. A test can therefore never make a live order.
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

**Screenshots**: `imeta` tags (NIP-92) on the run's message, their addresses at the end of its
text, as on any message with pictures. The three built-in tests have no browser and take none;
a test agent (§8) attaches its own.

The results are also kept in the register (param `belfry.tests`: `last`, `runs` (the five
newest per test), `threads`, `blocking`, `allow`, `stopped`, and `added`, the tests described
in words), so the console's page needs no relay; without a groups relay a run is only kept
there.

## 5. The console: `belfry.<domain>/tests`

Stewards (the belfry's admins) only; in the menu under Belfry. Built to the boards
console/tests, tests-running, tests-add and tests-blocked of the canvas "Belfry · Console".

- **The list**: "Tests", **Run all**, "Run by themselves before the belfry is updated or the
  website published, and by hand.", a line about the last run ("Last run 2 h ago, by Ada · 3 of
  4 passed", "Before the update, …"), then "Defaults · 3" and "Added · N". A row: the test's
  short name, a lock and "Blocking" when it is, its line, the status (Passed, Failed, Skipped,
  Never run; Running or Waiting during a run) and when. **Add a test** at the end.
- **During a run**: the button reads "Running 2 of 4…", the line "Started by Ada, just now";
  the page asks `GET /tests/state.json` every few seconds and shows itself again when a test
  ended (`static/tests.js`).
- **A test**, opened in the column to the right (`/tests/t/<name>`): "Default test · a thread
  in #tests (closed)" or "Added by Ada · …", **What it checks**, the **Blocking** switch ("If
  it fails, the update or the publish waits"), **Runs**: the five newest as messages (who ran
  it, when, "before the update, stopped it", the status, the words, the steps, the
  screenshots), **Open in chat** (`chat.<domain>/#/c/tests/thread/<id>`) and **Run**. A
  described test also has "Change this test" and "Remove it" (asked first).
- **Stopped** (a blocking test failed before an update or a website version): a red box
  "Update stopped. A blocking test failed: Buy a ticket. Fix it and run it again, or a steward
  can update anyway." with **Run it again** (the tests that stopped it) and **Update anyway**.
  Update anyway asks first ("Update anyway? The belfry updates although this test failed: …"),
  then does what `belfry tests allow update` does (§6), written in the log with who did it, and
  asks for the update at once (the console's own "Update now": the button says "Updating…").
  For a website version the box says "Website update stopped" and **Publish anyway** lets the
  next version through: the steward approves it again. The box goes when a steward went ahead
  or the next run before that thing passes.

Forms carry the console's csrf and answer with fixed messages; nothing from the address is
shown (a test's name in a path only picks a test).

## 6. Before an update and before a website version

Setting `TESTS_BEFORE`: words apart by spaces or commas, any case. `website`, `update`,
`deploy` (§12); `all` for the three; `off`, or empty, for only by hand. Default
`website update deploy`. A belfry whose settings say `website update` (the default before
2026-12-17, written out) keeps exactly that: nothing runs around its deploys.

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
- a **skipped** test never stops anything and never warns, whatever its option.
- **Going ahead anyway** is a steward's: `belfry tests allow website|update` on the server, or
  **Update anyway** / **Publish anyway** on the console's page (§5), lets the next one through,
  once, within an hour. `BELFRY_SKIP_TESTS=1 belfry update` skips the run altogether.
- A run of all tests includes the described ones (§8); the gate treats them alike.
- When the tests can't run (a run is going on already, the runner itself breaks, the service
  does not answer the command line) nothing is stopped: a belfry that is down must stay
  updatable.

## 7. The command line

- `belfry tests`: the list.
- `belfry tests run [NAME…]`: runs them in the running service and prints each step. Exit 1
  when a test failed, 2 when the service could not be asked.
- `belfry tests run --before update|website|deploy`: the gate's run; exit 3 when a blocking
  test failed.
- `belfry tests run --after deploy`: the run right after a deploy (§12); exit 0 whatever
  failed, 2 when the service could not be asked.
- `belfry tests allow website|update|deploy`: §6, §12.
- `belfry tests ghosts`: the tests' ghost people (§11), by role, never a key or an address.
  `belfry tests ghosts remove` takes them away (409 while a run is going on); the next test
  that needs one makes it again.
- `belfry apply --anyway` (or `BELFRY_APPLY_ANYWAY=1`): §12.

They go through `POST /internal/tests/run`, `/internal/tests/allow` and
`/internal/tests/ghosts` on the service (the
hook token; `/internal/*` is refused by the proxy on every host).

## 8. Tests added by describing them

SRV-97: "More tests are added by describing them to a test agent (one's own agent, or a
belfry-run agent with an OpenRouter key)." Code: `testagent.py`, `testbrowser.py`.

### 8.1 A described test

A name, what should happen in plain words, the blocking option, and who runs it. Added,
changed and removed by a steward on the console's page (**Add a test**); at most 20.

- Kept in the register (`belfry.tests` → `added[<name>]` = `{name, what, agent, owner, by,
  by_key, at}`; `agent` is `"belfry"` or the key of one of the steward's own agents; the
  blocking option where the others keep theirs). Its name is `d-` and six hex characters.
- Its thread is the same kind 9 by the groups key with the `belfry/test` self-label (§4):
  subject = the name, content = the name and the words. Two more tags, both existing ones:
  `["by", <the steward's key>]` (who added it, as on other things the belfry writes for
  someone) and, when a steward's agent runs it, `["p", <the agent's key>]` (it is mentioned).
- A change of the words is a kind 1010 edit by the groups key (`h`, `e` = the thread, `k` 9,
  the same tags, the new content). Removing it is a kind 9005 on the thread.
- No new kind and no new tag.

### 8.2 The belfry's test agent

Named "<Community> Tester". It is not an account: its runs are written by the groups key like
the built-in tests' runs, and it spends the OpenRouter key the steward who added the test
saved for their agents (`belfryagents.saved_key`; console → Agents). Model: `TESTS_AGENT_MODEL`,
else `AGENTS_MODEL`.

A run (`testagent.run_belfry`): the model is told the test and given ten tools; each turn it
calls some, the belfry carries them out and answers with the page as text.

| tool | what it does |
| --- | --- |
| `open(url)` | opens an https address of the belfry's own domains |
| `click(text)` | clicks a button, link, tab or label by its words |
| `type(field, text)` | fills a field found by its label or placeholder; a list by a choice's words |
| `press_enter()` | Enter in the field typed in last |
| `read()` | the page now: address, title, fields, what can be clicked, its words |
| `wait(seconds)` | at most 10 |
| `screenshot(caption)` | keeps a JPEG for the run's message |
| `new_address(kind)` | `visitor`: an address at the tests' domain, watched; `tester`: a ghost tester's (§3) |
| `read_mail(address)` | the mails the belfry wrote to one of its addresses: subject, words, own links, code |
| `done(status, words)` | ends the test: `passed`, `failed` or `skipped`, one or two sentences |

**Limits, each run** (settings, read as text; empty = default): 25 turns of the model
(`TESTS_AGENT_STEPS`), 180 seconds (`TESTS_AGENT_SECONDS`), 150 000 tokens
(`TESTS_AGENT_TOKENS`), 0.50 US dollars when OpenRouter says the cost (`TESTS_AGENT_COST`);
600 tokens an answer, 6 screenshots, 5 visitor addresses. A limit reached = **failed**, with
the limit in words. Pages the model read more than three pages ago are cut to their first
lines, so a long run does not pay for them again at every turn. Screenshots are never sent to
the model.

**Only the belfry's own sites.** `open` refuses anything that is not https on one of the
belfry's own names (`domains.own_name`), and the browser itself is told to fail every request
to another host (CDP `Fetch`), pictures and scripts included: a payment provider's page does
not open. **Nobody real is written to**: `type` refuses any text holding an e-mail
address that is not one it got from `new_address`. **Never real money**: a visitor's address can't order (409 `test_only`, §3); a
tester's order is a test order; when the run ends every open order of its tester is cancelled.

**Skipped, not failed**, when the test could not be tried: no saved OpenRouter key, no tests'
browser, the browser or OpenRouter not answering or refusing the key, or the agent itself
saying a visitor in a browser can't try this.

**The record**: the screenshots (the ones it took and one of how it ended) are uploaded to the
belfry's Blossom as the belfry's key (`drops.upload`) and ride as `imeta` on the run's kind
1111 with the status label (§4). The message starts as any run does, then the agent's words,
then its steps ("Opened belfry.test/", "Clicked “Follow”"; never a query string, an address
or a code).

**Nothing stays**, as in §2: the watches end, the tests' people are forgotten. Not covered: an
event application a test visitor completes would leave a guest (see §10).

### 8.3 The tests' browser

A headless Chromium in its own container, compose profile `tests-browser`
(`chromedp/headless-shell`), driven by the service over the DevTools protocol
(`testbrowser.CdpBrowser`, through `wsync.connect`). On the server:

    BELFRY_TESTS_BROWSER=1 belfry config && belfry apply      # 0: off, the container goes

which sets `TESTS_BROWSER=1` and `TESTS_BROWSER_URL=http://tests-browser:9222`. No port is
published; it holds no secret and no volume; no capability, 768 MB of memory and 512
processes at most. Each run has a private window (its own cookies), closed at the end. It
reaches the belfry's sites the way anyone does, by name through the proxy, so a described test
does exercise the way in from outside (§9). The container stays up between runs (the service
has no way to start a container, by design). Measured on 2026-12-17: the image takes about
0.8 GB of disk (225 MB to download); the container 40 MB of memory idle, 80 MB after a few
pages. Without it the belfry's agent's tests are
skipped and the Add form says so.

### 8.4 A steward's own agent

The steward picks one of their own agents (an agent with its own key that is theirs; not one
the belfry runs) as the runner. The agent is put in `tests` as a plain member (kind 9000). The
shape it follows is in `skills/belfry-tests` (`belfry.<domain>/skills/tests.md`, `skills.tests`
in belfry.json).

- **The belfry asks** (`testagent.ask_own`): a kind 1111 reply in the test's thread by the
  groups key, content "Run this test now, please: nostr:<the agent's npub>", with the thread's
  reply tags and `["p", <agent>]`. No label: a message with no status label is not a run.
- **The agent answers** in the same thread with its own run: kind 1111, the same reply tags,
  `["L", "belfry/test-status"]`, `["l", "passed"|"failed"|"skipped", "belfry/test-status"]`,
  its words as content, its screenshots as `imeta` (uploaded to Blossom with its own key).
- **The belfry waits** up to 300 seconds (`TESTS_AGENT_WAIT`) for a run by that agent's key,
  newer than its question; that message is the run (the belfry posts none of its own). No
  answer in time, or the agent no longer one here: **skipped**, so a sleeping agent never
  stops an update.
- **Its visitor's mail**: `POST belfry.<domain>/api/v1/tests/mailbox` `{"test": "d-…"}`, NIP-98
  by the agent, only while the belfry waits for its run of that test (409 `no_run` otherwise,
  404 `unknown`) → `{"address", "until", "mails": [{"subject", "text", "links", "code"}]}`: one
  address at the tests' domain, watched until the run ends, and what was written to it. The
  agent can't buy as a tester this way (no endpoint gives it one): paid flows are the belfry's
  agent's.

## 9. What a run does not prove

- **The way in from outside.** The built-in tests run inside the service: the proxy's routes,
  its rate limits, DNS and certificates are not exercised. A described test run by the belfry's
  agent does go through them (§8.3).
- **Signed-in things.** A test agent is a visitor: it cannot sign in as a member, so nothing
  behind a session is tried by it. The built-in tests sign calls as the ghost people (§11),
  which proves the API's rules, not a session in a browser or the signer.
- **Real delivery.** The mail is caught before the provider: a paused provider, a wrong key or
  a rejected sender is not seen.
- **The request as a message.** `apply` does not post in "Requests to join", makes no account
  for the applicant and tells no admin; accepting a request is not tried. The signer is only
  asked whether its seed is unlocked.
- **Paying.** Nobody pays the Stripe test session; the webhook, the admission and the receipt
  are not tried. The event application stops at the code.
- **Real mail.** `mail` starts at the routes mail-in calls and ends where the provider would
  be given the message: port 25, TLS, DKIM / SPF / DMARC of a real sender (its sender is
  unproven, as a stranger's), the provider's answer and the outside mailbox are not tried.
  The group's address is its id (`pod-tests-…@domain`), not a plain alias.
- **Live relays and providers.** Nothing here has run against a real relay, signer, Stripe or
  Odoo yet: the channel `tests` and its messages on zooid (a closed, non-private channel; who
  can read it), the `#l` lookup, Stripe's test mode, a test Odoo's invoice and credit note.

## 10. Open

1. Who reads `tests`: it is closed (only its stewards write) and not encrypted (the owner's
   answer); any member can read it on the relay.
2. The belfry's test agent has no identity of its own: its runs are by the groups key, its
   name only in the console. An account for it (a key in the signer, a profile) would show a
   face in the thread, at the cost of an account that members see.
3. Decided 2026-12-17 (SRV-112): a limit reached is "skipped", like a silent own agent. Only
   what the agent itself judged false is "failed".
4. The board says a described test "answers in the test's thread with the steps it will take"
   and that a reply in the thread changes it: not built. A test is changed on the console's
   page; the agent decides its steps anew at each run.
5. A test visitor that completes an event application (code entered) leaves a guest account:
   `selftest_forget` never deletes a contact that holds a pass. The prompt does not forbid it.
6. Not run for real yet: the model's loop against OpenRouter (the tool calls' shape, the
   `usage` cost field), a run's messages on a live relay, the upload to Blossom, an own agent
   answering, the container started by `belfry apply` on a box. Tried by hand on 2026-12-17:
   `CdpBrowser` against the `chromedp/headless-shell:stable` container started with the
   compose service's limits (no capability, 768 MB, 512 processes): a public page and the chat's
   start page of a live belfry opened and read, a screenshot taken, an address of another site
   refused; and against a desktop Chromium: typing, a list, a click, a refused outside link.
7. The run before every website version adds its time and one message per test in `tests`;
   described tests add up to three minutes each (five for an own agent that does not answer).

## 11. Ghost people: a member and a steward nobody sees

Tests of signed-in things need someone to sign in as. The belfry keeps two **ghost people**
for that (`selftests.ghost`), made the first time a test needs one and reused after:

| role | name | address | what it is |
|---|---|---|---|
| `member` | Test Member | `ghost-member@belfry-tests.invalid` | a contact and an active pass, tier member |
| `steward` | Test Steward | `ghost-steward@belfry-tests.invalid` | the same; **not** a registered admin |

- **The key** is derived at each use from the belfry's hook token (HMAC) and kept nowhere; the
  signer has no account for a ghost. A test signs its calls (NIP-98) with it, as an app does.
- **Hidden by the register itself.** Their contact and pass carry `ghost`; every list, count
  and search of the register leaves them out (`Register._all`). Only a question that names one
  (its key, its contact, its address) finds it, which is what a signed call needs. So no
  Members list, directory, whois, relay allow list, statistics, digest or mention picker has
  them, without each of those having to know. They are hidden like personas too
  (`personas.keys`), also from a steward who asked to see personas.
- **Never mailed, never pushed.** The address can't get mail (`.invalid`, never handed to a
  provider); a ghost registers no device.
- **A say only during a run.** The ghost steward is in no list of admins. While a test acts as
  it (`T.ghost`, undone when the test ends), `membership.is_admin` / `is_member` answer yes
  for its key. Today that covers the requests to join (`POST /api/v1/applications`); other
  admin checks (`apps.admin_pubkeys`) do not know it. In a group a test made, the ghost
  steward is a steward by the group's own role (9000).
- **Removing them**: `belfry tests ghosts remove`. What a run forgets (`selftest_forget`)
  never touches them.
- **Groups of the tests** have ids starting `pod-tests-` and live for one run. Nobody is
  pushed about a message in one (`push.Watcher.handle`).

Not built: the test agent's browser signing in as a ghost. It needs a session the signer
knows (an account for the ghost in the signer, or a console session minted for the tests'
browser): next, with its own decision on what such a session may do.

## 12. Before and after a deploy

`belfry apply` runs the tests itself when it brings **other code** than the one applied last
(`applied.json` in the setup folder holds that commit, written when an apply ends; a change of
settings only is the same commit and runs nothing). With `deploy` in `TESTS_BEFORE` (§6):

1. **Before**, against what runs now (`belfry tests run --before deploy`, recorded as "run by
   the belfry, before a deploy"). A failed blocking test ends the apply before anything is
   pulled or restarted, exit 1, with: "The belfry's tests failed, so the new code was not
   applied: “…”. … To go ahead anyway, a steward runs on the server: belfry tests allow deploy
   (or: belfry apply --anyway)". `belfry apply --anyway`, `BELFRY_APPLY_ANYWAY=1` and
   `belfry tests allow deploy` go ahead (the first two are written in the changelog).
   When the service does not run yet (a first install) nothing is asked.
   `belfry update` has run them already before fetching (its own gate, §6): its apply does not
   run them a second time.
2. **After**, on the new code (`belfry tests run --after deploy`, "after a deploy"; the
   command is tried again for a minute while the service starts). Nothing is ever undone. Tests
   that failed, blocking or not, are told to the stewards once per apply: **one mail** to the
   admins with the tests' titles, the **runs' own messages** in `tests`, and a row **Tests** on
   the console's Status ("failing since the update of …") until a later run after a deploy
   passes.

Only a failed blocking test stops an apply. A tests' command that crashes, is not known to
the running (older) code, gets no answer or takes more than five minutes stops nothing: the
command gives up after 300 s, `timeout` ends it after 330 s, and the apply goes on.

Both runs have 240 seconds (`DEPLOY_SECONDS`). A test that could take longer than what is
left (a described test of the belfry's agent may take its 180 s; a steward's own agent is
waited for 300 s) is **not started**; the output names it ("Not run, for lack of time"). The
four defaults always fit. `BELFRY_SKIP_TESTS=1` skips both runs.

The first apply of this code on a belfry finds no `applied.json`: it counts as other code.
Its before-run asks the old code, which does not know `--before deploy`, so nothing is
stopped; its after-run is the first real one.
