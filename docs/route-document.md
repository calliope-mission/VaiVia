# The route document: the product

Ratified 2026-08-20. **PostGIS is the working store and holds the project's value. The
route document is the product**: one JSON document and one map per route. It is what a
user sees, what a favourite or a future comment attaches to, and what has to be right.

Routes users see are built at ask time by `vaivia_routes.document.build_document`
(called from `backend/chat/planner.py`). `pipeline/export/route_documents.py` builds the
same document for mapped OSM relations, for QA only.

## Everything else is a reader

```
   pack (from PostGIS) ──draw + build_document──>  route document (JSON + GeoJSON)
                                                          │
                          ┌───────────────┬───────────────┼──────────────────┐
                          ▼               ▼               ▼                  ▼
                        Neo4j          the API      the frontend     the social layer
                  (:Route) on save    serves it      renders it     attaches to its id
```

No reader redefines a route. Neo4j holds one `(:Route)` per saved route (favourite or
share, `graph/save_route.cypher`). If a reader needs a field the document does not have,
the field goes **in the document**, not into that reader. Otherwise two tiers describe a
route differently again.

- **The document is versioned** (`schema_version`), because readers outlive producers.
- **The document is self-contained.** Attribution, licence and provenance travel inside
  it, so a consumer cannot strip the ODbL obligation by accident.
- **Two runs of the same route produce byte-identical JSON**, apart from
  `provenance.run_id`. Any other diff means the data moved.
- **The network ships the same way**: `export.pack` emits it as one versioned artefact
  (`docs/route-design.md`), and the planner is a reader of it.

## What is in it

The contract is `pipeline/schemas/route-document.schema.json`; this is the reasoning.

| block | holds | why it is shaped that way |
|---|---|---|
| `shape` | `loop` \| `out_and_back` \| `destination` \| `circular` \| `linear` | What shape of outing this is, **and how that is known**. `loop`/`out_and_back`/`destination` are constructed by the planner. `circular`/`linear` are measured on a mapped route (`pipeline/export/shape.py`). The pairs stay distinct so a classifier bug can never pass as planner intent |
| `identity` | name, `ref` (CAI sentiero number), activity, network scope, waymark, from/to, operator, regions, source id | The `ref` and the painted waymark are how a walker recognises a route on the ground |
| `geometry` | GeoJSON LineString or MultiLineString, WGS84 | **The map.** A MultiLineString is a route this network holds in pieces, and `continuity` says so |
| `bbox` | `[minx, miny, maxx, maxy]` | So a reader can index and cull without parsing the geometry |
| `measures` | distance, ascent, descent, lowest, highest | **No duration.** See below |
| `profile` | parallel `distance_m[]` / `elevation_m[]` | The altitude profile the card draws |
| `surface` | length-weighted distribution, plus a dominant | "62% unpaved" is a fact; "unpaved" alone is a claim |
| `difficulty` | SAC grade, the distribution, **and the rule that produced it** | Nobody has to guess how the number was derived |
| `continuity` | pieces, continuous, `reason` | A route in nine pieces says so rather than being drawn across the holes |
| `terminals` | 1–2 per route, each with `start_classes`, network `nearest_start_m`, `reachable`, four-season `seasons` | The start/end contract below |
| `direction` / `reverse_of` | which direction this document walks, and its sibling's id | §5 below |
| `recommended` | of a direction pair, whether THIS direction is the one to suggest | 2.1 (owner, 2026-08-27): climb the steep side, descend the gentle one, by mean climbing gradient per direction; null when undirected, unpaired or profileless |
| `categories` | distance/climb/difficulty/surface class twins | Leading-digit classes carried in the document, boundaries from measured quintiles |
| `divergence` | where a route leaves the corridor shared with same-start siblings, and `approach_m` | §6 below |
| `places` | what the route passes, each with `offset_m` and `distance_along_m` | Computed against the merged line, see below |
| `quality` | warnings, matched fraction, edges without a profile | Carried, never filtered on |
| `provenance` | run id, producer, sources with licence and attribution | Every PostGIS row carries its `run_id`; the document carries it out |

### Three rules carried in, not reinvented

**Difficulty is the hardest grade covering ≥ 5% of the length**, never the max: 30 m of
scramble must not label a 20 km valley walk alpine (`SIGNIFICANT_SHARE` in
`shared/routes/vaivia_routes/document.py`).

**Absent is not zero.** A route with any unprofiled edge reports `ascent_m: null`, not a
partial sum.

**Places are positioned at assembly**, with `ST_LineLocatePoint`-style location against
the *merged* line, which does not exist until the route does. The bound is **100 m**,
where `qa.distance_band` puts "near" (measured: median 7 places per route, p90 34;
against 12 and 59 at 250 m). Every place carries `offset_m`, so a reader wanting 30 m
filters on it.

### Duration is deliberately absent

