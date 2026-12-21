# Contributing to the Belfry server

This repository runs Belfry's server: the onboarding/API service, the signer, relays, proxy
configuration, the installer, and the contracts every app follows. Read `CLAUDE.md` and
`docs/requirements/*.md` first; requirements are newer than any other document here, and the
code is the last word when they disagree.

## Repository layout

| Path | What lives there |
| --- | --- |
| `services/onboarding/` | The main FastAPI service (Python >= 3.12). `belfry_onboarding/` holds the routes, settings, register, mail, events, agents, guardrail bridge and the CLI. `tests/` holds the pytest suite and in-memory fakes. |
| `services/signer/` | Belfry's own signer (Rust): NIP-46 bunker, HTTP RPC, key custody. |
| `services/push-gateway/` | APNs/FCM push sender. |
| `services/vote/`, `services/village/` | Optional community apps (Node 24). |
| `infra/` | `docker-compose.yml` and overlays (`prod`, `noodoo`, `signer`, `nginx`, …), `proxy/Caddyfile`, `blossom/`, `relay/`, `groups-relay/`, `authentik/`, `keycast/`, `issuer/`, `verifier/`, `mint/`, `git/`, `imap/`, `odoo/`, `scripts/`. |
| `infra/.env.example` | Commented template for local stack and deploy settings. Copy to `infra/.env` via `infra/scripts/gen-secrets.sh`; never commit `infra/.env`. |
| `infra/DEPLOY.md` | Running a belfry on a real server: DNS, proxy, admin network, custody seed, backups, deploy-time steps. |
| `infra/proxy/Caddyfile` | TLS, one hostname per service, admin-network gates, per-IP rate limits, client-IP pass-through. |
| `docs/` | Feature contracts (`encrypted.md`, `mail.md`, `sales.md`, `agents.md`, `register.md`, …). |
| `docs/requirements/` | Product rules with IDs (`SRV-*`, `UI-*`, `ENC-*`, `EV-*`). |
| `odoo/addons/belfry_pass/` | Optional Odoo add-on for the old register, invoicing and shifts. |
| `skills/*/SKILL.md` | Agent instructions served at `belfry.<domain>/skills/<name>.md`. |
| `brand/`, `examples/`, `install.sh`, `Makefile` | Brand assets, reference app, installer, local commands. |

## Local development

### Onboarding service directly

```bash
cd services/onboarding
python3.12 -m venv .venv
. .venv/bin/activate
pip install -e '.[dev]'
```

Run it with the HTTP/1.1 parser (required for walt.id's Java client, which sends
`Upgrade: h2c` over plain HTTP):

```bash
uvicorn belfry_onboarding.app:app --port 8100 --http h11
```

Lint and format:

```bash
ruff check . && ruff format --check .
```

`pyproject.toml` pins `requires-python = ">=3.12"`, `pytest` and `ruff` under the `dev`
extra.

### Full Compose stack

Needs Docker with Compose v2, `make`, `curl`, `jq`, `python3`, `openssl` and roughly 6 GB of
RAM:

```bash
make up          # start postgres, odoo, authentik, keycast, relay (not onboarding)
make bootstrap   # create DBs/users/tokens, writes infra/secrets/
make up-app      # build and start everything including onboarding
make smoke       # invite -> pay -> accounts created once
```

`make down` stops the stack and keeps volumes; `make logs` follows logs. The current
`README.md` notes the local stack and smoke test have not been re-verified against the
production default (own signer + own SQLite register); check `make` output before assuming it.

### Running tests

Targeted onboarding suite (no external services needed; all fakes are in-process):

```bash
cd services/onboarding
pytest tests/test_guardrails.py tests/test_guardrails_hardening.py \
       tests/test_guardrails_round2.py tests/test_clientip.py \
       tests/test_steward.py tests/test_core.py
```

Full onboarding suite:

```bash
cd services/onboarding && pytest
# or from the repo root:
make test-onboarding
```

By default the suite runs against the FakeKeycast signer. To exercise the own-signer path:

```bash
BELFRY_TEST_SIGNER=belfry pytest
```

`tests/conftest.py` reads `BELFRY_TEST_SIGNER` (`keycast` default or `belfry`), switches the
`keycast` fixture to `FakeSigner`, switches `authentik` to `RegisterStewards` (stewarder flags
in the register), and sets `PASS_SIGNIN=belfry`. Tests about Authentik are marked
`authentik_only` and skipped on the own-signer run; signer-specific tests use `keycast_only`.

