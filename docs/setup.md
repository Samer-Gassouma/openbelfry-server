# A new belfry's first run, and undoing a claim

Decided by Xavier on 2026-11-13: no code to set up a new belfry. First come, first served, and
one command on the server for the unlikely case that someone else claims the admin's place.

## The homepage until a website is published

`https://<domain>/` (HOMEPAGE=nsite with nothing published, which is how install.sh starts)
shows a placeholder in the belfry's look (`theme.frame`: the base theme, plus the community's
theme folder if one is set). Fixed text and the settings only, no script. Two states:

- **No admin yet**: the community's name, one line on what a belfry is, **Set up this belfry** →
  `https://belfry.<domain>/setup`, and "Or let your agent do it" with the line to give an agent
  (`Join the belfry at <domain> as my agent: follow https://belfry.<domain>/agents.md`).
- **An admin, no website**: how to publish one (ask an agent, `skills/belfry-homepage`), who can
  publish, the link to `/website`, how agents ask to join, and "Join or sign in".

`https://belfry.<domain>/` shows the same choice to visitors while there is no admin.

## The welcome page

The wizard's last step ("Your belfry is ready", after the mail key is set and the first admin's
code is right) opens `belfry.<domain>/welcome` (`welcomepage.py`). The first admin is signed in to
the console from the account step on, so the page opens at once. Built to the canvas "Belfry ·
Welcome and Agents" (boards welcome/*, invite/*; ONB-101, `docs/belfry-agents.md` §10–§11):

