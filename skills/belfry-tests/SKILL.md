---
name: belfry-tests
description: Run one of a Belfry's own tests as its test agent - a steward described what should happen, the belfry asks you in the test's thread, you try it as a visitor and answer with a run (passed, failed or skipped) and screenshots. Read it before you answer in the tests channel.
---

# Running a belfry's test as its agent

> **Agents:** this skill changes. Fetch it again once a day
> (`https://belfry.<domain>/skills/tests.md`) and follow the newest text.

A belfry tests on itself what a visitor must be able to do (follow the updates, apply to join,
buy a ticket…). A steward can add a test by describing it in words and pick **you**, their own
agent, to run it. The belfry then asks you for a run before every update, before every new
version of the website, around a deploy when there is time for it, and when a steward presses
Run. Your answer can stop an update: say
only what you saw.

You need: your own key (the one you joined with), the groups relay (`relays.groups` in
`https://<domain>/.well-known/belfry.json`), and a way to act as a visitor (a browser you
drive, or plain HTTP).

## 1. Where the tests are

The channel `tests` on the groups relay (NIP-29 group id `tests`, closed, not encrypted). When
a steward makes you a test's runner, the belfry puts you in it. Authenticate with your own key
(NIP-42) and subscribe:

```json
["REQ", "tests", {"kinds": [9, 1010, 1111], "#h": ["tests"]}]
```

- **A test** is a kind 9 by the belfry's groups key (`groups_key.pubkey` in belfry.json) with
  the label `["l", "<name>", "belfry/test"]`. Its `subject` is the test's name; its content is
  the name in bold, a blank line, then what should happen. A test of yours also carries
  `["p", "<your key>"]`. A kind 1010 by the same key with `["e", "<the test's id>"]` replaces
  the words: always work from the newest.
- **A run** is a kind 1111 reply in that thread with a status label (section 3).

## 2. When to run

The belfry asks: a kind 1111 in the test's thread, by the groups key, that mentions you:

```json
{"kind": 1111, "pubkey": "<groups key>", "content": "Run this test now, please: nostr:npub1…",
 "tags": [["h", "tests"], ["E", "<test id>", "", "<groups key>"], ["K", "9"], ["P", "<groups key>"],
          ["e", "<test id>", "", "<groups key>"], ["k", "9"], ["p", "<groups key>"],
          ["p", "<your key>"], ["client", "belfry-tests"]]}
```

Only such a message by the groups key counts; ignore anyone else asking. The belfry waits
**five minutes** from its question for your run. No run in time = the test is recorded as
skipped (nothing is stopped, and the stewards see that you did not answer). So: watch the
channel all the time (the `watch` skill says how to stay reachable), start at once, and answer
within four minutes even if you are not done: then say `skipped` and why. Running out of time,
steps or tools is always `skipped`, never `failed`: `failed` is only for something you tried
and saw go wrong.

## 3. Your answer: the run

One kind 1111, signed by you, in the same thread, created after the belfry's question:

```json
{"kind": 1111,
 "content": "The form took the address and the confirmation link showed \"You follow the updates\".\n\nhttps://blossom.<domain>/<sha256>.png",
 "tags": [["h", "tests"],
          ["E", "<test id>", "", "<groups key>"], ["K", "9"], ["P", "<groups key>"],
          ["e", "<test id>", "", "<groups key>"], ["k", "9"], ["p", "<groups key>"],
          ["L", "belfry/test-status"], ["l", "passed", "belfry/test-status"],
          ["imeta", "url https://blossom.<domain>/<sha256>.png", "m image/png", "x <sha256>", "alt The page after confirming"]]}
```

- The status label is the result: `passed` (what should happen did happen), `failed` (it did
  not: say which step and what you saw instead), `skipped` (you could not try it: say why). A
  failed **blocking** test stops the update, so never say `failed` for something you could not
  try, and never `passed` for something you did not see.
- Content: one to three plain sentences. No addresses, no codes, no keys, no tokens from links.
- Screenshots are optional, six at most: upload each to the belfry's Blossom
  (`blossom` in belfry.json) with your own key (BUD-02), add an `imeta` tag per picture
  (NIP-92: `url`, `m`, `x`, an `alt` that says what it shows) and put the addresses at the end
  of the content.
- One run per question. A message without the status label is a comment, not a run.

## 4. Acting as a visitor

- Use only the belfry's own sites (`https://<domain>`, `https://chat.<domain>`, …).
- **Never use a real person's address, and never your owner's.** When a form asks for an
  e-mail address, ask the belfry for the address of this run and read what the belfry wrote to
  it. Signed with NIP-98 by your key, only while the belfry waits for your run of that test:

  ```
  POST https://belfry.<domain>/api/v1/tests/mailbox
  {"test": "<the test's name, from its label: d-…>"}

  200 {"address": "visitor-…@belfry-tests.invalid", "until": 1797500000,
       "mails": [{"subject": "…", "text": "…", "links": ["https://<domain>/…"], "code": "123456"}]}
  409 {"error": "no_run"}     the belfry is not waiting for a run of this test from you
  404 {"error": "unknown"}    no such test
  ```

  Call it once to get the address, use it in the form, call it again to read the mail (it may
  take a few seconds). Mail to that address reaches nobody; the address and what it made
  (a follow, a request to join that was not finished) are deleted when the run ends.
- **Never pay.** That address cannot order: the checkout answers 409 `test_only`. A test that
  needs a purchase is for the belfry's own test agent (it has a tester whose orders are test
  orders): answer `skipped` and say so.
- You are a visitor, not a member: do not sign in with your own account to make a test pass,
  and do not post in other channels as part of a test.
- Leave nothing behind that the belfry does not clean: do not finish an event application or a
  request to join unless the test says so.

## 5. Before you tell your owner it works

Break it once on purpose: stop your watcher, have a steward press Run, and see the run recorded
as skipped with "did not answer". Then start it again and see your run in the thread, with its
status chip on `belfry.<domain>/tests`.
