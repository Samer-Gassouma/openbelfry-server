# Mail apps (IMAP and SMTP)

A member reads and sends their mail with an ordinary mail app (Thunderbird, Apple Mail, K-9,
Outlook…): their own address, and one folder for each closed group they belong to that takes
e-mail. Status: **built, on main**; off by default (`IMAP=1` per belfry); not yet proven with
real mail clients. Decided by Xavier (2026-12-16), privacy design "option 1".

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
- **Sending:** from the member's own address, or from a group's address when the member may
  answer as that group: the chat's rule (`mail.may_send`, the same for the apps and mail apps),
  which is "the group's shared inbox is on, the member is active, and the member is one of the
  group's admins" (`mail.group_admins`):
  - a **closed group**: its own stewards only (its creator and whoever has the admin role in
    it), never the belfry's admins as such;
  - an **open channel**: its admins as the relay lists them (39001, which names every belfry
    admin), its creator and whoever has the admin role in it. An open channel has no folder in a
    mail app, but such an admin can still send as its address from one;
  - an **event's** group: its hosts (creator and co-hosts).
  Any other From: refused. A mail sent as a group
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
- **The other honest limit: the server sees every password at login.** The onboarding service
  receives each app password in the clear when a mail app logs in (from Dovecot's passdb and
  from mail-submit). An unchanged server keeps none of it; a **modified** server (someone with
  root on the box changing the code) could keep the password, or the unwrapped secret, at the
  member's next login and read the mailbox from then on. "The belfry can't read it" holds for
  the disk and the backups (a copy of the volume and the store opens nothing), not for a
  server someone has changed.
- **Whoever can sign as the member can still act on mail apps through the API:** turn them on
  when they are off (a new, empty mailbox, with the notice mail in it), turn them off (which
  deletes the mailbox) or delete a password. What they can't do any more is get into an existing
  mailbox without one of its working passwords.
- A new app password works from the moment it is made, or never: the first one is made with the
  mailbox (`on`); every later one only when a working password is typed into the same call
  (`unlock`), which unwraps the secret and seals it to the new one. There are no "waiting"
  passwords: a mail-app login never fills one in. (An earlier draft did: whoever could sign an
  API call as the member, any of their chat sessions or the signer, could have made a waiting
  password and read the mailbox from the member's next login on. Found by the security review
  of 2026-12-16.)
- Every new password, the first included, puts a notice mail in the member's INBOX ("A new
  mail-app password "<name>" was made …"), so a password the member did not make shows up in
  their own mail apps.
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
- Wrong passwords: 30 failures per address in 10 minutes (an IPv6 address counts by its /64),
  and 10 per mailbox, then every try is refused until the window passes (the answer is the same
  as a wrong password). A failure counts against the mailbox **only when the password's id (its
  first group) is one of that member's passwords**: a stranger typing made-up passwords is
  stopped by the address limit and never locks the member out. Unknown login names count per
  address too. The `unlock` of `create` has its own limit per member (10 in 10 minutes). The
  counters are in the onboarding service's memory: a restart empties them.

## 4. The API

`POST belfry.<domain>/api/v1/imap` (NIP-98, like every API call). The JSON body's `action`:

| action | body | answer |
|---|---|---|
| `status` (or no action) | | `{available, on, address, username, server, passwords: [{id, name, created, last_used, ready}], folders: [address…]}` |
| `on` | `{name}` | `{on: true, password, id, name, server}` — the first password, shown once |
| `off` | | `{on: false, deleted: true}` — the mailbox is deleted |
| `create` | `{name, unlock}` | `{password, id, name, ready: true}` — `unlock` = one of the member's working passwords (§2) |
| `delete` | `{id}` | `{deleted: id}` |

`server` = `{host, imap: {port: 993, security: "tls"}, smtp: [{port: 465, security: "tls"},
{port: 587, security: "starttls"}], username}`.