### How the tests use `fakes.py`

`tests/fakes.py` provides in-memory stand-ins for every external dependency:

- `FakeOdoo` — implements `OdooApi` (`search_read`, `read`, `read_one`, `create`, `write`,
  `unlink`, addon RPC methods). It reads `odoo/addons/belfry_pass/models/*.py` at import time
  and refuses fields the add-on does not define (or any `belfry_*` field not added to the
  standard model), matching Odoo's `Invalid field` error. That keeps the register contract
  honest.
- `FakeAuthentik`, `FakeKeycast`, `FakeSigner`, `FakeIssuer`, `FakeVerifier`, `FakeRelay` —
  `respx`-backed HTTP fakes or in-memory equivalents.
- `RegisterStewards` — stands in for Authentik's steward group when the suite runs with
  `BELFRY_TEST_SIGNER=belfry`.
- Guardrail and steward tests reuse the `rsvc` fixture from `tests/test_guests.py`: services
  wired to a real `Register` (SQLite) in a temp directory, so the tests exercise the own-register
  path.

Fixtures in `conftest.py` give each test its own `REGISTER_PATH`, disable real DNS and
outbound relay connections, and reset per-test caches.

## Operational CLI

Run inside the onboarding container or with the venv active:

```bash
python -m belfry_onboarding <command> [args]
# in Compose:
docker compose --profile app exec -T onboarding python -m belfry_onboarding <command> [args]
```

Verified subcommands (`belfry_onboarding/__main__.py`):

| Command | Purpose |
| --- | --- |
| `reconcile` | Activate paid invoices without an active pass, revoke refunded ones. |
| `expire` | Expire active passes past `date_end`. |
| `sync-relay` | Rewrite the relay whitelist from active passes (needs `RELAY_CONFIG_PATH`). |
| `sync-participants` | Sync Authentik's `belfry-participants` group to active passes. |
| `login-link <pass_id>` | Mint and store a new one-time sign-in link for an active pass. |
| `add-steward <email> [name]` | Create/find the Authentik user, add to `belfry-stewards`, give the free pass. |
| `steward-passes` | Give every steward their free pass (idempotent). |
| `backfill-steward-attributes [--dry-run]` | Ensure active members'/stewards' Authentik users have `odoo_partner_id` and `belfry_member_number`. Idempotent; `--dry-run` reports without PATCHing. Prints `{"checked", "updated", "skipped", "errors"}`. |
| `import-stewards` | Copy Authentik's stewards group into the register (needs `AUTHENTIK_URL`, `AUTHENTIK_TOKEN`). |
| `usernames` | Give members whose username is still a number a name slug. |
| `nip05-move [--dry-run]` | After a domain move, rewrite profiles pointing at the old domain. |
| `publish-starter-events` | Publish missing profile, follow and relay lists for active passes. |
| `sync-programme` | Publish the programme and room bookings as calendar events. |
| `restore-keys` | Recreate every partner's signer account from the custody seed. |
| `accounting-check` | Check the external accounting Odoo's configured ids and candidates. |
| `accounting-book [pass_id]` | Book paid tickets in the external accounting Odoo. |
| `homepage-publish [--title] [--by]` / `homepage-status` | Publish a static site tarball from stdin as the apex nsite; show what is served. |
| `tests [list\|run\|allow\|ghosts] [names…] [--before update\|website\|deploy] [--after deploy]` | Run/list the belfry's own self-tests. |
| `setup-reset [--all-admins] [--dry-run]` | Remove the first admin so `/setup` is open again. Prints JSON. |
| `sales-status` | Whether this belfry can sell passes (no values printed). |
| `signer-migrate <plan\|import\|verify\|close-window\|open\|carry-back\|drop-archive>` | Keycast -> own-signer migration; reads Keycast rows as JSON on stdin. See `--exclude`, `--keycast-admin`, `--accept-*`, `--no-stewards`, `--keys-only`. |
| `has-people` | Print `yes`/`no`: whether the register has or ever had a member. |
| `pay-link [--amount] [--communication] [--description]` | Mint a signed `belfry.<domain>/pay` link. |
| `mailcheck [--target]` | Probe port 25 of the MX over IPv4 and IPv6. |
| `inbox <channel> [on\|off]` | Show or toggle a channel's shared inbox. |
| `register-import [--force]` | Copy people, passes and invites from Odoo into the belfry's own register. |

