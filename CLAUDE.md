# VaiVia

Chat route planner for hikers, trail runners and mountain bikers over OSM in Lecco and Bergamo.
Folders: `pipeline/` (geodata, its own uv project), `shared/routes/` (pack engine both uv projects use),
`backend/`, `gateway/`, `frontend/`, `infra/`. Design doctrine: `docs/plan.md`.

## Commands
- Install: `cd backend && uv sync`; `cd pipeline && uv sync` (separate venvs, never run one from the other); `npm ci` in `gateway/` and `frontend/`; hooks once per clone: `git config core.hooksPath .githooks`.
- Test: `bash infra/check.sh` (lint + tests for areas changed since `origin/develop`; `--all`, `--quick`, or name areas). Route parity (skipped by the checks): `VAIVIA_PACK_DIR=<full pack-parity dir> uv run pytest ../shared/routes/tests/test_parity.py` in `pipeline/`.
- Run: `cp .env.example .env`; from repo root `docker compose --env-file .env -f infra/docker-compose.yml up -d neo4j postgis`; `cd infra && supabase start`; `cd backend && uv run uvicorn api.main:app --reload`; `npm run dev` in `gateway/` and `frontend/`.
- Evals (in `backend/`): `uv run python -m scripts.eval_golden` (`--graph`, `--answers`, `--only <ids>`); `uv run python -m scripts.check_intents_live` (paid).
- Pipeline (in `pipeline/`): `uv run python migrate.py` (`--dry-run` lists); `uv run python -m export.review_bundle`.

## Freedom
- You may change any file, folder, or dependency in this repo.
- Fix root causes. Never silence errors or skip tests to pass.

## Constraints (ask me before changing this section)
- Never commit secrets or .env files.
- Ask before git push, deploy, or deleting files you didn't create.
- To change a constraint: propose the rule and why, then wait for my yes.

## Workflow
- Multi-file or unclear task: explore, write a short plan, then implement.
- Before finishing: run tests/build and fix failures.
- Read `docs/decisions.md` before changing the area it covers (architecture, pipeline, graph, git). Add lasting decisions there.
- `docs/ROADMAP.md` step order is mine. Plans live in `docs/plans/` (frontmatter `status`, `step`, `next`); `quick:` in my message means no plan.
- Branch from `develop`, PR to `develop`; `main` only by release PR or `hotfix/`. Conventional Commits.
