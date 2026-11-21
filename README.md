# VaiVia

**Describe an outing in plain words; get a route drawn for you, now, over real OSM paths.**

> *"A mountain bike loop near Lake Como, about three hours, with a hut to eat at."*
> *"A nature walk from Bergamo, no asphalt."*
> *"Two hours out and back to a lake I can swim in, not far from Lecco."*

VaiVia is a chat route planner for hikers, trail runners and mountain bikers in Lecco
and Bergamo. A Next.js chat UI, a Fastify gateway that is the only public service, a
FastAPI backend, and a route planner (`shared/routes/`) that draws each route when you
ask, over a network the pipeline builds from OpenStreetMap in PostGIS. Answers stream
token by token.

[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/)
[![Neo4j 5.x](https://img.shields.io/badge/neo4j-5.x-green.svg)](https://neo4j.com/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.110+-teal.svg)](https://fastapi.tiangolo.com/)
[![Next.js](https://img.shields.io/badge/Next.js-15-black.svg)](https://nextjs.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

**Status:** open beta on vaivia.dev (sign up on the site). See [`docs/ROADMAP.md`](docs/ROADMAP.md).

---

## How a route is made

`pipeline/` cleans OSM into PostGIS and exports a binary **pack**: the routable network
as numpy arrays. The backend loads the pack at startup. When you ask, the model turns
your words into a validated intent, Python compiles it into numbers, and the planner
draws up to three routes over the pack in memory. Neo4j holds OSM places and the routes
users save. Details: [`docs/route-design.md`](docs/route-design.md),
[`docs/architecture.md`](docs/architecture.md).

---

## Two guarantees the architecture exists to enforce

### 1. The browser never reaches anything but the gateway

The Fastify gateway is the only public service and carries **no business logic**. It
verifies Supabase sign-in tokens (against the JWKS, with `iss` and `aud` pinned),
rate-limits per user with an IP fallback, enforces an origin allowlist, pre-checks the
per-user daily LLM cost quota, and proxies four path prefixes: `/trails`, `/routes`,
`/chat`, `/feedback`. Everything else 404s. The backend trusts only a shared-secret hop
and never parses a token.

### 2. The LLM never sees or writes Cypher

The model's only structured output is a plan of validated subqueries
(`TrailSearchIntent | OutingIntent | RouteIntent | SemanticThemeIntent |
ClarifyIntent`). Python, not the model, merges them and maps the result onto the planner
or onto named, read-only, parameterized templates in `backend/graph/queries.cypher`. No
intent field can carry a query, a template name or a database id. A single `Clarify`
anywhere poisons the whole plan and runs nothing. Against the live API, 7 of 7 injection
and jailbreak payloads were contained this way. Guard tests fail the build if a template
writes, traverses a semantic edge inside a path, or leaves a traversal unbounded.

The full list of owner-ratified rules is [`docs/decisions.md`](docs/decisions.md).

---

## Architecture

```
Browser (static Next.js on Cloudflare Pages, MapLibre)
   │  HTTPS + Supabase sign-in token, SSE
   ▼
Gateway (Fastify, TS)        ONLY public service; token · rate limit · origin · quota · SSE proxy
   │  shared secret, Docker network only
   ▼
Backend (FastAPI, Python)    intents → composer → pack planner or named Cypher templates
   ├──▶ Neo4j 5 + APOC        places, saved routes, vector index
   └──▶ Supabase Postgres     auth, chat history, usage ledger, quotas, favorites, feedback

pipeline/ ──▶ PostGIS ──▶ exports: pack, route documents, Neo4j load
```

Design: [`docs/plan.md`](docs/plan.md) · Graph model:
[`docs/architecture.md`](docs/architecture.md) · Known failure modes:
[`docs/fragilities.md`](docs/fragilities.md) · Deploy: [`docs/deploy.md`](docs/deploy.md)

---

## Quick start

Prerequisites: Python 3.11+ and [uv](https://docs.astral.sh/uv/), Node 22, Docker, the
Supabase CLI. For chat: an OpenAI API key.

Follow the "Commands" list in [`CLAUDE.md`](CLAUDE.md) (install, run, test). In short:

```bash
cp .env.example .env      # NEO4J_PASSWORD and POSTGIS_PASSWORD are required
docker compose --env-file .env -f infra/docker-compose.yml up -d neo4j postgis
(cd infra && supabase start)
cd backend && uv sync && uv run uvicorn api.main:app --reload    # docs at :8000/docs
cd gateway && npm ci && npm run dev
cd frontend && npm ci && npm run dev                             # http://localhost:3000
```

Routes need a pack: set `PACK_DIR` to one. Without it the backend refuses outing asks
in words. Ingestion for local dev stays offline (`--mock`).

---

## Repository layout

```
VaiVia/
├── pipeline/        # OSM → PostGIS → pack and route documents (its own uv project)
├── shared/routes/   # vaivia_routes: the pack planner both uv projects use
├── backend/         # FastAPI: chat, planner wiring, Neo4j layer, scripts, evals
├── gateway/         # Fastify (TS): auth, rate limit, origin, quota, SSE proxy
├── frontend/        # Next.js + MapLibre: chat, cards, map, Playwright e2e
├── infra/           # compose files, deploy and backup scripts, Supabase migrations
├── docs/            # design, decisions, roadmap, plans, runbooks
└── CLAUDE.md        # commands and workflow; rules in docs/decisions.md
```

---

## Testing and evaluation

```bash
bash infra/check.sh --all     # lint, unit tests and the frontend build, fully offline
```

The git hooks in `.githooks/` run it on commit and push; there is no GitHub CI.

```bash
# end-to-end against a running stack (add E2E_LIVE=1 to spend one real OpenAI turn)
cd frontend && E2E_EMAIL=… E2E_PASSWORD=… npm run test:e2e

# golden dataset: does the model decompose questions correctly?
# --graph adds live retrieval, --answers grades the answer, --only <ids> reruns a few
cd backend && uv run python -m scripts.eval_golden

# adversarial containment: costs money, needs OPENAI_API_KEY, must stay 7/7 clarify
cd backend && uv run python -m scripts.check_intents_live
```

Run the last two after touching prompts or intents, and extend
`backend/fixtures/golden_questions.json` when adding an intent field.

---

## Data and licensing

The code in this repository is MIT-licensed (see [`LICENSE`](LICENSE)). The data it
uses is not covered by that licence:

- **OpenStreetMap** data is © OpenStreetMap contributors, under the
  [Open Database Licence (ODbL)](https://www.openstreetmap.org/copyright). Anything you
  publish that is derived from it must attribute OSM and respect the ODbL's share-alike
  terms.
- **Trailforks**: no data is used. A synthetic test fixture
  (`backend/fixtures/trailforks_mock.json`) remains for tests. See
  [`docs/licensing.md`](docs/licensing.md).

Respect the Overpass API's usage policy: send a descriptive `User-Agent`
(`OVERPASS_USER_AGENT`) and do not hammer it.

---

## Contributing

Pull requests are welcome. Read [`CONTRIBUTING.md`](CONTRIBUTING.md) and
[`docs/decisions.md`](docs/decisions.md), which lists the rules that are easiest to
break by accident.

---

## License

MIT — see [`LICENSE`](LICENSE).
