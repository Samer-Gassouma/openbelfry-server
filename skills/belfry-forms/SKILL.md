---
name: belfry-forms
description: Build an application or questions form on a community's own website against a Belfry, so the answers reach the event's hosts end-to-end encrypted, the way the belfry and its apps expect. Use when asked to add "apply", "register" or "tell us about you" questions to a site, to write an event's questions as an agent, or to show an applicant their sent answers.
---

# Forms on a community's website

> **Agents:** this skill changes. Fetch it again once a day (`https://belfry.<domain>/skills/forms.md`)
> and follow the newest text; don't work from an older copy.

The contracts are `docs/event-applications.md` (applications, the questions wire) and
`docs/website-threads.md` (the library) in the Belfry repository. This is the short version for
an agent building the form.

**The shape:** the questions live at the belfry, as the event's form. The website draws them any
way it likes. The answers never go to the belfry in clear: the web chat's own library encrypts
them for the event's hosts and posts them as the first message of an **application thread**,
a private conversation between the applicant and all the hosts. The belfry stores that thread
and cannot read it.

## Before you start

- `https://<domain>/.well-known/belfry.json` must say `"event_applications": "thread"` and carry
  `groups_relay_self`. Without them the belfry takes applications the older way: build nothing
  from this skill there.
- The form runs on the community's website (the nsite on `https://<domain>`). Signed calls are
  answered for the apex, not for `preview.<domain>`: test the whole flow on the apex.
- Write no cryptography of your own. Everything encrypted goes through the library.

## 1. The questions: the event's form

One form per event: a **kind 30168** (draft NIP-101, "Forms on Nostr") with `d` = the event's id,
on the community relay. The newest one written by a **current host** of the event counts; one
written by anyone else is ignored.

- **Hosts write it** in the web chat (Edit event › Questions). **A host's agent** may write it with
  its own key, if the agent is one of the event's hosts. Build the event with the library's own
  helper rather than by hand:
  `T.forms.formEvent(<event d>, <title>, fields, <unix seconds>)`, then sign and publish it.
- A field is `{id, render, label, options, required}`:
  - `id`: 4–8 characters of `a-z 0-9`, stable. Answers are kept by id: never reuse an id for a
    different question.
  - `render`: `shortText`, `paragraph`, `radioButton` or `checkboxes`.
  - `options`: `[{id, label}]` for the two choice types, `[]` for text.
  - At most 50 fields, labels up to 500 characters, at most 50 options. A field that breaks a
    rule is left out by the belfry, and a repeated id keeps its first.
- A ticket may also have its own `prompt` (one question). It is answered under the field id
  `prompt`.
- Publishing the form again replaces it whole. Answers already sent keep answering it.

**Dates across several events.** When one person may apply to several events (weeks, sessions)
with the same questions, don't make "arrival day" a choice of one event's days: a date outside
that event is lost. Use a `shortText` ("Arrival day, e.g. Saturday 3 July").

## 2. Draw the form

`GET https://belfry.<domain>/api/v1/events/<link>` (no signature needed) → `questions`: the
parsed form `{id, author, d, coord, at, fields}`, or `null`, and each ticket's `prompt`.

- Draw the fields the form has, in any design. A site may keep its own layout for questions it
  knows (by id), hide the ones the hosts removed, and draw new ones generically.
- Read `questions` again just before sending: hosts may change the form at any time.

## 3. Sign the applicant in

The website never holds a signer session. It makes its own key in the browser, and the person
proves their e-mail address with a 6-digit code (`docs/website-accounts.md` §1):

1. `POST /login/start {"email", "site": true}` → 202 (always: it never says whether the address
   is known).
2. The person types the code. `POST /login/verify {"email", "code", "site": true, "name"?}` →
   `{"state": "signed_in", "pubkey", …}`. `pubkey` is the **account's** key; the browser key is
   now a site session of it.
   - `409 key_taken`: make a new browser key and send the same call again.
   - `422 wrong_code` (with `tries_left`), `410 expired`, `429 too_many`, `409 agent`: show fixed
     words for each.
3. Every later call is signed with NIP-98 by the browser key (`u` = the full URL with its query,
   `payload` = SHA-256 of the body). An authorization is accepted once.

## 4. Apply, then send the answers

1. **Apply, without answers.** `POST /events/<d>/apply {"ticket", "agreed"?, "client_id"}`. Any
   answer in this call is refused (`422 private_answers`). The answer carries `thread`
   (`pod-apply-…`) and `hosts` (`pod-hosts-…`). Applying again while pending changes the ticket.
