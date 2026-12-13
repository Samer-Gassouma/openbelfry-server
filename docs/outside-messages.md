# Outside messages

A member of a belfry can be written to from any Nostr client, at their `name@domain`, and can
answer. Status: **server built** (`belfry_onboarding/outside.py`, tests with fakes only). Never
run against a real public relay or a real outside client. No app shows it yet.

Rules: MSG-95…MSG-102 in `requirements/messages.md`, N-00 in `requirements/nips.md`.

## 1. What it is, and what it is not

Belfry's own private messages are format 3 ([encrypted.md](encrypted.md)): every device has its
own key, the belfry holds none of them, the belfry cannot read a message between two members.
No other Nostr client speaks format 3. What they speak is **NIP-17** (a kind 14 message, sealed
and gift-wrapped, NIP-59 / NIP-44) and the older **NIP-04** (kind 4). Both encrypt to the
person's *identity key*, and a member's identity key is held by the belfry's signer, never by
a device.

So the belfry is a **proxy**, exactly as it is for e-mail ([mail.md](mail.md)):

- a message from outside arrives encrypted to the member's identity key. The belfry opens it
  once (the signer does the decryption; the key never leaves it), and at once encrypts it again
  in format 3 for the member's devices. It keeps no copy of the text.
- the member's answer goes from their device to the belfry in format 3, and the belfry sends it
  on as a standard NIP-17 message (or NIP-04 when that is what the conversation uses), signed
  as the member by the signer.

**The honest security statement.** A conversation with somebody outside passes through the
belfry in the clear for a moment, in both directions. Whoever runs the belfry's server could
read it, as they could read the member's e-mail. It is encrypted on the public relays (nobody
there reads it) and on the belfry's own relay (format 3). It is **not** end to end. The apps
must say so: two levels, never the same lock (MSG-98).

Nothing changes between two people of the same belfry: their messages stay format 3, end to
end, and never touch a public relay.

Not sent outside, in this version: read receipts (8576), typing, reactions, files (kind 15),
edits. Not taken from outside: files (kind 15), reactions (kind 7), group chats (a kind 14 with
several `p` tags). These are dropped and counted, never half-shown.

## 2. Being found

Settings (environment text, `infra/docker-compose.yml`):

| Setting | Default | |
|---|---|---|
| `OUTSIDE_MESSAGES` | `0` | `1` turns the feature on for the belfry (off by default: a belfry turns it on once its members' apps show outside conversations; a member's own switch is then on by default) |
| `OUTSIDE_RELAYS` | `wss://relay.damus.io wss://nos.lol wss://relay.primal.net` | spaces or commas; only `wss://` names on the public internet, none of the belfry's own, at most 8 |

It also needs `ENCRYPTED_FORMAT=3`, the belfry's own register and the belfry key: without
them it is off, whatever `OUTSIDE_MESSAGES` says.

**Reachable** = an active member (stewards included) whose key the signer holds, with their
own switch on. Never a guest, never an agent, never an account that holds its own key.

For every reachable member the belfry:

- answers `/.well-known/nostr.json?name=<name>` with `"relays": {"<hex>": [OUTSIDE_RELAYS]}`
  next to `names` (NIP-05);
- publishes on each of `OUTSIDE_RELAYS`:
  - their **kind 0**, the event exactly as it is on the community relay (the member's own
    signature; the belfry signs nothing here);
  - a **kind 10050** (NIP-17: where their direct messages go), `["relay", url]` per relay;
  - a **kind 10002** (NIP-65), `["r", url]` per relay (read and write);
  the two lists signed as the member through the signer.

A round every 10 minutes (the first 20 seconds after start, and at once after a switch) sends
what a relay does not have yet. What each relay took is remembered, so nothing is sent twice;
a changed profile goes again.

When the member switches off, or the membership ends, the belfry publishes an **empty** 10050
and 10002 for them and `relays` leaves nostr.json. Their kind 0 is not deleted from the public
relays (it is theirs; a delete request would be signed in their name for something they did
not ask). When the whole feature is turned off (`OUTSIDE_MESSAGES=0`) nothing more is
published, the empty lists included: turn the members' switches off first, or accept that the
lists stay until they are replaced.

belfry.json gains, when on:

```json
"outside": {"messages": true, "relays": ["wss://relay.damus.io", "wss://nos.lol", "wss://relay.primal.net"]}
```

## 3. In: what the member's devices get

The belfry keeps one connection per outside relay and asks for kind 1059 and kind 4 with a `p`
tag of a reachable member (gift wraps from two days before the relay was last heard, NIP-59
back-dates them; kind 4 from ten minutes before).

Checks, in order. Anything that fails is dropped and counted, with no answer to anybody:

