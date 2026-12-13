# Remote apps: signing in to another Nostr app with a Belfry account

A member opens a third-party Nostr app (for example gitworkshop.dev → "Remote Signer"). The
app shows a QR code of a `nostrconnect://` address (NIP-46, started by the client): the app's
own key, a few public relays, a secret. The member scans it with the Belfry phone app, which
calls the API below. From then on **the belfry's onboarding service is that app's remote
signer**, on the app's relays, with the member's key, which the signer (Keycast) holds.

Keycast is not changed. Its own NIP-46 signer listens on the belfry's bunker relay only and
never sends the acknowledgement a `nostrconnect://` app waits for, so it cannot serve these
apps. The onboarding service does the NIP-46 part and asks Keycast for each operation over
`POST /api/nostr` with the member's token (`clients/keycast.py`: `sign_event`,
`nip44_encrypt`, `nip44_decrypt`, `nip04_encrypt`, `nip04_decrypt`).

There are two ways in, both NIP-46, and after either the connection is the same thing:

- **the app's code** (`nostrconnect://`, started by the client): the member scans the app's QR
  with a phone app, or pastes the address on the web or on the iPhone (the API takes the string
  as it is: `POST /remote-apps {"uri": "nostrconnect://…"}`);
- **a bunker link** (`bunker://`, started by the signer): the member asks the belfry for a link
  and pastes it into the app (Primal, Amethyst, any app with "remote signer" / "bunker URL").
  See "Bunker links" below.

The member's key never leaves the signer in either (PRIV-30): the app gets signatures, never
the key.

Code: `services/onboarding/belfry_onboarding/remoteapps.py`; rows in the own register
(`register.py`, table `remote_apps`); tests `tests/test_remote_apps.py`, `tests/test_remote_apps_bunker.py`.

## Who may

Every call is NIP-98, signed by **the account's own key** (what the phone app's session signs
with), on `https://belfry.<domain>/api/v1/remote-apps…` (the same routes answer at
`/api/remote-apps…` on the pass host).

| Caller | Answer |
| --- | --- |
| a member or an admin (an active pass that is not a guest's or an agent's) | served |
| a guest | 403 `guest` |
| an agent | 403 `agent` |
| a key that is nobody's account here, a website session key included | 403 `no_pass` |
| a member who holds their own key (preview, connect and bunker link only) | 409 `own_key` |
| a belfry on Odoo's register | 409 `unsupported` |
| the signer not answering (preview, connect and bunker link) | 503 `signer` |

## The API

### `POST /remote-apps/preview` `{"uri": "nostrconnect://…"}`

Nothing is stored, no relay is contacted.

```json
{"name": "Git Workshop", "url": "https://gitworkshop.dev", "host": "gitworkshop.dev",
 "image": "https://gitworkshop.dev/icon.png",
 "asks": {"sign": true, "decrypt": false}, "known": false}
```

- `asks.decrypt` is true when the URI's `perms` name `nip44_decrypt` or `nip04_decrypt`, or
  when it has no `perms` at all (the app may then ask anything).
- `known`: this client key is connected to this account already.

How the URI is read (`parse_uri`). Anything else is 422 `invalid_uri` with a `reason`:

| Part | Rule | `reason` |
| --- | --- | --- |
| scheme | `nostrconnect://`, the whole URI at most 4096 characters | `bad_scheme` |
| client key | 64 hex characters that are a public key | `bad_key` |
| `relay` | at least one | `no_relay` |
| `relay` | each `wss://host[:port][/path]`: no `ws://`, no IP literal, no `localhost`, no single-label name (the belfry's internal services), no `.local` / `.internal` / `.lan` / `.home` / `.corp` / `.arpa` / `.localhost`, no user, query or fragment; at most 8 after duplicates are dropped | `bad_relay` |
| `secret` | 1 to 128 characters | `no_secret` |

`name` (at most 60 characters, one line), `url` (https, a public host name, at most 200;
`host` is its host name) and `image` (https, at most 300) are null when they do not fit: never
an error. `perms` is a comma list of `method` or `method:param`; entries that do not read that
way are dropped (what is not understood is not granted). An empty `perms` counts as none.

### `POST /remote-apps` `{"uri": "…", "decrypt": true|false}` → 201 `{"app": {…}}`

1. The service starts listening for the app on the URI's relays (kind 24133 is ephemeral:
   relays do not keep it, so listening comes first).
