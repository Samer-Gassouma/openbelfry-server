# Mail apps (IMAP and SMTP)

A member reads and sends their mail with an ordinary mail app (Thunderbird, Apple Mail, K-9,
Outlook…): their own address, and one folder for each closed group they belong to that takes
e-mail. Status: **designed and built on a branch** (`imap`), not deployed anywhere. Decided by
Xavier (2026-12-16), privacy design "option 1".

Rules: SRV-90…SRV-96 in `requirements/server.md`, PRIV-48…PRIV-52 in `requirements/privacy.md`.

## 1. What it is

- **Off by default, per belfry.** Setting `IMAP` (`0` | `1`, default `0`). Off: the Dovecot
  container and the submission listener do not exist (compose profile `imap`), no port is open,
  belfry.json says nothing, the API answers `409 imap_off`, mail-in delivers exactly as before.
- **Then per member.** When the belfry has it on, each member turns it on for themselves (the
  apps' Settings, `POST /api/v1/imap`). Nobody else gets a mailbox.
- **Who:** members only (an active pass that is not a guest's or an agent's: `whois.kinds`).
  Guests: `403 guest`. Agents: `403 agent`. Anyone else: `403 not_member`.
- **What the mail app sees:**
  - `INBOX`: every mail that reaches the member's own address (`name@` any of the belfry's
    domains, `domains.py`), from the moment they turned it on;
  - one folder per **closed group** they are in that takes e-mail, named after the group's
    address (`hello@opensourcevillage.org`): every mail that group accepted from a **proven**
    sender (DKIM or SPF aligned, `belfry-auth` pass).
  - Not: open channels, private groups (their mail is encrypted for devices, the belfry can't
    give a plain copy without breaking that), events, mail from unverified senders (CH-96: those
    stay in the chat under "Unverified senders" for stewards; **left out of the folders in v1**),
    and **no older mail** (it is encrypted end to end for the member's devices; the mailbox starts
    empty when switched on).
- **Sending:** from the member's own address, or from a closed group's address when the member
  may answer as that group (the chat's rule, `mail.outgoing`: the group's shared inbox is on and
  the member runs the group: its own stewards). Any other From: refused. A mail sent as a group
  is also posted in the group's chat like a reply from the app (the "sent" card, in the thread
  of the e-mail it answers when the belfry finds it by `In-Reply-To` / `References`).
- **Read / unread, deletions:** each member has their own copy, so their flags and deletions are
  theirs alone. No sync with the chat in v1 (later work: reading a mail in the app marks it read
  in the chat and the other way round).

## 2. Privacy: the mailbox is encrypted, its key locked by the member's passwords

The belfry keeps a mailbox only for members who turn it on, **encrypted** with Dovecot's own
`mail_crypt` plugin (folder keys, `mail_crypt_save_version = 2`, curve prime256v1,
`mail_crypt_require_encrypted_user_key = yes`):

- Each mailbox has a key pair. New mail is encrypted with the **public** key: the belfry can add
  mail at any time and cannot read it afterwards.
- The **private** key is stored encrypted with a random **mailbox secret** (32 bytes, given to
  Dovecot as `mail_crypt_private_password`).
- The mailbox secret is never stored in the clear. It is stored only **wrapped by each app
  password**: per password, `scrypt(password, salt, N=2^15, r=8, p=1)` → 64 bytes; the first 32
  are the password's check value (stored as SHA-256 of them), the last 32 an X25519 private key
  whose public half is stored. The secret is wrapped to that public key (ephemeral X25519,
  HKDF-SHA256, AES-256-GCM). Without an app password the belfry cannot unwrap it.
- When a mail app logs in, the password is checked, the secret unwrapped and handed to Dovecot
  for that session. **While a member's mail app is logged in, the mailbox is readable on the
  server** (in Dovecot's and the onboarding service's memory): that is the honest limit, the same
  as any IMAP server. When no client is logged in, nobody on the server can read it.
- A new app password made while no other one is at hand can't get the secret yet: it is stored
  "waiting" (its public key only) and filled in the next time any working password logs in
  (or at once, when the member types a working one: `unlock`). The API says which.
- **Turning off deletes the mailbox:** the password rows (and so every wrapped secret) are
  deleted first, which makes the mailbox unreadable for good; then the folders are deleted
  (best effort). What stays in the volume is the mailbox's directory with empty indexes and its
  private key sealed by the deleted secret: nothing readable. Removing those directories is
  for later (§10).
