# On-demand routes: the pack planner

Every route is drawn at ask time, for one person, from what they said. The pipeline
exports the cleaned network as one file set, the **pack**. The backend loads it at
startup and draws routes in memory with scipy. Ratified 2026-09-02; the precomputed
catalogue it replaced was retired in R7. The history (asks A–E, slices, the parity
oracle) is in `docs/plans/done/on-demand-routes.md`.

## How it fits together

The LLM never draws. It emits a pydantic intent (`backend/chat/intents.py`) or
`Clarify`. Python turns the intent into numbers (`chat/compile.py`), the planner draws
(`chat/planner.py` over `shared/routes/vaivia_routes`), and the answer is built from
counts, not prose.

```
  PostGIS ──export.pack──> packs/<run_id>/network.npz + manifest.json   (pipeline)
                                  │  read whole at startup
                                  ▼
  /chat ──> OutingIntent ──compile──> constraints ──plan──> 3 documents ──> cards
                                                                │
                                   favourite/share: store the document + one (:Route)
```

Neo4j keeps meaning (places, names, favourites, map-back). It gives up geometry.

### Why not route inside Neo4j

Measured on the local stack, 2026-09-01 (84,137 intersections, 200,565 `CONNECTS_TO`,
GDS 2.13.12):

| Operation | Time |
|---|---|
| Full GDS projection (undirected, 401k rels) | 317 ms, 92 MiB |
| A→B `shortestPath.dijkstra`, 7 km | 22.6 ms |
| Yen's k=5, same pair | 187 ms |
| `allShortestPaths.dijkstra.stream`, one source, filter ≤ 8 km | 6.5 s (no cost cutoff) |
| `allShortestPaths.delta.stream` | timed out (> 10 s) |
| Spatially pre-filtered local projection + bounded SSSP | 1–3 s + 0.77 s |
| pgRouting `pgr_drivingDistance`, one start | 5.8 s (graph rebuilt per call) |

Point-to-point in the graph is fine. But every loop, out-and-back and destination
route needs a **bounded distance field** from the start ("everything within N km"),
and GDS has no cost cutoff. scipy's `dijkstra(limit=)` over a CSR of the same graph
does it in milliseconds and holds the whole network in about 35 MB.

## The pack

`pipeline/export/pack.py` writes `packs/<run_id>/network.npz` and `manifest.json`, one
export per pipeline build. The format (every array, its type and length, and the
checks a pack must pass to load) is `SPEC` and `validate` in
`shared/routes/vaivia_routes/pack.py`. Read that, not a copy.

In short: vertices, edges with a cost per direction (−1 means forbidden), edge
geometry with elevation, places (starts are the `is_start` mask),
`start_trail_share_5km`, one `potential` array (network distance to the nearest place
of each kind), a drive-time matrix (`drive_min`, pgRouting over OSM car roads), a rail
matrix (`rail_min`, GTFS), and in the manifest the gazetteer, code tables and licence.
Every drawn route carries the pack's `run_id`.

Size: about 35 MB on disk, read whole (small enough that validation touching every
array costs nothing); about 250 MB in memory once the per-activity graphs are built.

## Ask time

1. **Intent.** `extract_plan` emits an `OutingIntent` or `Clarify`. `here` is a typed
   `near: {lat, lon}` on `ChatRequest`, checked against the coverage bbox and attached
   after extraction; a test asserts the LLM mock never sees it.
2. **Compile** (`chat/compile.py`, pure Python): hours × activity × party → a distance
   band and an ascent cap from a stated pace table (`core/durations.py`, labelled *our
   estimate*); party → sac/mtb caps; setting → urban share cap or floor; surface
   exclusions → a cost factor and a share cap; waypoint roles → place-kind sets;
   `start.mode` → candidate starts (`here` → drive matrix ≤ `max_drive_min`, ranked by
   `trail_share_5km`; `station` → rail; `named` → the pack's own places first, Neo4j
   POIs only as a fallback for a start); `area` → gazetteer, and `covered: false` is a
   Python `Clarify` that names what *is* covered.
