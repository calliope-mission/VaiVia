# Deploy runbook

How VaiVia runs outside the dev stack. The decisions and their reasons are in
`docs/plan.md` ("Deploy strategy", Phase 9); this file is the commands.

```
browser ──▶ Cloudflare Pages            static frontend (frontend/out)
        ──▶ Supabase (hosted)           sign-in, chat history, quotas
        ──▶ front door ──▶ gateway ──▶ backend ──▶ neo4j
                                          │          postgis ◀── jobs (pipeline)
            caddy | tunnel | tunnel-quick   └── pack + documents (host dirs)
```

One compose project, two files: `infra/docker-compose.yml` (neo4j, postgis —
shared with dev) + `infra/compose.prod.yml` (backend, gateway, jobs, the front
doors). The **front door** is a profile, chosen by `FRONT_DOOR` in the env file:

| `FRONT_DOOR` | What | When |
|---|---|---|
| `caddy` | Caddy on 80/443 for `SITE_ADDRESS`, automatic TLS | a server with a domain; or `localhost` for a laptop check |
| `tunnel-quick` | Cloudflare quick tunnel: random `https://*.trycloudflare.com`, no account, no open ports | **the laptop beta**, before there is a domain |
| `tunnel` | a named Cloudflare Tunnel (`CLOUDFLARE_TUNNEL_TOKEN`) at `api.<domain>` | once the domain is on Cloudflare — laptop or server |

Everything secret lives in **one env file** (template: `infra/prod.env.example`),
never in the repo, an image or CI.

---

## 1. Laptop check (nothing public)

Proves the production images and wiring on this machine. Uses the dev
Neo4j/PostGIS volumes, so the passwords are the dev ones.

```bash
# an env file OUTSIDE the repo, from the template
cp infra/prod.env.example ~/vaivia-local.env      # then fill it in:
#   FRONT_DOOR=caddy  SITE_ADDRESS=localhost  HTTP_PORT=8080  HTTPS_PORT=8443
#   PACK_HOST_DIR=<a pack dir, e.g. pipeline/packs/pack-parity>
#   DOCUMENTS_HOST_DIR=<an empty dir>   VAIVIA_ENV_FILE=<this file's path>
#   NEO4J_PASSWORD / POSTGIS_PASSWORD = the dev ones (the volumes keep them)
#   NEO4J_HTTP_PORT / NEO4J_BOLT_PORT / POSTGIS_PORT = the dev ones too: the
#     neo4j/postgis containers are SHARED with dev, and an env file without
#     them recreates neo4j on the default ports, cutting off the dev backend
#   ALLOWED_ORIGINS=http://localhost:3000

VAIVIA_HOME=. COMPOSE_DIR=infra VAIVIA_ENV_FILE=~/vaivia-local.env \
  infra/deploy.sh local --build

curl -k https://localhost:8443/healthz             # {"status":"ok","database":"up","pack":"…"}
```

`DATABASE_URL` is either the hosted Supabase or, with `infra/compose.laptop.yml`
added, the local one by container name (section 2): the backend encrypts every
Postgres connection except loopback and single-label Docker names
(`backend/core/pg.py`), and the local Supabase speaks no TLS.

Stop: `docker compose -f infra/docker-compose.yml -f infra/compose.prod.yml --env-file ~/vaivia-local.env --profile caddy down`
(the dev neo4j/postgis volumes are untouched).

## 2. Laptop on vaivia.dev (public, no server)

`vaivia.dev` from this laptop: Cloudflare Pages serves the frontend from
`main`, the named tunnel `vaivia-laptop` carries `api.vaivia.dev` to the
gateway and `auth.vaivia.dev` to the LOCAL Supabase Auth. **Up only while the
laptop is on and awake.** Every request still goes through the gateway's
sign-in, rate limits and daily cost caps. Closed beta: signups are off, the
owner creates each tester. Plan: `docs/plans/deploy.md`, Stage 1.

### Once

1. **Local Supabase keys.** `config.toml` reads the JWT secret and both API
   keys from the environment, because the built-in ones are public. They live
   in `supabase.env` in the repo root (gitignored, kept out of images by `.dockerignore`) (`SUPABASE_AUTH_JWT_SECRET`,
   `SUPABASE_AUTH_PUBLISHABLE_KEY` = `sb_publishable_…`,
   `SUPABASE_AUTH_SECRET_KEY` = `sb_secret_…`), never in the repo.
   `signing_keys.json` sits next to `config.toml` (gitignored); the gateway
   trusts only those keys (JWKS).
