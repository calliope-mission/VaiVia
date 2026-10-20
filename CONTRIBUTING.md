# Contributing to VaiVia

Thanks for your interest. This document covers local setup, the conventions we
follow, the invariants you must not break, and the pull request process.

Two files are worth reading before you write any code:

- [`CLAUDE.md`](CLAUDE.md) — commands and workflow, stated tersely. It is also
  what AI coding assistants in this repo are bound by.
- [`docs/decisions.md`](docs/decisions.md) — the owner-ratified rules a
  contributor is most likely to break by accident.
- [`docs/plan.md`](docs/plan.md) — the design doctrine and target architecture.
  Read it before any structural change. Step order: [`docs/ROADMAP.md`](docs/ROADMAP.md).

---

## Development setup

### 1. Fork and clone

```bash
git clone https://github.com/<your-username>/VaiVia.git
cd VaiVia
```

### 2. Install dependencies

Backend dependencies are managed with [uv](https://docs.astral.sh/uv/) and
declared in `backend/pyproject.toml`. **Not pip, and there is no
`requirements.txt`.**

```bash
cd backend && uv sync      # creates .venv/ with runtime + dev deps
```

Prefix commands with `uv run` (`uv run pytest`) rather than activating the venv.

Gateway and frontend are plain npm workspaces:

```bash
cd gateway  && npm install
cd frontend && npm install
```

### 3. Start Neo4j

```bash
cp .env.example .env      # NEO4J_PASSWORD is required; there is no default
docker compose --env-file .env -f infra/docker-compose.yml up -d neo4j
```

Run this from the repo root — `--env-file` is required because the compose file
lives in `infra/`. The container needs both **APOC** and **GDS**, and they do not
arrive the same way:

- **APOC is bundled.** The image ships it at `/var/lib/neo4j/labs/` and the
  entrypoint copies it into place on every start. No network involved, so it is
  the only entry in `NEO4J_PLUGINS`.
- **GDS is a download, and it is deliberately *not* in `NEO4J_PLUGINS`.** The
  image ships no GDS jar, so listing it there would refetch it from
  `graphdatascience.ninja` on every single start. The jar lives on the
  **`neo4j_plugins` volume** instead, put there once by hand.

The volume is what makes GDS survive `up -d --force-recreate`, and leaving GDS
out of `NEO4J_PLUGINS` is what makes the volume trustworthy: the entrypoint's
installer runs unconditionally, never checks whether the jar is already present,
and never checks `wget`'s exit status — and `wget --output-document` truncates
its destination *before* the transfer. One 64 MB download dying halfway would
overwrite a working jar with a corrupt one. Losing GDS is not loud: nothing on a
serving path calls it since R7, so the app keeps answering and only
`scripts.check_graph_connectivity` fails.

**Seeding the volume**, once per machine — `RETURN gds.version()` coming back
unknown means it has not been done, or the local copy is gone:

```bash
mkdir -p infra/neo4j/plugins        # ~64 MB, gitignored

# Either copy it out of a container that already has a working GDS. The path
# differs by container: this branch mounts /plugins, but a container created
# before it has the jar under NEO4J_HOME instead, so try both.
docker cp vaivia-neo4j:/plugins/graph-data-science.jar \
          infra/neo4j/plugins/graph-data-science.jar
docker cp vaivia-neo4j:/var/lib/neo4j/plugins/graph-data-science.jar \
          infra/neo4j/plugins/graph-data-science.jar

# ...or fetch it once, to a temp name, so a failed transfer cannot destroy a
# good copy. Match the version to the Neo4j image in infra/docker-compose.yml.
curl -fL --output infra/neo4j/plugins/gds.jar.part \
  https://graphdatascience.ninja/neo4j-graph-data-science-2.13.12.jar \
  && mv infra/neo4j/plugins/gds.jar.part \
        infra/neo4j/plugins/graph-data-science.jar

# then, into the volume:
docker cp infra/neo4j/plugins/graph-data-science.jar vaivia-neo4j:/plugins/
docker restart vaivia-neo4j
```

`infra/neo4j/plugins/` is gitignored: it is a local pin, not a repo artefact.
Keep the copy — it is what makes the next recreate safe. See
`docs/fragilities.md` #16 for why a projection that silently covers less than the
graph matters.

### 4. Start Supabase (auth, chat history, quotas)

Development runs against a **local** Supabase stack, not a hosted project. The
config lives in `infra/supabase/`, so the CLI is pointed at it:

```bash
cd infra && supabase start
supabase status          # prints the URL, the anon/publishable key and the DB URL
```

First run pulls several GB of images; later ones take seconds. `supabase stop`
shuts it down and keeps the data, `supabase stop --no-backup` throws it away.

Two things about this stack are deliberate.

**It signs with ES256.** `infra/supabase/signing_keys.json` holds a locally
generated asymmetric key, so the local Auth service publishes a JWKS endpoint
and the gateway verifies tokens through exactly the code path it uses against a
hosted project. A symmetric local secret would have meant developing against an
auth path that production never runs. **That file is a private key**: it is
gitignored, and it must stay that way. Regenerate with
`supabase gen signing-key --algorithm ES256`.

**Only auth, Postgres and PostgREST are enabled.** Realtime, Storage, Edge
Functions and the analytics collector are switched off in `config.toml`, because
nothing in VaiVia reaches them and every container left running is memory spent
on nothing.

The stack seeds a development account and one stored conversation
(`infra/supabase/seed.sql`), so a fresh clone has something to sign in as and
something to resume:

```
dev@vaivia.local / vaivia-local-dev
```

That password is in the repository on purpose. The stack binds to loopback,
holds nothing but fixture data, and `supabase db reset` recreates it — a shared,
documented local account is what makes the setup reproducible. It follows that
it must never be used for anything that is not this stack. The Playwright suite
signs in as it:

```bash
cd frontend
E2E_EMAIL=dev@vaivia.local E2E_PASSWORD=vaivia-local-dev npm run test:e2e
```

Three of the four tests run against the local stack. The fourth spends a real
OpenAI turn and stays behind `E2E_LIVE=1`.

Migrations under `infra/supabase/migrations/` are applied when the stack starts.
Against a hosted project, apply them with the repo's own runner instead — the
Supabase CLI expects a linked project and its own directory layout:

```bash
cd backend && uv run python -m scripts.apply_migrations
```

### 5. Seed the graph

```bash
cd backend
uv run python -m scripts.init_schema
uv run python -m ingestion.osm_ingest --region Lecco
uv run python -m ingestion.trailforks_ingest --mock
```

Local dev and CI ingestion must stay **offline**: always `--mock` for
Trailforks, never the live API. OSM ingestion does hit live Overpass; it is
idempotent, so re-running is cheap in graph terms but not in Overpass load.

### 6. Run the checks

From `backend/`, before every PR:

```bash
uv run ruff check .
uv run black --check .
uv run pytest tests/ -v
```

And `npm test` in `gateway/` and `frontend/`.

---

## Invariants — do not break these

These came out of an architecture review and are load-bearing. A PR that
violates one will be rejected on principle, not on style.

### The gateway is the only public service, and it holds no business logic

Auth, rate limiting, origin control, quota pre-check, SSE proxying. That is the
whole list. If your change adds domain logic to `gateway/`, it belongs in the
backend instead. Backend and Neo4j stay internal; the backend trusts only the
shared-secret hop and never parses a token.

### The LLM never sees or writes Cypher

`/chat` uses OpenAI structured outputs to decompose a message into validated
atomic pydantic subqueries (`backend/chat/intents.py`). `backend/chat/composer.py`
— Python, not the model — merges them tightest-wins and maps the result onto
parameterized named templates in `backend/graph/queries.cypher`.

**Never add a field to an intent that can carry a query, a template name, or a
database identifier.** That single change would hand the boundary away.
Out-of-scope or adversarial input must resolve to `Clarify`, which poisons the
whole plan so no query runs.

OpenAI's strict structured outputs reject `oneOf` and `discriminator`; run any
new schema you send to the model through `to_strict_schema()`.

### Cypher lives in `.cypher` files

Query-service Cypher goes in `backend/graph/queries.cypher` as a named template
(`// name: <x>`) and runs via `db.run_named("<x>", **params)` — parameters only,
never string interpolation. Guard tests in `backend/tests/test_query_loader.py`
fail the build if a template mutates data, traverses a semantic edge inside a
path expression, or leaves a traversal unbounded.

### Graph model rules

See [`docs/architecture.md`](docs/architecture.md) and
[`docs/fragilities.md`](docs/fragilities.md) for the reasoning. In short:

- **Never merge OSM and Trailforks nodes.** The only link is
  `(:Trail)-[:COMPOSED_OF {seq, match_confidence}]->(:Segment)`, created by
  proximity (≤ `SPATIAL_MATCH_THRESHOLD_M`, default 20 m) plus `highway_type` /
  `surface` compatibility. There is no `MAPS_TO`.
- **Routing is Intersection→Intersection** via `CONNECTS_TO`. Segments are not
  routing vertices; never put `PASSES_BY` or another semantic edge in a path
  expression.
- **Trail identity lives only on `(:Trail)`** — never filter by trail name on a
  segment.
- **Always bound traversals** (`*..100`) and pre-filter spatially. Route drawing
  is not the graph's job — the pack engine draws every route, A-to-B included
  (`docs/route-design.md`).
- **Ingestion must be idempotent** — `MERGE` on `osm_way_id` / `osm_node_id` /
  Trailforks IDs. Re-running must leave counts identical.
- Distance-along-trail must use `COMPOSED_OF.seq`; an unordered
  `sum(s.length)` is wrong.
- Semantic-search endpoints return `503`, not empty results, when the vector
  index is unpopulated.
- Hazards are season-scoped: `hazards_spring/summer/autumn/winter` per season,
  `seasonal_hazards` as the union for display. A source record with no season
  puts the union in every season — a hazard we cannot place in time is always
  possible.

---

## Testing expectations

- CI runs the three unit suites and must stay **fully offline**. No test may
  reach Overpass, Trailforks, OpenAI, Supabase, or a real Neo4j.
- Backend tests run against a fake graph client; the offline fake cannot catch
  Cypher syntax errors, so a new template needs a live run before you claim it
  works.
- Playwright e2e (`frontend/`) is a local/pre-deploy check. It reads
  `E2E_EMAIL` / `E2E_PASSWORD` and skips itself when they are unset; the live
  OpenAI turn is further gated behind `E2E_LIVE=1`.
- After changing chat prompts or intents, run:

  ```bash
  cd backend
  uv run python -m scripts.eval_golden            # add --graph for live retrieval
  uv run python -m scripts.check_intents_live     # costs money, needs OPENAI_API_KEY
  ```

  The adversarial half of `check_intents_live` must stay **7/7 clarify**. Extend
  `backend/fixtures/golden_questions.json` whenever you add an intent field or a
  template.

---

## Code conventions

### Python

- 3.11+, type hints required on all public functions.
- `async`/`await` for I/O (Neo4j driver, HTTP).
- Formatter **Black**, linter **Ruff**.

### TypeScript

- Strict mode, gateway and frontend both.
- The gateway stays thin (see the invariant above).

### Commits

[Conventional Commits](https://www.conventionalcommits.org/):

```
feat: add elevation backfill from SRTM
fix: handle null surface tag in OSM segments
docs: add query examples for routes past a hut
refactor: extract spatial matching into its own module
test: cover the proximity threshold edge cases
```

### Branches

Two long-lived branches, and everything else is short-lived.

```
main      ----o------------o----------o    production, protected, tagged
             /            /          /
          release      release   hotfix/*
           /            /
develop  -o--o--o--o---o--o--o----o-------  the development environment
          /     /        /
      feat/a  fix/b   feat/c
```

- **`main` is production.** It is protected: no direct pushes, no force pushes,
  no deletion, and a pull request with all three CI jobs green before anything
  merges. Nothing lands here except a release from `develop` or a hotfix.
- **`develop` is the development environment** and the repository default, so a
  new pull request targets it unless you deliberately say otherwise. This is
  where features integrate, and what the local stack in
  [Development setup](#development-setup) is pointed at.
- **Work branches off `develop`** and merges back into it:

```
feat/elevation-backfill
fix/null-surface-tag
docs/query-cookbook
chore/branch-strategy
```

- **A release is a pull request from `develop` to `main`**, tagged on merge
  (`v0.2.0`). Nothing is rebased or cherry-picked into it: what has been tested
  on `develop` is exactly what ships.
- **A hotfix branches from `main`** (`hotfix/gateway-401`), merges to `main`,
  and is then merged back into `develop` in the same sitting — a fix that lives
  only on production will be silently reverted by the next release.

One thing the protection deliberately does not do: it requires no approving
review, because a single maintainer cannot approve their own pull request and a
rule nobody can satisfy gets switched off rather than followed. The pull request
itself is still required, so every change to production is reviewable after the
fact and CI has always run on the merge result.

### Secrets

Never commit a key, password, or connection string — not even in a test fixture
or a comment. `.env` files are gitignored and must stay that way. If a
credential is exposed anywhere, including a chat transcript, treat it as
compromised and rotate it.

---

## Documentation duties

A change is not finished until the docs match it:

- `docs/architecture.md` — data model changes.
- `docs/query-examples.md` — new query patterns.
- `docs/fragilities.md` — a new failure mode, or a mitigation for an old one.
- `docs/plans/<plan>.md` — update `status` and `next` in its frontmatter; `/roadmap`
  refreshes the status table in `docs/ROADMAP.md`.

---

## Pull request process

1. Open an issue first for anything non-trivial, so the approach can be agreed.
2. Branch from `develop`, and target `develop` — the repository default, so this
   is what a new pull request does on its own. Only a release or a hotfix
   targets `main`.
3. Keep the PR focused — one feature or fix.
4. Add or update tests for changed behaviour.
5. Update the relevant `docs/` file.
6. Make sure `ruff`, `black`, `pytest`, and both `npm test` suites pass. CI runs
   the same three jobs and they must be green before a merge into `main`.
7. Review: an outside contribution needs a maintainer's approval. The
   maintainer's own pull requests do not, since GitHub does not let anyone
   approve their own — CI and the pull request itself are the gate there.

---

## Where to start

| Area | Key files | Good first issues |
|---|---|---|
| Ingestion | `backend/ingestion/osm_ingest.py`, `trailforks_ingest.py` | New POI types, better error handling, new regions |
| Graph schema | `backend/graph/schema.cypher` | Indexes, constraints |
| Query layer | `backend/graph/queries.cypher`, `backend/api/routes/` | New named templates and endpoints |
| Chat | `backend/chat/intents.py`, `composer.py`, `prompts.py` | Golden-dataset coverage, composer edge cases |
| Frontend | `frontend/app/`, `frontend/components/` | Map interactions, accessibility |
| Docs | `docs/` | Clearer examples, documenting a fragility you hit |
| Tests | `backend/tests/`, `gateway/test/`, `frontend/test/` | Edge-case coverage |

---

## Questions

Open a GitHub Discussion, or file an issue with the `question` label.
