# Applications to an event: an encrypted thread with the hosts

Status: **contract, not built** (third revision, 2026-12-15, with the owner's go). Rules:
`docs/requirements/events.md` EV-73 … EV-86, `docs/requirements/encryption.md` ENC-61, ENC-63,
ENC-64 (ENC-62 is replaced). Replaces the first version of this document (a thread the belfry
could read, built on this branch in `eventapps.py`, never deployed): what stays from it is marked
**kept**, what goes **gone**, what is new **new**.

> "The first person to initiate the conversation (in this case the applicant) generates a shared
> nsec as metadata and encrypts the message for the npub of the co-hosts group. The members of
> that private group then receive the shared nsec that they can use to decrypt and encrypt the
> messages for this thread." (owner, 2026-12-15)
>
> "Each member device has its own nsec/npub pair, but there should be mostly only one shared
> nsec/npub per group of devices that rotates at every change in the list of devices or on a
> schedule. In any case, the idea is that it's always clear what's the latest npub of the group
> so anyone can start a new thread with the group" (owner, 2026-12-15)
>
> "Forget about chat or phone apps, any app. So anyone starting a thread with anyone or any group
> should be able to generate a secret (shared nsec)." (owner, 2026-12-15)

## 1. In one page

- **Two layers of keys** (ENC-63, ENC-64):
  - **a group key**: every private group of devices (here: the event's hosts) has one current
    shared keypair. Its secret is wrapped for every device of every member; it changes whenever
    the group's devices change, and on a schedule. Its current public half is always findable,
    with proof that a member's device made it.
  - **a thread key**: whoever starts a thread (here: the applicant) makes a keypair for it, wraps
    its secret once for the group's current public key and once for each of their own devices,
    and writes the thread with it. The group's members open that one wrap with the group's
    secret, then read and write the thread with the thread key.
- **Any app** may do any of it: the web chat, the phone apps, the community's website, an agent.
  A website session's browser key is a device like any other (EV-84). No trust levels between
  apps (owner: "that complexity is not warranted").
- For an event: **the hosts group** (`pod-hosts-…`: creator + co-hosts by role) has the group
  key; **each participant's thread** (`pod-apply-…`: the participant + the hosts, on the groups
  relay for storage and access) is encrypted with a thread key the participant made. The
  applicant needs only the hosts group's current public key: no device lists.
- Everything said in a thread is **end-to-end encrypted**: answers to the hosts' questions,
  messages, reactions, files. The belfry never holds a group key or a thread key.
- **Nothing goes into the event's group `ev-<d>`** until the person is let in (free ticket:
  approval; priced: payment) (**kept**). The belfry records only who applied, to which ticket,
  the state, the charter agreements accepted (`agreed`, **kept**), when.
- **Questions** for every participant (EV-81, EV-85): draft **NIP-101 forms** (kind 30168 with the
  event, kind 1069 answers inside the thread), with an optional ticket scope per question
  (EV-86), unused for now.
- Hosts **approve and decline** from any app (EV-80). The applicant can **withdraw** (EV-83).
  Declined and withdrawn people keep writing. Nothing is deleted automatically (EV-82).
- **Guests take part** (ENC-61): a new applicant is a guest; so may be a co-host.
- Applications of the old kind (9021s in `ev-` groups) keep working (§13).

Own register only (409 `unsupported` with Odoo). Format 3 only (409 `unsupported` at format 1).

## 2. The relay groups

Two kinds of NIP-29 groups on the groups relay, both made and kept by the groups key, both
`closed` + `private`, both refusing every change by hand (409 `managed` on `/group-roles`,
`/group-meta`, `/group-powers`, invites, guest links, cards, archive, delete), whoever asks.

| | The hosts group | A participant's thread |
|---|---|---|
| Id | `pod-hosts-<8>` | `pod-apply-<8>` |
| Members | the event's hosts (9000 `admin`) | the participant (9000, no role) + the hosts (9000 `admin`) |
| Holds | the group key's announcements and envelopes (§5); the hosts' own conversation (EV-66: "a group of the event's co-hosts") | the thread key's envelopes and the thread (§6) |
| Made | at the event's first question or first application | at the application, or when a ticket holder is asked the questions (§3) |
| 9002 name | "Hosts" | "Application" |