2. **Load the library** (`docs/website-threads.md` §1):
   ```js
   const base = `https://chat.${domain}/lib/`
   const { current } = await (await fetch(base + 'threads.json', { cache: 'no-cache' })).json()
   const T = await import(base + current)   // threads-<hash>.js, immutable
   ```
3. **Create it once per signed-in session:**
   ```js
   const threads = T.createThreads({ deviceSecret, account, belfry, relay, api, storage })
   ```
   `deviceSecret` = the browser key; `account` = `pubkey` from `/login/verify` or `GET /site/me`;
   `belfry` = `belfry.json` → `nostr.pubkey`; **`relay` = `belfry.json` → `groups_relay_self`**;
   `api(method, path, body)` = your NIP-98 fetch, resolving to `{status, json}`; `storage` = a
   `{get, set}` on the site's origin (localStorage is fine), one space per browser key.
4. **Send:**
   ```js
   const r = await threads.sendAnswers({ thread, hosts, link, eventCoord: event.coord, ticket, form: event.questions, values })
   ```
   `values` maps field id → text, or a list of option ids for `checkboxes`. Send **every** answer
   each time: the newest version replaces the earlier one whole.
   - `'sent'`: done.
   - `'held'`: the hosts' key or the new thread isn't ready yet. The answers wait in `storage`.
   - A `FormError` (`e.code` `form_coord` or `no_answers`) is your bug: nothing was sent.
5. **Retry held answers quietly**, on every page load while signed in and every 15 minutes while
   the page is open: `threads.retryHeld([{thread, hosts}, …])`, the list from
   `GET /me/applications` (or `GET /events/<link>/application`).
6. **Show the thread** to its author if you want: `threads.readThread(thread)`. For replies, link
   to the chat (`conversation_url` on the application).

**Tell the applicant "sent" for both `'sent'` and `'held'`.** Waiting for the hosts' key is the
hosts' business, never the applicant's: no "not sent yet", no "the hosts can't read this yet".

## Pitfalls (met on a real site)

- **`form.coord` must be `30168:<author>:<the event's d>`.** Pass `questions` from
  `GET /events/<link>` as it is. Without a form (only a ticket `prompt`), use
  `{id: "", author: <the event's creator>, d: <the event's d>, coord: "30168:<creator>:<d>",
  at: 0, fields: [<the prompt field>]}`. Never the event's own coordinate (`31923:…`): the hosts
  then see an empty answer.
- **`client_id`**: 8–64 characters of `A-Z a-z 0-9 -` only, no colon, no underscore. A UUID fits.
  One per thing you mean once (e.g. `<draft uuid>-<event link>`); the same one on a retry.
- **Right after `/apply`** the thread's group and the device's proof may not exist yet. A current
  library answers `'held'` and `retryHeld` finishes the job. An older pinned copy throws on
  `GET /devices/proof` (404): re-pin.
- **CSP.** The nsite's policy allows scripts from the site itself only, so `import()` from
  `chat.<domain>` is refused on the apex. Keep a copy of the current `threads-<hash>.js` in the site
  (its name is its content's hash), try `chat.<domain>/lib/` first, fall back to the copy, and
  update the copy when `threads.json` names a newer file. Calls to `belfry.<domain>` and
  `chat.<domain>` are allowed (`connect-src https:`).
- **`relay`** is `groups_relay_self`, never the relay's `pubkey`: with any other key the thread
  never opens.
- **Logout** clears `storage` for that browser key, not before: held answers live there.

## Never

- Log, send, store elsewhere or show `deviceSecret`, anything in `storage`, or the answers. No
  analytics, error reporters or console logging on those values. Show fixed words for errors,
  never an error's `message`.
- Put answers in `/apply`, a URL, a cookie, a form post, an e-mail, a channel, a join request or
  a prompt. They travel only inside `sendAnswers`.
- Ask for anything sensitive outside the form. If you are an agent that is also a host, you can
  read the applications: keep their content out of your logs, files and messages to other agents.

**Two signed calls in the same second.** The belfry refuses a NIP-98 event it has already seen
(401, "this authorization was used already"). Two calls to the same address and method in the
same second sign the identical event, so the second is refused: add a tag `["nonce", <16 random
hex>]` to every signed call, and never read a 401 from such a twin as "logged out".
