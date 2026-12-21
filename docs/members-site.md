# Members' pages: members.<domain>

The members-only part of a community's website. The owner, 2026-12-21: "Make sure there is a
default members only website on members.domain that requires you to connect as a member of the
belfry, a member being defined as someone that has ever been accepted / invited by someone else
already a member of the belfry."

Served by the belfry (`services/onboarding/belfry_onboarding/membersite.py`). Rules: SRV-133 to
SRV-138. For an agent: `skills/belfry-members-site` (`https://belfry.<domain>/skills/members-site.md`).

Status: built on the server. Never run on a live belfry or in a real browser yet. No app links to
it; no page of the public website links to it by itself.

## The host

```
https://members.<domain>
```

| Path | What |
| --- | --- |
| `/me/login` and its steps | the sign-in of this host: e-mail and 6-digit code (or a passkey), under the line "This part of the website is for members." |
| `/me/logout` (POST) | signs this browser out of this host |
| `/theme/…`, `/static/…`, `/brand/…` | the look of the belfry's own pages |
| any other path, signed out | 303 to `/me/login`. No content, and nothing of the address asked for, is shown. A plain path is remembered (a cookie of the sign-in) and opened after signing in; a query is dropped |
| any other path, signed in, may not enter | 403, one fixed page: "This part is for members of <name>." and a link to `https://chat.<domain>/apply` |
| any other path, signed in, may enter | the published pages (below), or the default page while nothing is published |
| anything that is not GET or HEAD | 404 |

The host has no API, no pass, no console and no hand-over to them.

Every answer of the pages carries `Cache-Control: private, no-store`, `X-Robots-Tag: noindex`,
`Referrer-Policy: no-referrer` and its own Content-Security-Policy: everything from this host
only, **no inline scripts** (a published page runs scripts from files of the site), inline styles
allowed, no framing. The sign-in page gets the proxy's policy for the belfry's own pages.

## Signing in

The same page as the belfry's other sign-ins (`passlogin.py`), served on this host. The session
it makes is a session of this host only:

- the cookie is host-only and its signed content says `"host": "members"`;
- the belfry takes a session with that mark on members.<domain> only, and takes no session
  without it there. A session of pass.<domain>, dropbox.<domain> or belfry.<domain> is no session
  here, and the other way round (the mark is checked before any other rule reads the request).

Who gets a code here: whoever signs in anywhere else on the belfry (an active pass, an admin),
**and** someone whose passes have all ended but who may enter (a former member): this host is
the only one where they still sign in. An address nobody may use gets the usual "No member has
this address" answer.

Somebody who gets hold of a members session reads the members' pages as that person, and nothing
else.

## Who gets in

One function, `membersite.may_enter(svc, partner_id)`. The owner's definition is recursive
("accepted / invited by someone else already a member"), and so is the function: an inviter
counts when they may enter themselves (followed six steps deep; a circle of invitations lets
nobody in).

| Who | In? | Read from the register |
| --- | --- | --- |
| An admin of the belfry | in | `res.partner.belfry_steward`, or the stewards list (`console.admin_emails`) |
| A member (invited by a member's link, added by an admin, accepted application, printed card that makes members, a membership the belfry sold) | in | a `belfry.pass` whose `tier` is not `guest`, state `active` |
| A former member | in | the same pass, state `expired`, or `revoked` with a bookkeeping reason (`became a member`, `signed in with their own account`, `moved to the account of the same address`, `their member left`) |
| A member's own agent | in | a pass of tier `agent` |
| A guest invited by someone who may enter (guest link of a channel, "add to this channel", a meeting's guest held by a member, an agent invited as a guest, a printed card's guest when the person who started the card may enter) | in, also after the guest pass ended | a pass of tier `guest` whose `guest_inviter` is a key of a person who may enter |
| A guest a host accepted for an event | in | a row of `applications` (events.sqlite) for one of the person's keys, state `approved`, `paid` or `in`, whose `decided_by` is a key of a person who may enter |
| Someone who wrote on a public page or opened a request | out | a guest pass with an empty `guest_inviter` (`web_guest`) |
| A ticket taken or bought with no host's decision; a pass given away by a buyer's link | out | a guest pass with `guest_event`, no inviter, no approved application |
| An applicant to the belfry not accepted yet | out | no pass |
| An applicant to an event not accepted yet; an invitation not confirmed yet | out | a `pending` pass |
| The reader of a printed card's topic (no e-mail) | out | cannot sign in; the pass has no inviter who may enter unless the card's starter may |
| Someone an admin or steward removed | out | any pass `revoked` with `revoke_reason` `removed by an admin`, `steward`, `agent removed by a steward` or `removed by its member`, and no pass that is active today. Let in again (a new active pass): in |
| A pass closed for money (refund, chargeback, credit note) or for an unknown reason | does not count | `revoked` with any other `revoke_reason` |

Cases the register cannot decide, read strictly (out, or no change):

- A host's yes to an **old-style join request** to an event (a 9021 on the groups relay answered
  with a 9000) leaves no record at the belfry and looks like a free ticket somebody took: out.
  Applications recorded at the belfry (docs/event-applications.md) count.
- Being **let into a channel or group** by its steward makes no pass: the person keeps the
  standing their own passes give.
- Being **removed from one channel or group** (a 9001) is not known to the register: no change.
- A person whose passes had all ended **before** an admin removed them in the console: that
  removal closes active passes only and leaves no mark, so they still count as accepted once.
- A **membership the belfry sold** counts as a member tier although nobody "accepted" the buyer
  in person: selling it is the belfry's acceptance. (To confirm by the owner.)

