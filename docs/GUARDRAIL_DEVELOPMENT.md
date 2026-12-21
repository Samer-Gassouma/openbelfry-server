# Guardrail bridge — development guide

The guardrail bridge lives in `services/onboarding/belfry_onboarding/guardrails.py` and is
mounted by `app.py` (`guardrails.register(app)`). It gives AI agents a Belfry-native identity
and policy layer with no separate login and no MCP: it reuses the belfry's existing sessions,
NIP-98 signed requests, register and agent passes.

Related files:

- `services/onboarding/belfry_onboarding/guardrails.py` — routes, auth, policy kernel, store.
- `services/onboarding/belfry_onboarding/clientip.py` — client address behind trusted proxies.
- `services/onboarding/belfry_onboarding/settings.py` — `Settings` (env loading).
- `services/onboarding/belfry_onboarding/register.py` — SQLite register for `REGISTER=belfry`.
- `services/onboarding/belfry_onboarding/stewards.py` — admin lookup / own-signer mode.
- `services/onboarding/belfry_onboarding/passkeys.py` — passkey endpoints (own register only).
- `infra/proxy/Caddyfile` — proxy, client IP, rate limits.
- `infra/docker-compose.yml`, `infra/.env.example`, `infra/DEPLOY.md`.

## Architecture and end-to-end data flow

```
browser (console / passkey session)  ─┐
NIP-98 signed client / agent key     ─┼─▶ Caddy (TLS, per-IP limits, CF-Connecting-IP
loopback dev header (dev only)       ─┘      -> X-Forwarded-For {client_ip})
                                                  │
                                                  ▼
                                           onboarding :8100
                                           ├─ /api/v1/guardrail/*
                                           ├─ /api/guardrail/*  (same router)
                                           ├─ identity: cookie / NIP-98 / dev header
                                           ├─ register: Odoo or SQLite (REGISTER)
                                           └─ guardrail.sqlite (policies, agents, JIT,
                                              handoffs, audit)
                                                  ▲
                                                  │ NIP-98 / owner-check Bearer
                                           local guardd :8300 (GUARDD_URL,
                                           reported by GET /status)
```

### Identity and register

- **Humans** authenticate as one of:
  - console session cookie (`console.COOKIE`),
  - pass-page session cookie (`mypass.SESSION_COOKIE`, signed with the pass-page secrets),
  - NIP-98 `Authorization: Nostr <event>` (kind 27235) whose pubkey holds an active member
    pass or admin rights,
  - in local development only: `X-Belfry-Dev-Member` when `GUARDRAIL_DEV_MODE=1` and the TCP
    peer is loopback (`127.0.0.1`, `::1`, `::ffff:127.0.0.1`, `localhost`).
- **Agents** authenticate with NIP-98. A key is treated as an agent if it appears in the
  guardrail store or holds a `belfry.pass` of tier `agent` in the Belfry register. Agents are
  belfry passes owned by a member (`agent_owner`). When the agent pass is revoked/inactive or
  the owning member's active member pass disappears, `identity_for` denies all checks
  (`identity.revoked`, `identity.inactive`, `identity.owner_revoked`).
- **Register abstraction.** Every guardrail lookup goes through `svc.odoo`, the same
  `OdooApi` facade the rest of onboarding uses:
  - `REGISTER=odoo` (or empty with `ODOO_API_KEY` set): real `OdooClient` against the
    `belfry_pass` add-on.
  - `REGISTER=belfry`: `Register` (SQLite at `REGISTER_PATH`, default
    `/data/register/register.sqlite`), which implements the subset of Odoo RPC onboarding
    calls (`res.partner`, `belfry.pass`, `agent_owner`, …).
  The guardrail code therefore works with both registers without an Odoo module change
  (`GET /owners/{pubkey}` in particular is documented in `infra/DEPLOY.md` as working with both).