`backfill-steward-attributes` is the deploy step documented in `infra/DEPLOY.md`:

```bash
$C --profile app exec -T onboarding python -m belfry_onboarding backfill-steward-attributes --dry-run
$C --profile app exec -T onboarding python -m belfry_onboarding backfill-steward-attributes
```

On a belfry with its own signer (`SIGNER=belfry`, no Authentik) it reports zeros. It skips
users whose attributes already match and never logs e-mail addresses.

## Security invariants

These are load-bearing. Do not weaken them without a reviewed change and tests.

1. **Fail closed on revocation and identity checks.**
   - Guardrail checks deny when the agent is not registered/active, its `belfry.pass` is not
     `active`, or its owning member has no active member pass (`identity_for`,
     `_owner_status`).
   - `GET /api/v1/guardrail/owners/{pubkey}` returns `503 unavailable` when the register
     lookup fails, never `active: true`.
   - Admin lookups that fail return an empty set, never an allow.
   - Guest and agent tiers never count as an active member for ownership or owner checks.

2. **Client IP only from trusted proxies.**
   - `belfry_onboarding/clientip.py` trusts `X-Forwarded-For` only when the TCP peer is inside
     `TRUSTED_PROXIES` (comma-separated IPs/CIDRs; default
     `127.0.0.0/8,::1,172.16.0.0/12,10.0.0.0/8`). An untrusted peer is the client and its
     header is ignored completely.
   - From a trusted proxy the chain is walked from the right, skipping trusted hops; the first
     untrusted address is the client. Garbage/missing headers fall back to the peer.
   - Behind Cloudflare, Caddy resolves `CF-Connecting-IP` before `X-Forwarded-For` and sends a
     single `X-Forwarded-For {client_ip}` upstream. Keep the onboarding service unpublished so
     only Caddy can reach it.

3. **Bearer gating on the guardrail owner check.**
   - `GET /api/v1/guardrail/owners/{pubkey}` is disabled (`503 disabled`) unless
     `GUARDRAIL_OWNER_CHECK_TOKEN` is non-empty. Missing or malformed bearer gets `401`, a
     wrong token gets `403` (constant-time `hmac.compare_digest`), an invalid pubkey gets `400`.
   - Never put the token in logs, responses, URLs, or client-side code. Share it only with the
     guardrail service.

4. **No secrets or PII leaks.**
   - Do not log secrets, tokens, full e-mail addresses or member PII. Existing code logs
     truncated pubkeys (`pubkey[:8]`) and member numbers/partner ids where needed.
   - Guardrail sandbox data is synthetic only and never reads the register; `data_tier:
     real` is always rejected. `assert_no_real_pii_leak` and
     `test_synthetic_sandbox_never_leaks_real_member_pii` enforce this.
   - Error responses use `{"error", "detail"}` with `Cache-Control: no-store`; malformed JSON
     is `400 invalid_json`, oversized bodies `413 payload_too_large` (256 KB limit).
   - Guardrail protected paths (`.env*`, keys, `services/signer/**`, `*.sqlite*`,
     `.local-dev/**`, `/proc/**`, `/etc/**`, …) are never readable/writable by agents.
   - NIP-98 replay protection applies to state-changing guardrail requests. Do not disable
     it.

5. **Signer/key custody.** A private key never leaves the machine that made it. No key
   export, no import, no "move to my own key".

6. **No personal data of real members** in code, tests, fixtures, logs or pages. Test
   fixtures use reserved domains (`*.test`, `*.invalid`).

## Branch, commit and pull request workflow

- `main` is protected and is what servers install from. Never push to it directly.
- Branch from `main` with a focused name (for example `feat/ai-guardrail`, `fix/...`).
- Keep commits small and atomic: one logical change per commit, tests with the change.
- Commit messages: imperative subject, short body explaining why. Do not add AI/tool
  co-author trailers.
- Before opening a PR: run the targeted tests plus `pytest` and
  `ruff check . && ruff format --check .` in `services/onboarding`. Run `BELFRY_TEST_SIGNER=belfry
  pytest` if you touched signer/register paths.
