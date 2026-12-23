# Members' keys: the belfry as their remote signer

Status: **DRAFT contract** (lead, 2026-12-23), from the owner's words of that day
(docs/requirements/encryption.md, ENC-105…110). Nothing here is built. It replaces encrypted.md §33.
To be read by belfry-encryption before anything is built.

## 1. What is true today

- The signer (`services/signer`) holds each member's key. The server talks to it with ONE service
  token, and with it may sign, encrypt or decrypt as any member at any time (`POST
  /accounts/<id>/sign | encrypt | decrypt`). No session is asked for, and no use is logged beyond a
  line for a refused bunker request.
- About thirty places in the server get a member's signer that way (`community.member_token`,
  `member_signer`). Most act for a request the member just made; some act alone (§4).
- `/accounts/<id>/export`, `/own-key` and `/derive` still exist. PRIV-30 forbids export.

So ENC-106 and ENC-107 are NOT true today. This contract makes them true, before anything more is
encrypted for identity keys.

## 2. Every use carries the session's own proof

A session is a key pair made on the person's device (the chat's or an app's client key, a website
session's browser key), approved by the 6-digit code, a passkey or a code from another session, and
kept by the signer as a **connection** of that account.

- **Over NIP-46** (chat and apps): unchanged. The request is signed by the session's key, and the
  signer already checks that the key is a live connection of that account.
- **Over the server's API**: the call is already signed by the session (NIP-98, kind 27235, bound to
  the address, the method and the body's hash). The server hands that very event to the signer with
  what it wants signed. The signer itself checks: the signature; that the key is a live connection of
  THIS account; the time (±60 s; one event serves one call, but several uses within it); and that
  what is asked fits the address called (a fixed table: address → kinds and methods). Then it signs,
  and logs. No new Nostr format: NIP-98 is the proof.
- The service token alone signs, encrypts and decrypts nothing any more. It keeps making accounts,
  binding a session after a proven code, listing and revoking.
- `/export`, `/own-key`, `/derive` go.

What this gives, honestly: a mistake or a break-in in the server can no longer use a member's key
without a live request of theirs. Whoever controls the whole machine, the signer included, still
could; no design on one server prevents that. The page about encryption says so.

## 3. The log

In the signer's own database, one row per use: time, account, connection (its device name is looked
up), way in (NIP-46 or the address called), method (sign + the event's kind, encrypt, decrypt),
allowed or refused and why. Never content, never the other person's key in clear (a hash, so that two
rows can be told alike). Append only: no endpoint changes or deletes a row; each row carries the hash
of the one before, so a gap shows. Kept 90 days (to confirm by the owner), then summed per day.
Members see their own: Devices › a session › "What it did with your key". Admins see counts, and an
alert when a use is refused as "no session".

## 4. What the server does alone today, and what becomes of it

| Today | Becomes |
|---|---|
| an outside Nostr message is opened on arrival | it waits, encrypted, until a session of the member asks (ENC-104a) |
| a member's e-mail is posted in a channel signed as them | posted by the belfry, naming them; signed as them only with their setting on, and then by a standing permission of theirs, logged as such (ENC-104b) |
| an accepted applicant's charter ticks and first profile are signed for them | signed by their own session when they tick, or at their first session |
| a request, a comment or an order signed as the person behind a website form | with the website session's or the applicant key's own signed call (§2) |
| profile changes that follow a username change, a nip05 move | in the call the member made; a move of the whole belfry waits for each member's next session |
| agents the belfry runs | they have their own keys and are the belfry's own: the runner is their session |

To check one by one while building; a place not in this table is brought to the lead.

## 5. Reading by identity

- An account's list (8570) gains its identity: `["device", <account key>, "self"]`, by default for every
  member and guest. Senders wrap conversation keys for it, as they already do for any `self` account.
- A new session asks the signer to open what was wrapped for the identity (narrow methods: open an
  envelope entry, open a pack, seal, wrap; never a general decrypt for outside apps).
- The lock says who could read: "Your belfry keeps a key that can open this. It uses it only when you
  ask, from a session you opened."
- **High security** (ENC-108): a private group made with "Only our devices": its key is never wrapped for
  an identity; today's device rules hold there. It is chosen when the group is made and never changes.
- **Conversations that exist when this is switched on**: to confirm by the owner (§8).

## 6. An event's hosts (replaces parts of event-applications.md §5 and §6)

- The hosts' group keeps its key pair `G`, the address people write to. `Gs` is wrapped for each host's
  **identity key**, never for devices: no host's device is named or counted anywhere.
- The maker of `G` is a host's account; its announcement is signed by that account. Device labels are no
  longer needed for announcements; messages keep them until the web and the phones no longer read them.
- `G` changes when a host is removed, and every 30 days. A host's new device changes nothing.
- **A new co-host** gets `G` from then on. The hosts already there see "Share the earlier applications
  with Lina?" (Share · Not now); Share wraps the earlier keys for the current `G`, keeping each key's own
  `prev-thread` tag.
- An applicant's thread key `T` is wrapped for `G` and for the applicant's identity, so they too get their
  application back by signing in.
- Lost devices are no longer a case: Android's proposals A and B are not needed.

## 7. Order

1. The signer: proof with every use, the log, no more export; the server's places moved over, one by one,
   the old way refused at the end. votc first.
2. The members' view of the log.
3. Applications by identity (§6): web and the websites' library, then the phones.
4. Reading by identity for conversations and groups: phones first, then the web, then the switch per
   belfry. High security with it.

## 8. To confirm by the owner

- Existing private conversations of people who use a phone app were promised "only your devices". Proposal:
  they stay as they are, with their double lock; new ones follow the default.
- How long the log is kept (proposal: 90 days).