- **Admins/stewards.** `_is_admin` checks, in order: admin pubkeys (`apps.admin_pubkeys`),
  admin e-mails (`console.admin_emails`), `res.partner.belfry_steward`, and
  `stewards.is_steward`. With Authentik (`SIGNER=keycast`) stewards are the Authentik group
  `belfry-stewards` (`STEWARD_GROUP`); with `SIGNER=belfry` (`stewards.own_mode`) admins live
  in the register as `res.partner.belfry_steward`, and `NoAuthentik` is wired in so no code
  accidentally calls Authentik.
- **Authentik / Keycast.** The guardrail bridge never calls Authentik or Keycast directly. On
  a `SIGNER=keycast` belfry, Authentik supplies the steward group and login; Keycast holds the
  keys and its OIDC scope mapping reads the Authentik attributes `odoo_partner_id` and
  `belfry_member_number` (see the backfill CLI below). Identity for the guardrail is the
  pubkey stored on `belfry.pass.keycast_pubkey`.

### State

- `guardrail.sqlite` sits next to the register by default:
  - `GUARDRAIL_DB` env var overrides the path.
  - Otherwise `Path(register_path).with_name("guardrail.sqlite")`, falling back to a temp file
    (`belfry-guardrail-<digest>.sqlite`) if that directory is not writable.
- Tables: `guardrail_agents`, `guardrail_policies`, `guardrail_jit`, `guardrail_handoffs`,
  `guardrail_audit` (append-only). WAL mode, `busy_timeout=5000`. Stores are cached per path
  in-process (`_stores`).
- Default policies are seeded on first open for roles `frontend_agent`, `backend_agent`,
  `security_reviewer`, `orchestrator`; human policies for `steward`, `member`, `guest` are
  defined in code (`HUMAN_POLICIES`).

### Caddy, hosted chat and cross-origin calls

- Caddy terminates TLS and proxies `pass.`, `belfry.`, `chat.`, etc. to `onboarding:8100`
  (`infra/proxy/Caddyfile`). `onboarding_site` denies `/admin/*`, `/hooks/odoo/*`,
  `/hooks/keycast/*`, `/issuer-shim/*`, `/internal/*`, `/docs`, `/openapi.json`, `/redoc`,
  `/blossom/auth`, `/apps-home` publicly, and applies per-IP rate limits including
  `/api/* 300 1m`.
- The hosted chat at `https://chat.valleyofthecommons.com` calls the JSON APIs cross-origin.
  Its origin must be listed in `API_CORS_ORIGINS` (see below). The generic `/api/*` CORS path
  is NIP-98 / invite-token only, no cookies (`settings.py` comment on `api_cors_origins`).
- The guardrail router has its own CORS middleware, active only for paths under
  `/api/v1/guardrail/` or `/api/guardrail/`:
  - Allowed origins = `http://127.0.0.1:5173` and `http://localhost:5173` (Vite dev),
    plus comma-separated entries in `GUARDRAIL_ALLOWED_ORIGINS`, plus comma-separated entries in
    `Settings.api_cors_origins` (`API_CORS_ORIGINS`).
  - Preflight `OPTIONS` returns `204` for an allowed origin, `403` otherwise.
  - Allowed headers: `Authorization, Content-Type, X-Belfry-Dev-Member, X-Thread-Key`;
    credentials are allowed for listed origins; responses carry `Vary: Origin`;
    `Cache-Control: no-store`.

### Local development with guardd

- The bridge does not start a guardd process. `guardd` is the local AgentGuard daemon that
  calls the bridge (typically on `http://127.0.0.1:8300`); the bridge reports its configured
  URL and reachability in `GET /status` under `guardd` (`GUARDD_URL`, default
  `http://127.0.0.1:8300`). Note: `reachable` is currently reported as `true` without an
  active probe — do not treat it as a health check.
- Local loopback setup uses port 8100 for onboarding, 5173 for the Vite chat, 8300 for guardd.
  For local testing without real NIP-98 keys, set `GUARDRAIL_DEV_MODE=1` and send
  `X-Belfry-Dev-Member: dev@belfry.test` from loopback only. The header is ignored outside dev
  mode and refused from non-loopback peers.

## HTTP endpoints

Both prefixes are mounted to the same router:

- `/api/v1/guardrail`
- `/api/guardrail`