2. It sends the NIP-46 acknowledgement: a kind 24133 event **signed as the member** (the
   remote-signer pubkey is the member's own pubkey), `p` = the client key, content =
   `{"id": <random>, "result": "<the URI's secret>"}` NIP-44-encrypted to the client key,
   to every relay of the URI.
3. When at least one relay accepts it within 8 seconds the connection is stored and the
   answer is 201. Otherwise nothing is stored: 502 `unreachable`.

`decrypt` is the member's answer to "may this app read my private messages?". It is kept as
true only when the app could ask for it at all (`asks.decrypt`); default false.

Errors: those of preview; 422 `invalid` (`decrypt` not a boolean); 409 `key_taken` (this
client key is, or once was, connected to **another** account: revoked connections count);
409 `limit` (10 live apps per account, unused bunker links included); 429 `too_many` (10 connects an hour per account,
counted in memory); 502 `unreachable`; 503 `signer`; 503 `relays_full` (see Limits).

Connecting the same client key again for the same account replaces the old row (new `id`).

A new connection starts with `profile` and `follows` on (see "The member's switches").

The secret is used for the acknowledgement and then forgotten: never stored, never logged.

### `GET /remote-apps` → `{"apps": [ … ]}`

The live connections, the newest first:

```json
{"id": "…", "name": "Git Workshop", "url": "https://gitworkshop.dev",
 "host": "gitworkshop.dev", "image": null,
 "decrypt": false, "profile": true, "follows": true,
 "state": "connected", "via": "nostrconnect",
 "created": 1795000000, "used": 1795000300, "expires": 1797592300}
```

No keys, no relays, no link. `used` is null until the app's first request and is written at
most once a minute. `expires` = `used` (or `created`) + 30 days.

- `state`: `connected`, or `pending` for a bunker link no app has used yet (its `expires` is
  the end of its ten minutes; after that it is no longer listed).
- `via`: `nostrconnect` (the app's code) or `bunker` (a bunker link).
- `decrypt`, `profile`, `follows`: the member's switches. For a connection made before
  `profile` and `follows` existed they show what the app's perms had asked (`sign_event:0`,
  `sign_event:3`), which is what still applies to it.

### `POST /remote-apps/bunker` `{"name"?: "Primal", "decrypt"?: false}` → 201

```json
{"id": "…", "url": "bunker://<the member's pubkey, hex>?relay=wss://bunker.<domain>&secret=<one-time secret>",
 "expires_at": 1795000600, "app": { … as in the list, "state": "pending", "via": "bunker" }}
```

See "Bunker links". `name`: what the member calls it, one line of at most 40 characters, or
absent. `decrypt`: a boolean, default false. Errors: 422 `invalid`; 409 `own_key`; 409 `limit`;
429 `too_many` (links count with connects: 10 an hour per account); 503 `signer`; 503 `relay`
(the bunker relay did not take the belfry's subscription within 3 seconds: no link is made).

This call takes no `client_id` (docs/retries.md): an answer that carries a secret is never
kept, so a repeat makes another link. The app shows the link once; it cannot be read again.

### `POST /remote-apps/<id>/permissions` `{"decrypt"?: bool, "profile"?: bool, "follows"?: bool}` → `{"app": {…}}`

Changes the switches named, leaves the others, and answers the connection as in the list. It
takes effect at the app's next request. Works for a pending link too. 422 `invalid` (a value
that is not a boolean); 404 `not_found` (someone else's, unknown, ended or lapsed). `decrypt`
is kept true only when the app could ask for it at all, as at connecting. Setting the same
values again changes nothing: safe to repeat.

### `POST /remote-apps/<id>/disconnect` → `{"ok": true}`

Idempotent for the owner; 404 `not_found` for someone else's or an unknown id. The next
request of the app is ignored at once. A pending bunker link is taken back the same way.

### What else ends a connection

- 30 days without a request.
- The account's last member pass closes (`core._close_pass` → `remoteapps.closed`): all its
  connections are revoked. Someone who is left with only a guest pass loses them too.
- The row stays in the register (revoked) so the client key can never become another
  account's.

`GET /api/me/sessions` is unchanged: these connections are **not** listed there (the phone
apps decode that list strictly; a new kind of row could break released builds). Use
`GET /remote-apps`.

## Bunker links

`POST /remote-apps/bunker` stores a row with no client key (`pending`) and hands out

```
bunker://<remote-signer pubkey>?relay=wss://bunker.<primary domain>&secret=<secret>
```

- **The remote-signer pubkey is the member's own pubkey**, as in the `nostrconnect://` way, so
  `get_public_key` answers the same key. Why not a key per connection: the belfry's signer
  (`services/signer`) listens on the bunker relay only for the bunker keys of its own
  connections (keys derived per connection, never an account's key; its subscription is
  `#p` = those keys and it drops anything else before any crypto), so requests addressed to a
  member's pubkey there reach only this service: no collision. And a key per connection
  would be a private key held by the onboarding service, which today holds none. NIP-46 allows
  both shapes.
- **The relay** is the belfry's bunker relay as apps reach it: the first of
  `BUNKER_PUBLIC_RELAYS`, else `wss://bunker.<domain>`. The service itself connects to it at
  its internal address (`SESSION_RELAY_URL`) when there is one. That relay takes kind 24133
  from any key and must never require AUTH for writes (the phone apps depend on it too).
  It takes none of the thirty relay places. If the belfry later moves to another domain, a
  link's connection stays on the bunker relay under its new name; the old name reaches the
  same relay while the old domain still answers (docs/domains.md).
- **The secret** is 32 characters of `secrets.token_urlsafe`. Only its SHA-256 is stored; it is
  never logged; it is in no answer but this one. It is good for **one `connect` within 10
  minutes**.

What the Hub does with a kind 24133 event on the bunker relay, `p` = a member who made a link
in the last hour, from a client key that has no connection there:

1. id, signature, age and "seen before" as for any request. Each unknown client key has its
   own count: at most 10 of its events a minute are read, the rest are dropped unread, so a
   stranger's flood is the stranger's alone. Behind it a backstop per member: 120 events a
   minute from every unknown key together.
2. It is decrypted with the member's key (NIP-44, or NIP-04 when it carries `?iv=`).
3. `connect` with `params` = `[<the member's pubkey>, <secret>, <perms, ignored>]`: the
   secret's hash is compared, in constant time, with each of the member's unused, unexpired
   links. A match binds the client key to that link in one statement (the secret's hash is
   dropped, `used` is set) and the answer is `"ack"`. The account's older connection of the
   same client key is replaced.
4. Anything else (a wrong secret, a used one, an expired one, another method, a client key
   that is or was another account's) is answered `{"id", "error": "invalid secret"}` and no
   more. A `connect` that carries a **non-empty wrong secret** counts against **the client
   key that sent it**: after 5 within the hour that key is ignored for an hour (its events
   are dropped before the signature check; nothing is decrypted for it). **Nothing an unknown
   app sends ends a link**: the secret is 192 random bits, guessing it is not a risk worth a
   switch that would let any stranger end a member's links. (Before 2026-12-13 five signed
   requests of any kind from anybody ended every pending link of a member.)
5. From then on the connection is a remote app like any other: same request checks, limits,
   idle expiry, disconnect. `connect` again from the bound client answers `"ack"`.

A member with no link made in the last hour is not listened for on the bunker relay, and an
unknown app that addresses them gets no answer (nothing is decrypted for it).

The perms an app names in `connect` are not kept: what a bunker-link connection may do is
decided by the member's switches and the rules below, not by the app.

Unused links are deleted from the register an hour after their time ended (they hold no client
key, so nothing has to be remembered).

## The member's switches

Per connection, set at connecting (`decrypt`) and changed with
`POST /remote-apps/<id>/permissions`:

| Switch | What it opens | Default for a new connection |
| --- | --- | --- |
| (none) | posting: notes, reactions, articles, zap requests, the seals of NIP-17 messages… everything the rules below do not refuse | always |
| `profile` | kind 0 | **on** |
| `follows` | kind 3 and the lists an app keeps for its user: 10000 (mutes), 10001 (pins), 10002 (relays, NIP-65), 10003 (bookmarks), 10006, 10007 (blocked and search relays), 10015 (interests), 10030 (emojis), 10050 (relays for private messages), 30000 (follow sets), 30002 (relay sets) | **on** |
| `decrypt` | `nip44_decrypt`, `nip04_decrypt`: the app reads what is encrypted to the member's key | **off** |

Defaults decided by the owner, 2026-12-13, for both ways in. Connections made before that keep
what they had: kind 0 and kind 3 only when the app's perms named them, the other lists open
(`profile` and `follows` are null in the register until the member sets them).

For a `nostrconnect://` app that gave perms, the perms still bound it: a switch never opens
what the app's own code did not ask for.

**A profile signed for an app is the member's profile.** After a kind 0 is signed, the service
publishes that same signed event, unchanged, to the community relay and the groups relay (best
effort, behind the answer), so Belfry's apps show the same name and picture. The app publishes
it where it likes.

## What the member should know

- A bunker link is a one-time secret: shown once, good for ten minutes and one app. Whoever
  has it in that time signs as the member within the rules below. An unused link can be taken
  back (Remove).
- The app never gets the key, and can never: call the belfry's API as the member, sign in to
  the belfry's relays, moderate or join groups, upload to or delete from the belfry's storage,
  touch the belfry's own settings, labels, devices or encrypted conversations.
- Private messages between members are encrypted per conversation with keys held by the
  members' devices (format 3, docs/encrypted.md). The account's key does not open them, so no
  remote app can read them, with or without `decrypt`.
- With `decrypt` on, the app reads what is encrypted to the member's key: NIP-17 and NIP-04
  messages addressed to them (messages from people outside the belfry, and older ones).
- Removing an app ends it at its next request.

## The signer loop (`Hub`)

Started with the service (`remoteapps.running`, own register only), rebuilt from the register
at start and every 30 seconds, and at once after a connect or disconnect.

- One websocket per distinct relay over all live connections, with one subscription:
  `{"kinds": [24133], "#p": [members with a connection on that relay], "since": now - 10}`.
  On the bunker relay the members who made a bunker link in the last hour are listened for
  too.
  A change sends a new REQ on the same socket. A relay that is down or refuses is tried again
  with backoff (1 s to 5 min) and logged once per relay per hour (its host name only).
- Before connecting, the relay's name is looked up; an address that is not a public one
  (private, loopback, link-local…) is refused and the socket goes to the address checked.
- A relay that asks for NIP-42 before it serves or accepts (CLOSED / OK `auth-required`) gets
  an AUTH signed as up to five of the members listened for there, once per connection. On an
  app's relay only members whose connection **on that relay** has `decrypt` on are named; when
  there is none, no AUTH is given (logged once per relay per hour, never the challenge) and the
  relay may then not serve the belfry. See "AUTH: only with private messages on" below. The
  belfry's own bunker relay is exempt (its challenge is its own).
- A request counts only when: kind 24133; exactly one `p` tag, a member's key; its author is
  the client key of a live connection of that member; it came from one of that connection's
  relays; id and signature are right; `created_at` within 2 minutes; not seen before (the last
  2000 event ids). The connection is read again from the register for every request, so a
  disconnect or a closed pass takes effect immediately.
- Content is decrypted with the member's key: NIP-04 when it carries `?iv=`, else NIP-44. The
  answer uses the same scheme, is `{"id", "result"}` or `{"id", "error"}`, kind 24133 signed
  as the member with `p` = the client key, and goes to the relay the request came from, only.
- The member's signer token is asked per member at most every 5 minutes. A signer failure
  answers `The signer isn't answering` when an answer can still be encrypted, and never stops
  the loop.

| Method | Result |
| --- | --- |
| `connect` | a `nostrconnect://` connection: the secret the request carries in `params[1]`, else `"ack"`; a bunker-link connection: `"ack"` |
| `ping` | `"pong"` |
| `get_public_key` | the member's pubkey |
| `get_relays` | `"{}"` |
| `switch_relays` | `"null"` (the signer has no other relays to move to) |
| `sign_event` (`params[0]` = the event as JSON) | the signed event as JSON, after the rules below; a template with someone else's `pubkey` is `Invalid params` |
| `nip44_encrypt`, `nip04_encrypt` (`[peer pubkey, text]`) | the ciphertext |
| `nip44_decrypt`, `nip04_decrypt` | the text; `Could not decrypt` when the signer cannot |
| anything else | error `Unsupported method` |

## What an app may ask (`allowed`, one pure function)

1. `connect`, `ping`, `get_public_key`, `get_relays`, `switch_relays`: always.
2. If the URI had `perms`, the request must be covered: `sign_event` alone covers every kind,
   `sign_event:<kind>` that kind, a method's name that method. Perms that named nothing
   readable cover nothing.
3. `nip44_decrypt` / `nip04_decrypt`: only when the connection's `decrypt` is true (and the
   perms, if any, name it).
4. **Always refused**, whatever the perms say:
   - kind 27235 (NIP-98) whose `u` tag is the belfry's domain **or any host under it**, or one
     of the hosts in its settings, or that has no readable `u` host. (Stricter than "belfry.,
     pass., apps., chat. and the apex": the groups relay's management API also takes NIP-98.)
   - kind 22242 (NIP-42 AUTH) whose `relay` tag is the community relay, the groups relay or
     the bunker relay (from the settings, plus `relay.`, `groups-relay.`, `bunker.<domain>`),
     or that has no `relay` tag. Other relays, other subdomains included, are allowed.
   - kind 22242 for **any** relay while the connection's `decrypt` is off (temporary, see
     "AUTH: only with private messages on").
   - kind 24133.
   - kinds 9000–9009, 9021 and 9022 (NIP-29 moderation and joins).
   - kind 24242 (Blossom) whose `server` tag is the belfry's Blossom host (`BLOSSOM_PUBLIC_URL`,
     `BLOSSOM_HOSTS`, `blossom.<domain>`) or that has no `server` tag.
   - kind 30078 whose `d` starts with `belfry:`, and kind 1985 in a `belfry/…` namespace (the
     belfry's settings and decisions).
   - kinds 8550–8579, 28572 and 38576: the belfry's own kinds (approving apps, devices and
     their keys, encrypted conversations and their receipts, typing in them).
   - kind 0 when `profile` is off; kind 3 and the lists above when `follows` is off. For a
     connection from before the switches: kinds 0 and 3 unless the perms name `sign_event:0` /
     `sign_event:3` explicitly.

   "The belfry's domain" means every domain of it: the primary one, those that also answer and
   those that redirect (docs/domains.md).