- `<8>`: 8 random characters `abcdefghijkmnpqrstuvwxyz23456789`, never derived from the event or
  the person (zooid serves a private group's 39000 to every relay member, encrypted.md §22). No
  tag on the metadata names the event, ticket or person.
- **Why a relay group per thread is still needed**: the groups relay's access control is per
  group (`h`). Putting the participant into the hosts group would let them fetch every other
  participant's thread (encrypted, but who applied and when would show) and would make them a
  member of the hosts' group of devices. A group per thread is the smallest thing that keeps
  each participant to their own thread with the relay doing the refusing. The belfry reads
  nothing in either.
- Why `pod-`: every app lists groups by that prefix and keeps them out of the Town list; a new
  prefix would show in the Town list of every released app (precedent: `pod-house-`, stays.md).
  Apps that know this contract show these groups under the event ("Hosts", "My application",
  the hosts' list), not in Groups. Released builds: Android v0.21.0 and main show them in Groups
  for their members only (checked from code); iOS and web being checked.
- The event behind a group: in the belfry's record and the API (§9), and in the `a` tags of the
  answers (§11). Nothing in clear on a relay links them.

## 3. Membership, kept in sync by the belfry

| What happens | The groups key does |
|---|---|
| An event gets its first question or application | makes the hosts group; 9000 admin every host |
| An application is recorded | makes the participant's thread group; 9000 the participant and every host |
| Someone gets a ticket without applying and the event has questions (open, bought, gifted, admitted) | makes their thread group |
| The first question is published | makes a thread group for every current holder without one |
| A co-host is added (by role, `checkin.py`, an accepted co-host invitation) | 9000 admin in the hosts group and in every thread group of the event |
| A co-host is removed | 9001 in all of them |
| Withdrawn, declined, approved, paid, let in, event cancelled or deleted | nothing: everyone stays and keeps writing |

A sync pass in the followers tick repairs drift (reads `events.hosts_of`, the holders, each
group's 39002). Membership changes the group key (§5), which is how the encryption follows.

## 4. Applying

The participant's app (any app) does:

1. `GET /events/<link>` → `tickets[]`, `questions` (§11).
2. Shows the ticket's `prompt`, the hosts' questions, the charter's agreements.
3. `POST /events/<d>/apply {"ticket", "agreed"?, "client_id"?}` (+ `"name"`, `"email"` without an
   account, EV-70). No answers in this call (`answer` / `request` → 422 `private_answers`).
   Someone new: 202 `code_sent`, then `POST /events/<d>/apply/verify {"email", "code", "client"?,
   "device"?, "site"?}` → the account (pending guest pass), this device bound to it (a chat
   session, or a site session with `"site": true`), on its device list. Answer, both ways:
   `{"applied": true, "application", "thread": "pod-apply-…", "hosts": "pod-hosts-…",
   "waitlist", "ticket"}`.
4. `GET /groups/<hosts>/key` (§9) → the hosts group's current key announcement, checked (§5).
5. Makes the **thread key** (§6), wraps it for the hosts' group key and for its own devices,
   publishes the envelope, then sends the answers (one kind 1069, §11) as the thread's first
   message (8572, outer `["silent","1"]`), then `POST /events/<link>/application/sent` (the
   app's word: sets `answers_sent_at`, pushes the hosts "<Name> sent their answers").
   - **The hosts group has no key yet** (no host device has been online since it was made): step
     4 answers `no_key` with the hosts' current device lists, and the thread key is wrapped for
     each host device directly (§6). Nothing waits.

Applying again while `pending` changes the ticket, the waitlist flag, `agreed` (**kept**); answers
change by a new 1069 (EV-67b, until the event ends). After `declined` or `withdrawn` it becomes
`pending` again in the same thread. While `approved`, `paid` or `in`: `{"already": true}`.

A ticket holder who never applied starts at step 4 when asked (§11 "a question added later").

## 5. The group key (ENC-63)

### What it is

A keypair `G` (public half `Gp`, secret `Gs`) for one private group's devices: the devices of all
its members (their 8570 lists; readers included; guests' and website sessions too). One current
`G` per group, numbered `n` = 1, 2, … .

### Announcement and envelope: one event, format 3's group envelope extended

```
kind 8571, pubkey = the maker's account (through its session, or as the account by the belfry
for a website session, §7), groups relay
tags: ["h", <group>], ["d", <Gp>], ["role", "group"], ["n", "<n>"], ["prev", <id of n-1>] (absent for n = 1),
      ["maker", <maker device>], ["lists", <hash as §16.1>]
content: JSON {
  <device pubkey>: nip44(conv(maker device secret, device pub), {"k": Gs, "K": Gp, "h": group, "n": n}),   ← one per device
  "maker": <maker device>,
  "declare": <event kind 8571 signed by the MAKER DEVICE: tags [["h", group], ["d", Gp], ["n", n], ["prev", …]], content "", created_at = now>,
  "proof": {"members": <the group's 39002, as zooid signed it>, "lists": [<current 8570 of every member, as the belfry signed it>]}
}
```

The entries are today's group envelope (encrypted.md §5, §16.1). New: `role`, `n`, `prev`,
`declare`, `proof`.

### How anyone checks it (members and outsiders alike)

1. `declare` is signed by `maker`, and names the same `h`, `d`, `n`, `prev`.
2. `proof.members` is signed by the groups relay's own key (NIP-11 `self`, pinned as for all group
   metadata) and lists the group's members.
3. Each `proof.lists` event is signed by the belfry key (from `belfry.json`), one per member,
   valid as an 8570 (§3), `n` not older than the newest the reader knows for that account.
4. `maker` is a device on one of those lists.
5. Members only: the entries match exactly the devices of those lists (§18.4); a member's device
   also checks its own entry opens to `Gs` whose public half is `Gp`.

**The current group key** = the valid announcement with the highest `n` whose `prev` chains to
one the reader holds (or `n` = 1); among valid ones with the same `n`, the lowest event id. An
announcement older than **37 days** is stale: an outsider does not start a thread with it (it
falls back to device wraps, §6), a member rotates.

**Who signs, and why**: a member's **device** (the `declare`), proven by the belfry's signed lists
and the relay's signed member list. Not the belfry's groups key: an announcement the belfry signs
would let a dishonest belfry put in a key of its own and read every new thread, invisibly. With
this rule the belfry can only do it by adding a device to a member's list, which every device of
that member shows (ENC-34): the same limit format 3 has today (encrypted.md §1).

### Rotation

- **Any member's device, in any app**, rotates when it sees: a member added or removed (39002), a
  device added or removed on any member's list, or the current key older than **30 days**. It
  waits a random 0–20 s, reads the newest announcement again, and publishes `n + 1` only if
  nobody did.
- Two at once: same `n`, both valid; the lowest id is current. A device that sees it lost
  re-wraps for the winner what it had wrapped for its own (§6) and drops its key for new wraps.
- A removed device or member is never in a later `G`; what they fetched stays theirs.
- Where readers find it: members on the groups relay (`{kinds:[8571], "#h":[group]}` with
  `role group`); anyone else through the belfry (`GET /groups/<group>/key`, §9), which serves it
  as stored and cannot forge it (it could only serve an older one: the 37-day rule bounds that).

## 6. The thread key (ENC-64)

### Starting a thread

The starter (any app, any person: here the participant) makes a keypair `T` (`Tp`, `Ts`) and
publishes, in the thread's relay group, **one envelope**:

```
kind 8571, pubkey = the starter's account, groups relay
tags: ["h", <thread group>], ["d", <Tp>], ["role", "thread"], ["maker", <starter device>],
      ["for", <hosts group>, <Gp>, "<n>"]
content: JSON {
  "g:<Gp>": nip44(conv(starter device secret, Gp), {"k": Ts, "K": Tp, "h": <thread group>}),
  <each of the starter's own devices>: nip44(conv(starter device secret, device pub), same),
  "maker": <starter device>
}
```

- Own devices: from the starter's own list (`GET /me/devices`, §9: any session kind may read its
  own account's list).
- **No group key yet**: instead of `g:<Gp>`, one entry per device of the hosts' lists that
  `GET /groups/<hosts>/key` returned (`no_key`). When the hosts group gets its first key, any
  host's device re-wraps (below).
- A group member opens `g:<Gp>` with `conv(Gs, starter device)` using the `G` named by `for`.
- Checks (every reader): the `maker` is a device of the starter's account (the participant's 8570
  is on the members relay, which hosts read; a participant reads its own); the thread group's
  `h` matches; `Tp` is the public half of `Ts`.

### Writing in the thread

Every message of the thread is format 3's group message unchanged: kind 8572, `["h", <thread
group>]`, `["d", <Tp>]`, content = a seal (kind 13) signed by the sending **device**, encrypted
for `Tp` (encrypted.md §6). Typing 28572, receipts, files: as in any private group. **Every
member writes with `T`**, whoever made it (this replaces §17.8's "only your own account's keys"
for threads).

A reader checks each seal's signer is a device of the rumor's author: a host's device against the
hosts' lists (members read them; the participant has them from the announcement's `proof`); the
participant's device against the participant's 8570.

### When the group key changes

- **A device or member added** (new `G`): any member's device publishes one more envelope for the
  same `T` (`role thread`, same `d`), with the `g:<new Gp>` entry only. The new co-host then reads
  the whole thread, from its start. (This is what "re-encrypt for the new co-host" now means; it
  replaces EV-67a's "shared only when a host chooses": to confirm with the owner, §15 Q1.)
- **A device or member removed**: the thread key **changes**: any member's device makes `T2`,
  wraps it for the new `Gp` and the participant's devices, publishes the envelope with
  `["prev-thread", <Tp>]`; later messages use `T2`. The removed one keeps what they fetched and
  can no longer fetch (9001 on the relay).
- **The participant's devices change**: same two rules, on the participant's side (an added
  device gets an envelope for the current `T`; a removed one makes the thread key change).

### Many threads

A thread group holds one current thread key at a time; several are kept for its history. For a
participant: one thread per event (their `pod-apply-` group). The same mechanism serves any
thread started with any group or person (§12, ENC-64 in general).

## 7. The website and other apps

- The community's website is an app (EV-84): a website session's browser key is a device
  (§10). With the web chat's encryption core as a library it applies, starts the thread, reads and
  writes it, and, for a host, rotates group keys and re-wraps threads like any app.
- What the website can't reach itself (it has no signer session and no relay connection as the
  account) goes through the belfry, which never sees inside: `GET /site/groups/<group>/events`
  (reading), `POST /site/groups/<group>/events` (the belfry wraps the website's device-signed
  content in the group event signed as the account), and `GET /groups/<group>/key` (which also
  gives the current lists a rotation needs).
- Website trust is accepted (owner, 2026-12-15): the website's code is the community's; no trust
  levels between apps.

## 8. Deciding, payment, mails and push

**Kept** from the second revision:

- `POST /events/<d>/decide {"application"? | "pubkey"?, "action", "ticket"?, "paid"?,
  "client_id"?}` by a host's account key or website session. Free → 9000 in `ev-<d>`; priced and
  sold by the checkout → `approved`, may pay, 9000 when paid; priced, not sold → 9000 with
  `["paid", "paid"]`. Decline: pass revoked, one mail without a reason. The belfry checks no
  required question (the hosts' app warns).
- Mails and push never quote a thread: new application → hosts at once ("<Name> applied to
  <event>", button to the thread); answers sent → hosts, push only; a non-silent 8572 in a thread
  → the other side, push at level "all", mail at most hourly by `replies`; approved priced / free
  / declined mails as before; withdrawn → hosts, push only.
- **New**: a rotation or re-wrap 8571 is never pushed.

## 9. Server endpoints

All under `belfry.<domain>/api/v1`, CORS for the apex. NIP-98 by the account key or a site session
acting as its account, unless said.

| Who | Call | Body | Answer | |
|---|---|---|---|---|
| anyone | `POST /events/<d>/apply` | `{"ticket", "agreed"?, "name"?, "email"?, "client_id"?}` | 200 `{"applied", "application", "thread", "hosts", "waitlist", "ticket"}` · 202 `code_sent` · 422 `private_answers` | changed |
| the code's key | `POST /events/<d>/apply/verify` | `{"email", "code", "client"?, "device"?, "site"?}` | as EV-70 + `application`, `thread`, `hosts` | changed |
| a participant of the event, or a member of the group | `GET /groups/<group>/key` | – | 200 `{"announcement": <8571>, "lists": [<8570>…]}` · 200 `{"no_key": true, "lists": [...]}` · 403 `not_allowed` | **new** |
| any session | `GET /me/devices` | – | 200 `{"list": <the account's current 8570>}` | **new** |
| participant | `POST /events/<link>/application/sent` | `{"client_id"?}` | 200 `{"answers_sent_at"}` | new |
| applicant | `POST /events/<link>/application/withdraw` | `{"client_id"?}` | 200 `{"state": "withdrawn"}` · 409 `already_in` | new |
| participant | `GET /events/<link>/application` | – | the record · 404 `none` | changed |
| participant | `GET /me/applications` | – | `{"applications": [...]}` | kept |
| host | `GET /events/<link>/applications[/<id>]` | `?state=` | records (+ `pubkey` for one), `earlier` | changed |
| host | `POST /events/<d>/decide` | §8 | as before | changed |
| site session, member of the group | `GET /site/groups/<group>/events` | `?kinds=&since=&until=&limit=` | `{"events": [...]}` | new |
| site session, member of the group | `POST /site/groups/<group>/events` | `{"kind": 8571 \| 8572 \| 28572, "tags", "content", "client_id"?}` | 201 `{"id"}` | new |

- `GET /groups/<group>/key` serves only `pod-hosts-` groups in this version, to: a member of the
  group, or an account with a record (application or ticket) for the group's event. It returns
  the newest announcement as the relay holds it (the belfry reads it as the groups key; it can't
  open an entry) and the current 8570 of every member. It shows the hosts' device keys and count
  to the event's participants: the price of letting them start a thread without waiting.
- `POST /site/groups/…/events`: tags must hold `["h", group]` and `["d", …]`; the belfry checks
  membership and the kind, never the content.

**The record**: as the second revision (`id`, `kind` application | holder, `event`, `ticket`,
`waitlist`, `state` pending | approved | paid | in | declined | withdrawn, `agreed`,
`answers_sent_at`, `created`, `updated`, `decided_at`, `person`, `can_pay`, `checkout_url`), with
`thread` and `hosts` (group ids) and `conversation_url` (`https://chat.<domain>/#/c/<thread>`).
Hosts also get `pubkey`, `email_known`.

**Gone**: from the first version `answer` storage, comments, reactions and their endpoints, tables
and mails; from the second revision `POST /device-lists`, "only hosts make keys", "Sharing earlier
keys" (now §6's automatic re-wrap).

**Errors**: **kept** plus 409 `managed`, 409 `already_in`, 422 `private_answers`, 403
`not_allowed`, 403 `not_member`, 409 `unsupported`.

## 10. Guests, website sessions, devices

- **ENC-61** (owner: "No reason why a guest couldn't be part of an encrypted conversation."):
  guests are members of groups and threads like anyone; they make and use keys.
- **Device lists** (8570, members relay, belfry-signed, unchanged format):
  - written for every account with an active pass (guests included: "Chat (guest)" is a chat
    session), and **new**: for an account whose only pass is a pending applicant's pass;
  - **new**: an account's live **site sessions** are devices, next to chat sessions, same cap of
    20 (`devices.entries_for` reads the site-session store; `devices.schedule` at site login,
    logout, idle prune, pass closed, the 10-session cap; `sitesessions.site_account` accepts a
    pending applicant's pass; `/sessions/removed` answers for a site key; `/api/me/sessions` shows
    them so Remove works).
- A participant reads no one's list from the members relay: their own comes from `GET
  /me/devices`, the hosts' from the announcement's `proof` (or `GET /groups/<hosts>/key`).
- Hosts read the participant's list on the members relay as today.
- No device list goes on any public relay; people conversations with a guest wait for the public
  relay (owner, 2026-12-15).
- Web chat guards that change: a guest's session runs the encryption; group and thread entries
  include guests; "Guests can't take part in private groups yet" goes; the people-conversation
  guard (`runtime.ts` ~373) stays.

## 11. The questions wire

**Kept** from the second revision, unchanged:

- **NIP-101 "Forms on Nostr"** (draft, PR #1190, open; checked in formstr-hq/nostr-forms): kind
  30168 template, one `["field", id, "text" | "option", label, options JSON, settings JSON]` per
  question, settings `{"renderElement": "shortText" | "paragraph" | "radioButton" |
  "checkboxes", "required": bool}`; answers kind 1069 with `["a", "30168:<author>:<d>"]` and
  `["response", id, value, "{}"]` (several options joined by `;`). Read by Formstr only. NIP-88
  polls don't fit (options only).
- One 30168 per event (`d` = the event's id, newest by a current host counts), for every
  participant (EV-85). **Ticket scope** (EV-86): `"tickets": [<ticket d>…]` in a field's settings
  JSON; absent = everyone; apps ignore it for now. Four types, field ids 4–8 `[a-z0-9]`, the
  ticket's `prompt` answered under id `prompt`. Served in `GET /events/<link>` → `questions`.
- The answers: one kind 1069 rumor in the thread (`["a", form]`, `["e", form version]`, `["a",
  event]`, `["ticket", d]`, `["response", …]…`), every answer each time, newest counts, outer
  `["silent","1"]`. Old apps drop the unknown kind quietly (Android checked; iOS and web being
  checked).
- **A question added later**: a host's app publishes the new version, then posts "New question
  from the hosts" (kind 9 with `["a", form]`) in every thread of the event. A holder without a
  thread gets one from the belfry first (§3) and starts it when they answer (§4 step 4).
- "Hasn't answered N questions": computed by the hosts' apps from the current form and the
  participant's newest 1069.

## 12. Mapping onto format 3, and the general rule

| Format 3 today (encrypted.md) | This contract |
|---|---|
| 8570 device lists, belfry-signed, members relay | unchanged; + site sessions and pending applicants |
| 8571 group envelope: `h`, `d` = K, one entry per device | **group key** = the same envelope + `role group`, `n`, `prev`, `declare`, `proof` |
| — | **thread key** = the same envelope kind with `role thread`, `for`, and an entry keyed `g:<Gp>` opened with the group's secret |
| 8572 group message, seal by the device, `d` = K | unchanged, `d` = the thread key |
| one current key **per writer**; send only with your own account's keys (§17.8) | one current group key per group; every member sends with the thread's key |
| a sender reads every member's list before each send | only a rotating device reads lists; a starter needs the group's announcement |
| a new member reads from the next key a writer makes | a new member reads the thread from its start once re-wrapped (§6) |
| 8572 / 8571 / 8573 / 8574 / 8575 / 28572 / 8576 | unchanged |

No new kind: two new values of a `role` tag, and new fields in the envelope's content.

**Should it be the rule for all private groups?** Yes, as the owner says (ENC-63 is general):
every private group gets a group key; its own conversation is then simply a thread whose key is
the group key itself (messages `d` = `Gp`), and anything started with the group from outside is a
thread wrapped for `Gp`. People conversations (DMs) can later follow the same shape: each person
is a group of their own devices with a group key, and a DM is a thread wrapped for each person's
`Gp`, which removes reading device lists from DMs. **Recommended order**: event threads first
(new, nothing to migrate), then ordinary private groups (old keys stay readable, new messages use
the group key), then DMs (needs a personal group key per person: the larger change).

## 13. Applications of the old kind

**Kept**: 9021s in `ev-` groups and their pending passes stay; `/decide {"pubkey"}` answers them;
`earlier` in the hosts' list; released apps that publish their own 9021 still make one. No thread.

## 14. Migration

None: never deployed. The first version's tables are rewritten (no `answer`, comments,
reactions; `kind`, `thread`, `hosts`, `answers_sent_at`, `withdrawn_at` added).

## 15. Still open

1. **History for a co-host added later**: §6 re-wraps the thread key, so a new co-host reads the
   whole thread from the start, automatically. EV-67a said nothing is shared automatically. To
   confirm.
2. **Hosts' device keys shown to participants**: `GET /groups/<hosts>/key` gives a participant the
   hosts' 8570 lists (device public keys and how many), needed to check the announcement and for
   the "no key yet" fallback. Format 3 never showed a correspondent's devices (ENC-26 shows only a
   count on screen; the keys were already readable on the members relay by any member).
3. **Rollback**: the belfry can serve an older announcement (never a forged one); the 37-day
   staleness rule bounds it to keys at most that old, which may include a removed device.
   Shorter schedule = smaller window, more rotations.

## 16. Risks, and the build order

**Technical risks**

- **Announcement forgery.** Needs a device on a member's belfry-signed list and the member on the
  relay-signed 39002. The belfry holds both signing keys, so a dishonest belfry can forge by adding
  a device to a member's list: visible on that member's devices (ENC-34), the same limit as format
  3. A stale announcement can be served (§15 Q3). Not possible: an announcement by the belfry's
  own key, by a non-member, or by the participant.
- **Two devices rotating at once.** Same `n`: lowest id wins, deterministic for every reader;
  the random wait makes it rare; the loser re-wraps its threads for the winner. Two different
  `n + 1` built on different `prev`s cannot both chain: the one on the reader's known chain wins,
  the other is reported (as forks of lists, ENC-34).
- **A participant starts before the hosts group has a key.** The fallback wraps the thread key to
  each host device from the lists (§6); the first host device online makes `G` and re-wraps every
  such thread for it. A host who adds a device before `G` exists reads those threads only after
  the re-wrap.
- **A thread whose starter's own device list is not readable yet** (a pending applicant just after
  the code): the app waits for its own device on `GET /me/devices` (at most 60 s, as §3 of
  encrypted.md) before wrapping for its own devices; its current device is always wrapped.
- **Website as a device**: its keys live in the community's own website code (accepted).
- **The groups relay serves a private group's 39000 to any relay member**: the group ids and names
  ("Hosts", "Application") show; nothing about the event or the person.

**Recommended build order**

1. Shared vectors first (N-0): `vectors/group-key.json` (announcement checks, chains, ties,
   staleness, entries vs lists), `vectors/thread-key.json` (envelope with `g:` entries, fallback
   device entries, re-wrap, thread-key change), `vectors/forms.json` (30168 → fields, scope,
   1069 merge, "hasn't answered"). Written by the web core, checked by the server's port
   (`enc.py`) and later the phones.
2. Server: records without answers, the two groups and their sync, `/groups/<g>/key`,
   `/me/devices`, site group events, site sessions and pending applicants as devices, withdraw,
   `/decide` from site sessions, mails and push. Deployed with everything inert for apps that
   don't know it (no group is made before an event has a question or an application).
3. Web core + web chat: group keys, threads, applying, the hosts' list, the question editor.
4. The website (OSV / votc): the same core as a library.
5. Phones (Android, then iOS, on the owner's word).
6. Later: ordinary private groups on group keys, then DMs (§12).