Errors use `{"error": "<code>", "detail": "<text>"}` with `Cache-Control: no-store`. Missing
auth → `401 unauthorized`; authenticated but wrong role → `403` (`not_member`, `not_admin`,
`not_human`); malformed JSON → `400 invalid_json`; body > 256 KB → `413 payload_too_large`.

Authentication (`_authenticate`):

1. `Authorization` header → NIP-98 verification. URL matching accepts the service's
   `PUBLIC_URL`, `SITE_URL`, `CONSOLE_URL`, request base URL and `Host` header, under either
   prefix. Body-bearing calls require the `payload` tag to equal SHA-256 of the raw body.
   State-changing guardrail calls check an in-memory replay cache (120 s TTL, 4096 entries).
2. Else console or pass-page session cookie; the session's partner must hold an active
   member pass (or be an admin). `/me` allows guests.
3. Else `X-Belfry-Dev-Member` (dev mode + loopback only). Value is an e-mail or 64-hex
   pubkey; caller is treated as admin/dev.

| Method | Path | Auth / caller | Behavior |
| --- | --- | --- | --- |
| GET | `/status` | Human (or dev). Agents are refused (`403 not_human`). | Returns service status: `ok`, `service: "agentguard"`, `dev_mode`, `guardd: {reachable, url}`, store `counts`, `policies`, `timestamp`. |
| GET | `/me` | Any authenticated caller; guests allowed. | Zero-login identity resolution. Agents must be registered in the store and active in Belfry (`403 identity.unknown_agent`, `identity.revoked`, `identity.inactive`, `identity.owner_revoked`). Humans with only revoked/inactive passes get `403 inactive`. Returns `pubkey`, `name`, `belfry_role` (`steward`/`member`/`guest`/`agent`), `guardrail_role`, `is_admin`, `active`, effective `policy`, and linked `agents` (owned/matching/register-linked; plain members see their own). |
| GET | `/owners/{pubkey}` | `Authorization: Bearer <GUARDRAIL_OWNER_CHECK_TOKEN>`. No session/NIP-98 path. | Owner activity check for the guardrail service. See below. |
| GET | `/agents` | Human (or dev). | Lists registered agents with effective policy and Belfry pass info (`belfry`: `registered`, `pass_state`, `tier`, `owner_active`). Optional `active=true|false`. Plain members are scoped to agents they own; admins/dev see all. |
| PUT | `/agents/{pubkey}/role` | Admin human (or dev). Replay-checked. | Binds/updates an agent. Body: `role` (one of `frontend_agent`, `backend_agent`, `security_reviewer`, `orchestrator`), optional `agent_id` (default `agent-<first 8 hex>`, regex `^[A-Za-z0-9_.:-]{1,128}$`, `409 agent_id_conflict` if taken), `active` bool, `owner_pubkey` (default resolved from the register), `data_tier` (`synthetic_only` or `anonymized_aggregates`; `"real"` → `403 real_data_forbidden`), `allowed_paths` list. Returns the agent view. |
| DELETE | `/agents/{pubkey}` | Admin human (or dev). Replay-checked. | Revokes the agent in the store and cancels its JIT grants; `404 unknown_agent` if absent. Returns `pubkey`, `active: false`, `revoked_at`. |
| POST | `/check` | Any authenticated caller; an agent may only check itself (signed key must match `pubkey`/`agent_id`, else `403 identity.pubkey_mismatch`). Not replay-checked. | Authorizes one request. Body: `agent_id` (required), `action` (`file_read`, `file_write`, `shell_exec`, `git_commit`, `git_push`, `secret_access`), `target` (required), `command` (required for `shell_exec`/`git_push`), optional `pubkey`, `role`, `context_text`, `branch`. Always answers `200` with `decision: allow|deny`, `reason`, `rule_id`, `matched_role`, `jit_grant_id`, `injection_detected`, `audit_id`, `timestamp`. Identity failures deny in-band with audit. `secret_access` is denied for every role. |
| GET | `/jit` | Any authenticated caller. Agents scoped to themselves. | Lists JIT elevation requests. Query: `state` (`pending`/`approved`/`denied`/`expired`), `agent_id`, `limit` (default 100, max 500). Returns `{"jit_requests", "count"}`. Plain members see only owned agents. |
| POST | `/jit` | Any authenticated caller. Replay-checked. | Creates a pending JIT request (`201`). Body: `agent_id`, `action`, `target`, optional `ttl_seconds` (positive int, default 300), `reason`, `pubkey`. Agents may only request for themselves. Humans referencing an unknown agent get `404 unknown_agent`. |
| POST | `/jit/{jid}/decide` | Admin human (or dev). Replay-checked. | Approves or denies a JIT request. Body: `decision` (`approve`|`deny`), optional `ttl_seconds`, `reason`. Approver recorded from caller email/label. |
| GET | `/handoffs` | Any authenticated caller. Agents scoped to themselves. | Lists handoffs. Query `agent_id`, `limit`. Plain members scoped to owned agents. |
| POST | `/handoffs` | Any authenticated caller. Replay-checked. | Creates a handoff (`201`). Body: `from_agent_id`, `to_agent_id`, `summary` (required), optional `files`, `next_steps` lists. An agent may only hand off from itself. |
| GET | `/audit` | Human (or dev); agents are refused. | Append-only audit log, newest first. Query `limit` (default 50), `decision` (`allow`|`deny`), `agent_id`. Plain members see entries for agents they own (plus their own pubkey). |
| POST | `/sandbox-data` | Authenticated. Not replay-checked. | Returns synthetic sandbox datasets. Body: optional `datasets`, `data_tier`, `seed`, `agent_pubkey`. Never reads the real register. `data_tier: real` → `403 real_data_denied`. A role's tier/datasets restrict what is served (`403 sandbox.tier_denied`, `sandbox.dataset_denied`); non-owners requesting another agent's data get `403 not_owner`. Appends an audit row on allow/deny. |
| GET | `/sandbox-data/{dataset}` | Authenticated. | Same as above for one dataset; query `seed`, `agent_pubkey`. |