- **Your public profile**, as everyone sees it (the logo, the default mark until one is set; the
  name; the description, a grey placeholder line until one is written), with an Edit icon. Edit
  mode changes the logo (PNG, JPEG or WebP by its first bytes, or an SVG rewritten from an
  allow-list, `svgclean.py`; at most 2 MB; put on the belfry's Blossom by the belfry's own key),
  the name and the description (at most 280 characters) together; Cancel · Save. Saving is
  `branding.save` as the signed-in admin (the kind 0 of the belfry's key, `name` included); a new
  name is also written as `BELFRY_NAME` in the setup's pending.env.
- **Invite**: three buttons, Agent · Steward · Member, each opening a window (agentspages.py):
  the Agent window (copy a prompt, or create an agent the belfry runs), a steward's link, a
  member's: `https://<domain>/apply` with its QR, or with "Skip the application" a link for one
  person (`POST /members/link`).

Admins only (signed out: the sign-in; a member: 403). It stays reachable at that address; it is
not in the menu. Messages are fixed words in the flash cookie.

## Open setup

While the belfry has **no admin at all** (no `infra/data/setup/first-admin.json` and nobody in the
stewards group), `https://belfry.<domain>/setup` opens the first-run wizard without a code: name
→ e-mail → username → mail provider → the 6-digit code sent to the admin. The page sets a setup
cookie marked `open`, which only counts while there is still no admin.

**Where the code comes from (UI-91).** Every server page with a code step (this wizard,
`belfry.<domain>/connect`, the sign-in page `/me/login` and with it the drop box's sign-in) says
"Type the 6-digit code we sent to <address>. It comes from <sender>. If you don't see it, look in
your spam folder." and, for an address at Gmail, Outlook, Yahoo Mail, iCloud Mail, Proton Mail or
Fastmail, shows "Open Gmail" (…) next to "Send a new code". The sender is the bare address of
`MAIL_FROM`, else `belfry@<domain>` (`mailer.from_address`); it is left out, here and in
`/.well-known/belfry.json` (`"mail": {"from": "<address>"}`), while the belfry has no mail
provider (`SMTP_HOST` empty or `mailpit`). The buttons come from one fixed table
(`mailproviders.py`), matched on the exact domain of the address the person typed; nothing is
looked up. The wizard learns the sender from `/setup/progress` (`mail`), because its page is made
before mail is switched on.

**"Not received?" (UI-92, SRV-130).** Under the wizard's code step a link "Not received?" opens a
short list, asked from the belfry when it is opened (`POST /setup/mail-debug`, `maildebug.py`):

- "Sent from <sender> through <provider>."
- the last mail for the admin's address, with its time: "accepted by <provider> (<its reply>)",
  "refused by <provider> for the recipient | for the sender | for the message | at sign-in:
  <code> <the provider's words>", "could not reach <provider> (<why, in fixed words>)", or "No
  mail has been sent yet." A refusal the person would not guess gets one more line in fixed
  words (Lettermint's "Unverified teams…" reply: the account is still under review);
- DNS checks of the sender's domain, ✓ / ✗ (or ? when DNS did not answer in 3 s), with the
  record to add when one is missing. Only what the provider's documentation fixes is checked.
  Lettermint: the Return-Path CNAME `lm-bounces.<domain>` → `bounces.lmta.net` (SPF rides on it)
  and DMARC; its DKIM names are the account's own, so the line only points to the dashboard and
  never shows a ✗. Resend: `resend._domainkey` (TXT), `send` (TXT SPF and MX), and DMARC without
  a ✗ when missing (Resend verifies without one). Another SMTP server: DMARC only;
- Resend's own word on the domain (`GET /domains` with the stored key; nothing for a
  sending-only key). Lettermint gives a project token no such answer (its domains and messages
  are Team API, for a team token the belfry does not hold);
- "Check your spam folder. Then 'Send a new code'."

The endpoint takes the same proof as the step's own posts: the set-up cookie (or an admin's
console session), the page's csrf, same origin; anyone else gets the usual 403 and nothing is
looked up. The answer never holds the admin's address. DNS and the provider are asked at most
once per 10 s per session. The provider's reply is outside text: control characters removed,
300 characters at most, the recipient's address masked, set on the page as text. The sign-in
pages (`/me/login`, `/connect`) do not have this: a visitor who is not signed in must not learn
the belfry's mail set-up.

- **Two people at once**: creating the first admin takes a lock (a thread lock and an `flock` on
  `infra/data/setup/.first-admin.lock`) and checks again inside it. One becomes the admin; the
  other gets "Someone else has just become this belfry's admin. Ask them to invite you." (409).
- **After the claim**, other visitors of `/setup` see that someone is setting it up, with a
  pointer to `belfry setup-reset`; they need a code or an admin's sign-in as before.
- **Codes keep working**: old links (`/setup?code=…`) and `belfry setup-code [NAME]`.
- The installer prints the plain `https://belfry.<domain>/setup`.

**Exposure**: a fresh belfry can be claimed by whoever reaches `/setup` first, from the moment
the stack answers on HTTPS until its owner opens the page. The installer says to open it at once.
Accepted by Xavier; the remedy is the reset below.

## `belfry setup-reset`

On the server, as root (or the belfry user):

    belfry setup-reset [--yes] [--all-admins] [--keep-settings]

It first shows who would be removed and which settings the setup page changed during the claim,
asks to confirm (type `yes`; `--yes` skips that), then:

1. **The first admin** (from `first-admin.json`) loses their memberships: every pass revoked, so
   the relays drop their key and their own agents go with them; their signer (Keycast) account is
   suspended; they leave the stewards group. With `--all-admins`, every other admin goes the same
   way (`/setup` opens only when nobody is admin; without the flag the remaining admins are listed).
2. `first-admin.json` and `first-admin-changes.json` are kept as `first-admin.reset-<time>.json`
   and `first-admin-changes.reset-<time>.json`; `reset.json` records the time, and every setup
   cookie made before it stops working (the claimant's console cookie already ended with the pass).
3. `pending.env` (settings queued but not applied yet) is deleted.
4. **Settings** the setup page changed while the claim stood (recorded in
   `first-admin-changes.json` by `write_pending`), unless `--keep-settings`:
   - **secrets are cleared**: a mail key (Resend or Lettermint) empties `secrets/smtp_password`
     and puts mail back to none (`SMTP_HOST=mailpit`, as a new belfry starts), because mail sent
     through a stranger's account would show them every sign-in code. Stripe, Mollie and the
     accounting key are emptied too;
   - **other settings get their earlier value** (name, sender, homepage, theme, `/git`, added
     apps, accounting ids). A name with no earlier value is kept.
   - Then `belfry apply`, so the services read them.
5. It prints what it did and the open `/setup` link, and records "Setup reset" in the changelog.

What it leaves: members the claimant invited, channels they made, their kind-0 profile on the
relay. Pending agents' requests stay for the next admin to answer. Run again with no admin, it
says there is nothing to reset. The Python side is `python -m belfry_onboarding setup-reset
[--all-admins] [--dry-run]` (prints JSON; `setup.reset`), the settings side
`infra/scripts/setup-revert.py`.
