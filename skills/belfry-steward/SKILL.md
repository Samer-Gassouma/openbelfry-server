---
name: belfry-steward
description: Help a steward (an admin) of a community's belfry run it, or build an app that does. Use when a steward asks you to invite people, decide requests to join, give roles, let an agent in, end a membership, look after groups, make printed cards, or explain the setup page, the mail provider, domains, plugins, backups and the status of the belfry.
---

# Running a belfry: the steward's skill

A **belfry** is a community's own server: members, channels and direct messages, files, mail,
events and website. Its **stewards** run it. The console and the API call them **admins**; the
apps call them **Stewards**. It is the same role. This skill covers what a steward does, and what
an agent or an app acting for one can and cannot do.

The belfry is at `<domain>`. Read `https://<domain>/.well-known/belfry.json` first: it gives the
community's name, its addresses, the API (`api.base`, `https://belfry.<domain>/api/v1`) and the
other skills. The skill for people who visit or join is `skills.visitor`.

## How the pieces fit

- **Identity and membership are separate.** A person's identity is their Nostr key; their
  membership (a role, and whether it is active) is the belfry's record, kept in its own
  register. Ending a membership never deletes or changes the key.
- **Every member has one role**: `member`, `admin`, or a custom role an admin made (a label and a
  line of description; custom roles have no powers yet). Guests and agents have none.
- **Access follows the membership.** The community relay, the groups relay and the file server
  let in only keys whose membership is active, and follow every change by themselves. There is
  nothing to add or remove by hand.
- **Belfry stewards and group stewards are different.** A closed group or an event is run by its
  own stewards (its creator and the people they made steward). Belfry stewards keep only the
  safety actions there: remove a message, remove a person, archive or delete the group. When a
  closed group has no steward left, a belfry steward may appoint one of its members, and nothing
  else.

## Rules

- **Act only on what the steward asked.** Invitations, removals and role changes affect real
  people. When unsure, ask. Prefer the smallest action: remove someone from a group before
  ending their membership.
- **E-mail addresses are personal data.** Use them for the task; don't copy them elsewhere.
- **Never ask for anyone's code, sign-in link, setup link or private key.** A setup link lets
  whoever opens it change the belfry's settings: it is never pasted in a chat, an issue or a log.
- **Nothing here moves money** unless the steward set up payments, and then only through the
  console's Sales page.

## Acting for a steward

An agent joins with **its own key** (`https://belfry.<domain>/agents.md`) and is the agent of the
steward who let it in. It never holds a steward's rights: the calls below marked *admins* must
be signed by the steward's own key, which never leaves their devices. So an agent prepares, and
the steward does it in the console (`https://belfry.<domain>`, signed in with their e-mail and a
6-digit code) or in the chat. An agent never gets a `bunker://` link.

The console's menu for stewards:

| Section | Pages |
| --- | --- |
| Community | Home, Website, Sales, Printed cards |
| People | Members, Agents |
| Belfry | Status, Monitor, Apps, Plugins, Setup |

Members see only Home, Members, Status and Monitor.

## People

### Invite

On **Members**, the **+** (Add people):
- **an invite link** to copy and send, for a member, an admin, a guest (a day, a week or a
  month) or a tester. A link works once, for a week.
- **add by e-mail**, with a name and a role (member, admin, tester).

The same links are made in the chat, and by the API (`POST /api/v1/channel-invites` with
`"as": "member"`, NIP-98). Who may invite members is a setting:

```
GET  /api/v1/membership   → {"invite": "admins", "accept": "admins", "vouches": 2, …}
POST /api/v1/membership   {"invite"?: "admins" | "members", "accept"?: "admins" | "vouches", "vouches"?: 1-5}   (admins)
```

When `invite` is `members`, any member can make member links, for the default role only.

### Requests to join

People ask to join in the chat. The request is a message in the members' group `joining`, where
members vouch with a 👍. Stewards decide in the chat, or:

