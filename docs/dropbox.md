# Drop boxes: dropbox.<domain>

A drop box is a link that lets anyone send photos or files to one channel, for a limited time
(a kind 30078 event in the channel, `d` = `drop:<token>`, with a NIP-40 expiration and, when
only signed-in members may upload, a `login` tag). The pages are served by the belfry
(`services/onboarding/belfry_onboarding/drops.py`). This page is the contract for the link
itself: where it lives, and what the apps write and recognise.

Status: built on the server. The three apps still write the older form (below); they change
when they are asked to.

## The link

```
https://dropbox.<domain>/<token>
```

`<token>` is 16 to 64 characters of `A-Z a-z 0-9 _ -`, as before. The host answers:

| Path | What |
| --- | --- |
| `/<token>` | the drop box (`?as=guest` goes straight to the upload form) |
| `/<token>/qr.svg` | the link as a QR code |
| `/<token>/signin`, `/<token>/name`, `/<token>/link` | the page's own steps |
| `/me/login` and its steps | the sign-in of this host (e-mail and 6-digit code, or a passkey) |
| `/theme/…`, `/static/…`, `/brand/…` | the look |
| `/` | redirects to the community's website |
| anything else | 404 |

The host has no API, no console hand-over (`/me/console` is a 404 there) and none of the pass's
pages. A drop box is reached by people who are not members, on a link that travels: the host
that takes their uploads holds nothing else.

## belfry.json

```json
{ "dropbox": "https://dropbox.<domain>" }
```

`dropbox` is present only when the belfry has the host. It is absent on a belfry that signs in
with Authentik (`PASS_SIGNIN=authentik`) and on one whose `DROPBOX_URL` is empty. On such a
belfry the proxy still knows the name `dropbox.<domain>`: the service answers 404 for every
path and method asked of it, before any route (drops.map_host), so the name is never one more
way to the service's other routes.

A sign-in started on this host is finished on this host: its flow is stamped with the host
that made it and refused anywhere else (passlogin.flow_origin).

## What an app does

- **Writing a link** (after publishing the 30078 event): when belfry.json has `dropbox`, the
  link is `<dropbox>/<token>`; when it has not, `https://<domain>/drop/<token>` as before.
- **Recognising a link** (to show it as a drop box, never as a bare address): all three forms,
  for good:
  - `https://dropbox.<domain>/<token>`
  - `https://<domain>/drop/<token>`
  - `https://pass.<domain>/drop/<token>`

  with `<domain>` any of the belfry's own names (belfry.json `domains`).
- The app never opens the page itself with a session: the link opens in the browser.

## The older links keep working

`https://<domain>/drop/<token>` and `https://pass.<domain>/drop/<token>` (and the same paths on
any other host of the belfry) answer a GET with a 302 to `https://dropbox.<domain>/<token>`,
query kept, sub-pages too (`/qr.svg`, `/signin`, `/link`). This stays for good: links people
kept, messages already sent, QR codes already printed. A form posted to the older path (a page
that was open while the belfry updated) is still taken where it was posted.

On a belfry without the host nothing changes: the apex sends `/drop/<token>` to
`pass.<domain>/drop/<token>`, which serves the page.

## Signing in on the host

A drop box that takes files from members only, or a guest who wants an upload posted as
themselves, signs in on the host itself: `dropbox.<domain>/me/login`, the same page as the
pass's. The session it makes is a session of this host only:

- the cookie is host-only (as every session cookie of the belfry) and its signed content says
  `"host": "dropbox"`;
- the belfry takes a session with that mark on dropbox.<domain> only, and takes no session
  without it there. A session of pass.<domain> is no session on dropbox.<domain>, and the other
  way round. Sessions made before this (no mark) keep working where they were made.

So somebody who gets hold of a dropbox session can upload to drop boxes as that member, and
nothing else: no pass, no console.

## Settings

| Setting | Default | |
| --- | --- | --- |
| `DROPBOX_URL` | `https://dropbox.<BELFRY_DOMAIN>` on a public deployment (`infra/docker-compose.prod.yml`); empty in a local run | the host. Set it empty in `infra/.env` to turn the host off. Needs `PASS_SIGNIN=belfry`. |

The proxy serves `dropbox.<domain>` in every case (`infra/proxy/Caddyfile`); with the host off
the service answers it like any other name. One request there is at most 260 MB: an upload is at
most 10 files of 25 MB each (250 MB) plus the form's own lines. DNS: the name is covered by the
`*.<domain>` record every belfry has; the proxy asks for its certificate when it starts with this file.

A belfry that moves to another domain (docs/domains.md) gets the host on its new primary name;
older names have no dropbox host, and their `/drop/<token>` links redirect as above.