### `GET /api/v1/guardrail/owners/{pubkey}` (owner check)

Used by the guardrail service to ask whether an agent's owning member still holds an active
membership.

- Disabled (`503 disabled`) if `GUARDRAIL_OWNER_CHECK_TOKEN` is unset or empty.
- Missing `Authorization` → `401 unauthorized` ("Authorization: Bearer token required.").
- Not a single Bearer token or contains whitespace → `401 unauthorized`.
- Wrong token (constant-time comparison) → `403 forbidden`.
- `pubkey` not 64 lowercase hex → `400 invalid_pubkey` (from `_parse_pubkey`).
- Register lookup error → `503 unavailable` ("Could not check membership right now."); never
  fails open.
- Success → `200 {"pubkey": "<clean hex>", "active": true|false}` where `active` is true iff
  an `active` `belfry.pass` row exists for that pubkey with a tier other than `guest` or
  `agent`. Querying works with `REGISTER=odoo` and `REGISTER=belfry` unchanged. Response has
  `Cache-Control: no-store`.

There is no separate "session/pass" endpoint under the guardrail prefix: human identity comes
from the regular console/pass-page session cookies or NIP-98 pass lookup, and the agent pass
state comes from `belfry.pass` (tier `agent`, state `active`, `agent_owner`). The only
guardrail endpoint exposing pass-derived state is `/me` (human `belfry_role`, agent
`identity.*` denials, linked agents) and `/agents` (`belfry` block per agent).

### `/check` decision pipeline (summary)

1. Validate body shape (`agent_id`, `action`, `target`, `command` rules) → `400` on bad input.
2. Agent caller self-binding, then `identity_for` (store record active + Belfry agent pass
   active + owner active). Denial is returned in-band (`decision: deny`) and audited.
3. Prompt-injection scan over `context_text` + `command` + `target` (Unicode NFKC, zero-width
   stripped, punctuation collapsed); match → `injection.detected` deny.