- Deleting the last working password is refused (the mailbox would be lost): turn mail apps off
  instead.
- On disk the mailbox lives under a random name (`m<16 hex>`), not the member's name or key.
- Backups include the mailbox volume. It is encrypted there too, by the same keys.

Proven on a side port (§9): a mail delivered over LMTP without the secret is not readable on
disk; a login with the right password reads it; a wrong password is refused.

## 3. App passwords

- Made by the belfry, shown **once**: `xxxxx-xxxxx-xxxxx-xxxxx` (letters and digits without the
  look-alikes). The first group names the password (its id, not secret); the other 15
  characters (about 74 bits) are the secret. Typed with or without the dashes, any case.
- Named by the member ("Thunderbird on the laptop"), listed with the date made and last used,
  deletable one by one. Apps list them next to the member's devices.
- At most 10 per member.
- Login name: the member's address, `name@<domain>` (any of the belfry's domains, or the bare
  name).
- Wrong passwords: 10 failures per mailbox and 30 per IP address in 10 minutes, then every try
  is refused until the window passes (the answer is the same as a wrong password).

## 4. The API

`POST belfry.<domain>/api/v1/imap` (NIP-98, like every API call). The JSON body's `action`:

| action | body | answer |
|---|---|---|
| `status` (or no action) | | `{available, on, address, username, server, passwords: [{id, name, created, last_used, ready}], folders: [address…]}` |
| `on` | `{name}` | `{on: true, password, id, name, server}` — the first password, shown once |
| `off` | | `{on: false, deleted: true}` — the mailbox is deleted |
| `create` | `{name, unlock?}` | `{password, id, name, ready}` — `ready: false` = waiting (§2) |
| `delete` | `{id}` | `{deleted: id}` |

`server` = `{host, imap: {port: 993, security: "tls"}, smtp: [{port: 465, security: "tls"},
{port: 587, security: "starttls"}], username}`.

Errors (`{"error", "message"}`): `409 imap_off` (the belfry has it off), `403 guest`,
`403 agent`, `403 not_member`, `409 already_on`, `409 not_on`, `422 invalid` (a name: 1 to 60
characters), `409 too_many` (10 passwords), `404 unknown_password`, `409 last_password`,
`401 wrong_unlock`, `503 imap_unavailable` (Dovecot did not answer; nothing was changed).

belfry.json, only when the belfry has it on: `"imap": {"host", "imap": 993, "smtp": 465,
"submission": 587}`. Absent when off.

## 5. Delivery

mail-in is unchanged (`mailfront.py`, port 25). After `mail.deliver` has delivered a mail as it
always does, and only when `IMAP=1`:

- for each **member** recipient it delivered to whose mailbox is on: a copy to `INBOX`;
- for each **group** it posted the mail in that is closed, not private and not an event, and only
  when the sender was proven (`aligned`): a copy into the group's folder for every member of the
  group (its 39002 list and its own stewards) whose mailbox is on and who is a member of the
  belfry (not a guest or agent).

The copies go to Dovecot over LMTP (port 24, inside the Docker network only), in a background
thread, after the SMTP answer: the sending server's answer never depends on Dovecot. A copy that
fails is tried twice more (after 30 s and 5 min), then logged and dropped (the chat still has the
mail). Any `X-Belfry-Folder` header from outside is removed; a group copy carries the belfry's own
`X-Belfry-Folder: <group address>`, which a global Sieve script (`infra/imap/belfry.sieve`) files
into that folder (made and subscribed on first use).

## 6. Sending (submission)

The `mail-submit` service (`belfry_onboarding/mailsubmit.py`, same image as mail-in) listens on
**465** (TLS from the start) and **587** (STARTTLS, required before AUTH). AUTH PLAIN / LOGIN
only, against the same app passwords (`/internal/imap/login`, which returns a short session
token signed with the hook token; the mailbox secret is not unwrapped for sending). Then:

- envelope sender and `From:` must both be the member's own address or a group address they may
  answer as (§1); anything else: `550 5.7.1`;
- at most 20 recipients; the usual size limit; `Bcc:` removed; the member's mail rate (60 an
  hour, shared with the apps);
- handed to the same outbound path as the apps' mail (`mail.submit` → the belfry's SMTP
  provider, which signs with DKIM);
- for a group: the sent card in the group's chat (`mail.sent_card`).

