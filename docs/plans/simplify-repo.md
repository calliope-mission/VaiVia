---
status: done
step: beta-hardening
next: none; every area simplified. Owner's calls are under Deferred
---

# Simplify the repo

Owner request (2026-10-20): run `/simplify` over the whole repo, one area per
branch and PR, in a fixed order. No behaviour changes in this plan: a finding
that needs one is written under "Deferred" instead of being fixed.

Each step: branch `chore/simplify-<area>` off `develop`, four review angles
(reuse, simplification, efficiency, altitude) over the area's code, apply the
fixes that keep behaviour, `bash infra/check.sh <area>` green, PR to `develop`.

The roadmap step is provisional (`beta-hardening`); the owner places it.

## Steps

- [x] S0 minimal `CLAUDE.md` (28 lines), rules moved to `docs/decisions.md`,
      `VaiVia` output style, permissions: PR/merge/tag/release/`supabase db push`
      allowed, `git push` and config edits ask (owner, 2026-10-20).
- [x] S1 `shared/routes/` (parity 627/627 against the full pack)
- [x] S1b `shared/routes/` second pass: two-way-only reduction cached per network
      (mtb strict out-and-back 176 → 35 ms a call), `direction_of` and `draw_to`
      replace three copies, one test edge factory (parity 627/627). Branch
      `chore/simplify-shared-routes-2`.
- [x] D `docs/` (owner, 2026-10-20): every doc checked against the code. `plan.md`
      cut to doctrine (phases live in `docs/plans/`), catalogue-era docs cut to
      what code still cites, README rewritten. Branch `docs/simplify-docs`.
- [x] S2 `infra/`: one env-file reader (`infra/lib.sh`), compose anchors
      (`docker compose config` unchanged), deploy pulls the images it skipped
- [x] S3 `gateway/`: one `identify` per mode and no second token check per
      request, quota decided per prefix at registration, `bearer()` test helper,
      Dockerfile build layer keyed on `src/` only
- [x] S4 `pipeline/`: `core.start_run`/`finish_run` replace 15 hand-written
      ledger blocks; one stale check in `curate/__init__.py`; pack trail share and
      network geometry vectorised (identical output); three SQL rewrites checked
      row for row against the store read-only
- [x] S5 `backend/`: `_destinations` decodes once (a destination ask spent
      ~2.7 s re-decoding one column), plan schema built once, place lookup off the
      event loop, shared trail-search params and hydration, dead code removed;
      planner output and the model's strict schema byte-identical
- [x] S6 `frontend/`: an open card's map and profile no longer rebuild on every
      streamed word, dead types/props/hooks removed, format helpers reused,
      README rewritten

## Deferred (would change behaviour)

From S1 (`shared/routes`):
- Cache `(dist, predecessors)` per `(source, two_way_only)` when nothing is
  penalised: one Dijkstra per start instead of one per destination/seed. Same
  output, but new per-network state with a memory cap to choose.
- Memoise `Pack.decode`: the planner calls it ~8 times per ask (once inside a
  loop, `planner.py:451`). Shared lists need callers that never mutate them.
- Make `WalkedEdge.source/target` required and drop the "pgRouting path"
  None skips in `assert_connected` / `mini_loops` (test fixtures change).
- `Pack.rail_matrix()` has no caller. Delete only with the owner's yes.
- `ids.canonical_piece` / `forward_is_stored` repeat the ring-or-line branch;
  left alone because route ids hang on it.
- `assemble()` sums the route length five times; passing `total` down changes
  signatures for little gain.