- A PR should state which requirement/contract it serves, which tests were run and their
  result, and any deploy-time action (env vars, CLI steps, migrations).

### Do not commit

- `infra/.env`, `infra/.env.bak.*`, `.env` anywhere.
- `infra/secrets/`, `infra/issuer/keys/`, `infra/keycast/master.key`, any `*.key`, `*.pem`,
  custody seed files or backups.
- Local databases: `register.sqlite`, `guardrail.sqlite`, `*.sqlite*`, `odoo/filestore/`.
- `infra/data/`, generated certs, `.built`/`.images` state files.
- Python caches and envs: `.venv/`, `__pycache__/`, `*.pyc`, `.pytest_cache/`,
  `.ruff_cache/`, `*.egg-info/`, `dist/`, `build/`.
- Node/build artifacts: `node_modules/`, `*.tsbuildinfo`.
- Editor and OS files: `.idea/`, `.vscode/`, `*.swp`, `.DS_Store`.

`.gitignore` already covers the main categories; if you find a new local artifact, add it to
`.gitignore` in a separate commit rather than committing the artifact.

## Production deploy checklist

Follow `infra/DEPLOY.md` for the full sequence. For the guardrail and client-IP work on a
deployed belfry (chat origin example: `https://chat.valleyofthecommons.com`):

1. **CORS for the hosted chat.** Set `API_CORS_ORIGINS` in `infra/.env` to the deployed chat
   origin, e.g. `https://chat.valleyofthecommons.com` (comma separated, or `*`). JSON APIs
   take NIP-98 or invite tokens, no cookies. Empty means same-origin only. `bootstrap.sh`
   writes the same value into Odoo for its pass API.
2. **Guardrail owner-check token.** Generate a long random value
   (`openssl rand -hex 32`) and set `GUARDRAIL_OWNER_CHECK_TOKEN` in `infra/.env`. Give the
   same value to the guardrail service, which sends `Authorization: Bearer <token>`.
   Unset/empty = endpoint `503 disabled` (deliberate, so it never leaks member existence).
3. **Trusted proxies.** Confirm `TRUSTED_PROXIES` matches the proxy hop (default loopback +
   Docker private networks works with Compose; set it if your proxy is elsewhere; empty trusts
   no proxy). Keep the onboarding service unpublished.
4. **Cloudflare / cloudflared.** The Caddy global `servers` block sets
   `client_ip_headers CF-Connecting-IP X-Forwarded-For`; every `reverse_proxy` sends
   `header_up X-Forwarded-For {client_ip}`. Do not remove either: without `CF-Connecting-IP`
   priority, a forged `X-Forwarded-For` prefix reaches per-IP limits.
5. **Steward attributes backfill (Authentik belfrys, `SIGNER=keycast`).** Run once after
   deploy and verify a second run updates nothing:
   `python -m belfry_onboarding backfill-steward-attributes --dry-run` then without
   `--dry-run`.
6. **Guardrail-specific runtime env (if deploying the bridge with guardd).** Set only what
   you need: `GUARDRAIL_REPO_ROOT` (defaults to `/home/ivan/openbelfry` when present, else
   cwd — set it to the deployed repo root), optional `GUARDRAIL_EXTRA_ROOTS`,
   `GUARDRAIL_DB`, `GUARDRAIL_ALLOWED_ORIGINS`, `GUARDD_URL` (reported by `/status`, default
   `http://127.0.0.1:8300`). Do not set `GUARDRAIL_DEV_MODE=1` in production; the
   `X-Belfry-Dev-Member` header is loopback-only and dev-mode-only.
7. **Registers and passkeys.** `REGISTER=belfry` (SQLite) is the default install;
   `REGISTER=odoo` keeps Odoo. Passkeys require the own register. With `SIGNER=belfry`,
   `PASS_SIGNIN` must be `belfry` (startup refuses `authentik`).

## Further reading

- [README.md](README.md) — what Belfry is and what runs.
- [docs/README.md](docs/README.md) — contract and requirement index.
- [infra/DEPLOY.md](infra/DEPLOY.md) — production deployment.
- [docs/GUARDRAIL_DEVELOPMENT.md](docs/GUARDRAIL_DEVELOPMENT.md) — the guardrail bridge:
  architecture, endpoints, env vars, client IP and register differences.
