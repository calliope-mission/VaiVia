# Design doctrine

The lasting design choices for VaiVia, first ratified 2026-08-15. Owner-ratified rules
are in `docs/decisions.md`. Step order is in `docs/ROADMAP.md`; the work is in
`docs/plans/` (finished plans in `docs/plans/done/`). Deploy commands are in
`docs/deploy.md`.

## Product decisions

| Decision | Choice |
|---|---|
| Ambition | Public beta: real users, abuse protection, LLM cost caps. Closed beta live on vaivia.dev since 2026-10-16 |
| UX | Chat first. One layout at every width: the conversation is the base layer, the composer never leaves the bottom, a route card opens in place with its own map |
| Frontend | Next.js as a static export (`output: 'export'`). **Rule: no Next.js server features** (no route handlers, SSR or middleware), so the same build can become an Android app |
| Gateway | Fastify. Sign-in check, rate limits, origins, quota pre-check, SSE proxy. **No business logic** |
| Backend | FastAPI. Runs the chat, draws routes over the pack, reads Neo4j |
| Routes | The pack planner (`shared/routes/`) draws every route at ask time, A-to-B included (`docs/route-design.md`) |
| Geodata | PostGIS, filled by `pipeline/`. It holds the value; the pack, route documents and Neo4j are rebuilt from it |
| Graph DB | Neo4j 5 Community + APOC: OSM places and saved routes (`docs/architecture.md`). GDS only for `scripts.check_graph_connectivity` |
| Accounts and history | Supabase: sign-in, chat history, quotas, cost ledger, favorites, feedback |
| LLM | OpenAI: structured-output intents; `text-embedding-3-small` |
| Data | OSM (ODbL), Copernicus GLO-30, GTFS, Wikipedia/Wikidata text on some places. No Trailforks data (`docs/licensing.md`) |
| Area | Lecco and Bergamo (`REGIONS`) |
| Streaming | SSE end to end |
| Environments | **One: production**, from `main`. Development is the local stack (`infra/docker-compose.yml` + `cd infra && supabase start`), gated by `infra/check.sh`. No staging until a second person deploys or a release breaks production twice |
| Branches | `main` is production (release PRs and `hotfix/*` only). `develop` is the default; every PR targets it (`docs/decisions.md`) |

## Target architecture

```
Browser (static Next.js on Cloudflare Pages)
   │  HTTPS + Supabase sign-in token, to api.vaivia.dev
   ▼
Cloudflare Tunnel (Stage 1) or Caddy (Stage 2) ── Fastify GATEWAY (the only public service)
   │   • token check (JWKS), origin/CORS control
   │   • per-user + per-IP rate limits, daily LLM quota check (Postgres)
   │   • request ids, structured logs, SSE passthrough
   ▼  Docker network only
FastAPI BACKEND
   │   • /chat: OpenAI intents (NEVER Cypher) → composer → planner or named templates
   │   • draws routes over the pack, loaded at startup
   ├──▶ Neo4j (places, saved routes)
   └──▶ Supabase Postgres (history, quotas, ledger)

pipeline/ → PostGIS → exports: pack, route documents, Neo4j load
```

Security: browsers reach only the gateway. The backend trusts only the gateway (shared
secret + network) and refuses to boot in production without the secret. LLM calls run
on the server, behind per-user cost caps checked before each call.

## The LLM boundary

`backend/chat/intents.py` defines the pydantic intents (`TrailSearchIntent`,
`OutingIntent`, `RouteIntent`, `SemanticThemeIntent`, `ClarifyIntent`) inside a
`PlanEnvelope`. `backend/chat/composer.py` (Python, not the model) merges them and maps
the result onto the planner or named templates in `backend/graph/queries.cypher`. The
rules are in `docs/decisions.md`, Architecture.

## Deploy strategy

Revised 2026-10-01 for the experiment ahead: **a database that grows a lot under a
self-improving agent, with few users**. Storage, memory and long jobs matter; request
scaling does not. So data and API live on machines we control, the static frontend on
Cloudflare Pages, and accounts on Supabase.

**Stage 1 (live since 2026-10-16):** the owner's laptop behind the named Cloudflare
Tunnel, local Supabase, frontend on Pages. Details and progress: `docs/plans/deploy.md`.

**Stage 2 (not started):** one server, same design.

| Decision | Choice | Why |
|---|---|---|
| Server | one EU VPS (8–16 GB RAM, ≥ 160 GB disk, provider snapshots on); a dedicated box when the graph outgrows it | memory and disk are the cost drivers, both cheapest unmanaged |
| Services | caddy or tunnel, gateway, backend, neo4j, postgis, a `jobs` container (pipeline, later the agent) | PostGIS holds the value; an agent improving the data needs the store on the server |
| Map files | Cloudflare R2, PMTiles (later) | replaces `tile.openstreetmap.org`, whose policy does not allow app traffic |
| Compose | `infra/docker-compose.yml` (dev) + `infra/compose.prod.yml` overlay | the overlay sets every in-network address in `environment:`, which beats `env_file`; one neo4j definition so settings cannot drift |
| Neo4j | self-hosted Community, image pinned | Aura rejected 2026-10-01: free tier already exceeded, no server config, GDS paid. Neo4j is a reader rebuilt from PostGIS, so it holds nothing irreplaceable |
| Images | `vaivia-{backend,gateway,jobs}:<sha>` from the repo root context, one root `.dockerignore` | how they reach the server is open (GitHub CI is off; `docs/plans/deploy.md` D3) |
| Gateway reachability | the Docker network + the front door only | `trustProxy` is safe only while nothing else can set `X-Forwarded-For`; one replica, since rate limits are in-process |
| Health | compose healthchecks that match the **body** | backend `/healthz` answers 200 with `"database":"down"`, so probes match `"database":"up"` and a pack `run_id` |

