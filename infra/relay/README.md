# Community relay (rnostr)

The relay the community apps talk to. Participants only: reading and writing need a NIP-42 AUTH as a pubkey on the whitelist, and the whitelist is derived from Odoo (`belfry.pass` in state `active`), never edited by hand. The Keycast NIP-46 relay (`keycast-relay`) is a different service and stays open.

| | |
| --- | --- |
| Image | `rnostr/rnostr:latest` (tested with 0.4.9), LMDB storage, NIP-42 auth extension, config hot reload |
| Host port | 3090 (`ws://localhost:3090`); inside Compose `ws://relay:8080` |
| Config | `rnostr.toml` here is the **template**. `relay-init` copies it into the `community-relay-config` volume on first start; afterwards the onboarding service rewrites `/relay-config/rnostr.toml` from the template whenever the set of active passes changes. |
| Data | volume `community-relay-data` (`/rnostr/data`) |

## Whitelist sync

`services/onboarding` (`belfry_onboarding/relay_whitelist.py`) renders the template: every line that ends in `# belfry:whitelist` gets `pubkey_whitelist = ["<hex>", ...]` with the `keycast_pubkey` of every active pass plus `RELAY_EXTRA_PUBKEYS` (comma separated, for Belfry's own announcement or steward keys). It runs

- at activation, with the new pubkey included before the kind-0 profile is published,
- after a revoke, expiry or reactivation,
- on `python -m belfry_onboarding sync-relay` and `POST /admin/sync-relay?token=` (cron or after editing the template),
- at service start.

rnostr runs with `--watch` and only reacts to data-modification events on the config path (not to a rename), so the file is rewritten in place. A half-written file fails to parse, rnostr keeps the previous config and reloads again on the final write. The auth extension re-reads its section on every reload (`Extensions::call_setting`).

An empty whitelist closes the relay to everyone, which is the intended default before the first pass is active.

The same rendering fills two more lines of the template: `readers = []  # belfry:readers` (the
belfry's own key, see "private kinds" below) and `hosts = []  # belfry:relay-hosts` (the relay's
own hosts, see "An AUTH must name this relay" below).

## Checks

```
docker compose -f infra/docker-compose.yml exec relay cat /rnostr/config/rnostr.toml | grep whitelist
docker compose -f infra/docker-compose.yml logs relay | grep -i reload
# events stored for a pubkey (reads the LMDB directly; works while the relay runs)
docker compose -f infra/docker-compose.yml exec relay rnostr export /rnostr/data/events -f '{"authors":["<hex>"]}'
```

`infra/scripts/smoke.sh` checks that the pubkey of the freshly activated pass is in the rendered config and that the participant's kind-0 profile was stored.

## Belfry's own image: private kinds, and AUTH for this relay only (`build/`)

The encrypted conversations (`docs/encrypted.md`, kinds 8571 keys, 8572 messages, 8573 key packs)
need a relay rule the official image does not have (§18.1): such an event reaches only a connection
authenticated as one of its `p` pubkeys. `build/` makes that image:

- `Dockerfile` clones rnostr at a pinned commit (`ARG RNOSTR_COMMIT`, main 2f21979 of 2026-11-23:
  the first with the `outgoing` extension hook, PR #51, which sees both stored results and live
  broadcasts), applies `patches/*.patch` in order, copies the committed `Cargo.lock` and builds
  with `--locked --no-default-features` (extensions: metrics, rate_limiter, count; no NIP-50
  search, no NIP-77 negentropy, neither of which this relay uses). Same layout as the official
  image: user `rnostr`, `/rnostr/config`, `/rnostr/data`, `rnostr relay --watch -c ./config/rnostr.toml`.
- `patches/0001-private-kinds.patch`: the extension `extensions/src/private_kinds.rs`, registered
  right after `Auth` (it reads the authenticated pubkey Auth keeps in the session), with its tests.
- `patches/0002-optional-search-negentropy.patch`: makes search and negentropy features of the
  binary so it builds without them.
- `patches/0003-private-kinds-readers.patch`: the `readers` setting of `[private_kinds]`, with
  its tests (since `belfry-relay:private-2f21979-2`).
- `patches/0004-auth-relay-hosts.patch`: the `[auth_hosts]` section, read by the `Auth`
  extension, with its tests (since `belfry-relay:private-2f21979-3`). See "An AUTH must name
  this relay" below.

The rule, on when the `[private_kinds]` section is present (`kinds`, default 8571–8573; `max_skew`,
default 300 s; `readers`, default none):

1. An EVENT message of these kinds, stored or live, goes only to a connection AUTHed as a pubkey
   in one of the event's `p` tags. No `p` tag, or no AUTH: nobody.
2. A REQ with a filter whose `kinds` are all private and whose `#p` is not exactly the AUTHed
   pubkey is answered `CLOSED` (`restricted:`, or `auth-required:` without AUTH). Filters that
   can also match other kinds (`{}`, `ids`, `kinds: [1, 8572]`) are served with the private
   events left out. COUNT and NEG-OPEN that could match a private kind need the same own form.
3. Writing one is refused (`OK false "invalid: …"`) when `created_at` is more than `max_skew`
   seconds from the relay's clock, either way.
4. A connection AUTHed as one of `readers` (64-hex pubkeys, case-insensitive; anything else makes
   the config invalid, and a reload keeps the previous one) is served every event of these kinds,
   stored and live, whatever its `p` tags, and its REQs on them need no `#p`. COUNT and NEG-OPEN
   are not widened. The template's line `readers = []  # belfry:readers` is rendered by the
   onboarding service with the belfry's own key (it sends the push notifications for these
   kinds); the readers are also put on the whitelist. `-1` images refuse the `readers` field
   (unknown field): the image must be `-2` or newer before the template with that line is
   rendered on a box, or the relay keeps its previous config on reload and fails at start.

