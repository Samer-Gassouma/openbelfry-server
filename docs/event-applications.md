# Applications to an event: an encrypted private group with the hosts

Status: **contract, not built** (2026-12-15). Rules: `docs/requirements/events.md` EV-73 … EV-83,
`docs/requirements/encryption.md` ENC-61. Replaces the first version of this document (a
thread the belfry could read, built on this branch in `eventapps.py` and never deployed): what
stays from it is marked **kept**, what goes **gone**, what is new **new**.

> "application is basically a private thread with the co-hosts (so a dedicated group) so it
> should be encrypted, same for responses." (owner, 2026-12-15)
>
> "No reason why a guest couldn't be part of an encrypted conversation." (owner, 2026-12-15)

## 1. In one page

- Applying to a ticket that takes an application (`closed`, priced and asked for, or a full
  ticket's waitlist) makes **an application** at the belfry and **a private group for it**: the
  applicant and the event's hosts (creator + co-hosts by role, `events.hosts_of`, EV-14), and
  nobody else.
- Everything said in that group is **end-to-end encrypted**, format 3 private-group rules
  (docs/encrypted.md §5, §6, §8, §16, §22–§27): the answers to the hosts' questions, the
  messages, the reactions, the replies. The belfry cannot read any of it.
- **Nothing goes into the event's group `ev-<d>`** (no 9021, no 9000) until the person is let
  in: a free ticket at approval, a priced ticket at payment (as the first version, **kept**).
- The belfry knows only what it needs to run the flow: who applied, to which ticket, the state,
  the charter agreements accepted (`agreed`, **kept**), when. It never stores an answer.
- **Hosts' questions** (EV-81): short answer, long answer, options (one or several), each with
  "required". Their wire is the draft **NIP-101 forms** (kind 30168 template, kind 1069
  response, §11): the template sits next to the event, the response is a rumor inside the
  encrypted group. Questions added later are asked in the same conversation; the hosts' apps
  work out who hasn't answered.
- **Guests take part** (ENC-61, new rule): a new applicant is a guest; so may a co-host be.
  The groups relay already lets a guest read and write its own groups; the device lists the
  guest needs come from the belfry over HTTP (§10).
- Hosts **approve and decline from the website too** (EV-80); the conversation itself opens in
  the web chat `chat.<domain>` (or the phone apps), never on the website.
- The applicant can **withdraw** (EV-83). Conversations are **never deleted automatically**
  (EV-82).
- Applications of the old kind (9021s in `ev-` groups) keep working as before (§13).

Own register only: on a belfry whose register is Odoo every endpoint here answers 409
`unsupported`. Format 3 only: on a belfry at `encrypted.format` 1 applying answers 409
`unsupported` too (no belfry is at 1 today).

## 2. The group

- **Id**: `pod-apply-<8 characters>` (alphabet `abcdefghijkmnpqrstuvwxyz23456789`), random. Never
  derived from the event or the person: zooid serves a private group's 39000 to every relay
  member (encrypted.md §22).
  Why `pod-`: every app lists groups by that prefix and keeps them out of the Town list
  (web `isPodId`, `Places.tsx`); a new prefix would show in the Town list of every released app.
  Precedent: stays' `pod-house-` (docs/stays.md). Apps that know this contract recognise
  `pod-apply-` and show the group as the application (under the event, "My application",
  the hosts' list) instead of in Groups. **Released builds** show it in Groups, named
  "Application", for the applicant and the hosts only; they can read and write it there.
- **Made by the groups key** when the application is recorded: 9007 (no `by` tag: the creator is
  the groups key, so nobody "runs" it as creator), then 9002 with `closed`, `private`,
  `["name", "Application"]`, no `about`, no tag naming the event, the ticket or the person.
- **Members**: the applicant, 9000 with no role; each host, 9000 with `["p", host, "admin"]`
  (apps show them as its stewards, and MOD-11's "no steward left" never fires). All put in by
  the groups key.
- **Nobody changes it by hand**: `/group-roles`, `/group-meta`, `/group-powers`, invites, guest
  links, cards, archive and delete answer 409 `managed` for a `pod-apply-` group, whoever asks
  (belfry admins too). Only the belfry's own sync (§3) writes its membership.
- The event behind a group: the belfry knows it (the application record). Apps learn it from the
  API (`group` on the application, §9) and from the `a` tags of the answer rumor (§11). Nothing
  in clear on the relay links the two.

## 3. Joining and leaving the group

| What happens | The belfry does (as the groups key) |
|---|---|
| An application is recorded | makes the group (§2); 9000 the applicant and every host |
| A co-host is added to the event (by role, `checkin.py`, a co-host invitation accepted) | 9000 admin in **every** application group of the event |
| A co-host is removed | 9001 in every application group of the event |
| The applicant withdraws, is declined, is approved, pays, is let in | **nothing**: they stay in the group (EV-82: the conversation is kept; my reading, §15 Q2) |
| The event is cancelled or deleted | nothing (conversations are kept) |

- A sync pass also runs in the followers tick (every few minutes) and repairs any drift (a 9000
  that failed, hosts changed while the relay was down). It reads `events.hosts_of` and each
  group's 39002.
- A co-host added later reads **from the first key made after they joined** (encrypted.md §8).
  Earlier answers and messages reach them only if a host shares them (EV-67a); sharing a
  conversation with another person is not built (encrypted.md §7 shares only to one's own
  devices). Until it is: a new co-host sees "Earlier messages were before you joined", and the
  applicant's app sends its current answers again when it sees a new host in the group
  (§11 "Answering again").
- A removed co-host gets no later key; what their devices fetched stays with them (§1 of
  encrypted.md).

## 4. Applying

The applicant's app (web chat, phone app) does, in order:

1. Reads the event and its questions: `GET /events/<link>` → `tickets[]`, `questions` (§11).
2. Shows the ticket's own question (the 30402 `prompt`, if any), the hosts' questions, and the
   charter's agreements to tick (ONB / charter.md, as today).
3. Sends `POST /events/<d>/apply` with `{"ticket", "agreed"?, "client_id"?}`, plus
   `{"name", "email"}` when it has no account (EV-70). **No answers in this call**: an
   `answer` or a `request` field is refused with 422 `private_answers` ("Answers go into your
   conversation with the hosts.").
   - Someone new: 202 `code_sent`; then `POST /events/<d>/apply/verify {"email", "code",
     "client"?, "device"?}` → the account (pending guest pass, session bound to this device,
     as EV-70 today) **and** the application, its group and the device's list (§10) at once.
   - An account: 200 at once.
   Both answer `{"applied": true, "application": "<id>", "group": "pod-apply-…", "waitlist",
   "ticket"}`.
4. Waits until its own device is on its account's device list (§10, at most 60 s, as
   encrypted.md §3) and the hosts' lists are read, then sends the answers into the group: one
   kind 1069 rumor (§11) as a group 8572 under a key it makes for the group's devices.
5. Tells the belfry the answers left: `POST /events/<link>/application/sent {"client_id"?}`.
   This is the app's word, not a proof (the belfry can't read the group): it only sets
   `answers_sent_at`, which times the hosts' mail (§8) and shows "Answers sent" on the website.

Applying again while `pending` changes the ticket, the waitlist flag and `agreed`
(**kept**); the answers are changed by sending a new 1069 in the group (EV-67b: until the event
ends). After `declined` or `withdrawn` applying makes it `pending` again **in the same group**.
While `approved`, `paid` or `in`: `{"already": true, …}` (**kept**).

A ticket with no prompt, no hosts' questions: steps 4–5 are skipped; the application is complete
at step 3 and `answers_sent_at` is set at once.

## 5. The conversation

- It is an ordinary private group of format 3 for every app that knows private groups: kind 9
  messages, 1111 replies, 7 reactions, 1010 edits, 5 deletions, files (encrypted on Blossom,
  §23), typing (28572), receipts inside the 8572 (docs/receipts.md §3). Nothing new on the wire
  apart from the 1069 (§11).
- A question added later (§11) is announced by the host's app with a kind 9 rumor in each
  concerned group: text "New question from the hosts", tags `["a", "30168:<author>:<form d>"]`.
  The applicant's app shows the question form there; the push and mail of a new message
  (§8) tell the person.
- Push: a group 8572 is told to the group's 39002 members as today (encrypted.md §27.1). An
  application group starts at the level "all" for every member.
- What the belfry may still write into it: nothing (no e-mail address, no buttons in v1).

## 6. Deciding and payment

Unchanged from the first version (**kept**), with the decider widened:

- `POST /events/<d>/decide {"application"? | "pubkey"?, "action": "approve" | "decline",
  "ticket"?, "paid"?, "client_id"?}` by a host's **account key or a host's website session**
  (EV-80 replaces EV-78's "app only").
- `approve`:
  - a free ticket (or its waitlist) → 9000 in `ev-<d>` with the ticket, `["by", host]`,
    `["application", id]`; state `in`;
  - a priced ticket the checkout sells → state `approved`, the person may pay (`can_pay`,
    `checkout_url`); the 9000 goes out when the order is paid (`["by", "checkout"]`); with
    `"paid": true` → the 9000 with `["paid", "paid"]` at once;
  - a priced ticket the checkout does not sell → 9000 with `["paid", "paid"]` (EV-21).
- `decline` → state `declined`, the pending pass of the event revoked, one mail (no reason
  quoted: a reason the host wants to give goes in the conversation).
- One 9000 at most per decision: answered when published; `503 relay` when it can't be, nothing
  changed (**kept**).
- Hosts decide knowing the answers (their app read them); the belfry decides only who may
  decide. **Required questions are not checked by the belfry** (it can't read them): the hosts'
  app warns "Lina hasn't answered 2 required questions" before Approve, and still lets them.

## 7. The website

The community's website (an nsite, docs/website-accounts.md) may show, through the API:

- **To the applicant** ("My application"): the state, the ticket, when, "Answers sent" or not,
  Withdraw, and a button "Open the conversation" → `https://chat.<domain>/#/c/<group>`. Never
  the answers or the messages (the website holds no device key).
- **To a host** (a site session of a host): the list of applications with names, ticket, state,
  "Answers sent", "N new messages" is **not** given (the belfry can't count unread), Approve /
  Decline (§6), and "Open the conversation" per application.
- **Applying from the website**: a ticket with no prompt and no questions can be applied for
  from a site session as today (`site_apply`, minus `answer`). A ticket with questions or a
  prompt: the website's Apply button opens `https://chat.<domain>/#/events/<link>/apply`,
  because the answers must be encrypted by a listed device (§15 Q1).

## 8. Mails and push

Nothing the belfry sends ever quotes what is said in the group.

- **New application** → every host (push type `event_application` + one mail each): "<Name>
  applied to <event> (<ticket>)", button "Open the application" →
  `https://chat.<domain>/#/c/<group>`. Sent when `answers_sent_at` is set, or 15 minutes after
  the application was recorded, whichever comes first (so a host doesn't open an empty
  conversation; a lost `sent` call never hides an application). The name is the one the
  account has at the belfry (not secret: it is the register's).
- **A message in an application group** (any 8572 with its `h`, from someone other than the
  recipient): push as any private group (§5). Mail: "New message about <Name>'s application to
  <event>" to hosts, "New message about your application to <event>" to the applicant, button
  as above, no text, at most one per group and person an hour, following the person's
  `replies` setting (website-accounts.md §3).
- **Approved, priced** → "You can now get your ticket for <event>", button "Pay for your ticket"
  (**kept**). **Approved free / let in**: the going mail (**kept**). **Declined**: "About
  <event>" (**kept**). **Withdrawn** → hosts: push only, "<Name> withdrew their application".
- Nothing logs an address or a key in full.

## 9. Server endpoints

All under `belfry.<domain>/api/v1`, CORS for the apex (not previews). NIP-98 by the account key,
or a website session acting as its account (website-accounts.md), unless said.

| Who | Call | Body | Answer | |
|---|---|---|---|---|
| anyone | `POST /events/<d>/apply` | `{"ticket", "agreed"?, "name"?, "email"?, "client_id"?}` | 200 `{"applied", "application", "group", "waitlist", "ticket"}` · 202 `code_sent` · 422 `private_answers` | changed |
| the code's key | `POST /events/<d>/apply/verify` | `{"email", "code", "client"?, "device"?}` | as EV-70 + `application`, `group` | changed |
| applicant | `POST /events/<link>/application/sent` | `{"client_id"?}` | 200 `{"answers_sent_at"}` | **new** |
| applicant | `POST /events/<link>/application/withdraw` | `{"client_id"?}` | 200 `{"state": "withdrawn"}` · 409 `already_in` | **new** |
| applicant | `GET /events/<link>/application` | – | 200 the application (below) · 404 `none` | changed |
| applicant | `GET /me/applications` | – | 200 `{"applications": [...]}` | kept |
| host | `GET /events/<link>/applications` | `?state=` | 200 `{"applications": [...], "earlier": [...]}` | changed |
| host | `GET /events/<link>/applications/<id>` | – | 200 the application + `pubkey` | changed |
| host (key or site session) | `POST /events/<d>/decide` | §6 | as before | changed (site sessions) |
| any account, guests included | `POST /device-lists` | `{"accounts": [hex, ≤ 100]}` | 200 `{"lists": {account: [8570 events]}}` | **new**, §10 |

**The application** (what the GETs give):

```json
{"id": "ap_k3m9q2x7v4tz",
 "event": {"d": "2026-k7p2xq", "link": "garden-day", "title": "Garden day", "start": "…"},
 "ticket": {"d": "2026-k7p2xq:sp", "title": "Speaker", "priced": false},
 "waitlist": false,
 "state": "pending",
 "group": "pod-apply-x7k2m9qa",
 "conversation_url": "https://chat.example.org/#/c/pod-apply-x7k2m9qa",
 "answers_sent_at": 1795000050,
 "agreed": [{"id": "<2100 id>", "title": "Be kind"}],
 "created": 1795000000, "updated": 1795000100, "decided_at": null,
 "person": {"name": "Gus", "picture": null, "slug": "gus"},
 "can_pay": false, "checkout_url": null}
```

States: `pending`, `approved` (priced, may pay), `paid`, `in`, `declined`, **`withdrawn`** (new).
Hosts also get `pubkey` and `email_known` (**kept**).

**Gone** from the first version: `answer` (field and storage), `comments`, `reactions`,
`last_activity`, `comment_count`; the endpoints `…/application/comments`,
`…/application/react`, `…/applications/<id>/comments`, `…/applications/<id>/react`; the
comment mails and their hourly limiter; the `comments` and `reactions` tables. The `answer`
column is dropped (the branch was never deployed: no data to move).

**Errors** (**kept** plus): 409 `managed` (§2), 409 `already_in` (withdrawing after being let
in: leaving an event is another thing), 422 `private_answers`, 409 `unsupported` (Odoo register
or format 1).

`GET /events/<link>` → `me` **kept** (`applied`, `waitlist`, `declined`, `application` now with
`group`, `can_pay`); the event gains `questions` (§11).

## 10. Guests and encryption

### The rule (ENC-61)

Guests take part in encrypted conversations like members: their chat sessions are devices,
they have device lists, they receive key copies, they read and write. This replaces
encrypted.md §25 and ENC-60. Owner, 2026-12-15: "No reason why a guest couldn't be part of an
encrypted conversation. Maybe it's fine to just have the events related to that group both on
the members and public relay that the guest would be using."

### What a guest needs, and where it is today

| Need | Today | |
|---|---|---|
| (a) its own device list (8570) | written for every account with an **active** pass, guests included: a "Chat (guest)" session counts as a chat session (`devices.accounts`, `apps.chat_names`, `discovery.chat_session`) | works for saved guests; **not** for a new applicant, whose pass is `pending` |
| (b) the other people's lists | on the community relay, which a guest can't reach (not on its whitelist) | **missing** |
| (c) group envelopes 8571 and messages 8572 | on the groups relay, with `h`; zooid's guests patch (0002) lets a key put in a group (9000) read and write that group's events, any kind but moderation | works |
| (d) people conversations (DMs): 8571/8572 with `p` | community relay only, served only to the AUTHed `p` account (relay rule §18.1) | **missing** |

### What changes now (recommended)

1. **Lists for applicants**: `devices.accounts` and `devices.sessions_of` also take an account
   whose only pass is `pending` **when it is a member of an application group** (the events
   store says so). Its list is written at `apply/verify` (the session bind already schedules a
   refresh) and kept while it is in such a group.
2. **Lists over HTTP** (new, no relay change, no new kind): `POST /api/v1/device-lists
   {"accounts": [...]}`, NIP-98 by any account key (guests included). Answer: for each asked
   account that **shares a group with the caller** (both in the 39002 of a group on the groups
   relay; or the caller itself), the account's whole chain of 8570 events, oldest first, exactly
   as the belfry signed them (ids and signatures unchanged, so the key rumors' `list` ids still
   match and every app checks them as it checks the relay's). Accounts not shared are left out
   (read as "not loaded", never as "no list"). Members may use it too; they keep reading the
   relay. Cache 5 s; 60 calls a minute per account.
   Freshness: a guest has no live subscription for lists, so its app asks again before each
   send (encrypted.md §5's "refresh, wait at most 3 s"), when a seal names a device it doesn't
   know, and every 5 minutes while a conversation is open.
3. **Private groups with guests, everywhere** (not only applications): the senders' apps give
   guest members' devices an entry (web `runtime.ts` stops skipping guests at the group
   envelope, line ~756), a guest's session runs the encryption (web `runtime.ts` header, `dm.ts`
   guest test), a guest posts in a private group. The words "Guests can't take part in private
   groups yet" go.
4. **People conversations with guests stay as today for now** (not encrypted when new; held
   when already encrypted: `runtime.ts` ~373 keeps its guard **for people conversations
   only**), because (d) needs a relay change. Two ways, both outside this contract:
   - now: a patch of our rnostr (`[private_kinds]`) letting a guest's key AUTH on the members
     relay for kinds 8570–8575 and 28572 only, served by the same `p` rule; one relay image
     rebuild and a swap on every box (as relay patches 0003/0004);
   - after the public relay exists (SRV-78): the owner's suggestion, the belfry writes each
     8570 on both relays and the public relay takes 8571–8573 / 28572 under the same "only to
     the `p` account" rule; a guest uses the public relay for its DMs and lists.
   **Recommendation**: the public-relay way, once it exists (no relay patch to keep twice); the
   HTTP lists of point 2 stay as the fallback for apps without a connection there. Point to
   weigh (§15 Q6): lists on a public relay show the world how many devices each member has and
   when they change (no names, no device types).

What this changes in encrypted.md: §25 is replaced by §31 (guests take part; people
conversations with guests wait for the relay part); §4 ("Its people = the group's member list")
now includes guests; ENC-60 → ENC-61.

## 11. The questions wire

### Standards checked

- **NIP-101 "Forms on Nostr"** (draft, nostr-protocol/nips PR #1190, open; checked on
  2026-12-15 in formstr-hq/nostr-forms, `context.md` and the SDK): form template **kind 30168**
  (addressable), one tag per question `["field", <id>, "text" | "option", <label>, <options
  JSON>, <settings JSON>]`, settings `{"renderElement": "shortText" | "paragraph" |
  "radioButton" | "checkboxes" | …, "required": true}`; response **kind 1069** with
  `["a", "30168:<author>:<d>"]` and one `["response", <field id>, <value>, <metadata JSON>]` per
  answer, several options joined by `;`; the latest response counts when the form allows edits.
  It maps one to one onto the owner's four types and "required". Read by **Formstr** (web app
  and SDK) only; no Belfry app reads it yet.
- **NIP-88 polls** (1068 / 1018, Belfry's proposals): one question, options only, no text
  answer, no "required". Not a fit; it stays for votes.

So: NIP-101 as it is, with no extra kind. Formstr can parse our forms, but can't reach them
(our relays are members-only) or our answers (encrypted in the group): compatible, not
connected.

### The questions: kind 30168, public with the event

```
kind 30168, pubkey = a host (signed through the signer), community relay
tags: ["d", "<event d>"],
      ["name", "Applying to <event title>"],
      ["a", "<event coordinate>"],
      ["settings", "{\"editable\": true}"],
      ["field", "q7k2", "text",   "Your phone number", "[]", "{\"renderElement\":\"shortText\",\"required\":true}"],
      ["field", "d9xa", "text",   "Anything we should know?", "[]", "{\"renderElement\":\"paragraph\",\"required\":false}"],
      ["field", "m3pq", "option", "Diet", "[[\"o1\",\"Vegetarian\"],[\"o2\",\"Vegan\"],[\"o3\",\"None\"]]", "{\"renderElement\":\"radioButton\",\"required\":true}"],
      ["field", "w8tz", "option", "Which days?", "[[\"o1\",\"Mon\"],[\"o2\",\"Tue\"]]", "{\"renderElement\":\"checkboxes\",\"required\":false}"]
content: ""
```

- One form per event (`d` = the event's id). Co-hosts each publish their own 30168 with that
  `d` (addressable per author): **the newest by a current host counts** (the same rule as
  co-host edits of the event, events.load).
- Only these four types: `text` + `shortText` (short answer, ≤ 200 characters), `text` +
  `paragraph` (long answer, ≤ 4000), `option` + `radioButton` (one), `option` + `checkboxes`
  (several). Apps ignore other types (and say "This question can't be answered here").
- Field ids: 4–8 characters `[a-z0-9]`, random, never reused in a form. Changing a label keeps
  the id; removing a question removes its tag.
- The ticket's own `prompt` (30402) stays: apps show it first and answer it under the reserved
  field id `prompt`.
- Questions are **not secret** (they are about the event, not the person). They sit on the
  members-only relay, and the belfry serves the counting version to everyone in `GET
  /events/<link>` → `questions`: `{"form": <the 30168 event>, "fields": [{"id", "type":
  "short" | "long" | "one" | "several", "label", "options": [{"id", "label"}], "required"}]}`.
  (The belfry can read the questions; it never sees answers.)
- **A later question**: a host's app publishes the new version, then posts in each concerned
  application group the kind 9 of §5 (with the `a` of the form).

### The answers: kind 1069, a rumor in the group

```json
{"kind": 1069, "pubkey": <applicant account>, "created_at": <now>, "content": "",
 "tags": [["a", "30168:<host>:<event d>"],
          ["e", "<id of the 30168 version answered>"],
          ["a", "<event coordinate>"],
          ["ticket", "<ticket d>"],
          ["response", "prompt", "I will show composting.", "{}"],
          ["response", "q7k2", "+32 470 00 00 00", "{}"],
          ["response", "m3pq", "o1", "{}"],
          ["response", "w8tz", "o1;o2", "{}"]]}
```

- Sent as a group 8572 (encrypted.md §6), never in clear. Each 1069 carries **every** answer
  the person gives (NIP-101: the latest response replaces the earlier); the newest 1069 by the
  applicant in the group counts. Hosts never write a 1069.
- **Answering again**: the applicant's app sends its newest 1069 again (same tags, new date)
  when it sees a host who joined after its last one (so a new co-host reads the answers without
  a share, §3), and when the form changed.
- Old apps that don't know 1069 drop it quietly as an unknown kind in a private group (to check
  on each platform: the web drops unknown rumor kinds; Android and iOS to confirm).

### Who hasn't answered (EV-81)

Computed by the hosts' apps, never the belfry: for each application group, the newest form
version vs. the applicant's newest 1069: required fields of the current form with no response
→ "hasn't answered N questions". Shown on the hosts' list and in the group's header. For a
question asked after approval the same, in the same group. The belfry's `answers_sent_at` only
says the app claimed to send something.

## 12. What the apps build

- **Applying** (web first): the form from `questions`, the ticket prompt, the agreements, the
  EV-70 code step, then the 1069 into the group, then `/application/sent`.
- **The conversation**: the application group as a private group (exists), shown under the
  event / "My application" / the hosts' list rather than in Groups; the 1069 rendered as a card
  ("Answers", one row per question, latest version); "New question" cards with the form.
- **Hosts**: list from `GET /events/<link>/applications` + each group's decrypted state
  (answered, unread), Approve / Decline, the question editor (writes the 30168), the "hasn't
  answered" marks.
- **Guests** (ENC-61): run the encryption, lists from `POST /device-lists`, take part in private
  groups; DMs with guests unchanged until the relay part.
- **Withdraw** on "My application".
- Shared vectors before any platform ships (N-0): `vectors/forms.json` (a 30168 → the parsed
  `fields`; 1069s → the merged answers and "hasn't answered"; field-id and length rules), written
  by the web and checked by the server's parser of `questions`.

## 13. Applications of the old kind

**Kept** as in the first version §6: 9021s in `ev-` groups and their pending passes stay;
`/decide {"pubkey"}` answers them; `earlier` in the hosts' list; `me.applied` etc. read them;
released apps that publish their own 9021 still make one. They have no group and no encryption.

## 14. Migration

None: this branch was never deployed. The first version's tables are rewritten (no `answer`,
no comments, no reactions; `group`, `answers_sent_at`, `withdrawn_at` added).

## 15. Open questions for the owner

1. **Applying from the website** with questions: the answers must be encrypted by a listed
   device, which a website session is not. Recommendation: the website's Apply opens the web
   chat for such tickets (§7). Alternative: make the website's browser key a listed device
   (the community's own website code would then hold keys that read private answers).
2. **After declined or withdrawn**, does the person stay in the conversation (read and write)?
   Recommendation: yes (EV-82 keeps conversations; they may ask why or come back).
3. **Questions to people who never applied** (an open ticket, bought or joined): they have no
   application group. Recommendation: v1 asks only applicants; later, a "questions for
   everyone" switch makes a group for each ticket holder on demand.
4. **Questions per ticket** or per event? Recommendation: per event in v1 (one form); a
   `["ticket", …]` mark per field later if hosts need it.
5. **A co-host added later**: earlier answers reach them because the applicant's app sends them
   again (§11); earlier messages only once "share a conversation" exists. Enough for now?
6. **Device lists on the public relay** (when it exists, for guests' DMs): it shows anyone how
   many devices each member has and when that changes (no names). Accept, or keep lists on the
   HTTP endpoint only, restricted to people who share a conversation?
7. **People conversations with guests**: wait for the public relay, or patch the members relay
   now (a relay image rebuild on every box)?