2. **Env file** `prod.env` in the repo root (gitignored) from `infra/prod.env.example`:
   `FRONT_DOOR=tunnel`, `CLOUDFLARE_TUNNEL_TOKEN`, a fresh
   `GATEWAY_SHARED_SECRET`, `ALLOWED_ORIGINS=https://vaivia.dev`,
   `DATABASE_URL=postgresql://postgres:postgres@supabase_db_vaivia:5432/postgres`,
   `SUPABASE_URL=https://auth.vaivia.dev`, the dev Neo4j/PostGIS passwords
   **and ports** (as in section 1), `OPENAI_API_KEY`, `PACK_HOST_DIR`,
   `DOCUMENTS_HOST_DIR`, `VAIVIA_ENV_FILE`.
3. **Tunnel public hostnames** (Zero Trust → Networks → Tunnels →
   `vaivia-laptop` → Public hostname), in this order:
   - `api.vaivia.dev` → `HTTP` `gateway:3001`
   - `auth.vaivia.dev`, path `^/auth/v1/(token|user|logout|settings)$` →
     `HTTP` `supabase_kong_vaivia:8000`. Everything else on that hostname,
     `/auth/v1/admin/*` and `/rest/v1` included, falls through to the
     tunnel's catch-all 404.
4. **Pages variables** (`vaivia` → Settings → Variables, Production):
   `NODE_VERSION=22`, `NEXT_PUBLIC_GATEWAY_URL=https://api.vaivia.dev`,
   `NEXT_PUBLIC_SUPABASE_URL=https://auth.vaivia.dev`,
   `NEXT_PUBLIC_SUPABASE_ANON_KEY` = the publishable key. Then retry the
   latest deployment: the values are baked in at build time.
5. **Testers:** Studio (`http://127.0.0.1:54323`) → Authentication → Add user,
   with "Auto Confirm User"; send the password by hand.

### Each time

```bash
# from the repo root
set -a && . ./supabase.env && set +a && (cd infra && supabase start)
VAIVIA_HOME=. COMPOSE_DIR=infra COMPOSE_OVERLAY=infra/compose.laptop.yml \
  VAIVIA_ENV_FILE="$PWD/prod.env" infra/deploy.sh laptop --build
```

`VAIVIA_ENV_FILE` must be an absolute path: compose resolves a relative
`env_file` against `infra/`, not the repo root.

Supabase must be up first: the overlay joins its Docker network
(`supabase_network_vaivia`), and compose refuses to start without it. Start
Supabase **with the env file loaded** every time, or it comes back on the
public default keys.

Stop being public: `docker compose -f infra/docker-compose.yml -f infra/compose.prod.yml -f infra/compose.laptop.yml --env-file prod.env --profile tunnel stop tunnel`.

Checks after a change: `https://auth.vaivia.dev/auth/v1/admin/users` → 404;
a sign-up from the site → "Signups not allowed"; Studio and Postgres
(`54323`, `54322`) are not reachable from another device. The Supabase CLI
publishes them on every interface, so keep Windows' firewall on for public
networks.

### Backups

Here the accounts live on the laptop, so a lost disk loses every tester.
Windows Task Scheduler runs **"VaiVia nightly backup"** at 03:30 (or as soon
as the laptop is on again): `infra/laptop-backup.sh` → `infra/backup.sh`.

- What: PostGIS, Supabase `public` + `auth` (on `SUPABASE_DOCKER_NETWORK`),
  Neo4j (`BACKUP_NEO4J=true`), the saved documents. About 300 MB a set.
  **Neo4j stops for about a minute** for its dump (Community cannot dump a
  running database), so chat answers fail during that minute.
- Where: `BACKUP_DIR` (`C:/Users/OAV/.vaivia/backups`), the newest 14 sets;
  log in `backup.log` there. Off the laptop: R2 bucket `vaivia-backups` via
  rclone, kept 14 days (`REMOTE_KEEP_DAYS`), when `RCLONE_REMOTE=r2:vaivia-backups`
  is in `prod.env`. The R2 credentials are in `backup.env` in the repo root
  (gitignored), not in `prod.env`, so the services never see them:

  ```
  RCLONE_CONFIG_R2_TYPE=s3
  RCLONE_CONFIG_R2_PROVIDER=Cloudflare
  RCLONE_CONFIG_R2_ACCESS_KEY_ID=<R2 API token: Access Key ID>
  RCLONE_CONFIG_R2_SECRET_ACCESS_KEY=<R2 API token: Secret Access Key>
  RCLONE_CONFIG_R2_ENDPOINT=https://<account id>.r2.cloudflarestorage.com
  RCLONE_CONFIG_R2_NO_CHECK_BUCKET=true
  ```
