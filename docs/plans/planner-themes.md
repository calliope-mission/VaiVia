---
status: todo
step: planner-themes
next: F5, the sentiero planner theme (spine discount on the pack cost columns)
---

# Phase 10 — Planner themes (drafted 2026-08-28; rewritten for the pack planner 2026-10-20)

Phase 12 replaced the catalogue factory this phase first planned. F0 (recipe registry),
F3 (short loops) and F4 (summit out-and-back) are dropped: the pack planner draws those
on demand. What survives is planner rules and themes in `shared/routes/` and pipeline
work that feeds the pack. The catalogue-era recipe tables and migration numbers are in
git history.

Every rule ships detect-only first; its verdict is switched on after the tolerance is
read from a measured distribution and examples are opened in QGIS
(`docs/decisions.md`, Pipeline). Every drop is counted.

## Review rules (planner invariants)

| rule | detects (walked sequence) | verdict once measured | tolerance |
|---|---|---|---|
| `mini_loop` | the walk returns to a vertex visited < L m earlier | excise `[i+1..j]`; both ends are one vertex, so the walk stays connected | L |
| `spur` | a palindromic sub-sequence inside a loop whose tip is not the destination and has no place nearby | excise; exempt for strict out-and-back | max spur m |
| `parallel_go_and_back` | sub-walk a→b in urban fabric, crow(a,b) < d, walked ≫ crow | reject | d, t |

## Checklist

- [ ] F1 rest — `urban_run_max_m`: the longest urban stretch along the walk, with a cap
  in the planner's rejections. `assert_connected` is done (`assemble.py`, called in
  `backend/chat/planner.py`). Tests: "an urban run is measured along the walk, not
  summed"; "absent is not zero".
- [ ] F2 rest — measure the `mini_loops` / `spurs` tolerances
  (`shared/routes/vaivia_routes/invariants.py`, detect-only today and not called by the
  planner), wire them in, then switch them from detect to excise. `parallel_go_and_back`
  is not built.
- [ ] F5 sentiero theme — spine = the relation's edges in `source_map.edge_route`,
  ordered by `(member_index, piece_index)`. Discount spine edges in the pack's cost
  columns, so the planner prefers the sentiero without being forced across a gap; a
  forbidden (−1) arc is never made legal. `spine_share` = metres on spine edges / total.
  Measure the discount, the minimum `spine_share` and the start distance first. Identity
  (`ref`, name) comes from the relation; the document is drawn over the relation, it is
  not the relation. Success: how many of the 302 withdrawn named routes answer again
  (`docs/route-document.md`).
- [ ] F6 urban areas — `source_map.urban_area` from `curate/urban.py`'s pre-subdivide
  union, named by its largest named constituent; `place.urban_area_id` on urban exits.
  For "start outside the city" asks.
- [ ] F7 `paved(highway, surface)` — one pure surface classification beside
  `load/legality.py` (`qa.surface_class`'s groups, highway fallback for untagged edges),
  for road-up / trail-down MTB loops: climb with unpaved penalised, descend with paved
  penalised, per-leg shares, floors measured first.
- [ ] No-asphalt literal — "no asphalt" means at most 5% (`docs/decisions.md`); the
  planner caps it at 10% today (`SURFACE_SHARE_CAP`, `backend/chat/compile.py`). The
  evals plan pins the band once this lands. Owner: not now (2026-10-19).

New PostGIS migrations take the next free number in `pipeline/sql/v2/`.