### Publishing data

The pack and the Neo4j rows must agree, so the order is the rule: **export** into a new
`data/packs/<run_id>/` → **load** Neo4j from the same run → **flip**
`ln -sfn <run_id> data/packs/current` → **reload** the backend → **audit**. Keep the
last two runs. Saved routes' documents live in `data/documents/` and are never pruned.
**Never run `trailforks_ingest --mock` against production**: the fixture is synthetic.

### Backups, restore, rollback

| Store | Irreplaceable | Backup | Restore |
|---|---|---|---|
| PostGIS (network, places, everything the agent improves) | **yes** | `infra/backup.sh` nightly `pg_dump`, copied to R2 | `pg_restore`, pipeline tests + one export green |
| Supabase Postgres `public` and `auth` | **yes** | `backup.sh` (`auth` when `SUPABASE_DOCKER_NETWORK` is set) | `pg_restore` into a local stack, `scripts.smoke_supabase` green |
| Saved routes' documents | yes | in the nightly set | copy back |
| Neo4j | no, rebuilt from PostGIS | `backup.sh` with `BACKUP_NEO4J=true` (stops it for about a minute) | re-publish, or load the dump |
| Packs | no, exported from PostGIS | the last two runs on disk | flip `current` back |
| Env files, GDS jar | small, hand-made | password manager | rewrite |

Rehearsed on the laptop 2026-10-13 (`docs/plans/deploy.md` L3). App rollback:
`deploy.sh <previous sha>`. Images are immutable by sha and migrations are additive, so
the previous image runs on the newer schema. A drop or rename ships one release after
its last reader is gone. Frontend rollback: Pages keeps every deployment.

### Deliberately not built

| Not built | Instead | Build it when |
|---|---|---|
| Staging | `infra/check.sh` + the local stack + `npm run test:e2e` | a second person deploys, or a release breaks production twice |
| Managed Neo4j, PaaS for the API | one machine | users, not data, become the scaling problem |
| Swarm / k8s / blue-green | compose; seconds of restart | not at this scale |
| Log shipping, dashboards | `docker compose logs` + request ids | a user problem the logs cannot answer by hand |
| Auto-rollback | `deploy.sh <sha>` by hand | it has been needed three times |
| Secrets manager, Terraform | env files `chmod 600` | a second operator or a second server |
| A tile server | PMTiles on R2 | tiles must be generated per request |

## Release process

1. `develop` is green: `bash infra/check.sh --all`. `docs/ROADMAP.md` says what ships.
   The PR body lists the migrations the release needs.
2. `cd frontend && npm run test:e2e` against the local stack. Run
   `eval_golden --graph --answers`; `scripts.check_intents_live` 7/7 `clarify` when a
   prompt or intent changed.
3. New migration: additive and idempotent. New env var: in the env file **before**
   merging, and in the `deploy.sh` preflight in the same PR.
4. PR `develop → main` titled `release: vX.Y.Z`; merge (no rebase, no cherry-pick).
   Pages builds the frontend from `main`.
5. Deploy by hand (`docs/deploy.md`). Then `git tag -a vX.Y.Z <merge sha>` and push the
   tag. If production breaks, `deploy.sh <previous sha>` and fix forward on `develop`.
6. `E2E_BASE_URL=https://vaivia.dev E2E_LIVE=1 npm run test:e2e` with the production
   test account.

**Hotfix:** `git switch -c hotfix/<x> main` → PR to `main` → merge → deploy →
`git switch develop && git merge main` in the same sitting. Tag with a patch bump.

## Phase numbers in code comments

0–5 `done/foundations`, 6 `beta-hardening`, 7 `done/bergamo-refactor`, 8 `evals`,
9 `deploy`, 10 `planner-themes`, 11 `done/one-ui`, 12 `done/on-demand-routes`.

## Later (not on the roadmap yet)

- **Phase 13, own map files.** Move the basemap off `tile.openstreetmap.org`
  (`frontend/components/MapView.tsx`). M1 a PMTiles basemap on R2, read by MapLibre with
  the `pmtiles` protocol, attribution unchanged. M2 terrain tiles, 3D terrain off by
  default. M3 live location while the page is open; sharing it through Supabase
  Realtime.
- **Phase 14, Android app.** The backend does not change. A1 a Trusted Web Activity of
  the site on Play internal testing, no background location. C1 Capacitor, only when C2
  is needed (`https://localhost` in `ALLOWED_ORIGINS`, App Links for auth mails). C2
  background location and offline map packs; Play reviews background location strictly.
- **Phase 15, self-improving agent.** Not designed. Standing constraints: it writes to
  PostGIS only, never Neo4j; it follows "look before repairing" (`docs/decisions.md`,
  Pipeline); it runs where the pipeline runs; its changes reach the chat only through a
  publish. Open: what it reads, what it may change without review.