Build (on a box with disk; never on a small dev machine), tests first:

```
docker build --target test infra/relay/build                       # unit + websocket tests
docker build -t belfry-relay:private-2f21979-3 infra/relay/build
```

To move to a newer rnostr: change `RNOSTR_COMMIT`, check the patches still apply, regenerate
`Cargo.lock` (`cargo generate-lockfile` in the patched tree) and bump the tag's last number.

### An AUTH must name this relay (`[auth_hosts]`, patch 0004, image `-3`)

Upstream's NIP-42 check (`extensions/src/auth.rs` at the pinned commit, lines 318–346) verifies
the AUTH event's id and signature, its kind (22242) and that a `challenge` tag equals the
connection's challenge. It never reads the `relay` tag, and it sets no limit on `created_at`.
So an AUTH event signed "for `wss://some.other.relay`" that carries this relay's challenge
signs the connection in. A challenge is not secret (the relay gives one to anyone who
connects), so whoever can get a member's key to sign an AUTH for *any* relay, an outside app
connected through the belfry's remote signer for instance (`docs/remote-apps.md`), could enter
the members-only relay as that member.

The rule, on when `[auth_hosts]` has a non-empty `hosts`:

- An AUTH is accepted only when it carries at least one `relay` tag and **every** `relay` tag
  names one of `hosts`. Only the host is compared: the scheme (`ws`, `wss`, `http`, `https`; one
  of them must be there), the port, the path, letter case and one final dot do not count.
  `wss://relay.example.org`, `WS://Relay.Example.org.:8080/x` and `https://relay.example.org/`
  are the same relay; `relay.example.org` without a scheme, `wss://user@relay.example.org`, an
  IPv6 literal, or anything else that is not a plain host name (letters, digits, `.`, `-`, `_`)
  names no relay.