- Not encrypted (owner's call, 2026-10-13): the sets hold emails and password
  hashes, so the R2 token and the Cloudflare login (two-step) are the guard.
- rclone: `rclone.exe` in `C:/Users/OAV/bin` (the wrapper adds `~/bin` to PATH,
  since the scheduled task's bash may not).
- By hand: `bash infra/laptop-backup.sh`.

Restore (rehearsed 2026-10-13, every count matched the live store):

```bash
# Supabase: into a scratch database first, compare, then the real one
docker exec supabase_db_vaivia psql -U postgres -c "CREATE DATABASE restore_check"
docker run --rm --network supabase_network_vaivia -v "<set dir>:/b:ro" postgres:17-alpine \
  pg_restore -d postgresql://postgres:postgres@supabase_db_vaivia:5432/restore_check --no-owner /b/supabase.dump
# PostGIS
docker exec vaivia-postgis psql -U vaivia -d postgres -c "CREATE DATABASE restore_check"
docker exec -i vaivia-postgis pg_restore -U vaivia -d restore_check --no-owner < <set dir>/postgis.dump
# Neo4j: stop it, then load over the live database
docker compose ... stop neo4j
docker compose ... run --rm --no-deps --user 7474:7474 --entrypoint neo4j-admin \
  -v "<set dir>:/backups:ro" neo4j database load neo4j --from-path=/backups --overwrite-destination=true
docker compose ... start neo4j
```

"Schema public already exists" and "permission denied to change default
privileges" from the Supabase restore are expected (a fresh database has
`public`; the defaults belong to Supabase's own roles).

The quick-tunnel beta (`tunnel-quick`, `infra/laptop-publish.sh`, hosted
Supabase) still works but is replaced by this section.

## 3. Server (later — Phase 9 D3/D4)

Bootstrap once, on a fresh Ubuntu VPS:

```bash
adduser --disabled-password deploy && usermod -aG docker deploy   # docker installed first
ufw allow 22,80,443/tcp && ufw enable                              # 80/443 only for FRONT_DOOR=caddy
install -d -o deploy -m 750 /srv/vaivia /srv/vaivia/{data/packs,data/documents,backups,supabase}
# as deploy: /srv/vaivia/.env from infra/prod.env.example, chmod 600
# CI copies docker-compose.yml, compose.prod.yml, Caddyfile, *.sh and
# supabase/migrations into /srv/vaivia on every deploy (D3)
```

The data (D4): restore PostGIS from the workstation's dump
(`pg_dump -Fc` → `scp` → `docker compose … exec -T postgis pg_restore …`),
copy the GDS jar into the `neo4j_plugins` volume (CONTRIBUTING.md, "Start
Neo4j"), then the first `infra/publish-pack.sh`. Then `deploy.sh <sha>`.

## 4. Operate

| Task | Command |
|---|---|
| Deploy a version | `deploy.sh <sha>` (CI does it on merge to `main`, D3) |
| Preflight only | `deploy.sh <sha> --check` |
| Roll back | `deploy.sh <previous sha>` — migrations are additive, the old image runs on the newer schema |
| Logs | `docker compose … logs <service> --since 1h \| grep <request-id>` |
| Backup | `infra/backup.sh` — PostGIS + Supabase `public` (+ `auth` on the laptop) + saved documents (+ Neo4j with `BACKUP_NEO4J=true`) → `backups/<stamp>/`, keeps 14, copies to R2 when `RCLONE_REMOTE` is set |
| Restore (rehearse in D5) | `pg_restore` the dump into the local PostGIS / `supabase start` stack, then the pipeline tests / `scripts.smoke_supabase` |
| One-shot pipeline job | `docker compose … --profile jobs run --rm jobs python -m <module>` |

## 5. When the domain exists

1. Put the domain's DNS on Cloudflare.
2. Zero Trust → Networks → Tunnels: create a tunnel, add the public hostname
   `api.<domain>` → `http://gateway:3001`, copy its token into
   `CLOUDFLARE_TUNNEL_TOKEN`; set `FRONT_DOOR=tunnel` (or `caddy` +
   `SITE_ADDRESS=api.<domain>` on a server with ports 80/443).
3. Pages → the project → Custom domains: `<domain>`; connect the project to the
   git repo so `main` builds it, with build variables
   `NEXT_PUBLIC_GATEWAY_URL=https://api.<domain>` and the two Supabase values.
4. `ALLOWED_ORIGINS=https://<domain>`; Supabase Site URL / Redirect URLs → `https://<domain>`.
5. `deploy.sh <sha>` — and `laptop-publish.sh` is no longer needed: the address never changes.