4. `secret_access` → always deny.
5. Path analysis: bad chars/control chars → `policy.bad_path`; protected path
   (`PROTECTED_PATTERNS`: `.env*`, keys, `.ssh`, `secrets/`, `services/signer/**`,
   `*.sqlite*`, `.local-dev/**`, `/proc/**`, `/etc/**`, …) → `policy.protected_path`;
   outside repo root → `policy.outside_root`.
6. Command analysis for `shell_exec`, `git_commit`, `git_push` with a command: dynamic shell
   (substitution, backticks, here-strings, brace expansion), privilege/system/network/interactive
   tools, device paths, env tampering, inline interpreters, recursive scans/globs hitting
   protected paths, role-scoped path arguments, force push, destructive deletes, etc.
7. Effective policy (`_effective_policy`: role policy + per-agent `allowed_paths`/`data_tier`
   overrides) → allow if `role_allows`.
8. Active JIT grant for `(agent_id, action, target, pubkey)` → allow.
9. Otherwise deny (`rbac.<role>.deny.<action>`).

Every outcome appends an audit row.

## Environment variables

Settings are read by `Settings` (`settings.py`) from environment and from secret files in
`SECRETS_DIR` (default `/run/secrets`, lowercase file names; the environment variable of the
same name wins). In `infra/docker-compose.yml` the onboarding service mounts the relevant
secrets and passes non-secret settings via `environment`.

| Variable | Where wired | Default | Purpose |
| --- | --- | --- | --- |
| `API_CORS_ORIGINS` | `settings.py` `api_cors_origins`; compose `onboarding.environment`; `.env.example` | empty (same-origin only) | Comma-separated origins (or `*`) allowed to call `/api/*` from a browser; also added to guardrail CORS allowed origins. Example: `https://chat.valleyofthecommons.com`. Read by `discovery.py` for `/api/*` CORS with NIP-98/invite tokens, no cookies. |
| `GUARDRAIL_OWNER_CHECK_TOKEN` | `settings.py` `guardrail_owner_check_token`; compose `onboarding.environment`; `.env.example` | empty (endpoint `503 disabled`) | Bearer token required by `GET /api/v1/guardrail/owners/{pubkey}`. Share it only with the guardrail service. |
| `TRUSTED_PROXIES` | `settings.py` `trusted_proxies`; compose `onboarding.environment`; `.env.example` | `127.0.0.0/8,::1,172.16.0.0/12,10.0.0.0/8` | Proxies whose `X-Forwarded-For` is trusted for client IP extraction (`clientip.py`). Invalid entries are logged and ignored. Empty trusts no proxy. |
| `REGISTER` | `settings.py` `register_mode`; compose `onboarding.environment`; `.env.example` comments | empty → Odoo when `ODOO_API_KEY` set, else own register | `odoo` or `belfry` (`uses_register`). Chooses `OdooClient` vs SQLite `Register` for `svc.odoo` (used by guardrail pass/owner lookups too). |
| `REGISTER_PATH` | `settings.py` `register_path`; compose fixed `/data/register/register.sqlite` | `/data/register/register.sqlite` | Own-register SQLite file. `guardrail.sqlite` defaults beside it. Mounted via `register-data` volume. |
| `PASS_SIGNIN` | `settings.py`; compose | compose default `authentik`; `Settings` default `belfry` | `belfry` or `authentik`. With `SIGNER=belfry`, `PASS_SIGNIN=authentik` is refused at startup (`stewards.check_settings`). |
| `SIGNER` | `settings.py`; `.env.example` | `.env.example` shows `keycast`; `Settings` default `keycast` | `keycast` or `belfry`. `belfry` implies `stewards.own_mode` (no Authentik; admins in the register). |
| `GUARDRAIL_DEV_MODE` | read in `guardrails.py` (`_dev_mode`) — not in `Settings`, compose, or `.env.example` | unset | `1` enables `X-Belfry-Dev-Member` from loopback only. Never set in production. |
| `GUARDRAIL_ALLOWED_ORIGINS` | `guardrails.py` (`_allowed_origins`) — process env only | unset | Extra comma-separated browser origins for guardrail CORS (Vite origins are always allowed; `API_CORS_ORIGINS` is also merged). |
| `GUARDRAIL_DB` | `guardrails.py` (`_db_path`) — process env only | unset | Overrides the `guardrail.sqlite` path. |
| `GUARDD_URL` | `guardrails.py` (`_status`) — process env only | `http://127.0.0.1:8300` | URL reported under `guardd` in `GET /status`. |
| `GUARDRAIL_REPO_ROOT` | `guardrails.py` (`_repo_root`) — process env only | `/home/ivan/openbelfry` if it exists, else cwd | Repository root for path policy checks. Set explicitly for deployments. |
| `GUARDRAIL_EXTRA_ROOTS` | `guardrails.py` (`_extra_roots`) — process env only | empty | `os.pathsep`-separated extra roots allowed alongside the repo root. |

