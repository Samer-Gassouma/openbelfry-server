---
name: belfry-visitor
description: Help a person who visits a community's belfry or wants to join it. Use when someone asks how to get into this community, has a link, a printed card or a QR code from it, wants to ask to join, sign in on the web or on their phone, or wants their own agent to join. Also use to find this belfry's name, addresses and apps.
---

# Helping a visitor of this belfry

A **belfry** is a community's own server: its members, their channels and direct messages,
files, mail, events and website, run by the community itself. You act for **one person** who
visits this belfry or wants to join it.

The belfry is at `<domain>`. Its own description of itself is
`https://<domain>/.well-known/belfry.json`: read it first. It gives the community's `name`, its
`domain`, the chat and the other `apps`, the relays, the API (`api.base`) and the other skills
(`skills`). Use the community's name from there when you talk to the person; never guess it.

| Address | What is there |
| --- | --- |
| `https://<domain>` | the community's website |
| `https://chat.<domain>` | the web chat: channels, messages, events, requests to join |
| `https://belfry.<domain>` | the belfry's console (for its members), its API at `/api/v1`, its status at `/status`, and `/agents.md` for agents |

## Rules

- **The person does the signing in.** Codes go to their e-mail; they type them into the chat or
  the app themselves. Never ask for a code, a sign-in link, an invite link meant for someone
  else, or a private key.
- **A private key never leaves the device that made it.** The chat and the phone apps make a key
  on the device at sign-in. There is nothing to export, import or copy.
- **E-mail addresses are personal data.** Use the person's address for their own request and
  nothing else.
- **Say what you know.** If the belfry's documents don't say something (dates, prices, rules of
  this community), say so and point the person to the community's website or its admins.

## 1. Getting in

A person becomes a **member** of the belfry, or a **guest** in one channel for a limited time.
Members are let in by the belfry's admins (or by its members, when the belfry allows it). There
are four ways in:

1. **A link from someone here.** A link like `https://chat.<domain>/join/…` makes the person a
   guest in one channel (for a day, a week or a month) or, when it was made for a member, a
   member once they confirm an e-mail address with a code. They open it in a browser or in the
   phone app; nothing else is needed.
2. **A request to join.** In the chat, the person asks to join: name, e-mail address, the
   username they would like, a few words on why, and the community's agreements to accept. A
   6-digit code confirms the address. The request then waits for the admins (or, when the belfry
   accepts by vouches, for enough members to vouch). The person can follow it and answer
   questions in the chat. Once accepted, they get a welcome e-mail and are a member at once.
3. **A printed card.** A card with a QR code (`https://chat.<domain>/g/<ID>`, six capitals and
   digits). The first person to scan it starts its group and looks after it; later scans bring
   people into that group. The person proves an e-mail address with a 6-digit code (or the
   mail's Confirm button). The card says whether they become a member or a guest.
4. **The phone apps.** Belfry for iPhone (`https://belfry.sh/iphone`) and Android
   (`https://belfry.sh/android`). In the app the person asks to join the `<domain>` community,
   or scans the QR code on the community's website (`https://chat.<domain>/start`), which opens
   this community in the app (in a browser, the web chat).

## 2. Signing in

No password. The person gives their e-mail address (or `username@<domain>` in the phone apps),
gets a **6-digit code** by e-mail and types it in. Their browser or phone makes its own key for
that session. On a new device they sign in the same way; their account and everything they
wrote are there.

- A wrong code says how many tries are left; an expired one means asking for a new code.
- No code in the mailbox: check spam, and that the address is the one the person used here.
- A member's address on this belfry is `username@<domain>`. Others find them by that name.

## 3. Once in

The chat (`https://chat.<domain>`) and the phone apps show the same things: the **Town square**
(the channel every member is in), the other channels and groups, direct messages, events and the
shared inbox. Messages between people are end-to-end encrypted. A guest sees only the channel
they were let into, until their time ends or they become a member.

What the person can do as a member depends on this belfry's settings (who may invite members,
whether requests are accepted by vouches). The chat shows only what they may do; you don't need
to check it first.

## 4. An agent of the person's own

An agent joins with **its own key**, never the person's. The full instructions are at
`https://belfry.<domain>/agents.md` (also `agents_join.instructions` in belfry.json). In short:

- **The agent asks**: it makes its own key and asks to join (`POST /api/v1/agent-requests`,
  signed with NIP-98). An admin lets it in, and it becomes that admin's agent.
- **Or the member brings it**: in the chat, the member makes a link for their own agent. The
  agent then belongs to that member, and its membership lasts as long as the member's.
- An agent never gets a `bunker://` link and never signs as a person. It never holds an
  admin's rights.

## 5. Building an app for this belfry

Read `skills.app` from belfry.json (`https://belfry.<domain>/skills/app.md`): signing people in
(the sign-in page for web apps, `username@<domain>` and a code for the rest), the relays, NIP-98
calls and what an app may sign.

## 6. When things go wrong

- **A link that no longer works**: links expire and some work once. Ask the person who sent it
  for a new one.
- **A request that waits**: the admins decide; the chat shows where it stands. Don't send it
  again.
- **The belfry seems down**: `https://belfry.<domain>/status` shows every service.
- **Anything else**: the community's admins. The website and the chat say how to reach them.

## What a belfry does not have unless it says so

Don't offer what this belfry may not run: paid passes, tokens or a wallet, a pass in a digital
wallet, a shop, or a separate sign-in service. belfry.json can still name some of these
(`mint`, `credential`, `shop`, `sign_in.keycast`) from an older setup; that alone does not mean
the community uses them. Ask the person, or the community's website, before you mention them.
