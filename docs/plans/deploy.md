---
status: active
step: deploy
next: L4 email, when signup opens (SMTP sender verified for vaivia.dev); until then invite by hand
---

# Phase 9 — Deploy (ratified 2026-08-28)

## Stage 1 — the laptop on vaivia.dev (decided 2026-10-09)

Users reach `vaivia.dev`. Everything except the front end runs in Docker on the
owner's laptop and is public only while the laptop is on. The VPS (D3, and the
server halves of D4 and D5) becomes Stage 2, unchanged in design.

    vaivia.dev       → Cloudflare Pages (static frontend, D1's `output: 'export'`)
    api.vaivia.dev   → named Cloudflare Tunnel → gateway:3001 (auth check, CORS, rate limits, quota)
    auth.vaivia.dev  → same tunnel → local Supabase Auth, path `/auth/v1/*` only
    gateway → backend → Neo4j, local Supabase Postgres — Docker network only

Decided: no Caddy (Cloudflare holds the certificate; the tunnel routes); the
gateway stays Fastify in Docker, not a Worker (a Worker would need the backend
public); Supabase is the LOCAL stack, so accounts live on the laptop and
backups are not optional.

- [x] L0 (no branch) — done 2026-10-09: supabase.com login is GitHub with
  two-step login; the paused hosted projects are deleted; the Pages project
  `vaivia` builds `main`; the named tunnel `vaivia-laptop` exists with one
  public hostname, `api.vaivia.dev` → `http://gateway:3001` (`auth.vaivia.dev`
  waits for L2); the tunnel token and a production `GATEWAY_SHARED_SECRET` are
  in `prod.env` in the repo root (gitignored, and kept out of images by
  `.dockerignore`; never committed). Email: none for
  now — **closed beta**, accounts created by hand (L2); a real sender is L4.
- [x] L0b (no branch) — done 2026-10-09: Pages `vaivia` builds `main` (root
  `frontend`, `npm run build`, output `out`, previews off); release v0.2.0
  (`b9ff264`) deployed; custom domains `vaivia.dev` and `www.vaivia.dev`
  added. `NEXT_PUBLIC_SUPABASE_ANON_KEY` (the local stack's public key) is
  still to set before L2's first sign-in build.
- [x] L1 `feat/db-tls-opt-out` — decided 2026-10-09: NOT an `sslmode=disable`
  opt-out (the existing test that a hand-edited URL cannot downgrade a remote
  link stays). Instead `backend/core/pg.py` and `gateway/src/quotaStore.ts`
  count a single-label hostname (no dot, no colon, e.g. `supabase_db_vaivia`)
  as local, like loopback: public DNS names always carry a dot, so it never
  leaves the machine's Docker networks. Dotted names, IPv4/IPv6 addresses and
  `host.docker.internal` still encrypt; unparseable still encrypts.
- [x] L2 `feat/laptop-on-domain` — done 2026-10-13: a Studio-made tester signed in
  on vaivia.dev from a phone on mobile data and got routes; from outside,
  `/auth/v1/admin/users` (even with the real secret key), signup, invite,
  `/rest/v1` and path tricks all 404, `/chat` without a login is 401, CORS
  allows only `https://vaivia.dev`. Local Supabase public config in
  `infra/supabase/config.toml`: token issuer `https://auth.vaivia.dev/auth/v1`,
  `site_url` `https://vaivia.dev`, `[auth] enable_signup = false` (closed
  beta: testers made in Studio, auto-confirm, password sent by hand).
  *Found 2026-10-13:* the stack ran on the public default JWT secret and keys
  (the default `sb_secret_…` read `/auth/v1/admin/users`); `config.toml` now
  reads `jwt_secret`, `publishable_key`, `secret_key` from
  `supabase.env` in the repo root (gitignored, kept out of images by `.dockerignore`), and the old defaults are refused. `[auth.email]
  enable_signup` stays true: in the CLI it also switches email sign-in off.
  `infra/compose.laptop.yml` joins backend, gateway and tunnel to
  `supabase_network_vaivia` (Postgres `supabase_db_vaivia`, JWKS and auth via
  `supabase_kong_vaivia:8000`); `deploy.sh` takes it as `COMPOSE_OVERLAY`.
  Tunnel: `auth.vaivia.dev` only for `^/auth/v1/(token|user|logout|settings)$`,
  the rest 404s (an allow-list, so no separate admin block is needed).
  Runbook: `docs/deploy.md` section 2. Done when a tester account created in
  Studio signs in from another network, gets a streamed `/chat` answer token
  by token on vaivia.dev, and `https://auth.vaivia.dev/auth/v1/admin/users`
  is refused. Known limit: sign-in rate limits are per IP and every request
  arrives from the tunnel, so all testers share them.
  Found on the way: Pages bakes `NEXT_PUBLIC_*` in at build time, so a new
  variable needs a retried deployment (saving it starts no build); a typo
  in the tunnel hostname (`auth.vavia.dev`) left auth.vaivia.dev without DNS.
  Open: add `signup` to the tunnel path so a sign-up attempt reaches Supabase's
  "Signups not allowed" (the frontend now says the beta is invite-only).
- [x] L2b `fix/pipeline-migrations-rerun` — done 2026-10-13: `migrate.py` first
  drops every plain view the chain creates (23, one `DROP VIEW IF EXISTS a, b, …`
  so Postgres orders them), then replays all files in ONE transaction; a view
  outside the chain that depends on one still stops the run. Materialized
  views are left to their files. Pure tests in `tests/test_migrate.py`; the
  dev store replayed in 26 s; `deploy.sh laptop --build` ran end to end.
  Was: the PostGIS chain could not be re-run
  on a store at head: `0001`–`0003` `DROP VIEW qa.v_start`, which
  `0010_drive_rail.sql`'s `qa.v_drive_start` depends on, so `migrate.py`
  stops in `0001` (rolled back, nothing changed). `deploy.sh` runs it on every
  deploy; the laptop deploy skipped it by hand (`compose up`) because the dev
  store is already at head. Fix without editing applied files (e.g. the runner
  skipping files already recorded, or a pre-step dropping dependent views).
- [x] L3 `chore/laptop-backups` — owner's calls 2026-10-13: off the laptop to
  Cloudflare R2 (rclone), not encrypted, Neo4j dumped too. *Done:*
  `infra/backup.sh` dumps Supabase `public` AND `auth` when
  `SUPABASE_DOCKER_NETWORK` is set, Neo4j when `BACKUP_NEO4J=true` (stopped
  for ~1 min: Community cannot dump a running database; a trap restarts it),
  takes the overlay, writes to `BACKUP_DIR` (`~/.vaivia/backups`), keeps 14
  sets, R2 keeps 14 days (~300 MB a set, inside the free 10 GB);
  `infra/laptop-backup.sh` wraps it for Task Scheduler ("VaiVia nightly
  backup", 03:30, catches up after sleep). Restore rehearsed 2026-10-13 into
  scratch copies: Supabase 3 users / 79 conversations / 344 messages,
  PostGIS 21 tables / 23 views / 101,951 edges, Neo4j 206,412 nodes /
  390,890 relationships, all equal to live. Off the laptop since 2026-10-14:
  bucket `vaivia-backups`, a token scoped to it (Object Read & Write) in
  `backup.env`, rclone 1.75.2 in `~/bin` (the wrapper puts it on PATH); the
  first set (20261014T094206Z, ~300 MB) is in the bucket, and the 03:30 run
  that night finished on its own. *Left:* the go-live checks below.
  Go-live checks (run 2026-10-14, closed 2026-10-16):
  - [x] `GATEWAY_DEV_NO_AUTH` absent: only a comment in `prod.env`, not in
    the gateway's environment; `/chat` without a token answers 401.
  - [x] Studio and the database NOT reachable from the network. Through
    Cloudflare they 404, but the CLI publishes 54321-54323 on every
    interface and Windows allows "Docker Desktop Backend" on Private AND
    Public: anyone on the same Wi-Fi reaches Studio (no login) and Postgres
    (`postgres:postgres`). Fix: an inbound Block rule for TCP 54321-54323,
    every profile (Block beats Allow; loopback is not filtered, so local use
    and the tunnel, which uses the Docker network, are unaffected). Rule
    "VaiVia block Supabase ports" added 2026-10-14 (Inbound, TCP
    54321-54323, Block, Any profile).
  - [x] Sign-in rate limit. 35 wrong-password sign-ins through
    auth.vaivia.dev in a row: all 400, no 429. The CLI gives GoTrue no
    `GOTRUE_RATE_LIMIT_HEADER`, so its per-IP limits never apply (and with
    it, every request would come from the tunnel's one address). Fix: a
    Cloudflare rate-limiting rule on `auth.vaivia.dev` path
    `/auth/v1/token`, keyed on the visitor's IP. Rule "auth sign-in"
    (the free plan matches the path only, which only auth.vaivia.dev
    serves): 5 requests / 10 s per IP, Block 10 s. Seen 2026-10-16: five
    400s, then 429s, then 400 again after the block. Watch the expression
    preview: a leading space in the value (`" /auth/v1/token"`) matched
    nothing for two days.
- [ ] L4 `feat/auth-email` (when signup opens) — an email-sending service
  (SMTP; Resend or Brevo free tier) with vaivia.dev verified as sender
  (its DNS records in Cloudflare); `[auth.email.smtp]` in `config.toml`, the
  password from the env file; signups on with email confirmation; the
  confirm and reset links land on `https://vaivia.dev`. Done when a stranger
  signs up with a real address, confirms it, and resets a password.

## The D-steps (ratified 2026-08-28; D1 and D2 serve both stages, D0 and D3–D5 are Stage 2, the VPS)

- [ ] D0 (no branch) — Stage 2; the secrets work for Stage 1 is L0. rotate the OpenAI key and the Supabase database and account passwords (the two high-severity handoff blockers; this supersedes the handoff next-step); mint production-only `NEO4J_PASSWORD` and `GATEWAY_SHARED_SECRET`; register the domain; clear the two blockers in this plan. Nothing in D1–D5 lands on a server before this.
- [ ] D1 `feat/dockerfiles` — `backend/Dockerfile` (root context, `uv sync --frozen --no-dev`, commit `backend/uv.lock`), `gateway/Dockerfile`, `frontend/Dockerfile` + `output: 'standalone'` in `next.config.mjs`, one root `.dockerignore`; `docker-compose.yml:152-153` comment updated. *(recommended)* `Settings.vaivia_env` + boot refusal when it is `production` and `gateway_shared_secret` is empty (`core/config.py:57-60`, `api/middleware.py:67-68`), mirroring `gateway/src/config.ts:29-37`, tested like `gateway/test/config.test.ts:6-14`. Done when each image boots locally and its healthz answers.
- [ ] D2 `feat/prod-compose` — `infra/compose.prod.yml` (caddy + three app services; the `environment:` block; neo4j image pinned; body-checking healthchecks; logging caps; `/srv/vaivia/{documents,migrations}` mounts), `profiles: ["dev"]` on graphhopper/postgis and the `:1-3` header in the dev file, `infra/Caddyfile` (`handle_path /api/*`, `flush_interval -1`), `infra/deploy.sh` (preflight → migrate → pull → up → healthz + `gds.version()`), `infra/backup.sh`, `docs/deploy.md` with the once-only bootstrap (`deploy` user, ufw 22/80/443, `/srv/vaivia/{.env,documents,migrations,backups}`, first migrations from the workstation per Phase 0, GDS jar per `CONTRIBUTING.md:94`). Done when the prod compose runs on the laptop with `DOMAIN=localhost` and a streamed `/chat` answer arrives token by token through Caddy. Its quick-tunnel and hosted-Supabase laptop beta is replaced by Stage 1's L2; the `tunnel` profile and the images stay.
- [ ] D3 `feat/ci-deploy` — Stage 2 (VPS). `images` (GHCR push, `permissions: packages: write`, packages public) and `deploy` jobs in `ci.yml`, both `if: github.ref == 'refs/heads/main'`, `deploy` `needs:` all five; secrets/vars as listed; `main`'s required status checks on GitHub updated to the four suites + `images` (`deploy` is **not** required — it never runs on a PR); VPS bootstrapped per `docs/deploy.md`. First real deploy = `v0.1.0`; rollback rehearsed once with `deploy.sh <previous sha>` on the live box. Fix `CONTRIBUTING.md:256`, `:319`, `:379` ("three" jobs — four, five with `images`) in the same PR.
- [ ] D4 Stage 2 (VPS): `feat/publish-pack` (was `publish-catalogue`; renamed 2026-09-02 by Phase 12) — `infra/publish-pack.sh` (rsync `packs/<run_id>/` + places/starts load through the tunnel → backend reload → audit, `--dry-run`); first fill over the tunnel (schema, both regions' places and starts, embeddings, the pack); the backend's `/healthz` reports the pack `run_id`; an on-demand route's geometry served over `https://<domain>/api`. Until slice 7 of Phase 12 lands, the catalogue documents ship alongside the pack. Go-live checks in this plan: `GATEWAY_DEV_NO_AUTH` absent, hosted JWKS, `ALLOWED_ORIGINS`, Supabase Site URL / redirect URLs pointed at `<domain>` (the confirm-email flow, Phase 5's sign-in bullet), post-deploy e2e green. E5 decided before this lands.
- [ ] D5 `chore/backups-and-uptime` — Stage 2 (VPS); Stage 1's restore rehearsal is L3. `backup.sh` in cron (keep 14); heartbeat cron → healthchecks.io, e-mail verified by stopping the backend for six minutes; **one restore rehearsed**: last night's `pg_dump` into the local Supabase, `scripts.smoke_supabase` green; date recorded here. Closes Phase 6's deploy line.

## Blockers (carried over from handoff.md, 2026-10-08)

- ~~**high** — the OpenAI API key was shared in plaintext.~~ Rotated 2026-10-09.
- ~~**high** — the Supabase account password was shared in plaintext.~~ Closed 2026-10-09: the hosted projects it belonged to are deleted, and the account signs in through GitHub with two-step login. The old text stays in the git history of `handoff.md`, harmless now.
- v0.1.0 is tagged on `a8ddd98` and pushed, so production has a release to roll back to.

## Not bugs

- Supabase auth is parked locally: `GATEWAY_DEV_NO_AUTH=true` runs everything as `dev-local-user`; the gateway refuses it in production.