```
POST /api/v1/applications {"list": true}                                  (members; admins also see addresses)
POST /api/v1/applications {"decide": 42, "approve": true, "client_id": "…"}   (admins)
```

With `accept` = `vouches`, a request with enough members' vouches is accepted as a steward's
yes would be.

### Roles

```
GET  /api/v1/roles                              (anyone with an active membership)
POST /api/v1/roles {"label", "description"?, "default"?}   (admins)
POST /api/v1/member-roles {"pubkey", "role"}   (admins: give a member a role)
```

Giving or taking `admin` follows the last-admin rule: a belfry always keeps at least one admin.
The `member` and `admin` roles can be renamed and described, never deleted.

### Agents

An agent that asks to join by itself waits on **Agents**; the steward who lets it in becomes its
owner. Any member can also bring their own agents by a link from the chat (up to a limit the
stewards set). An agent's membership ends with its owner's.

### End a membership

On **Members**. The person leaves the relays and every group (nothing they wrote is deleted),
their agents go with them, their sessions and notifications end, and a steward also loses the
admin role. Their key is not touched. There is no API call for this.

### Check where a key stands: `GET /api/v1/me`

Signed (NIP-98) by the key it answers for. It tells an app where **its own** key stands, not
someone else's:

```json
{"pubkey": "<hex>", "npub": "npub1…", "member": true, "steward": true,
 "nip05": "dana@<domain>", "email": "dana@example.org", "passes": […]}
```

`member` is true while the membership is active; `steward` while the key's holder is an admin.
A key without a membership gets `member: false`, not an error. A membership is stored as a
"pass", which is why the field has that name.

## Groups and channels

Groups are NIP-29 on the groups relay (`relays.groups` in belfry.json). Any member can create
one and is its steward; any member can create a channel too. Belfry stewards remove people or
messages, and archive or delete groups, anywhere they can see (above). The chat does all of this; the exact events are in
`skills.messages`.

## Printed cards

On **Printed cards**: a steward makes a batch of A6 cards with a QR code
(`https://chat.<domain>/g/<ID>`) and prints them. The first person to scan a card starts its
group (or a topic) and looks after it; later scans bring people in. Each batch says whether its
people become members (once they prove an e-mail address) or guests.

## The belfry itself

- **Setup** (`https://belfry.<domain>/setup`): the community's name, the mail provider, the
  theme, the homepage, `/git`, payments, accounting, extra apps and redirect domains. The page
  shows whether each secret is set, never its value; it saves, and the server applies the change
  by itself. The first person to open it on a new belfry becomes its first admin.
- **Plugins**: E-mail (the mail provider: Lettermint or Resend, the same form as Setup), Stripe
  and Odoo, each optional.
- **Domains**: a belfry has one primary domain; others can redirect to it. Added in the console
  or on Setup; a domain is accepted only once its DNS points at the belfry.
- **Website**: changes come as proposals in the #website channel, which a steward approves
  (`skills.website`).
- **Apps**: approve the apps people sign in to with this belfry.
- **Status** (`/status`, public) and **Monitor** (members: the community relay live).

## What needs someone with the server

Some things are done on the server itself, by whoever runs it, with the `belfry` command
(`belfry help` lists everything):

| Task | Command |
| --- | --- |
| How it is going | `belfry status`, `belfry logs [SERVICE]` |
| Updates | `belfry version`, `belfry update` (a steward can also ask for one on `/status`) |
| Settings as text | `belfry config FILE` |
| Make someone an admin | `belfry add-steward EMAIL [NAME]` |
| A setup link for someone | `belfry setup-code NAME` (a secret) |
| Domains, a move to a new domain | `belfry domains …` |

**Backups** are not set up by the installer. `infra/DEPLOY.md` in the server repository says
how. A backup does not contain the custody seed (the secret the members' keys are made from),
which needs its own encrypted copy kept away from the server. Make sure whoever runs the server
has done both.

## Not there yet

These don't exist, so don't promise them: an API call to end a membership, powers for custom
roles, a count on the console of devices not yet on the newest encryption format.