Errors (`{"error", "message"}`): `409 imap_off` (the belfry has it off), `403 guest`,
`403 agent`, `403 not_member`, `409 already_on`, `409 not_on`, `422 invalid` (a name: 1 to 60
characters), `409 too_many` (10 passwords), `404 unknown_password`, `409 last_password`,
`422 unlock_needed` (`create` without a working password), `401 wrong_unlock`,
`503 imap_unavailable` (Dovecot did not answer; nothing was changed).

`ready` in `status` and `create` is always `true` for passwords made by this version (kept for
the apps' sake).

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

The copies go to Dovecot over LMTP (port 24, on the internal network only, §7), in a background
thread, after the SMTP answer: the sending server's answer never depends on Dovecot. A copy that
fails for a passing reason is tried twice more (after 30 s and 5 min), then logged and dropped
(the chat still has the mail); a copy refused for good (5xx: over the quota) is dropped at once.

**No header ever chooses a folder.** A group's copy is delivered to the LMTP recipient
`<mailbox>+<folder with "=" for "@">` (`recipient_delimiter = +`), e.g.
`m1a2b…+hello=opensourcevillage.org`; the global Sieve script (`infra/imap/belfry.sieve`) reads
that detail (`envelope :detail`) and files the copy into `hello@opensourcevillage.org` (made and
subscribed on first use). The folder name comes only from the belfry's own list (the group's
address, checked against a strict pattern: one `@`, no `/`, `=` or `+`); the recipient is written
by the onboarding service and LMTP is not reachable from anywhere else. Any `X-Belfry-Folder`
header a sender writes (any case, spaces or tabs before the colon, folded) is still removed, so
it never shows in the mail apps.

## 6. Sending (submission)

The `mail-submit` service (`belfry_onboarding/mailsubmit.py`, same image as mail-in) listens on
**465** (TLS from the start) and **587** (STARTTLS, required before AUTH). AUTH PLAIN / LOGIN
only, against the same app passwords (`/internal/imap/login`, which returns a short session
token signed with the hook token; the mailbox secret is not unwrapped for sending). Then:

- envelope sender and `From:` must both be the member's own address or a group address they may
  answer as (§1); anything else: `550 5.7.1`;
- exactly one `From:` header (a second one: `550 5.7.1`) and at most one `Sender:`; a `Sender:`
  that names anything but the address the mail is sent as or the member's own address is removed
  (the same check in `mail._send_checked`, for the apps' mail too);
- at most 20 recipients; the usual size limit; `Bcc:` removed; the member's mail rate (60 an
  hour, shared with the apps);
- handed to the same outbound path as the apps' mail (`mail.submit` → the belfry's SMTP
  provider, which signs with DKIM);
- for a group: the sent card in the group's chat (`mail.sent_card`).

