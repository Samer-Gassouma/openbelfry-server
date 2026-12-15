# Applications to an event: an encrypted private group with the hosts

Status: **contract, not built** (revised 2026-12-15 with the owner's answers). Rules:
`docs/requirements/events.md` EV-73 … EV-86, `docs/requirements/encryption.md` ENC-61, ENC-62.
Replaces the first version of this document (a thread the belfry could read, built on this
branch in `eventapps.py`, never deployed): what stays from it is marked **kept**, what goes
**gone**, what is new **new**.

> "application is basically a private thread with the co-hosts (so a dedicated group) so it
> should be encrypted, same for responses." (owner, 2026-12-15)
>
> "it should be a shared nsec/npub for that private group (like any group, it should just share
> a common secret that may change over time as devices are added/removed)" (owner, 2026-12-15)

## 1. In one page

- Every participant of an event that asks questions, and everyone who applies to a ticket that
  takes an application, has **a conversation with the hosts**: a private group of their own
  (applicant or ticket holder + the event's hosts: creator + co-hosts by role,
  `events.hosts_of`, EV-14), and nobody else.
- Everything said in it is **end-to-end encrypted** under **one shared group key** (§5, ENC-62):
  one keypair, made by a host's device, its secret wrapped for every device of the group, made
  again when the group's devices change. The belfry never holds it.
- **Nothing goes into the event's group `ev-<d>`** until the person is let in: a free ticket at
  approval, a priced ticket at payment (**kept**).
- The belfry knows only what it needs to run the flow: who applied, to which ticket, the state,
  the charter agreements accepted (`agreed`, **kept**), when. It never stores an answer.
- **Hosts' questions** (EV-81, EV-85): short answer, long answer, options (one or several),
  each "required" or not, asked of **every participant** whatever their ticket (for now). The
  wire is the draft **NIP-101 forms** (kind 30168 template, kind 1069 response, §11); the
  format already carries an optional ticket scope per question (EV-86), unused for now.
- **The community's website is an app of its own** (EV-84): a website session's browser key is
  a device of the account, on its device list, and the website encrypts and decrypts itself
  with the same code as the web chat. Applying with questions works on the website.
- **Guests take part** (ENC-61): a new applicant is a guest, so may be a co-host or a gift
  redeemer. With the shared group key they need nobody's device list (§10).
- Hosts **approve and decline from the website or the apps** (EV-80).
- The applicant can **withdraw** (EV-83). Declined and withdrawn people keep the conversation
  and keep writing in it. Conversations are **never deleted automatically** (EV-82).
- Applications of the old kind (9021s in `ev-` groups) keep working as before (§13).

Own register only: on a belfry whose register is Odoo every endpoint here answers 409
`unsupported`. Format 3 only (409 `unsupported` at format 1; no belfry is at 1 today).

## 2. The group

