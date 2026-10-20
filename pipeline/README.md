# VaiVia geodata pipeline

Sources → PostGIS → **the pack** (+ the review bundle) → the backend's planner.

**This database is the working store that holds the value** (`docs/route-document.md`).
Curated geometry, elevation, route names and places live in PostGIS (`vaivia-postgis` in
`infra/docker-compose.yml`). `export.pack` writes the routable network as one file set,
and the backend draws every route over it at ask time (`docs/route-design.md`). QGIS, the
review bundle and the state notebook are readers of the store.

Read first:

- `docs/data-sources.md` — the evaluated sources and their verdicts (Phase 0 deliverable).
- `docs/metadata-rules.md` — how attributes survive splitting and joining, and the
  PostGIS-vs-Python division of labour. Code implements this table, not its own judgement.

## Layout

```
load/       sources into staging.* tables (OSM, car roads, DEM, GTFS)
topology/   noding, metadata propagation, QA detectors and automated repairs
draw/       divergence.py only — drawing lives in shared/routes/vaivia_routes
curate/     route join, DEM sampling, places, urban share, drive and rail matrices
schemas/    the route document contract, read by every downstream tier
export/     the pack, the review bundle, route documents (QA only), the parity asks
sql/        migrations, applied in filename order by migrate.py
tests/      pure-function tests (no database in the loop)
```

## Running

```bash
# from the repo root: start the working store (POSTGIS_PASSWORD in .env)
docker compose --env-file .env -f infra/docker-compose.yml up -d postgis

# from pipeline/: deps, then schema
uv sync
uv run python migrate.py     # idempotent; --dry-run lists files

# base layers (Phase 2). Downloads land in pipeline/data/ (gitignored):
#   nord-ovest-latest.osm.pbf   https://download.geofabrik.de/europe/italy/
#   glo30_N45_E009.tif          s3://copernicus-dem-30m/Copernicus_DSM_COG_10_N45_00_E009_00_DEM/
#   trenord_gtfs.zip            https://www.dati.lombardia.it/download/3z4k-mxz9/application/zip
uv run python -m load.osm  --pbf data/nord-ovest-latest.osm.pbf
uv run python -m load.dem  --tif data/glo30_N45_E009.tif
uv run python -m load.gtfs --zip data/trenord_gtfs.zip --feed trenord
```

Checks before a PR: `bash infra/check.sh pipeline` from the repo root (lint, format, and
the pipeline and shared/routes tests).

## QGIS

Failures are inspected visually, then their repairs automated — never the reverse order.
Connect QGIS directly to the store (Layer → Add Layer → PostgreSQL):

| field | value |
|---|---|
| Host / Port | `127.0.0.1` / `5433` (or `POSTGIS_PORT` from `.env`) |
| Database | `vaivia_geo` |
| User / Password | `vaivia` / `POSTGIS_PASSWORD` from `.env` |

Ready-made layers, latest run only — add these by name rather than filtering by hand:

| layer | what it shows |
|---|---|
| `qa.v_network` | every edge, with highway/surface/sac_scale/name — the context the findings sit on |
| `qa.v_gap_dangle_pair` | two loose ends within tolerance, not joined. **The classic gap** |
| `qa.v_gap_dangle_edge` | a loose end near another edge's interior: under/overshoot |
| `qa.v_gap_dangle_junction` | a loose end stopping just short of an existing junction |
| `qa.v_overlap` | the same ground mapped twice, with `shared_m` |
| `qa.v_degenerate` | sub-metre edges and self-loops |
| `qa.v_island` | components too small to hold a route |
| `qa.v_dangle` | all loose ends — for judging whether a dangle is a defect or a real dead end |
| `qa.v_fix` | what the last repair pass changed, with how far each end moved |
| `qa.v_route` | **one line per named route** (752 features): ref, name, network, km, and `pieces` — how many disconnected parts it comes out in |
| `qa.v_route_edge` | every edge that carries a route, with the route's identity as real columns |
| `qa.v_route_coverage` | how much of each relation the network holds; `matched_fraction` near 0 is a route clipped away by the region bboxes |
| `qa.v_elevation` | every edge with ascent, descent and **gradient** — style the network by steepness |
| `qa.v_route_elevation` | the 752 routes with climb, lowest and highest point |
| `qa.v_draw` | **the parity oracle** (`catalogue.route`, the retired pre-drawn routes the pack engine is checked against): loops from real starts, with score, off-road, retrace, MTB — all as classes |
| `qa.v_place` | every snapped POI, settlement and stop, with `distance_m` and the start verdict |
| `qa.v_place_link` | **the layer for judging a snap**: a line from each place to the vertex it attached to — sort by `distance_m` descending |
| `qa.v_start` | where a walk can begin: one point per vertex, with what makes it a start |
| `qa.v_urban_exit` | where a lane leaves a settlement, with "the town continuing" — a start or not is still open |
| `qa.v_drive_start` | each start with its shortest drive from any settlement, as a class |