- the event is valid (id, signature), has exactly one `p`, of a reachable member;
- **NIP-17**: the wrap opens with the member's key; the seal is a kind 13 with a valid
  signature; the rumor opens; the rumor's `pubkey` is the seal's `pubkey` (NIP-17: else anybody
  could write as anybody); the rumor is a kind 14 whose `p` tags name the member and nobody
  else; the rumor's id is computed, never taken as given;
- **NIP-04**: the content opens with the member's key and the author's;
- not from the member themself; not seen before (the event's id, and the message's id: the
  same message in two wraps or on two relays is delivered once);
- at most 40 000 bytes as delivered; at most 30 messages an hour from one sender to one
  member, 200 an hour to one member (and 600 events an hour opened with one member's key,
  junk included).

Then it is delivered as mail is ([encrypted.md](encrypted.md) §10): the belfry as a sender, an
8571 key envelope and one 8572 per person on the community relay. The rumor inside:

```json
{
  "kind": 14,
  "pubkey": "<the belfry key>",
  "created_at": <the original's, never later than now>,
  "tags": [
    ["p", "<member>"],
    ["outside", "nip17" | "nip04"],
    ["outside-from", "<the outside person's key, hex>"],
    ["outside-id", "<the original's id: the kind 14 rumor's, or the kind 4 event's>"],
    ["e", "<id>", "<relay>", "<marker>"],
    ["subject", "<text>"]
  ],
  "content": "<the text>"
}
```

(`e`, `q` and `subject` only when the original had them.)

**How an app must read it.** The message is from `outside-from`, not from the belfry. It is
accepted only when the seal's signer is the belfry key (the usual rule for a service's copy,
encrypted.md §17): a kind 14 with `outside-from` whose seal is signed by anybody else is a
forgery and is dropped. The conversation is the pair (me, `outside-from`), one per outside
person, and it carries the "through the belfry" lock (MSG-98), never the end-to-end one.
`outside-id` is the id the other client knows the message by: an answer's `e` tag uses it.

*Deviation from the first design*, which had the rumor's `pubkey` be the outside person's key:
format 3 does not allow it. A copy made by a service is accepted only when the rumor's author
is the service (encrypted.md §17); a rumor "by" an outside key, sealed by the belfry, would be
dropped by every app. Hence `outside-from`.

**Held, never in the clear.** When a message cannot be delivered now (the member has no device
list yet, the signer, the register or the community relay does not answer), the belfry keeps
the **original encrypted event**, as it came, and opens it again later, for 7 days. No clear
text is written anywhere. After 7 days it is given up and counted.

**Over a limit is waiting, not lost.** An event that meets a limit (§7a) is *not* marked seen
and is kept the same way (state `waiting`), to be opened at a later pass. A held row remembers
only a hash of (member, sender) once a try learned the sender, so that a later pass does not
open it again while that sender is still over their count.

What is held is bounded: one event of at most 64 kB as it came; per member 200 events or
2 MB; in all 5000 events or 50 MB. An event that finds no room (or is too big to keep) is
dropped and counted (`dropped:held_full`, `dropped:held_too_big`, `dropped:rate`) and is **not
remembered**: when a relay shows it again (at the next connection, for two days) it gets
another chance. Each pass (every two minutes) opens up to 500 held events, the one that waited
longest for a try first; after three tries an event is tried less often (up to every 30
minutes), so every one gets its turn.

**Who is not an outside sender.** A sender whose key is an account of this belfry (a member, a
guest, an agent, a service key) is dropped and counted (`dropped:inside`): people here are
written to the usual way, and guests have no direct messages. (Whether a member who uses an
outside app with their belfry identity should reach another member this way is an **open
question for the owner**; today both directions say `inside`.)