Note: the guardrail-only variables (`GUARDRAIL_DEV_MODE`, `GUARDRAIL_ALLOWED_ORIGINS`,
`GUARDRAIL_DB`, `GUARDD_URL`, `GUARDRAIL_REPO_ROOT`, `GUARDRAIL_EXTRA_ROOTS`) are read via
`os.environ` directly in `guardrails.py`. They are not declared in `Settings`, not passed by
`infra/docker-compose.yml`, and not listed in `infra/.env.example` on this branch — add them
yourself when running the bridge with guardd in Compose or production.

Secrets in Compose are files under `/run/secrets` (`settings.py`'s `secrets_dir`), not env
vars. `GUARDRAIL_OWNER_CHECK_TOKEN` is passed as an environment variable in compose.

## Cloudflare client-IP pass-through

### Caddy (`infra/proxy/Caddyfile`)

- Global `servers` block:
  - `trusted_proxies static private_ranges`
  - `client_ip_headers CF-Connecting-IP X-Forwarded-For` — Caddy prefers Cloudflare's
    `CF-Connecting-IP` (clients cannot forge it through Cloudflare) and ignores forged
    `X-Forwarded-For` prefixes.
- Every relevant `reverse_proxy` block (including `onboarding:8100` in `onboarding_site`,
  `console.`, `belfry.`, chat and app hosts) sets:
  `header_up X-Forwarded-For {client_ip}` so upstreams receive the single resolved client
  address, not the raw header chain plus the proxy peer.
- The host nginx overlay (`docker-compose.nginx.yml`) passes a PROXY protocol header from
  loopback so `remote_ip` stays the visitor's address.
- Caddy rate limits (`rate_limit` zones) use the resolved client address and support
  `RATE_LIMIT_EXEMPT` CIDRs for venue Wi-Fi.

### `clientip.py`

`clientip.client_ip(request)`:

- Takes the TCP peer (`request.client.host`). If it is not a valid IP, it returns the raw
  peer string (or `"?"`); headers are never trusted for an unknown peer.
- Loads trusted networks from `request.app.state.services.settings.trusted_proxies`, falling
  back to `os.environ["TRUSTED_PROXIES"]`, then `DEFAULT_TRUSTED_PROXIES`
  (`127.0.0.0/8,::1,172.16.0.0/12,10.0.0.0/8`).
- If the peer is not trusted, returns the peer (header ignored).
- If trusted, reads `X-Forwarded-For`, splits on commas, walks right-to-left skipping trusted
  addresses, and returns the first untrusted address. Any unparseable entry aborts and
  returns the peer (no guessing). Only-trusted chains return the peer. IPv4-mapped IPv6 is
  normalized to IPv4; ports/brackets are stripped.

Used for per-IP limits and audit addresses (e.g. `applyverified.PER_IP` 20/client
address/hour), on top of register per-address/per-key limits and Caddy's own per-IP limits.
Per-IP counters are in-process memory and reset on restart.

## Known limitations and register differences

- **Passkeys** work only on the belfry's own register (`REGISTER=belfry`, where
  `svc.odoo` is a `Register`). `POST /api/passkeys` answers `409 unsupported` ("Passkeys need
  the belfry's own register.") when Odoo is the register. Passkey sign-in is part of
  `connect.py` / `mypass.py`, not the guardrail router; guardrail auth accepts the resulting
  session cookies.
- **Stewards/admins differ by signer/register:**
  - `SIGNER=keycast` + Authentik: admins are Authentik users in `STEWARD_GROUP`
    (`belfry-stewards`); steward pages sign in via OIDC application `belfry-steward`. They
    must have Authentik attributes `odoo_partner_id` (int) and `belfry_member_number` (str)
    because Keycast's OIDC scope mapping reads them.
  - `SIGNER=belfry`: no Authentik (`NoAuthentik`), admins are `res.partner.belfry_steward` in
    the register, steward pages use the pass-page sign-in (`passlogin.py`). `AUTHENTIK_TOKEN`
    is not needed.
- **`backfill-steward-attributes [--dry-run]`** fixes missing Authentik attributes for active
  members and stewards (skips non-`guest`/non-`agent` only; skips users already matching;
  never PATCHes on dry run; never logs e-mail addresses; returns
  `{"checked","updated","skipped","errors"}`). On a belfry without Authentik
  (`stewards.own`) it returns all zeros. Run once after deploying the relevant code, then
  again without `--dry-run`; a second run updates nothing.
- **`GET /owners/{pubkey}`** treats only active passes with tier other than `guest`/`agent`
  as active. It is intentionally disabled unless the token is configured. Register failures
  return `503`, never `200 false` (avoiding both fail-open and existence leaks: with the
  endpoint disabled, member existence is not queryable publicly).
- **Guardrail store lifecycle:** `guardrail.sqlite` is local to the onboarding container's
  volume; with the default Compose layout it is beside `register.sqlite` in the
  `register-data` volume (when `REGISTER=belfry`). If `GUARDRAIL_DB` points to tmpfs or the
  directory is read-only, state falls back to a temp file and is lost on restart.
- **In-memory pieces:** the NIP-98 replay cache (120 s, 4096 entries) and the store cache are
  per-process; restarting resets replay protection history, and multiple workers do not share
  replay state. Per-IP rate limits are also in-process.
- **`/status` guardd block** reports `reachable: true` without probing guardd; only `url` is
  from configuration.
- **Guardrail local-only env vars** (`GUARDRAIL_DEV_MODE`, `GUARDRAIL_ALLOWED_ORIGINS`,
  `GUARDRAIL_DB`, `GUARDD_URL`, `GUARDRAIL_REPO_ROOT`, `GUARDRAIL_EXTRA_ROOTS`) are not in
  `Settings`, Compose, or `.env.example`; set them explicitly in the process environment.
- **Sandbox data** is always synthetic/aggregate and never reads the real register;
  `data_tier: real` is forbidden for agents and goes through steward JIT in the product model
  (the bridge currently rejects it outright). Cross-origin browser calls to guardrail
  endpoints allow credentials only for origins listed in `API_CORS_ORIGINS` /
  `GUARDRAIL_ALLOWED_ORIGINS` / the two Vite dev origins.
- **Odoo register vs own register for guardrail queries:** both implement the `belfry.pass`
  fields the guardrail uses (`keycast_pubkey`, `tier`, `state`, `partner_id`, `agent_owner`).
  The own register is a JSON-document SQLite store with Odoo-like many2one shapes; if you add
  a guardrail query field, make sure `register.py`'s `M2O`/model handling and
  `core.pass_fields` support it for both registers, and update `tests/fakes.py` expectations
  (FakeOdoo validates fields against the Odoo add-on source).

## Verification and tests

Unit tests for the bridge and its dependencies (no external services):

```bash
cd services/onboarding
pytest tests/test_guardrails.py tests/test_guardrails_hardening.py \
       tests/test_guardrails_round2.py tests/test_clientip.py \
       tests/test_steward.py tests/test_core.py
```

What each file covers:

- `tests/test_guardrails.py` — auth paths (401 without auth; dev header only loopback + dev
  mode; NIP-98 member/admin; console and passkey session cookies; revoked sessions refused),
  `GET /me` zero-login identity (steward/member/guest/agent, revoked pass/agent denials),
  `PUT /agents/{pubkey}/role` binding and persistence across app restarts, RBAC allow/deny
  for default roles and validation, prompt-injection blocking, unknown-agent in-band deny,
  revoked pass/owner denial, agent-signed checks, pubkey mismatch, `DELETE` immediate
  revocation + JIT cancellation, JIT request/approve/deny/expiry/validation, handoffs and
  agent scoping, append-only audit filters, status counts and CORS, helper sanity, synthetic
  sandbox PII-leak check (`assert_no_real_pii_leak`), sandbox role/tier scoping and revoked
  identity denial, protected real DB/secret paths, role overrides (`data_tier`,
  `allowed_paths`), member visibility scoped to owned agents.
- `tests/test_guardrails_hardening.py` — path canonicalisation, protected paths, symlinks,
  root escapes, command analyzer edge cases, Unicode-normalised injection detection, NIP-98
  replay protection, request size limit (256 KB), malformed input handling; every case goes
  through `/api/v1/guardrail/check`.
- `tests/test_guardrails_round2.py` — brace expansion, globs expanding to protected paths,
  recursive scanners, `xargs`/`parallel`, pipe-to-interpreter, system/network/interactive
  tools, device paths, env tampering, inline awk/sed/python/node escapes, directory-valued
  targets, role-scoped shell arguments, `**/.env*`, and PUT role input validation.
- `tests/test_clientip.py` — untrusted peer ignores spoofed `X-Forwarded-For`, trusted peer
  parsing, multi-hop trusted chains walked right-to-left, garbage/missing headers fall back to
  peer, IPv6/CIDR matching, and the per-IP code limit that relies on `client_ip`.
- `tests/test_steward.py` — steward pages: disabled without secrets, OIDC login with PKCE and
  client secret, unauthenticated redirect, non-steward refusal, bad state refusal, CSRF on
  create invite, revoke invite, marking paid activates the pass, manual payment guards, adding
  a steward creates/reuses the Authentik user, concurrent activation runs once.
- `tests/test_core.py` — core activation and backfill: `backfill_steward_attributes` fills
  missing Authentik attributes, skips present ones, dry-run makes no PATCH and a second run is
  idempotent, CLI accepts `backfill-steward-attributes --dry-run`, plus starter-event
  backfill/profile tests and own-key handling.

Run the suite on the own register/signer too when changing register-backed code:

```bash
BELFRY_TEST_SIGNER=belfry pytest
```

Manual checks against a local onboarding service (`uvicorn ... --port 8100 --http h11`):

```bash
curl -s http://127.0.0.1:8100/health
```

Dev-mode status from loopback (start the service with `GUARDRAIL_DEV_MODE=1`):

```bash
curl -s -H 'X-Belfry-Dev-Member: dev@belfry.test' \
  http://127.0.0.1:8100/api/v1/guardrail/status
```

Owner check with the configured token:

```bash
curl -s -H "Authorization: Bearer $GUARDRAIL_OWNER_CHECK_TOKEN" \
  http://127.0.0.1:8100/api/v1/guardrail/owners/<64-lowercase-hex-pubkey>
```

Expected: `200 {"pubkey": "...", "active": true|false}`; without a token configured the
endpoint answers `503 disabled`; missing/malformed bearer `401`; wrong bearer `403`.

Production deploy steps for these settings (CORS origin for
`https://chat.valleyofthecommons.com`, `GUARDRAIL_OWNER_CHECK_TOKEN`, `TRUSTED_PROXIES`,
Cloudflare `CF-Connecting-IP`, and the steward backfill CLI) are in
[CONTRIBUTING.md](../CONTRIBUTING.md) and [infra/DEPLOY.md](../infra/DEPLOY.md).
# Zero-config Claude Code

From an OpenBelfry checkout, run `cd guardrail && ./install.sh` on Linux/macOS or `cd guardrail; .\install.ps1` in Windows PowerShell, then use the multi-agent and custom-agent `guardctl setup` wizard to configure detected agents or a JSON/TOML config path. The wizard pre-selects all detected agents for one-Enter confirmation; non-interactive installs auto-configure all detected agents. Run `guardctl sync` and launch your agent; SessionStart loads the live access level and hooks check tool calls with guardd.