Connections: at most 10 at once from one address (an IPv6 address by its /64) and 200 in all; a
connection over that gets `421 4.7.0` and is closed. A connection that sends nothing for 60 s is
closed (aiosmtpd's default was 5 minutes per command); while the belfry hands a received mail to
the provider the wait is 3 minutes.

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
- **Listeners inside:** LMTP (24) and doveadm's HTTP API (8080) listen only on the container's
  address in the internal `default` network: `start.sh` resolves the Compose alias
  `dovecot-internal` (set on that network alone) and writes both listeners into `local.conf`;
  it refuses to start without that address. They are not reachable from the `edge` network that
  mail-in, mail-submit and the proxy share (checked: connection refused there).
- **Quota:** Dovecot's quota plugin (`count` backend, `quota_vsizes`), the limit per mailbox from
  the userdb (`quota_rule = *:storage=<IMAP_QUOTA>`, setting `IMAP_QUOTA`, default `2G`, a number
  with K, M, G or T). A delivery over it is refused (`552 5.2.2`, the copy dropped, the chat
  still has the mail) and so is an APPEND (`NO [OVERQUOTA]`); mail apps see it with `GETQUOTA`.
- **TLS:** the certificate Caddy holds for `IMAP_HOST` (default the belfry's domain, the MX
  host), read from Caddy's data volume like mail-in. `start.sh` copies it at start and every six
  hours (`doveadm reload`). No certificate yet: no login listener until there is one.
  `ssl = required`; no plaintext login on any port.
- Only 993 is published (no 143).
- doveadm's API key is its own secret, `imap_doveadm_key` (`infra/secrets/`, made by
  `gen-secrets.sh`; `belfry apply` makes it on a belfry that doesn't have it), mounted only in
  Dovecot and the onboarding service. The hook token, which mail-in and mail-submit also hold,
  no longer opens doveadm (checked: refused). Without the key the onboarding service makes no
  doveadm call and Dovecot doesn't start.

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
  that call; (then) a waiting second password was refused until the first one logged in
  (waiting passwords are gone since, §2);
- LMTP delivery to the inbox and, through the Sieve rule, to a group's folder, made without the
  secret; a sender's own `X-Belfry-Folder` header removed; no plaintext in the volume or the
  store;
- IMAP on 993 with the password reads both folders; a wrong password is refused; 143 closed;
- submission: 465 TLS sends as the member's own address through `mail.submit`; 587 offers no
  AUTH before STARTTLS; another member's From refused with 550 5.7.1; a wrong password 535;
- turning off: passwords gone, login refused, messages gone.

Proven again on 2026-12-16 after the security review's fixes (same box, same isolation, a
stand-in for the onboarding service's passdb / userdb, everything removed afterwards):

- LMTP to `<mailbox>+hello=belfry.test` lands in the folder `hello@belfry.test` (the Sieve rule
  on the detail); a mail carrying `X-Belfry-Folder : evil@x.y` lands in INBOX and no such folder
  is made;
- LMTP and doveadm listen only on the internal network's address: from a container on the
  second (edge-like) network both ports refuse the connection;
- doveadm answers its own key and refuses the hook token;
- with a 1 MB quota a 1.5 MB delivery gets `552 5.2.2 Quota exceeded` and an APPEND
  `NO [OVERQUOTA]`; `GETQUOTAROOT` shows the limit;
- the Caddyfile with the new `error /internal/* 404` lines validates in the live proxy image.

Two bugs were found this way and fixed (with tests): the API held the store's lock while doveadm
asked the userdb, which waited for the same lock (doveadm gave up after 30 s); and turning off
forgot the mailbox before deleting its folders, so Dovecot no longer knew it.

Not proven: the new password rules, the notice mail, the From / Sender checks and the
connection caps against the real services (unit tests only); a real belfry (real register, Caddy's real certificate and its six-hourly reload, a
member's real address on several domains), a real mail app (Thunderbird, Apple Mail), a group
reply through a real provider and its sent card in the chat, behaviour under load, a real
unverified sender left out.

## 10. Later

- **Re-key after a password is deleted.** Deleting a password deletes its wrapped secret, but
  the mailbox secret itself stays the same: someone who once held that password and copied the
  wrapped secret, or the secret itself while logged in, can still open the mailbox with a copy
  of the volume. A fresh secret (Dovecot re-encrypting the private key) on delete would close
  that.
- **Deleting a former member's mailbox.** When a membership ends, logins are refused at once
  (`is_member`), but the mailbox and its password rows stay until someone turns it off; the
  belfry should delete them (as `off`) when the membership closes.
- **Failed copies live in memory.** A copy that failed waits up to 5 minutes in a timer of the
  onboarding service; a restart in between drops it (the chat still has the mail).
- Removing a turned-off mailbox's directory; flag sync with the chat; unverified senders' folder
  for stewards; private groups (would need the mail app to be a device); older mail; quota
  per member set by admins; an app screen (canvas first).

## 11. The sent card says where it came from (2026-12-16)

A mail a member sends as a group from a mail app is posted in the group like a reply from the
app (§6), with one more tag on the card: `["via", "mail-client"]`. The chat then shows "Sent from
a mail client · as <address>" (board home/mail-client-group-reply). Cards sent from the apps
carry no `via` tag.