5. A refusal answers `{"id", "error": "Not allowed"}`.

Why: with rule 4 an outside app can post as the member on public relays, but cannot call the
belfry's API as them, cannot authenticate to the members-only relays, cannot moderate or join
groups, and cannot upload to or delete from the belfry's storage.

### AUTH: only with private messages on (temporary)

The community relay (rnostr) accepts a NIP-42 AUTH event whatever relay its `relay` tag names.
So an AUTH signed "for `wss://anything`" that carries the community relay's challenge opens
the members-only relay as the member: a remote app could ask for one with `sign_event`, and a
hostile app relay could pass the community relay's challenge on to the Hub and get one back.
Refusing the belfry's own relay names (above) does not stop either.

The relay patch that closes this exists: `infra/relay/build/patches/0004-auth-relay-hosts.patch`
(image `belfry-relay:private-2f21979-3`, `infra/relay/README.md` "An AUTH must name this
relay"). With it the community relay accepts an AUTH only when its `relay` tag names one of the
relay's own hosts, and those are exactly hosts this service and the signer never sign an AUTH
for on behalf of an outside app (rule 1 above). An AUTH for `wss://anything` then opens
nothing here, whoever passes the challenge on.

Until every belfry runs that image with the hosts rendered, the interim rule stays in the code: a kind 22242 is signed, by `sign_event` or by the Hub for an app's relay, only
for a connection whose `decrypt` switch is on. Such a connection can already read the member's
private messages, so the AUTH gives it nothing it was not given by the member. Connections
from before this rule keep the `decrypt` value they have. When the relay patch is live on every
belfry this rule goes (one condition in `allowed`, one in the Hub, and their tests), and an AUTH
for an outside relay is signed for any connection again. It must not go earlier: a belfry on an
older relay image, or with an empty `hosts` list, has only this rule.

What the patch changes for a connection with `decrypt` on, already while the interim rule
stands: the AUTH it can obtain no longer opens the community relay (see "Known limits").
The groups relay (zooid) always refused an AUTH for another address. The bunker relay asks for
no AUTH for writes and must never start to.

What it costs meanwhile: an app whose relay demands AUTH (private relays, some paid ones) does
not work for a member who left "private messages" off for it.

`allowed` is also what `/api/nostr` applies to an approved outside app (`appsignin.py`), and
`services/signer/vectors/limits.json` holds it and the signer's `limits.rs` to the same cases.
That file is unchanged and still passes. Two things are in the service only:

- the `profile` and `follows` switches exist for remote apps alone (keyword arguments of
  `allowed`, absent for every other caller, who keeps "kinds 0 and 3 are refused");
- the refusal of kinds 8550–8579, 28572 and 38576 is new here and applies to remote apps and
  to `/api/nostr`. The Rust signer's `limits.rs` does not have it yet: a NIP-46 connection of
  scope `outside` made by the signer itself is still signed these kinds. To add there, with
  cases in `limits.json`, at the next signer change.

## Limits

| What | Limit |
| --- | --- |
| live apps per account | 10, unused bunker links included (409 `limit`) |
| connects and bunker links per account | 10 an hour together (429 `too_many`; in memory, reset by a restart) |
| a bunker link | one `connect`, 10 minutes |
| wrong secrets in `connect` per unknown client key | 5 an hour, then that key is ignored for an hour (in memory) |
| events of one unknown client key read, for a member with a recent link | 10 a minute, then dropped unread |
| events of every unknown key together, per such member (the backstop) | 120 a minute, then dropped unread |
| relays per URI | 8 |
| distinct relays over all connections | 30, the bunker relay not counted. A new connection uses those of its relays already in use plus as many new ones as fit; when none remains: 503 `relays_full` |
| requests per connection | 120 a minute, then error `Too many requests`; beyond 240 a minute requests are dropped unread (the signer is not asked to decrypt them) |
| idle | 30 days |

## Failure modes

- **The onboarding service restarts**: the app's requests during the restart are lost (kind
  24133 is not stored by relays); the app waits or times out and asks again. Connections are
  rebuilt from the register at start.
