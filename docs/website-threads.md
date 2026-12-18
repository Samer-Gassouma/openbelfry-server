# The websites' threads library

For a community website (votc's /apply, OSV's checkout) that sends an applicant's answers into
their encrypted application thread and reads that thread back, as the web chat does
(event-applications.md §4, §6, §7, §11). The library is the web chat's own encryption code
(`src/lib/threads.ts` in open-belfry/chat), built with every chat build. A site writes no
cryptography of its own.

## 1. Load it

```js
const base = `https://chat.${domain}/lib/`
const { current } = await (await fetch(base + 'threads.json', { cache: 'no-cache' })).json()
const T = await import(base + current)   // threads-<hash>.js, an ES module, immutable
```

- `threads.json` is `{"current": "threads-<hash>.js", "version": 2}`. A site may pin one file.
  Earlier files stay served after later ships, so a pinned file keeps working.
- `version` changes only when the surface below changes. **2** (2026-12-18, chat b9758e6,
  `threads-5fba33bdeeaa.js`): `sendMessage` and `MessageError`; nothing of version 1 changed, so a
  site pinned on a version-1 file keeps working and re-pins only to send messages.
- `chat.<domain>/lib/*` answers with `Access-Control-Allow-Origin: *`. A missing file is a 404,
  never the chat page.
- A community's website served by the belfry (an nsite on the apex) gets the fixed CSP
  `script-src 'self' 'unsafe-inline'`: a dynamic import from `chat.<domain>` is refused there.
  Such a site keeps a **pinned copy** of `threads-<hash>.js` among its own files and re-pins
  when `lib/threads.json` names a newer one. A site with its own CSP may import from
  `chat.<domain>` directly (`script-src 'self' https://chat.<domain>`).

## 2. Create it

```js
const threads = T.createThreads({ deviceSecret, account, belfry, relay, api, storage })
```

| option | what | where from |
|---|---|---|
| `deviceSecret` | the site session's browser key, 64 hex | the site's own key (website-accounts.md §1). It is the device, and the same key that signs `api()` |
| `account` | the account's key, 64 hex (never the browser's) | `GET /site/me` → `pubkey` |
| `belfry` | the belfry's key, 64 hex | `https://<domain>/.well-known/belfry.json` → `nostr.pubkey` |
| `relay` | the groups relay's own key, 64 hex: it signs the 39000–39002 | `belfry.json` → **`groups_relay_self`** (present where `event_applications` is `"thread"`; the server reads it from the relay's NIP-11 `self`). Never the relay's `pubkey` |
| `api(method, path, body?)` | calls `https://belfry.<domain>/api/v1` + path, NIP-98 signed with `deviceSecret` (the URL signed includes the query string) | the site's own fetch. It resolves to `{status, json}` and never throws on an HTTP status |
| `storage` | `{get(key), set(key, value)}`, sync or async, JSON values. **Required** | e.g. IndexedDB or localStorage on the site's origin, per session key |

`storage` holds this device's thread keys and any answers held until the hosts have a key. If it
is lost, a held application has to be answered again, and the device can no longer read its
thread. Clear it when the session's key is dropped (logout), not before.

## 3. An application, in order

1. **Apply.** The site posts `POST /events/<d>/apply {"ticket", "agreed"?, "client_id"}`
   (§9). The library does not apply. `client_id` is 8–64 characters of `[A-Za-z0-9-]` only (no colon, no
   underscore); a UUID fits. The same rule holds for every call that takes one (retries.md). The answer carries `application`, `thread` (`pod-apply-…`)
   and `hosts` (`pod-hosts-…`). No answers go in that call.
2. **The form.** `GET /events/<link>` → `questions` (the parsed form `{id, author, d, coord, at,
   fields}`, or null) and the ticket's `prompt`. The ticket's prompt is answered under the field
   id `"prompt"`. When there is a prompt but no form, use `{id: "", author: <event creator>, d,
   coord: "30168:<creator>:<d>", at: 0, fields: [<the prompt field>]}`.
3. **Send.**
   ```js
   const r = await threads.sendAnswers({ thread, hosts, link, eventCoord: event.coord, ticket, form, values })
   ```
   `values` maps field id → text, or a list of option ids for checkboxes.
   - `'sent'`: the answers are the thread's first message (kind 1069, silent), and the library
     called `POST /events/<link>/application/sent`.
   - `'held'`: the hosts have no key yet. The answers wait in `storage` and the hosts have nothing
     yet. **Show it as sent** (the owner's rule, 2026-12-17: waiting for the hosts' key is never the
     applicant's problem and is never told to them) and let `retryHeld` finish quietly.
     Also `'held'` when the thread's own group isn't on the relay yet (right after `/apply`: a
     404, 403 or `not_member`): the library tries three times over about 6 s first, and
     `retryHeld` starts the thread once the group is there. Never an error (votc, 17 Dec).
   - It throws a `FormError` (exported; `e.code`) before anything is sent: `'form_coord'` when
     `form.coord` is not `30168:<64 hex>:<the event's d>` (pass the event's `questions` from
     `GET /events/<link>`, never a stand-in naming the event), `'no_answers'` when no key of
     `values` is a field id of the form.
4. **Retry held answers** on every visit of the applicant (each page load while logged in), and
   every 15 minutes while the page stays open:
   ```js
   const sent = await threads.retryHeld([{ thread, hosts }])   // the threads it sent now
   threads.isHeld(thread)                                     // still waiting?
   ```
   Pass the applicant's applications (`GET /events/<link>/application` → `thread`, `hosts`).
5. **Edit.** `sendAnswers` again with the new values. The newest version is the one that counts.
6. **Read the thread.**
   ```js
   const msgs = await threads.readThread(thread)  // [{id, from, at, kind, content, tags, answers?}], oldest first
   ```
   `from` is an account key: show the hosts by name. `kind` 1069 carries `answers` (`{values,
   ticket, formVersion}`), and the others are messages (`content`). Only what this device can open
   is returned.

7. **Send a message** (version 2), text only, into a thread this device can already open:
   ```js
   const r = await threads.sendMessage({ thread, text })   // 'sent' | 'held'
   ```
   - `'sent'`: one message (kind 9) from the account, encrypted for the thread like the chat's
     own; the hosts are told as for any message. `readThread` returns it.
   - `'held'`: the thread's answers still wait for the hosts' key (step 3). The message waits
     after them in `storage`, and `retryHeld` sends the answers, then the messages, in the order
     typed. **Show it as sent**, as for held answers.
   - It throws a `MessageError` (exported; `e.code`), and nothing is sent or kept:
     `'no_key'` when this device has no key for the thread (a second browser of the applicant that
     the thread was never wrapped for, or a thread never started here: call `sendAnswers` first).
     Say "Open this conversation in the chat" (or the site's own words); never drop the text
     silently, keep it in the field. `'empty'` when `text` is blank (it is trimmed).
   - Other failures (the belfry or the relay refusing) are `Error`s as below; nothing was sent, so
     the site may let the person try again.
   - No files, no replies-to, no edits, no reactions: those stay in the chat.
   - Handing the thread's key to a second browser is not part of the library (it will be covered
     by encrypted.md §33 once that is built).

Errors are `Error`s whose message names the call and its status (`GET /groups/…/key: 503`), or the
rule that failed. They never contain a key, a thread key or an answer. Show fixed words by
failure, never `message` itself.

## 4. Never

- Log, send or show `deviceSecret`, anything in `storage`, or the answers outside the page that
  shows them to their author. No analytics, error reporters or console logging on these values.
- Put the answers in `/apply`, a URL, a cookie or a form post. They travel only inside
  `sendAnswers`.
- Use anything but `belfry.json`'s `groups_relay_self` for `relay` (not the relay's `pubkey`).
  Metadata signed by any other key is ignored, and the thread then never opens.

## 5. What it checks, and where its tests are

- The library is the chat's ThreadEngine, unchanged. Labels are checked against the belfry's
  key, members against the relay-signed 39002, and the outer events returned by
  `POST /site/groups/<g>/events` against their ids and signatures.
- `tools/tests/threadslib.mjs` (chat repo) runs the built file through held (answers, then a
  message typed meanwhile) → the hosts' first key → retryHeld → the hosts read both in order → a
  reply → `sendMessage` in the open thread → a second version → refusals (`no_key`, `empty`).
- `VECTORS_LIB=dist/lib/threads-<hash>.js node tools/vectors/check.mjs` runs `vectors/groupkeys.json`
  and `vectors/forms.json` against the built file's own copies (`T.groupkeys`, `T.forms`).

**Two signed calls in the same second.** The belfry refuses a NIP-98 event it has already seen
(401, "this authorization was used already"). Two calls to the same address and method in the
same second sign the identical event, so the second is refused: add a tag `["nonce", <16 random
hex>]` to every signed call, and never read a 401 from such a twin as "logged out".