Why not Dovecot's own submission service: it can only relay to another SMTP server, which would
still have to be ours to check From against groups, post the card and use the provider settings;
the onboarding service has all of that already.

The mail app keeps its own copy in its Sent folder (IMAP APPEND), encrypted like everything else.

## 7. Dovecot

Image `dovecot/dovecot:2.3.21` (Debian; has `mail_crypt`, Lua auth and Pigeonhole). Files in
`infra/imap/`: `dovecot.conf`, `belfry.lua` (passdb + userdb), `belfry.sieve`, `start.sh`.

- **passdb / userdb = Lua** calling the onboarding service on the internal network
  (`/internal/imap/auth`, `/internal/imap/userdb`, hook token; never reachable from outside, the
  proxy blocks `/internal/`). The answer is plain `key=value` lines (no JSON library in the image).
  - `auth`: user + password → `user=<mailbox name>` and `userdb_mail_crypt_private_password`.
  - `userdb`: mailbox name → `home`. During the few seconds the onboarding service makes a
    mailbox's keys (`doveadm mailbox cryptokey generate -U` over doveadm's HTTP API, port 8080,
    internal only) it also returns the secret, then forgets it.
  - A passdb lookup without a password (LMTP, doveadm) never succeeds: nobody logs in without one.
- **TLS:** the certificate Caddy holds for `IMAP_HOST` (default the belfry's domain, the MX
  host), read from Caddy's data volume like mail-in. `start.sh` copies it at start and every six
  hours (`doveadm reload`). No certificate yet: no login listener until there is one.
  `ssl = required`; no plaintext login on any port.
- Only 993 is published (no 143).
- doveadm's API key is the hook token.

## 8. Turning it on for one belfry

1. **devops:** open **993, 465 and 587** (TCP, IPv4 and IPv6) in the box's Hetzner firewall.
   Nobody else does this.
2. An admin: console → **Mail apps** (`belfry.<domain>/mail-apps`; not in the menu yet: there
   is no canvas board for it) → Turn on (or on the box: `IMAP=1` in `infra/.env`, then
   `belfry apply`). The console writes `BELFRY_IMAP` through the setup page's pending settings;
   the host applies it (profile `imap`: containers `dovecot` and `mail-submit`, volume
   `imap-mail`).
3. Members turn it on for themselves in their app (until the apps have the screen: the API).

Turning it off for the belfry removes the containers; the mailboxes stay in the volume (still
encrypted) and come back when it is turned on again.

## 9. What is proven, what is not

Proven on the belfry.brussels box (isolated Docker network, no published ports, everything
removed afterwards), with **this branch's code and files**: the real `infra/imap/` files
(`start.sh`, `dovecot.conf`, `belfry.lua`, `belfry.sieve`) in `dovecot/dovecot:2.3.21`, the real
`imap.py` / `mail.submit` in the belfry-onboarding image behind a stand-in app (fake register,
names and outgoing SMTP), the real `mailsubmit.py`, a self-signed certificate in Caddy's layout:

- turning on makes the keys through doveadm's API while the userdb hands out the secret only for
  that call; a waiting second password is refused, then works once the first one logged in;
- LMTP delivery to the inbox and, through the Sieve rule, to a group's folder, made without the
  secret; a sender's own `X-Belfry-Folder` header removed; no plaintext in the volume or the
  store;
- IMAP on 993 with the password reads both folders; a wrong password is refused; 143 closed;
- submission: 465 TLS sends as the member's own address through `mail.submit`; 587 offers no
  AUTH before STARTTLS; another member's From refused with 550 5.7.1; a wrong password 535;
- turning off: passwords gone, login refused, messages gone.

Two bugs were found this way and fixed (with tests): the API held the store's lock while doveadm
asked the userdb, which waited for the same lock (doveadm gave up after 30 s); and turning off
forgot the mailbox before deleting its folders, so Dovecot no longer knew it.

Not proven: a real belfry (real register, Caddy's real certificate and its six-hourly reload, a
member's real address on several domains), a real mail app (Thunderbird, Apple Mail), a group
reply through a real provider and its sent card in the chat, behaviour under load, a real
unverified sender left out.

## 10. Later

Removing a turned-off mailbox's directory; flag sync with the chat; unverified senders' folder for stewards; private groups (would need
the mail app to be a device); older mail; quotas per mailbox; an app screen (canvas first).