- **A public relay refuses kind 24133**, wants payment, or rate-limits: the acknowledgement
  needs one relay of the URI to accept; later answers are sent without waiting for the
  relay's OK, so a refusal shows as the app timing out.
- **The signer is down**: connect is 503 `signer`; requests get an error when one can be
  encrypted, else nothing.
- **The member moves to their own key**: the signer has no token for them any more; requests
  fail and the connection lapses after 30 days (it is not revoked at the move).
- **The rate counters, the seen ids and the token cache are in memory**: one onboarding
  process is assumed.

- **A bunker link and the bunker relay down**: no link is made (503 `relay`). Later, while the
  relay is down, apps connected by a link get no answers; the Hub reconnects with backoff.
- **Someone who knows a member's pubkey** can, during the hour after that member made a link,
  have up to 10 events a minute per client key (120 a minute over all their keys) decrypted
  and answered "invalid secret". They cannot end a link, and they take the real app's place
  only by filling the member's 120 a minute, which the app's retry outlasts. They gain
  nothing else.

## Known limits

- **An AUTH is signed only for connections with `decrypt` on** (temporary; "AUTH: only with
  private messages on"). On a belfry whose relay does not check the `relay` tag yet (an image
  older than `belfry-relay:private-2f21979-3`, or an empty `[auth_hosts]` list), a connection
  with `decrypt` on can still obtain an AUTH that the community relay accepts, and so read the
  members-only relay as the member: that is within what the member granted (their private
  messages), but it is more than "decrypt" says. It ends on each belfry the moment its relay
  runs the patched image with its hosts rendered.