The answer is kept for 30 seconds per person: a removal shows within that time. When the
register cannot be read, nobody is let in.

On a belfry whose register is Odoo, guests and agents do not exist; only member-tier passes and
admins count. (The host needs the belfry's own sign-in, so in practice its own register.)

## The pages

Files kept on the box: `infra/data/members-site/current/` (mounted in the service as
`/belfry-members-site`, setting `MEMBERS_SITE_DIR`). `infra/data` is in every backup
(`infra/scripts/backup.sh`). The version before the last publish is `previous/` next to it: one
version back, no more.

| Request | Answer |
| --- | --- |
| `/`, `/folder/` | the folder's `index.html` as it is, else its `index.md` rendered |
| `/folder` | 302 to `/folder/` |
| `/path/file.ext` | the file, by its kind; a `.md` file is rendered |
| `/path/name` with a file `name.md` | that file, rendered |
| anything else | 404, a page of the belfry |

- A path is made of parts of `A-Z a-z 0-9 . _ -`, none starting with a dot. Anything else, a link
  on disk, a file outside the folder or a kind of file not in the list is a 404.
- Markdown is rendered inside the belfry's own page (logo, colours, footer) with the renderer of
  the theme pages (`pages.render`): headings, paragraphs, lists, tables, quotes, bold, code,
  links. HTML inside Markdown is shown as text.
- Kinds of file: `.md .txt .html .htm .css .js .mjs .png .jpg .jpeg .gif .webp .avif .svg .ico .pdf`.
- `/me/…` is the sign-in's: no page can live there.

**The default page**, while nothing is published: the community's name, "Members' pages", one
paragraph saying this is the members-only part of the website and nothing has been published
yet. A belfry admin also sees "How to publish": the command and the skill's link.

## Publishing

No proposal or approval step in this version (later: proposals in #website as for the public
website). What an admin publishes is live at once.

### On the server

```
belfry members-site publish DIR     # replaces everything; the version before is kept once
belfry members-site status
```

The folder goes to the service as an archive; the service checks every path and kind of file and
is the only one that writes the data folder. Dotfiles and dot-folders are left out; a file of
another kind stops the publish.

### Over the API

```
POST https://belfry.<domain>/api/v1/members-site/publish        (also /api/members-site/publish)
Authorization: Nostr <NIP-98 event, with the payload tag>        a belfry admin's key
{ "zip": "<base64 of a zip file>", "paths": ["/handbook/"], "client_id": "…" }
```

- `zip`: at most 20 MB, at most 2000 files, 50 MB a file and 200 MB in all once unpacked. Every
  entry's path is checked (the parts above; not absolute, no `..`, no leading dot, no link); one
  bad entry and nothing is published.
- `paths` (optional, up to 10): folders ending with `/` or single files, as the public website's
  scoped publish. Only those change: there, the zip's files replace what was (a file not sent is
  removed); the rest of the site stays; files of the zip outside the scope are ignored.
- `client_id` (optional, docs/retries.md): a repeat gets the first answer.

Answer: `{"ok": true, "files", "added", "changed", "removed", "paths", "url"}`.

| Status | `error` | When |
| --- | --- | --- |
| 401 | `unauthorized` | no or bad NIP-98 |
| 403 | `not_admin` | the key is not a belfry admin's |
| 404 | `not_found` | the belfry has no members' pages (`MEMBERS_URL` empty) |
| 400 | `invalid_json` | no `zip` |
| 422 | `invalid_zip`, `empty`, `invalid_path`, `invalid_type`, `invalid_paths`, `invalid` | the zip, a path, a kind of file, `paths`, `client_id` |
| 413 | `too_large`, `too_many` | sizes and counts |
| 409 | `no_storage`, `in_progress` | no folder for the pages; the first try still runs |
| 500 | `not_written` | the disk refused |

CORS as every `/api/*` call. An admin's agent cannot publish with its own key (it is not an
admin's): it prepares the folder and an admin publishes.

## belfry.json

```json
{ "members": "https://members.<domain>", "skills": { "members_site": "https://belfry.<domain>/skills/members-site.md" } }
```

`members` is present only when the belfry has the host.

## Settings

| Setting | Default | |
| --- | --- | --- |
| `MEMBERS_URL` | `https://members.<BELFRY_DOMAIN>` on a public deployment (`infra/docker-compose.prod.yml`); empty in a local run | the host. Set it empty in `infra/.env` to turn it off: the host then answers like any unknown name, belfry.json has no `members`, the publish API answers 404, and no request is touched. Needs `PASS_SIGNIN=belfry`. |
| `MEMBERS_SITE_DIR` | `/belfry-members-site` in Compose (`infra/data/members-site` on the box); empty elsewhere | where the pages are kept. Empty: the default page, and publishing answers `no_storage`. |

The proxy serves `members.<domain>` in every case (`infra/proxy/Caddyfile`). DNS: the name is
covered by the `*.<domain>` record every belfry has; the proxy asks for its certificate when it
starts with this file. A belfry that moves to another domain (docs/domains.md) gets the host on
its new primary name; older names have none.

## Not built

- Proposals and approval for members' pages; a line in a channel when they change.
- Reading the pages with a key (NIP-98) instead of a browser session: an agent cannot fetch them
  by itself today, although a member's agent counts as someone who may enter.
- Any link to the host from the apps, the console or the default homepage.
- Different circles of readers (a page for some members only).
- Restoring `previous/` by a command (an admin with a shell moves the folder).
- A record of who published what: the API writes one log line (the count of files, no name);
  `published.json` in the folder keeps the time and the counts of the last publish.
