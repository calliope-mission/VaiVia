---
status: active
step: beta-hardening
next: S4 pipeline/ on chore/simplify-pipeline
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
- [ ] S4 `pipeline/`
- [ ] S5 `backend/`
- [ ] S6 `frontend/`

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
- Retire `tunnel-quick`: the profile, `laptop-publish.sh` and the deploy branch.
  Deleting a file needs the owner's yes.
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

## Decisions
- S1: the parity test is the behaviour gate for `shared/routes`. CI skips it;
  run it with `VAIVIA_PACK_DIR` pointing at a full `pack-parity` export.