- The relay's check stands on one invariant: every host rendered into `[auth_hosts]`
  (`relay_whitelist.relay_hosts`) is a host `own_hosts` and the signer's
  `SIGNER_OWN_RELAY_HOSTS` treat as the belfry's own. `tests/test_relay_whitelist.py` holds the
  Python side; the signer's list is set in `infra/docker-compose.signer.yml` (`relay`, the
  domain, `SIGNER_ALSO_RELAY_HOSTS`) and has no such test. On a development machine the relay
  also answers to `localhost`, which the signer's list does not name.
- The counts of unknown client keys (rates, wrong secrets, ignored keys) are in memory, at most
  5000 keys each, the oldest forgotten first; a restart forgets them.
- `Register.remote_bad` and the `bad` column are no longer used (kept: the column is in live
  databases).

## Not verified

- Nothing of the bunker-link way ran against a real app (Primal, Amethyst, an nsec.app-style
  client) or the real bunker relay: whether each accepts a remote-signer pubkey that equals
  the user's pubkey, sends `connect` with `[pubkey, secret]`, accepts `"ack"`, copes with a
  refused kind, and whether the bunker relay's limits (100 messages a second per connection)
  and the signer's own traffic there leave room for it. `switch_relays` answering `"null"`
  follows the NIP's text and was tried with no client.
- Whether the released phone apps decode `GET /remote-apps` rows with the new fields
  (`state`, `via`, `profile`, `follows`) and a `pending` row.
- The copy of a signed kind 0 to the community relay and the groups relay ran against fakes
  only.

- Nothing ran against a real Keycast: that `POST /api/nostr` takes `nip44_encrypt`,
  `nip44_decrypt`, `nip04_encrypt`, `nip04_decrypt` with params `[pubkey, text]` and answers
  `{"result": "<string>"}`, that the member's token from `preload-user` may call them, that it
  stays valid for 5 minutes, and that the signer's own policy lets every kind an app asks for
  through, are assumptions (the fake signer in the tests implements them with real NIP-44 v2
  and NIP-04).
- Nothing ran against a real relay or a real app (gitworkshop.dev or any other): whether such
  apps accept the member's own pubkey as the remote-signer pubkey, whether they send `connect`
  after the acknowledgement, and which relays accept kind 24133 from an unknown key.
- The public-address check of relay names was tested with a faked lookup only.
- The phone apps do not have the screens yet.