- **Id**: `pod-apply-<8 characters>` (alphabet `abcdefghijkmnpqrstuvwxyz23456789`), random, never
  derived from the event or the person: zooid serves a private group's 39000 to every relay
  member (encrypted.md §22).
  Why `pod-`: every app lists groups by that prefix and keeps them out of the Town list (web
  `isPodId`, `Places.tsx`); a new prefix would show in the Town list of every released app.
  Precedent: stays' `pod-house-` (docs/stays.md). Apps that know this contract recognise
  `pod-apply-` and show the group as the conversation with the hosts (under the event,
  "My application", the hosts' list), not in Groups. Released builds: Android v0.21.0 and main
  show it in Groups (named "Group") for its members only (checked from code, 2026-12-15); iOS
  and web being checked.
- **When it is made** (by the groups key): when an application is recorded; and for someone
  who holds a ticket without having applied (open ticket, bought, gift redeemed, admitted by a
  host) **when the event has questions**: at the moment they get the ticket, or for every
  current holder when the first question is published (the sync of §3 does it).
- 9007 (no `by` tag: the creator is the groups key, so nobody "runs" it as its creator), then
  9002 with `closed`, `private`, `["name", "Application"]`, no `about`, no tag naming the event,
  the ticket or the person.
- **Members**: the participant, 9000 with no role; each host, 9000 with `["p", host, "admin"]`
  (apps show them as its stewards; MOD-11's "no steward left" never fires). All by the groups
  key.
- **Nobody changes it by hand**: `/group-roles`, `/group-meta`, `/group-powers`, invites, guest
  links, cards, archive and delete answer 409 `managed` for a `pod-apply-` group, whoever asks
  (belfry admins too). Only the belfry's own sync (§3) writes its membership.
- The event behind a group: the belfry knows it (the record). Apps learn it from the API
  (`group` on the record, §9) and from the `a` tags of the answer rumor (§11). Nothing in clear
  on a relay links the two.

## 3. Joining and leaving the group

| What happens | The belfry does (as the groups key) |
|---|---|
| An application is recorded | makes the group (§2); 9000 the applicant and every host |
| Someone gets a ticket without applying, and the event has questions | makes their group; 9000 them and every host |
| The event's first question is published | makes a group for every current ticket holder who has none |
| A co-host is added to the event (by role, `checkin.py`, an accepted co-host invitation) | 9000 admin in **every** conversation group of the event |
| A co-host is removed | 9001 in every conversation group of the event |
| Withdrawn, declined, approved, paid, let in, event cancelled or deleted | **nothing**: everyone stays; declined and withdrawn people keep writing (owner, 2026-12-15) |

- A sync pass in the followers tick repairs drift (a 9000 that failed, hosts changed while the
  relay was down, holders without a group). It reads `events.hosts_of`, the event's holders and
  each group's 39002.
- A co-host added later reads from the first key made after they joined (§5). **A host may
  share earlier messages with them** (owner, 2026-12-15: "an existing host can also re-encrypt
  for the new co-host"): §5 "Sharing earlier keys". Nothing is shared automatically (EV-67a).
- A removed co-host gets no later key; what their devices fetched stays with them.

## 4. Applying

The participant's app (web chat, phone app, **or the community's website**, EV-84) does:

1. Reads the event and its questions: `GET /events/<link>` → `tickets[]`, `questions` (§11).
2. Shows the ticket's own question (the 30402 `prompt`, if any), the hosts' questions that apply
   to the ticket, and the charter's agreements to tick (as today).
3. `POST /events/<d>/apply` with `{"ticket", "agreed"?, "client_id"?}`, plus `{"name",
   "email"}` without an account (EV-70). **No answers in this call**: `answer` or `request`
   → 422 `private_answers` ("Answers go into your conversation with the hosts.").
   - Someone new: 202 `code_sent`, then `POST /events/<d>/apply/verify {"email", "code",
     "client"?, "device"?}` → the account (pending guest pass, as EV-70), this device bound to
     it (a chat session, or for the website a **site session**, §10), the record and its group,
     and this device on the account's device list.
   - An account: 200 at once.
   Both: `{"applied": true, "application": "<id>", "group": "pod-apply-…", "waitlist",
   "ticket"}`.
4. Writes the answers as one kind 1069 rumor (§11) and **keeps it on the device** until the
   group has a key with an entry for this device (§5). Then it sends it as a group 8572 with the
   outer `["silent","1"]` (the belfry can't see the kind; without the tag it would push "New
   message" to the hosts) and calls `POST /events/<link>/application/sent` (the app's word,
   not a proof: it sets `answers_sent_at`, shown on the website and in the hosts' list, and sends
   the hosts the `event_application` push "<Name> sent their answers").
   While it waits the app says "Your answers are ready. They'll be sent as soon as a host opens
   the conversation." and the text stays editable. The website keeps it in the browser's storage
   for that site (§10, §15 Q1).

Applying again while `pending` changes the ticket, the waitlist flag and `agreed` (**kept**);
the answers change by a new 1069 (EV-67b, until the event ends). After `declined` or `withdrawn`
it becomes `pending` again in the same group. While `approved`, `paid` or `in`: `{"already":
true, …}` (**kept**).

A ticket holder who never applied answers the same way from step 4, from the conversation
(the hosts' "New question" message, §5) or "My ticket".

A ticket with no prompt and no questions: step 4 is skipped; `answers_sent_at` is set at
recording.

## 5. Keys: one shared key per group (ENC-62)

### The rule for these groups

- A group has **one current key** `K` (a keypair; its public half names it, its secret is what
  is shared). It is made by **a device of one of the group's hosts** (an admin in the group's
  39002 by role): the "keeper" for that moment. The participant's devices never make one.
- The keeper wraps the secret for **every device of every member**: the hosts' devices and the
  participant's devices (chat sessions, phone apps, website sessions, readers), read from their
  8570 lists on the members relay. The envelope is today's group envelope (encrypted.md §5 and
  §16.1: kind 8571, `["h", group]`, `["d", K]`, `["maker", device]`, `["lists", hash]`, one entry
  per device), signed by the keeper's account through the signer.
- **New:** each entry's plaintext also carries `"lists"`: the current 8570 event of every member
  of the group, exactly as the belfry signed them (`{"k", "K", "h", "lists": [<8570>…]}`). A
  holder checks the belfry's signature on each, then that every entry of the envelope is a device
  on one of them (encrypted.md §18.4), then that the maker is a host's device on them. So the
  participant authenticates keys and messages with no access to the members relay.
- **Every member sends with the group's current key**, whoever made it (unlike §17.8, below).
  "Current" = the newest valid key for the group (by `created_at`, then lowest event id) made by
  a host's device. Two hosts re-keying at the same moment: both valid, every message names its
  key, senders converge on the newest.
- **Re-key** (a host's device, automatically, when it is online and sees it): a member joined or
  left (39002), any member's list changed (a device added, removed, a reader), or the key is 30
  days old. A device that **left** is never in a later key.
- **No key yet, or this device has no entry in the current key** (a new device, a new member):
  the device **holds** what it would send, with the text kept and editable, and shows "Waiting
  for a host to open the conversation". Any host's app that is open re-keys within seconds of
  seeing the change (its live subscription on the groups relay sees the 9000 / the list change);
  the "new application" push and mail (§8) get a host there. The belfry never makes or holds a
  key.
- **Sharing earlier keys** (owner's answer 5): a host's device may hand earlier keys of the
  group to a member who joined later (a new co-host): one more 8571 with the same `["h"]` and
  `["d", <old K>]`, entries only for the new member's devices, `["share", <new member>]`. A
  holder accepts it when its maker is a host's device on the carried lists. Shown as "Share
  earlier messages with <name>" on the hosts' side when a co-host joins; never automatic.

### What differs from today's private groups (encrypted.md §17.8, §18.7)

| | Today (format 3 private groups) | Shared group key (ENC-62) |
|---|---|---|
| Who makes keys | any member's device, for itself: one current key per writer | a host's (group admin's) device only: one current key per group |
| Who sends with a key | only devices of the account whose device made it (§17.8) | every member, with the group's current key |
| What a sender must read | every member's list, before every send | nothing (the key carries the lists); only the keeper reads lists |
| A new device or member | reads and writes at once (its own key) | reads and writes once a host's device re-keys; holds meanwhile |
| Guests, website | need every member's list (not reachable for a guest) | need none |
| What protects against a rogue entry | each writer chooses its own readers | every holder checks each entry against the carried, belfry-signed lists |

Should it be the rule for **all** private groups? **Recommendation: yes, with one change**: in
an ordinary private group **any member's device that can read every member's list** may be the
keeper (not only stewards), so a group never waits for its stewards to come online; guests,
website sessions and anyone without access to the lists never make keys and simply use the
current one. Application groups keep "hosts only" (the participant can't read the hosts' lists
anyway, and the hosts decide who reads). Not decided by the owner yet (§15 Q2); until then ENC-62
covers conversation groups only, and §17.8 stays for other private groups.

## 6. Deciding and payment

**Kept** from the first version, with the decider widened:

- `POST /events/<d>/decide {"application"? | "pubkey"?, "action": "approve" | "decline",
  "ticket"?, "paid"?, "client_id"?}` by a host's **account key or website session** (EV-80
  replaces EV-78).
- `approve`: free ticket (or its waitlist) → 9000 in `ev-<d>` with the ticket, `["by", host]`,
  `["application", id]`, state `in`; priced ticket the checkout sells → state `approved`, the
  person may pay (`can_pay`, `checkout_url`), 9000 when paid (`["by", "checkout"]`), or at once
  with `"paid": true` (`["paid", "paid"]`); priced ticket the checkout does not sell → 9000 with
  `["paid", "paid"]` (EV-21).
- `decline` → state `declined`, the pending pass of the event revoked, one mail without a reason
  (a reason goes in the conversation).
- One 9000 at most per decision: answered when published; `503 relay` when it can't be, nothing
  changed.
- Required questions are not checked by the belfry (it can't read them): the hosts' app warns
  "Lina hasn't answered 2 required questions" before Approve, and still lets them.

## 7. The website

The community's website (an nsite) is an app of its own (EV-84): signed in with a site session,
its browser key is a **device** of the account (§10). With the web chat's encryption code as a
library (§12) it:

- **applies** (§4), with questions: it makes the 1069, holds it, sends it encrypted;
- shows **the conversation** with the hosts (read, write, reactions) for the participant, and
  for a host (per application or holder);
- shows **status**: "My application" (state, ticket, answers sent, Withdraw), the hosts' list
  (names, ticket, state, answers sent, Approve / Decline);
- does **not** make group keys in this version: a website session can't read the members
  relay's lists (§15 Q3). A host on the website reads and writes with the current key like
  anyone; re-keying happens on their chat or phone app.

What the website can't reach directly (it holds no signer session and no relay connection as
the account) goes through the belfry, which never sees inside the events (§9 "site group
events"):

- reading the group's events (39000–39002, 8571, 8572) through the API;
- publishing a seal signed by the website's own key: the belfry wraps it in the group event
  signed as the account (through the signer, as `eventchat.py` already does for a site
  session's messages) and publishes it.

## 8. Mails and push

Nothing the belfry sends ever quotes what is said in a conversation.

- **New application** → every host (push `event_application` + one mail each): "<Name> applied
  to <event> (<ticket>)", button "Open the conversation" → `https://chat.<domain>/#/c/<group>`.
  Sent **at once** (the hosts' devices make the key: §5), never later.
- **Answers sent** (`/application/sent`) → hosts: push `event_application` only.
- **A message in a conversation group** (an 8572 with its `h`, not silent, from someone other
  than the recipient): push as any private group (encrypted.md §27.1), level "all" for every
  member of these groups. Mail: "New message about <Name>'s application to <event>" to hosts,
  "New message about your application to <event>" to the participant, button as above, no text,
  at most one per group and person an hour, following the person's `replies` setting
  (website-accounts.md §3). For a ticket holder the words say "your ticket" / "<Name>'s
  ticket".
- **Approved, priced** → "You can now get your ticket for <event>" (**kept**). **Approved free /
  let in**: the going mail (**kept**). **Declined**: "About <event>" (**kept**). **Withdrawn** →
  hosts: push only, "<Name> withdrew their application".
- Nothing logs an address or a key in full.

## 9. Server endpoints

All under `belfry.<domain>/api/v1`, CORS for the apex (not previews). NIP-98 by the account
key or a site session acting as its account (website-accounts.md), unless said.

| Who | Call | Body | Answer | |
|---|---|---|---|---|
| anyone | `POST /events/<d>/apply` | `{"ticket", "agreed"?, "name"?, "email"?, "client_id"?}` | 200 `{"applied", "application", "group", "waitlist", "ticket"}` · 202 `code_sent` · 422 `private_answers` | changed |
| the code's key | `POST /events/<d>/apply/verify` | `{"email", "code", "client"?, "device"?, "site"?}` | as EV-70 + `application`, `group`; `"site": true` makes the key a site session (no `bunker_url`) | changed |
| participant | `POST /events/<link>/application/sent` | `{"client_id"?}` | 200 `{"answers_sent_at"}` | **new** |
| applicant | `POST /events/<link>/application/withdraw` | `{"client_id"?}` | 200 `{"state": "withdrawn"}` · 409 `already_in` | **new** |
| participant | `GET /events/<link>/application` | – | 200 the record · 404 `none` | changed |
| participant | `GET /me/applications` | – | 200 `{"applications": [...]}` | kept |
| host | `GET /events/<link>/applications` | `?state=` | 200 `{"applications": [...], "earlier": [...]}` (holders without an application included, `kind: "holder"`) | changed |
| host | `GET /events/<link>/applications/<id>` | – | 200 the record + `pubkey` | changed |
| host (key or site session) | `POST /events/<d>/decide` | §6 | as before | changed |
| site session, member of the group | `GET /site/groups/<group>/events` | `?kinds=&since=&until=&limit=` (kinds among 39000–39002, 8571, 8572) | 200 `{"events": [...]}` as the relay has them | **new** |
| site session, member of the group | `POST /site/groups/<group>/events` | `{"kind": 8571 \| 8572 \| 28572, "tags", "content", "client_id"?}` | 201 `{"id"}`: published as the account; tags must hold `["h", group]` and `["d", …]`; 8571 only from a host | **new** |

**The record**:

```json
{"id": "ap_k3m9q2x7v4tz", "kind": "application",
 "event": {"d": "2026-k7p2xq", "link": "garden-day", "title": "Garden day", "start": "…"},
 "ticket": {"d": "2026-k7p2xq:sp", "title": "Speaker", "priced": false},
 "waitlist": false, "state": "pending",
 "group": "pod-apply-x7k2m9qa",
 "conversation_url": "https://chat.example.org/#/c/pod-apply-x7k2m9qa",
 "answers_sent_at": 1795000050,
 "agreed": [{"id": "<2100 id>", "title": "Be kind"}],
 "created": 1795000000, "updated": 1795000100, "decided_at": null,
 "person": {"name": "Gus", "picture": null, "slug": "gus"},
 "can_pay": false, "checkout_url": null}
```

`kind`: `application` or `holder` (a ticket holder's conversation; state `in`, no decision).
States: `pending`, `approved`, `paid`, `in`, `declined`, `withdrawn` (**new**). Hosts also get
`pubkey` and `email_known` (**kept**).

**Gone** from the first version: `answer` (field and storage), `comments`, `reactions`,
`last_activity`, `comment_count`; the four comment / react endpoints; the comment mails and
their limiter; the `comments` and `reactions` tables. **Gone** from the previous revision of this
contract: `POST /device-lists` (the shared group key carries the lists, §5).

**Errors** (**kept** plus): 409 `managed` (§2), 409 `already_in`, 422 `private_answers`, 403
`not_member` (site group events), 409 `unsupported`.

`GET /events/<link>` → `me` **kept** (`applied`, `waitlist`, `declined`, `application` now with
`group`, `can_pay`); the event gains `questions` (§11).

## 10. Guests, website sessions and encryption

### The rules

- **ENC-61**: guests take part in encrypted conversations like members. Owner, 2026-12-15:
  "No reason why a guest couldn't be part of an encrypted conversation."
- **EV-84**: a website session is a device. Owner, 2026-12-15: "the website is an app on its own
  and should be able to directly encrypt for the private group of co-hosts."
- **ENC-62**: one shared key per conversation group (§5).

### What a participant needs, and where it is

| Need | How |
|---|---|
| its own device on a list (8570) | written by the belfry on the members relay, as today, for every account with an active pass (guests included: "Chat (guest)" is a chat session). **Changes**: (1) an account whose only pass is `pending` gets a list too while it is in a conversation group; (2) **site sessions are devices** (below) |
| the other members' lists | **not needed**: the current key carries them (§5) |
| the group's envelopes and messages | groups relay: zooid's guests patch (0002) lets a key put in a group (9000) read and write that group's events, any kind but moderation. A website session goes through `/site/groups/<group>/events` (§9) |

So no list is mirrored anywhere and nothing goes on a public relay (owner's answer 7: wait for
the public relay; answer 6: no device lists on any public relay).

### Server changes for website sessions as devices

- `devices.entries_for` lists the account's **live site sessions** (sitesessions store: the
  browser key, used in the last `IDLE_DAYS` = 30) next to its chat sessions, oldest first, in
  the same cap of 20 devices. A site session counts as a device the same way a chat session does;
  `/api/me/sessions` shows it ("Website · Safari on iPhone") so the person can Remove it (Remove
  = `site_drop`).
- `devices.schedule(account)` at every site-session change: login (`sitesessions.login`),
  logout, the idle prune, `closed` (pass ended), the 10-session cap.
- `sitesessions.site_account` accepts an account whose only pass is a `pending` applicant pass
  (today it ends the session when no pass is active: an applicant could not keep one).
- `GET /api/v1/sessions/removed` (encrypted.md §16.6) answers for a site key too.
- The website's seals are signed by its own key (a device key, as any device's). The outer group
  event is signed as the account by the belfry (§7), as for chat sessions through the signer
  today: the outer signature proves nothing (encrypted.md §17.15); the seal does.
- Known limit, said plainly: the website's code is the community's own (its webmaster or agent
  writes it), served by the belfry. Whoever changes the website's code can change what it does
  with the keys it holds. Today the same is true of the web chat's code and the belfry (§17.15);
  here the circle of people who can write that code is wider.

### What changes in the apps' guards

- Web chat: a guest's session runs the encryption (`enc/runtime.ts` header); private groups
  give guest members' devices entries (~line 756 stops skipping them); "Guests can't take part in
  private groups yet" goes. People conversations with a guest keep today's guard (~line 373:
  unencrypted when new, held when already encrypted) until the public relay (owner's answer 7).
- Phones: the same three changes, when they build conversation groups.

## 11. The questions wire

### Standards checked

- **NIP-101 "Forms on Nostr"** (draft, nostr-protocol/nips PR #1190, open; checked on
  2026-12-15 in formstr-hq/nostr-forms, `context.md` and the SDK): template **kind 30168**
  (addressable), one tag per question `["field", <id>, "text" | "option", <label>, <options
  JSON>, <settings JSON>]`, settings `{"renderElement": "shortText" | "paragraph" |
  "radioButton" | "checkboxes" | …, "required": true}`; response **kind 1069** with
  `["a", "30168:<author>:<d>"]` and one `["response", <field id>, <value>, <metadata JSON>]` per
  answer, several options joined by `;`; the latest response counts when edits are allowed.
  Read by **Formstr** (web app, SDK) only; no Belfry app yet.
- **NIP-88 polls** (1068 / 1018, Belfry's proposals): one question, options only, no text, no
  "required". Not a fit; it stays for votes.

So: NIP-101 as it is, no new kind. Formstr can parse our forms but can't reach them (members-only
relay) or the answers (encrypted in the group).

### The questions: kind 30168, with the event

```
kind 30168, pubkey = a host (signed through the signer), members relay
tags: ["d", "<event d>"],
      ["name", "Questions for <event title>"],
      ["a", "<event coordinate>"],
      ["settings", "{\"editable\": true}"],
      ["field", "q7k2", "text",   "Your phone number", "[]", "{\"renderElement\":\"shortText\",\"required\":true}"],
      ["field", "d9xa", "text",   "Anything we should know?", "[]", "{\"renderElement\":\"paragraph\",\"required\":false}"],
      ["field", "m3pq", "option", "Diet", "[[\"o1\",\"Vegetarian\"],[\"o2\",\"Vegan\"],[\"o3\",\"None\"]]", "{\"renderElement\":\"radioButton\",\"required\":true}"],
      ["field", "w8tz", "option", "Which days?", "[[\"o1\",\"Mon\"],[\"o2\",\"Tue\"]]", "{\"renderElement\":\"checkboxes\",\"required\":false,\"tickets\":[\"2026-k7p2xq:wk\"]}"]
content: ""
```

- One form per event (`d` = the event's id), for **every participant** (EV-85). Co-hosts each
  publish their own 30168 with that `d`: the newest by a current host counts (as co-host edits of
  the event, events.load).
- **Ticket scope** (EV-86): a field's settings JSON may carry `"tickets": [<ticket d>, …]`: the
  question is for holders of / applicants to those tickets only; absent or empty = everyone. It
  sits in NIP-101's own per-field settings (where `required` is), so Formstr ignores it as an
  unknown key. **Apps ignore it for now** and ask everyone; the server's `questions` passes it
  through.
- Four types only: `text` + `shortText` (≤ 200 characters), `text` + `paragraph` (≤ 4000),
  `option` + `radioButton` (one), `option` + `checkboxes` (several). Others are ignored ("This
  question can't be answered here").
- Field ids 4–8 characters `[a-z0-9]`, random, never reused in a form; a changed label keeps its
  id. The ticket's own `prompt` (30402) is answered under the reserved id `prompt`.
- Questions are not secret (about the event, not the person); the belfry serves the counting
  version in `GET /events/<link>` → `questions`: `{"form": <30168>, "fields": [{"id", "type":
  "short" | "long" | "one" | "several", "label", "options": [{"id", "label"}], "required",
  "tickets": [...]}]}`.
- **A question added later**: the host's app publishes the new version, then posts in every
  conversation group of the event a kind 9 rumor "New question from the hosts" with
  `["a", "30168:<author>:<event d>"]` (an ordinary, non-silent message: the participant is
  pushed and mailed, §8). Holders without a group get one first (§3).

### The answers: kind 1069, a rumor in the group

```json
{"kind": 1069, "pubkey": <participant account>, "created_at": <now>, "content": "",
 "tags": [["a", "30168:<host>:<event d>"],
          ["e", "<id of the 30168 version answered>"],
          ["a", "<event coordinate>"],
          ["ticket", "<ticket d>"],
          ["response", "prompt", "I will show composting.", "{}"],
          ["response", "q7k2", "+32 470 00 00 00", "{}"],
          ["response", "m3pq", "o1", "{}"],
          ["response", "w8tz", "o1;o2", "{}"]]}
```

- Sent as a group 8572 with the outer `["silent","1"]` (§4), never in clear. Each 1069 carries
  every answer the person gives; the newest 1069 by the participant in the group counts. Hosts
  never write one.
- Old apps drop an unknown rumor kind in a private group quietly (Android v0.21.0 and main,
  checked 2026-12-15 from code; iOS and web being checked).

### Who hasn't answered (EV-81)

Computed by the hosts' apps, never the belfry: per conversation group, the current form vs. the
participant's newest 1069: required fields of the current form (that apply to their ticket, once
apps read scopes) with no response → "hasn't answered N questions", on the hosts' list and in the
group's header. Same for a question asked after approval. `answers_sent_at` only says the app
claimed to send something.

## 12. What the apps build

- **The encryption core as a library** (web chat `src/core/enc`): the website imports it (a
  package built from the chat's repository, `open-belfry/chat`), so the website and the chat run
  the same rules and the same shared vectors.
- **ENC-62 conversation groups** in that core: holding the current key, re-keying on a host's
  device, `lists` inside entries, `share` envelopes, holding sends while there is no key.
- **Applying** (web chat, website, then phones): the form from `questions`, the prompt, the
  agreements, the EV-70 code step, the held 1069, `/application/sent`.
- **The conversation**: the group shown under the event / "My application" / "My ticket" / the
  hosts' list (not in Groups); the 1069 as a card ("Answers", a row per question, latest
  version); "New question" cards with the form.
- **Hosts**: the list (records + each group's decrypted state: answered, unread), Approve /
  Decline, the question editor (writes the 30168), "hasn't answered", "Share earlier messages
  with <name>" for a new co-host.
- **Guests and website sessions** as devices (§10).
- **Withdraw** on "My application".
- **Shared vectors** before anyone ships (N-0): `vectors/forms.json` (30168 → `fields`, scopes
  passed through, 1069s → merged answers and "hasn't answered") and `vectors/group-key.json`
  (entries with `lists`, rejecting an entry not on the lists, current-key choice, `share`),
  written by the web, checked by the server (it parses `questions`) and the phones.

## 13. Applications of the old kind

**Kept** as in the first version: 9021s in `ev-` groups and their pending passes stay;
`/decide {"pubkey"}` answers them; `earlier` in the hosts' list; `me.applied` etc. read them;
released apps that publish their own 9021 still make one. No group, no encryption.

## 14. Migration

None: this branch was never deployed. The first version's tables are rewritten (no `answer`, no
comments, no reactions; `kind`, `group`, `answers_sent_at`, `withdrawn_at` added).

## 15. Still open for the owner

1. **Answers held until a host opens the app.** With "only hosts make the key", a participant's
   answers wait on their device until a host's app is open; someone who applies on the website
   and closes the tab before that sends nothing until they come back to that browser. Options:
   (a) as written: wait, the hosts are pushed and mailed at once; (b) **recommended**: the
   apply answer carries the hosts' current 8570 lists (belfry-signed, only the hosts of the event
   applied to), so the participant's device makes the **first** key itself and the answers leave
   at once; every later key is the hosts'. It hands a participant the device lists of the event's
   hosts, which members can read anyway.
2. **ENC-62 for all private groups?** Recommended: yes, with any member's device that can read
   every list allowed to be the keeper (§5); until decided, only conversation groups.
3. **A host re-keying from the website**: needs the members' lists, which a website session
   can't read. Leave re-keying to the chat and the phones (as written), or let the belfry serve
   the members' lists of a group to a host's site session?
4. **The website holding keys**: the website's code is written by the community's webmaster or
   agent; whoever can change it can make it misuse the keys it holds. Accept for website
   sessions as devices (EV-84)?