From S1b (`shared/routes`, owner's call):
- `neo4j_rows.py` keeps `.get` fallbacks for schema-1.1 documents; drop them only
  if no stored favourite predates schema 2.0.
- `score(weights=)`, `ring_points(bearings=)`, `keep_distinct(max_overlap=)` and
  `Network.route(factor=)` are knobs no caller turns; the docstrings promise them.
- `invariants.py` (`mini_loops`, `spurs`) has no production caller until F2.
- `pack.ragged()` is used only by tests; the exporter builds offsets itself.
- `assemble()` could call `document.graded_share()`, but that rounds to 4 places
  and changes the card value.

From S2 (`infra/`, owner's call):
- ~~Retire `tunnel-quick`: the profile, `laptop-publish.sh` and the deploy
  branch~~ — done on `chore/delete-leftovers` (owner's yes, 2026-10-21).
- Pin `neo4j:5.26.29-community` in the base compose file, so dev uses the same
  image as the hand-seeded GDS jar (changes the dev image).
- One `compose()` for `deploy.sh` and `backup.sh` needs `MSYS_NO_PATHCONV` scoped
  to the Neo4j dump only; verify with one manual laptop backup first.
- Backend and pipeline Dockerfiles: copy `shared/routes/pyproject.toml` before
  `uv sync`, so a route edit does not reinstall numpy and scipy.
- `check.sh` could run the four areas in parallel.

From S3 (`gateway/`, owner's call):
- Drop the `x-user-email` header: no backend code reads it, and it carries
  personal data. Then `AuthUser` shrinks to `{ id }`.
- `test/authClaims.test.ts` "issuer pinning" only checks a constant against a
  pattern; the other tests already cover issuer pinning.
- Local `.env.example` sets `SUPABASE_URL=http://127.0.0.1:54321`, but the local
  Supabase stamps `https://auth.vaivia.dev/auth/v1` as issuer, so a fresh
  local login gets 401 unless `GATEWAY_DEV_NO_AUTH` is on.

From S4 (`pipeline/`, owner's call):
- ~~Bug: `topology/repair.py` refreshes `source_map.vertex_degree` before it
  recomputes components~~ — fixed on `fix/repair-vertex-degree`: one
  `refresh_topology()` in `build_network.py`, used by build and repair. The
  live store had no stale rows (0 of 80,113, 2026-10-20).
- ~~Bug: `curate/drive.py --dry-run` truncates and rebuilds `staging.car_edge`
  before it returns~~ — fixed on `fix/drive-dry-run`: the dry run still nodes
  (its counts need the road vertices), then rolls back.
- ~~Neither build nor repair clears `source_map.drive_min`, which holds vertex
  ids~~ — fixed on `fix/clear-drive-min`: both clear it and say to re-run
  `curate.drive`. Live store current (drive 2026-09-12 after the last
  topology run 2026-08-19; 0 of 1,296,469 rows dangling).
- ~~`finish_run` uses `now()`, the transaction start, so every run lasts 0 s~~
  — fixed on `fix/run-durations`: `clock_timestamp()`. Past rows keep 0 s.
- ~~Catalogue leftovers: `draw/divergence.py`, `export/parity.py`, the
  `export/document.py` re-export~~ — deleted on `chore/delete-leftovers`
  (importers now use `vaivia_routes.document`). Still open: `qa.v_draw` and
  the bundle's oracle layer — owner's call 2026-10-21: retire them (a new
  migration dropping the view, keeping `catalogue.route`) at the next network
  rebuild, which empties them anyway.
  `export/route_documents.py` with `orientation.py`/`shape.py` (~1,000 lines)
  only serves `--publish` for QA.
- Not done for lack of a database test: the shared edge-split helper in
  `repair.py`, merged `UPDATE`s in repair and elevation, review-bundle scans,
  memoised `terminal_for_point`, and the notebook profile (would change it).

From S5 (`backend/`, owner's call):
- ~~Bug: shared answer-usage counter~~ — fixed on `fix/cost-caps`: each turn
  passes its own `Usage` into `stream_answer`.
- ~~Bug: `/trails/semantic-search` with no quota check~~ — fixed on
  `fix/cost-caps`: it requires the user and runs `check_quota` first (429).
  Embedding tokens now count too (`fix/embedding-usage`): semantic search and
  the chat's theme search each write an embedding-model ledger row.
- `scripts/eval_golden.py` re-implements the turn planning and ignores
  `envelope.reset`; one `plan_turn()` in composer would change eval scores for
  reset turns.
- `outing_docs` grows without a per-conversation cap and lives across three
  files; one `OutingCache` class.
- Postgres round trips per turn: gather the reads on follow-up turns and make
  `record_usage` one statement (needs a database test; pool size 5).
- ~~Delete `scripts/export_osm_extract.py` (GraphHopper) and
  `scripts/cost_by_commit.py` (not backend)~~ — deleted on
  `chore/delete-leftovers`. ~~Drop `IntentEnvelope`~~ — done on
  `chore/drop-intent-envelope` (#105).
- `OutingIntent.fitness`, `theme`, `refine_from` are never read; removing them
  changes the prompt schema (re-run `check_intents_live` and the evals).
- Inline the one-user `route_card` fragment and drop fragment support.
- Not done: tests share one planner fixture in `conftest.py`; one Postgres
  `connect()` in `core/pg.py` for the scripts.

From S6 (`frontend/`, owner's call):
- The surface classes (paved/gravel/ground) are a copy of the backend's list in
  `lib/profile.ts`, and they already differ (`concrete:plates`). The backend
  should send a class per span and the class shares.
- Facts the UI derives that the API should send: the destination (cut from
  "To …" in the name; `destination_name` exists), the refinement chips'
  limits (`chipsFor`), the source count (split from the attribution string).
- Every turn re-renders on each streamed word: extract a memoised `Turn` with
  stable callbacks, or turn on the React Compiler.
- `MapView` still supports several lines at once; only one is ever passed.
- One `useOpenCards()` for ChatPanel and FavoritesView; one `Notice` and one
  `Wordmark` component; `postJson`/`getJson` in `lib/api.ts`; shared test
  fixtures; CSS rules that undo earlier ones (`.show-more`, `.route-kind`,
  `.route-card[data-open]`).
- Delete `lib/difficulty.ts` (fold `SAC_ORDER` into LoopCard), the unused
  `vv-*` token utilities, and tests that test local copies (`test/loop.test.ts`).

## Decisions
- S1: the parity test is the behaviour gate for `shared/routes`. CI skips it;
  run it with `VAIVIA_PACK_DIR` pointing at a full `pack-parity` export.