`qa.finding` and `qa.fix` are the underlying tables; `qa.fix` carries before/after geometry
for every automated repair, so a repair pass is reviewable after the fact and reversible if
a tolerance was wrong.

```bash
uv run python -m topology.build_network            # noded network + components
uv run python -m topology.qa --measure             # the near-miss distribution
uv run python -m topology.histogram                # the same, as a PNG to look at
uv run python -m topology.qa --dry-run             # counts, writes nothing
uv run python -m topology.qa --tolerance-m 2.0     # write findings
uv run python -m topology.repair --dry-run         # what would change, writes nothing
uv run python -m topology.repair                   # repair, recording every change

uv run python -m curate.routes --dry-run           # what the route join would write
uv run python -m curate.routes                     # join route relations onto the network
uv run python -m curate.routes --check             # is the stored join still current?

uv run python -m curate.elevation --dry-run        # DEM coverage + the check against OSM ele tags
uv run python -m curate.elevation                  # sample the DEM onto vertices and edges (~5 min)
uv run python -m curate.elevation --check          # is the stored profile still aligned?

uv run python -m curate.places --dry-run           # what would snap, and the start verdicts
uv run python -m curate.places                     # snap POIs, settlements and stops
uv run python -m curate.places --check             # are the stored places still current?

# for the pack: urban share, then the drive and rail matrices (each takes --dry-run)
uv run python -m curate.urban                      # metres of each edge inside urban fabric
uv run python -m load.roads --pbf data/nord-ovest-latest.osm.pbf   # car roads
uv run python -m curate.drive                      # settlement -> start minutes by car
uv run python -m curate.rail --zip data/trenord_gtfs.zip --feed trenord
```

The route join and the elevation sample both run **after** build and repair, and both of
those clear them: the join holds `edge_id`s and the profile is aligned to `geom` point by
point, so each is true only of the network that produced it. `--check` says whether what is
stored still describes the network in the database.

Elevation is sampled **bilinear**, and there is deliberately no noise threshold. Both were
measured, not chosen — nearest-neighbour sampling invents 47% of the climb on this network,
and `|dz|` never plateaus as point spacing falls, so there is no noise floor to subtract.
The tables are in `docs/metadata-rules.md`. Judge the DEM's accuracy on **saddles** (~4 m),
never on peaks: a 30 m cell reads a summit ~23 m low by design.

Repairs consume the **latest QA run's findings**, so what you judged in QGIS is what
changes. `qa.fix` holds before/after geometry for every one of them. The check that a pass
went right is the total length of the network: it must not move. See
`docs/metadata-rules.md` for what each rule repairs and the two ways the degenerate rule
was wrong before it was right.

**Look before repairing.** The tolerance comes from the histogram and from opening
examples in QGIS at each candidate distance — see `docs/metadata-rules.md`, which records
why 2 m and not 5.

## The parity oracle

Routes are no longer pre-generated: the backend draws them at ask time over the pack
(`docs/route-design.md`). `catalogue.route` stays as the oracle the pack engine is checked
against — the 627 asks it replays are committed in
`shared/routes/tests/fixtures/parity_asks.json` (dumped by `export.parity`). Layer:
`qa.v_draw`, coloured by `offroad_class` / `climb_class` / `mtb_class`.

## Route documents of mapped relations (QA only)

```bash
uv run python -m export.route_documents              # withdraw what it owns
uv run python -m export.route_documents --publish    # write them anyway, QA (~3 min)
```

Routes users see are documents the backend builds at ask time. This module builds the same
document for mapped OSM relations, which were withdrawn on 2026-08-26, so by default it
deletes what it owns. The contract is `schemas/route-document.schema.json`, checked in the
test suite; the reasoning is in `docs/route-document.md`.

## Neo4j