**Once.** Two wraps of the same message (two relays, or a sender's retry) deliver it once: the
rumor's id is checked and remembered under a lock, and a copy that arrives while the first is
being delivered waits and is then dropped as `twice`.

The usual push follows the 8572 ("New message", no content).

## 4. Out: what an app sends

The app sends a format 3 message **to the belfry key**, the way an e-mail goes out
(encrypted.md §10): a people conversation of the member and the belfry key. The rumor:

```json
{
  "kind": 14,
  "pubkey": "<member>",
  "created_at": <now>,
  "tags": [
    ["p", "<the belfry key>"],
    ["outside-to", "<the outside person's key, hex>"],
    ["outside", "nip17" | "nip04"],
    ["e", "<outside-id of the message answered>", "", "reply"]
  ],
  "content": "<the text>"
}
```

`outside` may be left out (`nip17`). `e` only for an answer. The member's own devices get
their copy of this same rumor as for any format 3 message: that copy **is** the sent message
in the conversation with `outside-to`. The belfry sends no copy to the member out on the
public relays.

*Deviation from the first design*, which had `["p", <outside key>]`: format 3 requires a
rumor's `p` tags to be the people of the key it is encrypted with (encrypted.md §17), here the
member and the belfry. Hence `outside-to`.

The belfry accepts it as it accepts a 1301 (the seal signed by a device on the author's list),
then:

- **nip17**: a kind 14 rumor (`pubkey` = the member, `["p", outside]`, the `e` / `subject`
  tags, the content), sealed in a kind 13 signed **as the member** through the signer
  (NIP-44 to the outside key), wrapped in a kind 1059 from a key used once, both dated at
  random within the last two days (NIP-59). Published to the other person's **kind 10050**
  relays (read on `OUTSIDE_RELAYS`, kept an hour); without one, the relays they read on
  (10002); without those, `OUTSIDE_RELAYS`. At most 4 of their relays; only public `wss://`
  names.
- **nip04**: a kind 4 signed as the member, NIP-04 through the signer, to the relays they read
  on (10002), else `OUTSIDE_RELAYS`. Only in a conversation the outside person started with
  NIP-04: **NIP-04 is answered, never started** (it leaks who writes to whom and has no
  forward protection; MSG-100).

The report is the one mail uses, a **kind 7679** by the belfry key, encrypted to the member's
account key (`ephemeral-pubkey` tag, NIP-44), with `["r", <the id of the rumor the app sent>]`:

```json
{"status": "delivered" | "failed", "outside": "nip17" | "nip04", "code": "<below>",
 "relays": <how many took it>, "attempted_at": <unix>, "delivered_at" | "failed_at": <unix>}
```

`delivered` means **a relay took it**, nothing about the other person's client.

| `code` | |
|---|---|
| `sent` | at least one relay took it |
| `refused` | every relay that answered said no, or the signer refused |
| `timeout` | no relay could be reached, or the signer did not answer, for 20 hours |
| `no_relays` | no relay to send to |
| `off` | outside messages are off (the belfry's setting, or the member's switch) |
| `not_member` | the author is not a member whose key the signer holds |
| `inside` | the key is somebody of this belfry (member, guest, agent, a service): write to them the usual way |
| `rate` | more than 60 outside messages in an hour |
| `nip04` | NIP-04 asked, in a conversation the other person did not start with it |
| `too_big` | over 40 000 bytes |
| `invalid` | no readable `outside-to`, or an unknown `outside` |

(`inside`, `nip04`, `too_big` and `invalid` are more than the first design listed.)

While something does not answer (the signer, every relay) the belfry tries again (30 s, 2 min,
10 min, then every 30 minutes) and reports nothing; the app shows "sending".

**Never sent twice.** A report for the rumor's id means it is done, across restarts. And before
anything leaves, the event that will be published (the gift wrap or the kind 4: encrypted) is
written in `outside.sqlite` under the rumor's id (`sending`). A later try publishes **that same
event** again (a relay that already has it says so), never a newly built one; the outcome
(`sent` / `failed`, the code, how many relays) is written before the report, so a report that
could not be published is published again without sending anything. A record found still
`sending` when a new try begins means the service stopped in the middle: whether the message
left is not known, so it is reported `timeout` and **not sent again** (the member sends again
if they want to). The same answer handled twice at the same moment: the second waits.

On a belfry with `OUTSIDE_MESSAGES` off a kind 14 with `outside-to` is nothing special: it is
not handled here and no report is published for it. (`off` is reported only where the feature
is on and either the member's switch is off or the belfry has no usable relay.)

## 5. Endpoints

All NIP-98, by a member (403 `no_pass`, `guest`, `agent`), at `belfry.<domain>/api/v1/…`.

**`POST /outside-messages`**: the member's switch (Me › Privacy). `{}` reads; `{"on": true |
false}` sets. Default on.

```json
{"on": true, "available": true, "relays": ["wss://…"], "address": "name@domain"}
```

`available` is false when the belfry has the feature off or the account cannot be reached
(own key); `relays` is empty unless `on` and `available`. 422 `invalid`, 409 `unsupported`
(Odoo as the register). On a belfry with `OUTSIDE_MESSAGES` off: `{}` answers
`{"on": false, "available": false, "relays": [], "address": ""}` and a change is refused 409
`off`; nothing is stored.

**`GET /outside-profile?pubkey=<hex>`**: what to show of an outside person, read from their
kind 0 on `OUTSIDE_RELAYS` by the belfry (a device never asks a public relay, and never fetches
an outside picture: PRIV-21).

```json
{"pubkey": "…", "name": "…", "about": "… (300 at most)", "picture": "https://belfry.<domain>/api/v1/link-preview/image/<hash>", "nip05": "name@domain"}
```

`picture` only when there is one at a public https address (served through the belfry's image
proxy); `nip05` only when their domain confirmed it to the belfry. Kept a day. 404 `unknown`
(no profile found; kept an hour), 422 `invalid`, 429 `too_many`, 503 `off` | `relay`.

**`POST /outside-lookup {"address": "name@domain" | "domain" | "npub1…" | "<hex>"}`**: who an
address is (New message, MSG-94).

```json
{"pubkey": "…", "name": "…", "nip05": "name@domain" | null, "relays": ["wss://…"], "inside": false}
```

(+ `picture`, `about` when known.) A bare domain is its `_` name. `inside: true` = somebody of
this belfry: the app opens the usual conversation. 404 `unknown` (their domain names nobody
so), 422 `invalid` (not an address, or one the belfry does not ask: a private or local name,
the belfry's own), 429 `too_many`, 503 `unreachable` | `off`.

Both lookups: 30 a minute per member. The NIP-05 request is made by the belfry to
`https://<domain>/.well-known/nostr.json?name=<name>`: the name must be public, every address
it resolves to must be public, the connection goes to the address that was checked, and a
redirect is never followed (NIP-05 forbids them). The whole exchange has 5 seconds, however
regularly the bytes keep coming (503 `unreachable`), and an answer over 64 kB is not read
(404 `unknown`).

**Their relays** (a 10050, a 10002, the `relays` of a nostr.json) are used only when they are
public `wss://` names that are not the belfry's: no host under any of its domains (the primary
one, those that also answer, those that redirect), none of the hosts in its settings, and no
other name that resolves to one of the belfry's own addresses or to a private one. At most 4.

## 6. What is kept, what is logged

`outside.sqlite`, next to the register (in the backups): the ids of events taken; held events
as they came (encrypted); the public events signed for members (kind 0, 10050, 10002) and which
relay has which; a hash per NIP-04 conversation (that it exists, not with whom in the clear);
when each relay was last heard. **No message text.**

Also: each answer sent outside, by the id of the member's rumor (state, code, and while it is
being sent the encrypted event that leaves), 30 days. Ids of events dropped for good are kept
3 days (as long as a relay could show them again), delivered ones 30 days.

