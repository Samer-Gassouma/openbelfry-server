# Branding, backdrop and the belfry's homepage in the chat

Rules: UI-87 (backdrop), UI-88 (the belfry's homepage), `docs/requirements/ui-rules.md`.
Boards: Branding canvas, `branding/backdrop-*` and `branding/belfry-home-*`.
Code: `branding.py`, `backdrop.py`, `belfryhome.py`; tests `tests/test_branding.py`,
`tests/test_backdrop.py`. Status: server built (branch `backdrop-home`), no client yet.

## 1. Branding (exists, unchanged)

The belfry's branding is the kind-0 profile of the belfry's own key (secret `belfry_nsec`, the
`nostr` key of belfry.json) on the community relay. No new kind: a logo is `picture`, the cover
`banner`, the colours `primary_color` / `secondary_color`, the description `about`. Read with
`GET /api/v1/branding` (anyone) or belfry.json `branding`; changed with `POST /api/v1/branding`
(NIP-98 by a belfry steward = admin). Logos and covers are uploaded by the app to the belfry's
Blossom first, then saved as https URLs (as today).

What is new in the answer: `backdrop` (§2), and `background` is now derived from it.

## 2. Backdrop (UI-87)

### 2.1 Kinds

| kind | what | files |
|---|---|---|
| `drawing` | Belfry's pencil belfry and town (default) | none |
| `none` | a plain background | none |
| `picture` | JPEG, PNG or WebP, 5 MB each | 1–4 forms |
| `video` | MP4 or WebM, 20 MB, muted, looping (30 s: the app checks; the server can't) | 1–4 forms + `fallback` (the still) |
| `svg` | an SVG drawing, 1 MB, may move (CSS / SMIL) | 1–4 forms |
| `live` | one HTML file, 1 MB, reacting to the open channels (§2.5) | `page` + `fallback` (the picture phones show) |

Types are checked by first bytes on the server (never by the name or the declared type).

### 2.2 Four forms, one upload

Forms: `light.wide`, `light.tall`, `dark.wide`, `dark.tall`. The steward adds one; the others are
made from it, each replaceable ("Customize") and back to auto (send `null`).

**Stored: only what was uploaded.** The answer fills every form, so every app draws the same
thing without its own rule. For a missing form the server takes, in this order: the same form
(own), the same mode's other form, the other mode's same form, the other mode's other form.
Such a form carries `"auto": true`, `"from": "<slot>"`, and `"veil"`:

- **Cut**: a wide file used tall (or the reverse) is drawn *cover*, anchored **bottom centre**
  (the board: "Tall ones keep the bottom and the middle").
- **Dimmed**: a light file used in dark mode has `"veil": 0.45`: draw a black layer of that
  opacity over it. A dark file used in light mode: `"veil": 0` (never lightened).

No server-side image processing: no transcoding, no new files.

### 2.3 Wire

In the belfry key's kind 0, field `belfry_backdrop` (an object; other clients ignore it):

```json
{"kind": "picture", "by": "<steward hex>", "at": 1765900000,
 "files": {"light.wide": {"url": "https://blossom.<domain>/<sha>.jpg", "sha256": "<sha>",
                          "type": "image/jpeg", "size": 812345, "w": 2400, "h": 1500}},
 "fallback": null, "page": null}
```

and `belfry_background` = `"drawing"` when the kind is `drawing`, else `"none"` (older builds
read only that: with any own backdrop they show no pencil town).

What the apps read, belfry.json `branding.backdrop` = `GET /api/v1/backdrop` =
`GET /api/v1/branding` `backdrop`:

```json
{"kind": "picture", "by": "<hex>", "at": 1765900000, "veil": 0.45,
 "light": {"wide": {"url", "sha256", "type", "size", "w", "h", "auto": false, "veil": 0},
           "tall": {"url", "sha256", "type", "size", "w", "h", "auto": true, "from": "light.wide", "veil": 0}},
 "dark":  {"wide": {…, "auto": true, "from": "light.wide", "veil": 0.45},
           "tall": {…, "auto": true, "from": "light.wide", "veil": 0.45}},
 "fallback": {"url", "sha256", "type", "size", "w", "h"},
 "page": {"url": "https://belfry.<domain>/api/v1/backdrop/page/<sha>.html", "sha256", "type": "text/html", "size", "name": "valley-live.html"}}
```

`drawing` / `none` are just `{"kind": …}` (+ `by`, `at` once set). `fallback` only for video
and live; `page` only for live; for `live` the four forms are the fallback picture (what
phones, reduced motion and low power show). A stored backdrop missing a required part reads as
`{"kind": "drawing"}` (never half of one). `by` is a key: apps show the steward's name, never
the key (UI-30); "Uploaded 16 Dec by Sam Rivera" = `at` + `by`'s name.

### 2.4 Saving

1. The app uploads each file to the belfry's Blossom (the existing photo upload, BUD-02,
   `blossom.<domain>`; stewards are members: 25 MB a file).
2. `POST /api/v1/backdrop`, NIP-98 by a belfry steward, optional `client_id` (docs/retries.md):

```json
{"kind": "picture",
 "light": {"wide": {"sha256": "<hex>"}, "tall": null},
 "dark":  {"wide": null, "tall": {"sha256": "<hex>"}},
 "fallback": {"sha256": "<hex>"},
 "page": {"sha256": "<hex>", "name": "valley-live.html"},
 "client_id": "…"}
```

Send the whole state each time (absent or `null` = auto). `drawing` / `none` need nothing else.
The server fetches each file from its own Blossom, checks it and republishes the kind 0 with
the rest kept. Answer `200 {"ok": true, "backdrop": <as in §2.3>}`.

Errors (`{"error", "message"}`): `400 invalid` (kind, a file not `{"sha256"}`), `400
invalid_json`, `401` (signature), `403 not_admin`, `409 not_uploaded` (not on this belfry's
Blossom), `409 in_progress` (client_id), `422 missing` (no file; video/live without `fallback`;
live without `page`), `422 too_large`, `422 wrong_type`, `422 unsafe_svg`, `422 unsafe_page`,
`503 blossom`, `503 no_key`.

The older `POST /api/v1/branding {"background": "drawing"|"none"}` still works and sets the
backdrop's kind (files are dropped from the answer).

### 2.5 Safety

- **SVG** is refused, not rewritten, when it has `<script`, `<foreignObject`, `iframe` /
  `embed` / `object` / `audio` / `video`, `on…=` handlers, `javascript:`, `@import`, `url(…)` or
  `href` to anything but `#…` or `data:image/…`, or `<!ENTITY`. Apps draw it **only as a
  picture** (`<img>`, CSS background, the platform's image view), never inline in the page and
  never in a web view.
- **Live page**: the server keeps a copy (folder `backdrop/` next to the register; refetched
  from Blossom if missing) and serves it at the `page.url` with
  `Content-Security-Policy: sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline'
  data: blob:; style-src 'unsafe-inline' data: blob:; img-src data: blob:; media-src data: blob:;
  font-src data:; connect-src 'none'; frame-src 'none'; …; form-action 'none'; base-uri 'none';
  frame-ancestors https://chat.<domain> …`, `Access-Control-Allow-Origin: *`, immutable cache,
  and the same policy (without `sandbox` / `frame-ancestors`) inserted as a `<meta>` at the top
  of `<head>`. So: no network at all, an opaque origin even when opened on its own, nothing
  loaded from anywhere but the file itself (inline, `data:`, `blob:`). Pages with
  `http-equiv="refresh"` are refused.
- **The web chat** (the only client that runs a live page):
  - fetches `page.url` and puts the text in `<iframe sandbox="allow-scripts" srcdoc="…">`:
    never `allow-same-origin`, `allow-forms`, `allow-popups`, `allow-top-navigation`; the frame
    has `aria-hidden="true"`, `tabindex="-1"` and `pointer-events: none` (no click reaches it);
  - its own page policy keeps `frame-src` to `'self'` (no `https:`): a script that sends the
    frame to another address is then refused by the chat's own policy;
  - shows the fallback picture under reduced motion, low power, if the page never says
    `ready` within 5 s, or if it fails.
- **Phones (iPhone, Android) never run a live page**: they show the four forms (= the fallback
  picture). A video plays muted and looping, the still under reduced motion / low power.

### 2.6 What the live page receives (web only)

By `postMessage`, all objects with `"belfry": 1`:

- page → chat: `{"belfry": 1, "type": "ready"}` (the only message the chat accepts from it;
  everything else is ignored).
- chat → page: `{"belfry": 1, "type": "hello", "mode": "light"|"dark", "width", "height",
  "reduced_motion": false, "community": "<name>"}` after `ready`, then `{"type": "mode", …}` on a
  change, and per event:
  `{"belfry": 1, "type": "event", "kind": "message"|"reply"|"reaction"|"join"|"leave"|"event"|"rsvp",
  "channel": "<channel's display name>", "author": "<display name>", "at": <unix>}`.

Only **open channels** (not closed, not private, not DMs, not Notes, not e-mail threads), and
never the text of anything, an emoji, a key, an id or an address. The page can't post, act as
anyone or reach anything (§2.5).

### 2.7 What the apps draw with an own backdrop (client rule, all three)

With any kind other than `drawing` the chat draws **none** of Belfry's drawing: no pencil town,
no tower, no houses, **no network** (mesh, nodes, packets, rings, ties), **no lit windows**,
and **no members' faces on the town**. Only the community's backdrop (and, with `none`, a plain
background). Header and composer sit on frosted glass over it (boards `backdrop-phone*`).

### 2.8 Not done / unproven

- Not tried with a real upload to Blossom or a real Safari / Chrome; `frame-ancestors` vs the
  proxy's `X-Frame-Options: SAMEORIGIN` on belfry.<domain> only matters for `src=` frames,
  which is why the chat uses `srcdoc`.
- Video length is not checked by the server (no decoder): the app refuses over 30 s.
- A live page script that navigates its own frame is blocked by the chat's `frame-src`, not by
  the page's policy: that rule must hold in the chat's CSP.

## 3. The belfry's homepage in the chat (UI-88)

### 3.1 `GET /api/v1/belfry-home`

Anyone; NIP-98 (GET, no body) when signed in. Answer by audience (`audience`):

```json
{"audience": "visitor" | "member" | "steward",
 "name": "Riverside Commons", "description": "…", "logo": "https://…", "cover": "https://…",
 "domain": "demo.belfry.sh", "since": "2025-03",
 "links": {"chat": "https://chat.<domain>/", "apply": "https://chat.<domain>/apply",
           "events": "https://<domain>/events", "console": "https://belfry.<domain>/"},
 "stats": {"members": 128, "members_new_month": 5, "open_channels": 3, "events_month": 6,
           "active_month": 46, "groups": 12, "channels": 9},
 "updates": [{"channel": "general", "channel_name": "announcements", "at": 1765900000,
              "text": "≤ 280 characters…", "author": {"name": "Ana Silva", "picture": "https://…",
              "pubkey": "<hex, members only>"}, "id": "<event id, members only>"}],
 "most_active": [{"pubkey": "<hex>", "name": "Ana Silva", "picture": "https://…", "messages": 41}],
 "me": {"most_active": true}}
```

- **Visitor** (signed out, or a guest): name, description, logo, cover, since, `members`,
  `members_new_month`, `open_channels`, `events_month`, and `updates` from **public** places only:
  the announcements in `general` and in channels whose page is public now (webthreads.py). No
  keys, no ids. No `active_month`, `groups`, `channels`, `most_active`, `me`, `console`.
- **Member** (a member or a member's agent): also `active_month`, `groups` (`pod-…`, private
  groups not counted), `channels` (not `ev-`, `pod-`, `prop-`, `ws-`, `charter`, `joining`;
  private ones not counted), updates from every open channel, `most_active` (top 5) and `me`.
- **Steward** (belfry admin): the member's answer + `links.console`.

Sources (all existing): members = active non-guest, non-agent passes in the register (`since` =
the earliest one's month; `members_new_month` = first pass in the last 30 days); updates = the
admins' announcements (kind 9 + `["t","announcement"]` by the group's creator or its 39001,
followers.py), last 90 days, newest first, at most 10, deleted ones left out; `active_month` =
members who wrote (9, 1111), reacted (7) or were seen (30078 `seen:<channel>`) in open channels
in 30 days; `most_active` = most kinds 9 + 1111 in open channels in 30 days, members only, never
anyone who switched it off; `events_month` = public events starting this calendar month (UTC).
Names and pictures from kind 0 on the community relay ("Somebody" without a name).
Kept 2 minutes per audience. A relay that can't be read: `503 relay` (+ `Retry-After`).

Not in this answer, already there for the apps: the full groups and channels lists (39000 on
the groups relay, the chat has them), "Coming up" (`GET /api/v1/events?visibility=public` for
visitors; members' own calendar), the logo / name / description edit (`POST /api/v1/branding`;
the name is also `BELFRY_NAME` through the console's setup), Apply (`chat.<domain>/apply`).

### 3.2 Privacy switch: `GET` / `POST /api/v1/privacy`

NIP-98 by the member. `{"most_active": true|false}` (default true = may appear in "Most active
lately"); `POST` with `client_id` allowed. Stored on the person's contact in the register
(`belfry_hide_active`), next to the profile's visibility, because the server must read it.
Errors: `400 invalid`, `401`, `403 not_here` (no active pass). Shown in Me › Privacy.

### 3.3 Follow updates without an account: `POST /api/v1/follow`

`{"email": "…", "frequency": "asap"|"weekly"|"monthly"}` (default weekly) → `202 {"ok": true,
"state": "sent"}`, the same answer whether the address was new or already following (nothing to
learn from it). The same as the website's form (`/follow`, followers.py): a confirmation link by
mail, then the public announcements of `general`, Unfollow in every mail. CORS: the chat's own
origin (`chat.<domain>`) like every `/api/*`. Errors: `400 invalid_json`, `422 invalid_email`,
`429 rate_limited` (10 an hour per IP), `503 not_recorded`. No signature: it works signed out.
