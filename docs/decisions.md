# Decisions

Owner-ratified rules moved out of CLAUDE.md (2026-10-20), unchanged. Read the
part that covers an area before changing it. Add new lasting decisions here.

## Architecture (owner-ratified)

- The Fastify gateway is the only public service and holds no business logic (auth, rate limits, origins, quota pre-check, SSE proxy). Backend and Neo4j are internal; the backend trusts only the gateway.
- The LLM never sees or writes Cypher. Structured outputs give pydantic intents (`backend/chat/intents.py`); Python (`chat/composer.py`) maps them onto named templates. Never add an intent field that carries a query, template name or database id. Out-of-scope or adversarial input becomes `Clarify` and runs no query.
- OpenAI strict schemas reject `oneOf` and `discriminator`: send every schema through `to_strict_schema()`.
- After changing prompts or intents, `check_intents_live` must stay 7/7 `clarify`. Extend `backend/fixtures/golden_questions.json` with new intent fields. Full `eval_golden` runs append to `backend/eval_runs.jsonl`; `--only` runs do not.
- Per-user daily LLM cost caps are checked before every OpenAI call. Chat history, usage and quotas live in Supabase (`infra/supabase/migrations/`). `/chat` streams SSE end to end.
- The route document is the product (`docs/route-document.md`). PostGIS holds the value; Neo4j, the API and the frontend only read the document. A field a reader needs goes into the document (`pipeline/schemas/route-document.schema.json`, versioned, licence and provenance inside).
- The user's words are read literally (owner, 2026-10-19): "no asphalt" is a hard limit (at most 5% of the way, a crossing); if nothing fits nearby, start further away rather than give in. "Nature walk" may include some asphalt if the outing as a whole is immersive. "About two hours" is a window (1.25-3 h), not a cap at 2.
- The pack planner draws every route at ask time, A-to-B included (`shared/routes/`, `docs/route-design.md`). A route id comes from its geometry, never a sequence or `run_id`.

## Pipeline (details in `pipeline/docs/metadata-rules.md`)

- Migrations are `pipeline/sql/v2/NNNN_*.sql`: add a file, never edit an applied one. `migrate.py` replays the whole chain in one transaction after dropping every view it creates, so a new view may stack on an older one. Views are `DROP VIEW IF EXISTS` + `CREATE VIEW`, never `CREATE OR REPLACE` (except `qa.latest_run`).
- Look before repairing: detectors write `qa.finding`, repairs write `qa.fix` with before/after and honour `--dry-run`. Tolerances come from a measured distribution, never a guess.
- Refresh the review bundle after every step that changes the store. Its `README.md` is generated; `review/REVIEW.md` is hand-written. Every styled field needs a `*_class`/`*_band` twin with a leading digit.
- Pipeline tests are pure and never touch a database (CI has no PostGIS). Every curated row carries its `run_id`.

## Graph

- Cypher lives in `.cypher` files under `backend/graph/`; query templates are `// name: <x>` in `queries.cypher`, run via `db.run_named`, parameters only. Guard tests in `tests/test_query_loader.py` block writes, semantic edges in paths, and unbounded traversals (`*..100`).
- Ingestion is idempotent (`MERGE` on stable ids) and offline in dev/CI (`--mock`). Never merge OSM and Trailforks nodes.
- Trailforks needs written consent we do not have (`docs/licensing.md`); no Trailforks data has ever entered the system. Wire nothing new to it.
- `Intersection`/`CONNECTS_TO` and the GDS plugin remain only for `scripts.check_graph_connectivity`. Semantic search returns 503 while the vector index is empty. Hazards are season-scoped (`hazards_<season>`, `seasonal_hazards` is the union).

## Workflow and gotchas

- No GitHub CI (owner's call 2026-10-18; `ci.yml` is manual-only): `infra/check.sh` green locally replaces "CI green" wherever `docs/plan.md` says it, and every PR body says it ran. Never push with `--no-verify` to skip a failing check.
- Branch from `develop`, PR to `develop`. `main` is production: reached only by a release PR or a `hotfix/…` branch (merged back to `develop`). Conventional Commits; branches `feat/ fix/ docs/ chore/`.
- Compose needs `--env-file .env` because the file lives in `infra/`. PostGIS listens on 5433; local Supabase owns 5432.
- Python: type hints on public functions, async for I/O, Black + Ruff. Gateway/frontend: TypeScript strict.
- When a change affects the data model, queries or fragilities, update `docs/` (pipeline changes: `pipeline/docs/`).
- `docs/explain/` HTML explainers (`/explain-doc`) are allowed; they are not tracking files.