Logs: counts, the first 8 hex characters of a key, a relay's host. Never text, never a whole
key. The console's Status page has a row "Outside messages": "listening on N of M relays for K
members", or "off"; no row on a belfry that never turned the feature on. With
`OUTSIDE_MESSAGES` off nothing of this runs and `outside.sqlite` is not created.

## 7. Limits (in memory, constants in `outside.py`)

| What | Limit | Over it |
|---|---|---|
| events opened with one member's key | 600 an hour | `waiting` (kept, not opened) |
| events opened for the whole belfry | 6000 an hour | opening pauses 5 minutes (logged once with the count); events meanwhile are `waiting` |
| delivered from one sender to one member | 30 an hour | `waiting` |
| delivered to one member | 200 an hour | `waiting` |
| answers sent outside by one member | 60 an hour | reported `rate` |
| held events | 64 kB each; 200 / 2 MB per member; 5000 / 50 MB in all | dropped, counted, not remembered |

A delivery counts when it was made, an open when it is tried. The limiter forgets keys nobody
used for its window, so it does not grow.

## 8. Known limits of this version

- A relay that demands NIP-42 AUTH before it serves direct messages is not listened on (the
  belfry would have to AUTH as each member). The three default relays serve kind 1059 by `#p`
  without it, as far as is known: **not verified**.
- A member who uses another Nostr client with their belfry identity (remote apps) and writes
  to another member from there: the message is dropped (`dropped:inside`) and never shown; an
  answer to a key of this belfry is refused `inside`. **Open question for the owner.**
- One sender who floods a member fills that member's 200 held places with their own waiting
  messages (delivered at 30 an hour); meanwhile another person's message that also has to wait
  (a limit, the signer down) finds no room and depends on a relay showing it again. A real
  answer to spam is the apps' "message requests" plus, later, a block list on the server.
- The outside sender's count is known only after the event is opened; the held row keeps a
  hash of it, not the key.
- "The belfry's own addresses" for a relay name are those its primary domain, `belfry.` and
  `chat.` resolve to; a relay name is looked up when the list is read, and again (public
  address only) when the connection is made.
- An app that does not know `outside-from` shows these messages as a conversation with the
  belfry key. Apps should ship reading before a belfry advertises members outside; there is no
  per-app gate.
- Spam: only the hourly ceilings. No allow list, no "message requests" on the server: that
  row is the apps' (MSG-99), from what the device knows of the sender.
- `relays` in nostr.json is answered by the belfry only with its own signer (`SIGNER=belfry`,
  every belfry today).
- The belfry does not check what the signer is willing to sign: kinds 10050, 10002, 13 and 4
  as a member are assumed allowed. **Not verified against the real signer.**