Neo4j no longer takes a bulk load (R7). A route reaches the graph only when a user keeps
it: the backend writes its document and one `(:Route)` through `vaivia_routes.neo4j_rows`
(`backend/graph/save_route.cypher`). Places and the trail graph come from the backend's own
ingestion.

## Exporting the pack

```bash
uv run python -m export.pack --dry-run                  # counts only, no build_run row
uv run python -m export.pack --out packs/               # the whole store (~10 s, ~35 MB)
uv run python -m export.pack --out ../shared/routes/tests/fixtures \
    --bbox 9.38,45.84,9.42,45.87 --name pack-lecco-3km  # the committed test fixture
```

The pack is the routable network as numpy arrays — `packs/<run_id>/network.npz` +
`manifest.json` — and it is what the backend draws routes over at ask time
(`docs/route-design.md`). Its format is one module, `shared/routes/vaivia_routes/pack.py`
(`SPEC`, `validate`), shared with the backend as an editable path dependency; the pipeline
only shapes rows into it. Edges routable by neither activity, zero-length edges and
self-loops stay behind; directional costs come straight from `catalogue.v_edges_foot/bike`
(−1 = forbidden), the profile is one sample per geometry point, and every string column is a
code into `manifest["codes"]`. A pack that breaks an invariant is refused at write time.
Each export is a `build_run` (stage `export`) with the counts and the byte size.

## The state notebook

```bash
uv run --group notebook jupyter nbconvert --to notebook --execute \
    --inplace notebooks/state.ipynb
uv run --group notebook jupyter nbconvert --to html \
    notebooks/state.ipynb --output state.html
```

`notebooks/state.html` is the page to open when the question is **where is this build**:
the ten state numbers, the whole network on one map, the repair history as it actually
happened, what is still open and where it clusters, six zoomed examples of what those
numbers look like on the ground, the 752 mapped route relations by area and by
category, a few of them close up over aerial imagery, one in full with its profile and
card, and the retired catalogue the parity test checks against. It reads the live store through
`notebooks/review_data.py`.

The maps sit on tiles — CartoDB Positron to place things, Esri World Imagery where the
ground itself is the point. They are fetched while the notebook **executes** and
rasterised into the pictures, so the page still opens with no network; only a refresh
needs one, and it takes about eight minutes for that reason. Tile attribution stays on
each map. Tiled maps are stored as JPEG and everything else as PNG: imagery is
photographic, and PNG holds it at five times the size.

Two steps, in that order: the first executes and keeps the outputs, the second renders
those same outputs. Executing twice would leave the notebook and the page reporting two
different runs. Both are committed **with** their outputs, so the state of the build reads
on GitHub without a database — which is also why they are the one exception to the root
`.gitignore`'s blanket `*.ipynb`.

It does not replace QGIS, and is not trying to. **This page answers where the build is;
QGIS answers whether a particular line is right.** Judging 164 overlaps one at a time is
the GeoPackage's job — the notebook can only tell you there are 164 and show you the worst.

Every number it prints that also appears in the generated `review/README.md` is *the same
query*: the metric definitions are imported from `export.review_bundle` rather than
retyped, so the two cannot drift. Colours come from the same `*_class` columns QGIS
colours by, for the same reason.

## The review bundle

```bash
uv run python -m export.review_bundle          # -> review/
uv run python -m export.review_bundle --zip    # and review.zip beside it
```

**Run this after every step that changes the store.** A bundle that lags the database is
worse than no bundle, because it looks current.

It writes one GeoPackage holding every layer, and a `README.md` **generated from live
queries** — the state, what is settled, what is open, every layer with the field to colour
it by, and every field with its meaning and its full list of categories and counts. Nothing
in it is hand-written except what each field means, so it cannot drift from the layers
beside it.

`review/REVIEW.md`, if you write one, is the opposite: hand-written, saying what is being
asked of this round. A rebuild **preserves** it — the questions asked against a set of
layers must outlive a rebuild of those layers.

Every styled field has a `*_class` or `*_band` twin (`steepness_class`,
`coverage_class`, `distance_band`, …) so a review is Symbology → Categorized → *Classify*,
never an expression written by hand. The leading digit is deliberate: QGIS sorts categories
by value, and without it `flat` lands between `gentle` and `moderate`.

## Provenance

Every curated row carries the `run_id` that produced it; `build_run` records each run's
stage, parameters and counts. Two runs are compared inside the database — there is no file
artefact to diff, deliberately.