- Otherwise the answer is `["OK", <id>, false, "restricted: this sign-in was made for another
  relay"]`. The connection stays unauthenticated and its challenge stays open: a right AUTH on
  the same connection still signs in; a REQ or EVENT before that gets `auth-required:` as
  always. The refusal is logged (`AUTH refused: made for another relay`, with the first relay
  tag's value cut at 120 characters; never the key) and counted
  (`nostr_relay_auth_unauthorized`, command `AUTH`).
- The other checks are unchanged and come first (signature, kind, challenge: `invalid:`); the
  whitelist is applied after sign-in as before.
- `hosts = []`, or no `[auth_hosts]` section: the tag is not looked at, as upstream and as
  images `-1` and `-2`.
- `report_only = true` (default false): a wrong tag is logged (`AUTH names another relay
  (report only: accepted)`) and the AUTH accepted. For a first day on a box, to see what
  clients really send before the rule bites. The template does not set it.
- `hosts` entries are plain host names. Anything else (a scheme, a port, a path, an empty
  string, an unknown field in the section) makes the configuration invalid: at start the relay
  does not start, on a reload it keeps the previous configuration (and logs the error), like
  for `readers`. The onboarding service only ever renders names that pass (it drops and logs
  the rest), because a refused reload would also hold back whitelist changes.
- A reload applies the new list to the next AUTH event. Connections already signed in stay.

**Why a section of its own.** rnostr's config loader keeps every top-level table it does not
know in a map (`Setting.extra`, `relay/src/setting.rs`) and an extension only parses the table
it asks for; tables nobody asks for are ignored (newer builds log one warning,
`configuration section has no registered extension`). Fields are another matter: `[auth]` and
`[private_kinds]` are parsed with `deny_unknown_fields`. So the official image and images `-1`
and `-2` read a file with `[auth_hosts]` exactly as before (checked on 2026-12-13 on the
Brussels box with `-2` and with the official v0.4.9 image, each on a side port with the
rendered new template: it starts, reloads a whitelist change written in place, and accepts an
AUTH for another relay; `-2` logs the one warning), while a `hosts` field inside `[auth]` would
have stopped them. **Image and template can therefore be rolled out in either
order**: old image + new template = no check; new image + old template = no check; new image
+ new template = the check.

**The hosts** are rendered by the onboarding service (`relay_whitelist.relay_hosts`) on the
line `hosts = []  # belfry:relay-hosts`:

| Host | From | Who names it |
| --- | --- | --- |
| `relay` | `RELAY_URL` (`ws://relay:8080`) | the onboarding service (publishing, reads, the mail, push and action watchers, the monitor stream) and the vote service: they put the address they connect to in the tag |
| `relay.<domain>` | `COMMUNITY_RELAY_URL` (`wss://relay.<domain>`; handed to apps in `/.well-known/belfry.json`) | the web chat, the phone apps, agents, the OSV apps |
| `relay.<old domain>` | each name of `ALSO_DOMAINS` (`docs/domains.md`) | devices that signed in under a name the belfry had before it moved |
| `localhost` | `COMMUNITY_RELAY_URL`'s default on a development machine (`ws://localhost:3090`) | `make up`, `smoke.sh` |

Domains that only redirect (`REDIRECT_DOMAINS`) serve no relay and are not listed. Every listed
host is one the two signers refuse an AUTH for to an outside app (`remoteapps.own_hosts`,
`SIGNER_OWN_RELAY_HOSTS`; a test holds the two lists together): a host listed here that an
outside app could get an AUTH for would reopen the door.

**Rolling it out on a box** (nothing here needs the relay's data touched; the database format
is the one of `-1` and `-2`):

1. Bring the image to the box (`docker save belfry-relay:private-2f21979-3 | ssh … docker load`;
   it is built on one box only).
2. Update the code (`git reset` to the commit with the new template) and apply as usual. The
   relay still runs `-2` and ignores the new section; the rendered config now has the hosts.
   Check them: `docker compose … exec relay grep -A1 auth_hosts /rnostr/config/rnostr.toml`.
3. Set `RELAY_IMAGE=belfry-relay:private-2f21979-3` in `infra/.env` and apply: only the relay is
   recreated (seconds). From its first connection it checks.
4. Check: the onboarding log has no `AUTH rejected`; `docker compose … logs relay | grep "AUTH
   refused"` shows only what should be refused; a member's app still reads.

The way back at any step: put `RELAY_IMAGE` back to `…-2` and apply. No config change is needed
for it, and none for going forward again.

`live-test/` holds the side-port test that was run against the built image before any box got
it (`run.sh` on a box that has the image and the onboarding image; it expects itself, `live.py`,
`hold.py`, `relay_whitelist.py` and this template in `/root/relay-build-3/live/work`, uses
throwaway keys, containers named `relaytest3*` on 127.0.0.1:3391, and touches nothing else):
AUTH for the relay's hosts in every spelling, for another relay, without a tag, the empty list
and the missing section, reloads in place (new list, invalid list, a connection signed in
before), the private-kinds rules, and the older images with the new template.

### Moving a belfry from `rnostr/rnostr:latest` (v0.4.9) to this image

A new install needs none of this: `install.sh` writes `RELAY_IMAGE` (the published image of the
checkout's `infra/relay/build`, `ghcr.io/open-belfry/belfry-relay:tree-<hash>`) into `infra/.env`
before the relay's first start, and `belfry apply` downloads it. The value stays what it is until
someone changes it: a later version of this folder does not move a running relay by itself.

Checked on a copy of belfry.brussels' relay data on 2026-11-23:

- **The database must be exported and imported once.** rnostr main bumped its LMDB schema
  (`DB_VERSION` 3 → 4, upstream 43beebd, addressable events are now keyed on the first `d` tag
  anywhere instead of only `tags[0]`). The new image refuses the old database at start (exit 1,
  "VersionMismatch") and prints the steps. With the relay stopped:

  ```
  rnostr export data/events > events.jsonl      # the old or the new image can export it
  mv data/events data/old_events
  rnostr import data/events events.jsonl        # with the new image
  ```

  On the Brussels copy: 14 events out, 14 in, same ids, relay up.
- Unchanged `rnostr.toml` files load (the stricter config checking of upstream fc0153f accepts
  ours); the only log line is a warning that the `[search]` section has no extension (this build
  has no search). The official v0.4.9 image starts with the `[private_kinds]` section and ignores it.
- Refusal prefixes changed (upstream af30694): a connection AUTHed as a key **not** on the
  whitelist now gets `restricted: pubkey not in whitelist` (v0.4.9 said `auth-required: …`);
  unauthenticated ones still get `auth-required: NIP-42 auth required`. Clients that retry on
  `auth-required` stop retrying for a non-member.
- Also new upstream: a whitelist reload closes open subscriptions of keys taken off it
  (fe154d6); NIP-11 reports `restricted_writes`; in-place whitelist rewrites still reload
  (checked: a key added by rewriting the file could read within seconds).