DIN 33466 rates the classic Grigna ascent at 10 hours where guidebooks say 6–8. So the
document has no duration field. Cards show an estimate labelled *our estimate*, from
`backend/core/durations.py`: a display number, not a fact about the route.

## Mapped OSM relations (QA only)

`vaivia_routes.document.PUBLISHED_KINDS` holds `generated` alone. Mapped relations were
withdrawn on 2026-08-26: our bboxes clip them, so many reach the store as shreds of the
route whose name they carry (of 751: 187 with a quality warning, 131 in pieces, 27
matching under 20% of their ways). `source_map.edge_route` still gives otherwise-nameless
edges a name and feeds `qa.v_route*`. The 302 named CAI *sentieri* left with them; Phase
10 F5 (`docs/plans/planner-themes.md`) is how they come back.

```bash
cd pipeline
uv run python -m export.route_documents              # withdraw what it owns
uv run python -m export.route_documents --publish    # write them anyway (QA)
```

## The start/end contract

Ratified and implemented at schema 2.0 (2026-08-25). Measured against the live store on
2026-08-23 (752 mapped relations, 228 generated routes, 8,110 start vertices). The full
argument and histograms are in git history.

### 1. A route has terminals, and every terminal is tested for reachability

**Reachability** belongs to a **terminal**, a point where a walker joins or leaves the
route. **Interest** belongs to a **turnaround**, the point you go back from
(`shared/routes/vaivia_routes/destinations.py::INTEREST`). Different tests on different
objects.

| shape | terminals | turnaround |
|---|---|---|
| `loop` / `circular` | 1 | none |
| `out_and_back` / `destination` | 1 | 1, the far end |
| `linear` | 2 | none |

Every terminal must pass the reachability test on its own. A turnaround is tested for
interest, not reachability: a summit two hours above the road is the point.

Still open: `curate/anchors.py::DESTINATION_NOT_START` should derive its keys from
`INTEREST`, so a new kind cannot be added to one and forgotten in the other.

### 2. Reachability has four seasons

`seasons` carries spring, summer, autumn and winter. **No gate tag means reachable**: the
absence of a gate tag is evidence of no gate. A transit-only terminal takes the GTFS
feed's service span (`load/gtfs.py` reads the calendar) and is `unverified`.

### 3. "Within 1 km" is network walking distance, and 1 km is measured

The measure is network distance over foot-legal edges, never straight line. The bound
comes from the 1,504 endpoints of the mapped routes: the count per 100 m falls from 533
to 26 across the first kilometre, then stays flat at 24–32 per bucket. Past about
1,000 m, distance to a start carries no signal. Re-measure after any network change.

### 4. Climb joins the descriptive categories; duration does not

`categories` carries the class twins (leading digit, so a legend sorts), so the map and
the chat answer describe a route the same way. Duration stays absent (above).

### 5. A document describes one direction of travel

A route where the walker chooses a direction is two documents (`loop`, `circular`,
`linear`). A route whose outing contains both directions is one (`out_and_back`,
`destination`). Each direction carries its own ascent, difficulty and profile, and
`reverse_of` names its sibling. Both share one geometry digest, so the id carries the
direction (`-fwd`/`-rev`). `fwd` is the lexicographic-minimum orientation, never
generation order or `edge_id`, so a photo on the anticlockwise walk never moves to the
clockwise one. Ids are minted only in `vaivia_routes/ids.py`.

### 6. Routes from one start share a corridor, and the document records where they part

Measured on 228 generated routes: of 2,127 pairs sharing a start, only 156 diverge at
once; 493 share a kilometre or more. So each document records its **divergence vertex**
and `approach_m`, computed once at assembly. Diversifying on it is the reader's ranking
rule.

### 7. Continuity stays descriptive and never becomes a filter

131 of 752 mapped routes come in pieces, mostly because our bbox clips them. So
`continuity` is carried, never filtered on. Terminals are taken at the outermost
endpoints of the merged geometry, and `reason` (`coverage_edge` | `network_gap` |
`unknown`) says why a route is in pieces. `distance_along_m` stays null on a multi-piece
route.

### Not settled

- Whether a lane exit out of a settlement is a start (`qa.v_urban_exit`; a one-word
  change in `anchors.py::EXIT_ONTO_TRAIL`).
- The interest weights in `destinations.py` are v0 parameters by design.

## The social layer

Photos, comments and likes attach to a route document by `id`. That design is
`docs/social-layer.md`; nothing is built yet.


## Validated catalogue documents (3.0)

Parco catalogue mode adds a separate `pipeline/schemas/catalogue-route-document.schema.json` contract. Its `pc1-` identity binds territory, reviewed start, character and canonical geometry. PostGIS stores content versions, approvals and immutable release membership. The existing 2.1 pack contract stays supported. See [local catalogue operation](parco-dei-colli.md) for review and sync gates.
