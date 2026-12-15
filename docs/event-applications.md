# Applications to an event: a thread between the applicant and the hosts

Status: **built** 2026-12-15 (server). Rules: `docs/requirements/events.md` EV-73 … EV-78.
Before this, an application was a NIP-29 join request (kind 9021) in the event's group
`ev-<d>`: everyone in the event's chat could see it, and the hosts answered it there. Now:

> "applications should just be sent to co-hosts, nothing to the chat of the event which should
> be only for approved people who have paid." (owner, 2026-12-15)
>
> "Add also a link 'My application' to check the status of the application which is in itself
> a thread that can have comments and reactions." (owner, 2026-12-15)

## 1. In one page

- Applying to a ticket that takes an application (`closed`, a price to ask for, or a full
  ticket's waitlist) **records the application at the belfry**. Nothing is published in the
  event's group: no 9021, no 9000. The hosts (the event's creator and its co-hosts by role,
  `checkin.py` / EV-14) are told by e-mail and push. Nobody else sees it.
- The applicant sees only what anyone outside sees (the event's public page) plus **their own
  application**: its state, their answer, and a thread with the hosts.
- **Each application is a thread**: the applicant and the hosts write comments and react with
  emoji (on the application or on a comment), from the website (a site session) and from the
  apps (NIP-98 by the account's key). Mails: the applicant when a host writes, the hosts when
  the applicant writes.
- **Not end-to-end encrypted.** The application, its comments and reactions are records of the
  belfry (the events store, `events.sqlite`, next to the register), served through the API
  below, as the public requests are. The belfry can read them. They are never on a relay.
- **Getting in:**
  - a free ticket: a host approves → the person is let into the event's chat (the group's 9000
    with the ticket, as before);
  - a priced ticket the checkout sells (docs/sales.md §10): a host approves → the person **may
    pay** (the checkout takes this ticket from them, `can_pay`); the 9000 goes out when the
    order is paid (`["by", "checkout"]`), never at the approval;
  - a priced ticket the checkout does not sell (the sales switch off, a price in hours or the
    host's own label): the host settles it with the person; the approval admits them with
    `["paid", "paid"]` (EV-21, unchanged);
  - a host may also admit at once, saying it is paid elsewhere: `"paid": true` on `/decide`.
  - A priced ticket that takes no application: bought through the checkout, in on payment,
    as before. Nothing here changes it.
- Applications sent before this (9021s in `ev-` groups, their pending passes) stay as they
  are: the hosts' apps read them on the relay and `/decide` answers them as before (§6).

Own register only: on a belfry that keeps its register in Odoo every endpoint here answers 409
`unsupported` (as `/apply` did already).

## 2. The application

```json
{"id": "ap_k3m9q2x7v4tz",
 "event": {"d": "2026-k7p2xq", "link": "garden-day", "title": "Garden day",
           "start": "2026-12-22T10:00:00+00:00"},
 "ticket": {"d": "2026-k7p2xq:sp", "title": "Speaker", "priced": false},
 "waitlist": false,
 "state": "pending",
 "answer": "I will show composting.",
 "agreed": [{"id": "<2100 id>", "title": "Be kind"}],
 "created": 1795000000, "updated": 1795000100, "last_activity": 1795000200,
 "decided_at": null,
 "person": {"name": "Gus", "picture": null, "slug": "gus"},
 "reactions": [{"emoji": "🙏", "count": 1, "mine": true}],
 "comments": [
   {"id": "c_…", "author": {"name": "Ada", "picture": "https://…", "slug": "ada", "role": "host"},
    "at": 1795000200, "text": "Which day?", "mine": false,
    "reactions": [{"emoji": "👍", "count": 1}]}],
 "can_pay": false, "checkout_url": null}
```

- `id`: `ap_` + 12 characters, opaque.
- `state`, one of:
  - `pending`: waiting for the hosts;
  - `approved`: a host approved a priced ticket the checkout sells; the person may pay
    (`can_pay`, `checkout_url` as on the event's ticket);
  - `paid`: approved, an order for it is paid, the 9000 is on its way;
  - `in`: the person holds a ticket of the event (approved free ticket, paid, or admitted);
  - `declined`: a host declined it.
- `answer`: what the applicant wrote (the ticket's `prompt` is the question), at most 2000
  characters, plain text.
- `agreed`: the charter's agreements the applicant accepted when applying, `[{id, title}]`
  (`id` = the agreement's 2100 id, `title` as the charter has it now; an empty `title` when the
  agreement is gone since or the charter can't be read). In the thread and in the hosts' list,
  so the hosts see which agreements the person accepted. `[]` when none.
- `person` (the applicant) and comment `author`s are `{name, picture, slug}` (eventchat.people:
  the profile's name, never a key or an address; `slug` of their profile page or null). A
  comment's `author.role` is `host` or `applicant`. `mine` marks the caller's own comments.
- `reactions` (on the application) and each comment's `reactions`: `[{emoji, count, mine?}]`,
  each person once per emoji, most used first (the shape of docs/requests.md §4c).
- `comments`: oldest first, all of them (a thread is short; no paging in this version).
- `last_activity`: the newest of created, updated, decided_at, a comment.
- **For hosts only** the answer also carries `pubkey` (the applicant's account key, which
  `/decide` takes) and `email_known` (whether the belfry has an address to mail them). Never an
  address.

One application per person and event. Applying again while it is `pending` changes its ticket,
answer, waitlist flag and `agreed` (`updated`; the hosts are not mailed again); after `declined` it
becomes `pending` again (the thread stays); while `approved`, `paid` or `in` the answer is
`{"already": true, ...}`.

## 3. Endpoints

All under `belfry.<domain>/api/v1` (CORS: the apex, as every `/api/v1` path; not previews).
NIP-98 by the account's own key, or by a website session (docs/website-accounts.md), which acts
as its account. `<link>` is the event's slug or id; `<d>` its id.

| Who | Call | Body | Answer |
|---|---|---|---|
| anyone (as before) | `POST /events/<d>/apply` | `{"ticket", "answer"?, "agreed"?, "request"?, "name"?, "email"?, "client_id"?}` | 200 `{"applied": true, "application": "<id>", "waitlist", "ticket"}`; someone new: 202 `code_sent` (EV-70) |
| the code's key | `POST /events/<d>/apply/verify` | `{"email", "code", "client"?, "device"?}` | as before; `applied` + `application` when the first call carried `answer`, else `needs_request` |
| applicant | `GET /events/<link>/application` | – | 200 the application (§2); 404 `none` |
| applicant | `GET /me/applications` | – | 200 `{"applications": [...]}`: every application of the account, newest activity first, without `comments` (`comment_count` instead) |
| applicant | `POST /events/<link>/application/comments` | `{"text", "client_id"?}` | 201 `{"ok": true, "comment": {...}}` |
| applicant | `POST /events/<link>/application/react` | `{"emoji", "comment"?, "remove"?, "client_id"?}` | 200 `{"reactions": [...]}` |
| host | `GET /events/<link>/applications` | `?state=pending\|approved\|paid\|in\|declined` | 200 `{"applications": [...], "earlier": [...]}` |
| host | `GET /events/<link>/applications/<id>` | – | 200 the application with `pubkey` |
| host | `POST /events/<link>/applications/<id>/comments` | `{"text", "client_id"?}` | 201 `{"ok": true, "comment": {...}}` |
| host | `POST /events/<link>/applications/<id>/react` | `{"emoji", "comment"?, "remove"?, "client_id"?}` | 200 `{"reactions": [...]}` |
| host (account key) | `POST /events/<d>/decide` | `{"application"? \| "pubkey"?, "action": "approve" \| "decline", "ticket"?, "paid"?, "client_id"?}` | 200 `{"approved": true, "state", "application"}` / `{"declined": true, ...}` |

- **Applying** (`/apply`): the old body still works. `answer` is new and preferred; a signed
  9021 in `request` (what the chat and the phones send) is still checked as before and its
  `content` is taken as the answer, but it is **not** handed to the relay. A member applies the
  same way now (no more 409 `publish_yourself`; a member's own 9021 published straight to the
  group is an application of the old kind, §6). A website session applies with `{"ticket",
  "answer"}` as before: nothing is signed any more.
- **Agreements** (`agreed`, optional, on every way of applying: `/apply`, the EV-70 form that
  rides with the code, a website session's apply): a list of charter agreement ids (2100 ids,
  hex, at most 100; anything else → 422 `invalid`). Kept only for agreements that exist now
  (`charter.clean_ids`, then the charter's current list); a body without `agreed` leaves what is
  stored. Stored on the application (`agreed`, JSON, column added to older `events.sqlite`).
  Nothing is published for it: the 👍 ticks of ONB-102 come only when someone becomes a member.
- **Someone new** (EV-70): the first call may carry `answer`; it rides with the code, and the
  right code records the application at once (`"applied": true, "application"`, no
  `needs_request`). A client that sends no `answer` gets `needs_request` as before and its
  follow-up `/apply` records it.
- **The hosts' list**: `applications` = the records (§2, with `pubkey`, without `comments`,
  with `comment_count`), newest activity first; `earlier` = the old kind still waiting on the
  relay: `{"pubkey", "person", "ticket", "waitlist", "answer", "created"}` (decided with
  `/decide {"pubkey"}`).
- **Who is a host**: the event's creator and its co-hosts by role (events.hosts_of, EV-14).
  Not the belfry's admins as such. A host may read, comment and react from a website session
  too; **deciding needs the account's own key** (an app; `/decide` never took a website
  session).
- **Deciding** (`/decide`): by `application` id, or by `pubkey` (the person's application of
  this event, else their old 9021, as before). `approve`:
  - a free ticket (or the waitlist of one) → the group's 9000 with the ticket, `["by", host]`,
    `["application", id]`; `state` `in` once the relay has it;
  - a priced ticket the checkout sells → `state: "approved"`, nothing on the relay, the
    applicant is mailed a link to pay; with `"paid": true` → the 9000 with `["paid", "paid"]`
    at once;
  - a priced ticket the checkout does not sell → the 9000 with `["paid", "paid"]` (the host
    settled it).
  `decline` → `state: "declined"`, the person's pending pass of the event is revoked and they
  are mailed (as the watcher's decline mail). Nothing on the relay, unless they held a ticket
  already (then the 9001 that takes it back, as before). `ticket` overrides the application's
  ticket. Deciding what is decided already answers the same again (`already` when they hold a
  ticket).
- **Comments**: `text` 1–8000 characters (trimmed). 30 an hour per person (429 `too_many`).
  No edits in this version.
- **Reactions**: the rules of docs/requests.md §4c (`emoji_of`: exactly one emoji, `+` / `-`
  as 👍 / 👎; `comment` = a comment id of this application, else 422 `invalid`; the same emoji
  twice changes nothing; `remove: true` takes the caller's own away). 60 an hour per person.
- `client_id` (docs/retries.md) on every write: a repeat is answered, not done twice.

**Errors**: 401 `unauthorized` (no or bad NIP-98); 404 `not_found` (no such event); 404 `none`
(the caller has no application to this event); 404 `unknown` (no such application of this
event); 403 `not_host`; 403 `use_app` (deciding from a website session); 422 `invalid`; 429
`too_many`; 409 `unsupported` (Odoo register); 409 `in_progress` (the same `client_id`, still
running); 503 `relay` (the 9000 / 9001 could not be published: nothing changed).

## 4. `GET /events/<link>` → `me`

Unchanged keys keep their meaning for both kinds of application: `applied` (waiting: pending,
or approved and not paid yet), `waitlist`, `declined`. New:

- `me.application`: `{"id", "state", "ticket", "waitlist"}` or null (the old kind has none);
- `me.can_pay`: true when one of the event's tickets has `can_pay` for this viewer (an approved
  application of a priced ticket makes its `can_pay` true; `checkout_url` follows).

## 5. Mails and push

- **New application** → every host with an address: "<Name> applied to <event>" (or "joined the
  waitlist of"), the ticket's title, the answer; button "Open the applications" →
  `https://chat.<domain>/#/events/<link>`. Push type `event_application` to the hosts' phones
  (§7 of docs/push.md).
- **A host comments** → the applicant: "<Host> wrote about your application to <event>", the
  text; button "My application" → the event's page (`https://<domain>/events/<link>`, which the
  website renders with `me.application`). Push `event_application`.
- **The applicant comments** → the hosts: "<Name> wrote about their application to <event>";
  button as for a new application. Push `event_application`.
- **Approved, a priced ticket**: the applicant: "You can now get your ticket for <event>",
  button "Pay for your ticket" → the ticket's `checkout_url` (else the event's page).
  Approved free ticket / admitted: the going mail of the watcher (unchanged). Declined: "About
  <event>" (unchanged words).
- Comment mails follow the person's `replies` setting (docs/website-accounts.md §3): `off` =
  none; any other choice = at most one mail per application and person an hour (a digest is
  not built for these). They end with the "Change or stop these e-mails" link. Hosts are
  mailed at the address of their account. An applicant at the event's address of their pass,
  else their contact's proven one.
- Nothing logs an address.

## 6. Applications sent before (the old kind)

- 9021s in `ev-` groups and the pending passes made for them stay. `events.people` still reads
  them; `/decide {"pubkey"}` still answers them with a 9000 / 9001 in the group (a priced
  ticket: `["paid", "paid"]`, as before); the watcher still mails and opens or revokes passes.
- `me.applied` / `me.waitlist` / `me.declined` still read them.
- A member's app that publishes its own 9021 in the group still makes an application of the
  old kind: the server cannot stop that. The apps move to `/apply` (EV-77).
- An event's cancellation mails both kinds.

## 7. What did not change

- The pending guest pass a new applicant gets at `/apply/verify` (EV-70) stays: it is their
  account in the register (their sign-in while they wait, `event_email`, the pass that opens
  when they are let in). It gives nothing on any relay. The event's group sees nothing of it.
- `/join` (open tickets), the checkout of tickets that take no application, offers.
- The hosts-only encrypted answers of EV-66 / EV-67 (docs/hosts-answers.md, a proposal) are not
  part of this; an application record can carry them later as an opaque field.