3. **Plan** (`vaivia_routes`): per candidate start, one bounded Dijkstra gives the
   distance field. Loops go s→v1→v2→s with walked edges penalised; out-and-back is a
   strict retrace; destination picks the alternative return. `assemble` → facts →
   **reject by stated limits, counting each rejection** → one rung of relaxation →
   `keep_distinct` → 3. A days>1 ask gets an honest refusal (single-day only, owner
   2026-09-12).
4. **Answer.** Three cards, an assumptions strip ("we read ~3 h as 12–18 km for kids
   on bikes"), refinement chips. Chips send a typed delta straight to the composer, with
   no model call. If nothing survives, the `Clarify` is built from the counts ("42 loops
   in reach, all had more than 10 % asphalt; allow some, or start further out?").
5. **Documents** are built in-process by `build_document`, with `ids.route_id` minted
   last, and cached per conversation as ordinals (`refine_from: 2`). Nothing is written
   until the user favourites or shares. Then the document is stored and one `(:Route)`
   goes to Neo4j.

Latency on the dev machine over the full pack (2026-09-11; VPS numbers still owed):
pack load and validate 210 ms, `Network.build` about 140 ms per activity, both once at
startup; bounded field (8 km) 3 ms median; point-to-point 26–30 ms; a 10 km loop draw
165 ms median, 225 ms p90; an out-and-back with alternative return 213 ms. Planning
runs off the event loop via `asyncio.to_thread`.

The engine reproduces all 627 ids of the old catalogue
(`shared/routes/tests/test_parity.py`, asks in `tests/fixtures/parity_asks.json`). The
pack is a multigraph: parallel edges must be merged only after costs are adjusted.

## OutingIntent

Defined in `backend/chat/intents.py`. No field carries a query, a template name, a
database id, a coordinate or a weight. `chat/compile.py` owns every number the planner
sees. `RouteIntent` (two place names) survives only as the model's extraction shape;
`composer.route_as_outing` turns it into an outing.

## Decisions ratified 2026-09-02

1. **No human review before a user sees a route.** The catalogue's QGIS pass is replaced
   by invariants in the planner (`assert_connected`; `mini_loops` and `spurs` exist but
   are not wired yet, Phase 10 F2), the parity test, a fixture pack cut from a 3 × 3 km
   tile, and a "report this route" action on the card.
2. **Cards show an estimated duration**, labelled *our estimate*. The route-document
   schema still refuses the field: it is a display number from `core/durations.py`, not
   a fact about the route.
3. **Drive time is pgRouting over OSM car roads in the existing PostGIS**, computed at
   pack export into `drive_min`. No external routing service.
4. **GDS is retired from routing.** A→B asks are drawn over the pack as an outing with
   a named start and a named end (`chat/planner.py` `_named_ends`), so there is one
   geometric truth. A name nothing matches is said in a clarify, never swapped for a
   place of the same kind. One-way routes (A to B, no return) are not drawn. The GDS
   plugin and the `Intersection`/`CONNECTS_TO` load stay only for
   `scripts.check_graph_connectivity`.
5. **A shared package** `shared/routes/` (import name `vaivia_routes`) is an editable
   path dependency of both uv projects. `infra/check.sh` runs its tests with the
   pipeline area.
6. **Neo4j heap max 1 g**, transaction-log retention 2 days. The freed gigabyte goes to
   the planner.

## Alternatives considered

- **Leg Graph**: hubs (starts, places) plus precomputed legs, routing over legs. Prefer
  it if coverage passes about 500k edges or leg-level QGIS QA is wanted.
- **Field & Stitch**: draw in Neo4j/GDS. Refuted by the measurement above.
- **Sampler**: random walks with acceptance. Unproven yield, non-deterministic, no ids.
- **Mosaico**: a leg atlas with character columns. Too much scope.
- **Agentic tool loop**: the model calls planner tools. Out by default: 8–12 model
  calls, 15–40 s, non-deterministic.
- **GraphHopper** (evaluated 2026-08-17/18): rounder loops and free elevation, but a
  sixth service and a second source of geometry. Dropped when routing moved onto the
  pack.
