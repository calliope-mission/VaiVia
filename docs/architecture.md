# Graph data model (Neo4j)

What Neo4j holds. It is a reader rebuilt from PostGIS and OSM; it holds nothing that
cannot be rebuilt. Routes are not drawn here: the pack planner draws them
(`docs/route-design.md`).

Two kinds of data live in it:

- **OSM network and places**: `(:Segment)`, `(:Intersection)`, `(:POI)`, `(:Region)`,
  loaded by `backend/ingestion/osm_ingest.py`.
- **Saved routes**: `(:Route)`, `(:Start)`, `(:Place)`, written when a user keeps a
  route (`backend/graph/save_route.cypher`).

`(:Trail)` is empty in production. Its only writer is `trailforks_ingest --mock`, a
synthetic test fixture. No Trailforks data has ever entered the system
(`docs/licensing.md`).

---

## Node Labels

### `(:Trail)`

A named trail. Empty in production; the test fixture fills it for `search_trails` and semantic search.

| Property | Type | Description |
|---|---|---|
| `id` | `STRING` | Fixture trail id |
| `name` | `STRING` | Human-readable name |
| `activity` | `STRING` | `mtb` \| `hike` \| `mixed` |
| `difficulty` | `STRING` | `Easy`, `Intermediate`, `Difficult`, `Pro` |
| `difficulty_level` | `INTEGER` | 1–4 numeric mirror of `difficulty`, for range filters |
| `difficulty_notes` | `STRING` | Free text: critical points, family-aptness, hazards prose |
| `description` | `STRING` | Description (embedding source) |
| `landscape_description` | `STRING` | Landscape and path character (embedding source) |
| `total_distance_m` | `FLOAT` | Total length in **metres** |
| `elevation_gain_m` / `elevation_loss_m` | `FLOAT` | Total ascent / descent (null until backfill where source lacks it) |
| `duration_hike_min` | `INTEGER` | DIN 33466 shape with calibrated vertical rates (450 m/h up, 600 m/h down — see `core/durations.py`); null if activity is mtb-only |
| `duration_mtb_min` | `INTEGER` | Speed-by-difficulty + climb estimate; null if hike-only |
| `best_seasons` | `LIST<STRING>` | e.g. `['spring','summer','autumn']` |
| `seasonal_hazards` | `LIST<STRING>` | e.g. `['snow','ice','mud_after_rain']` |
| `source` | `STRING` | `trailforks` (the synthetic fixture) |
| `description_embedding` | `LIST<FLOAT>` | Embedding of description + landscape + difficulty notes |

---

### `(:Segment)`

A physical piece of path or road, sourced from OSM. This is the atomic routing unit.

| Property | Type | Description |
|---|---|---|
| `osm_way_id` | `STRING` | Deterministic split-piece id `"<wayId>#<n>"` (ways are split at intersections) |
| `osm_parent_way_id` | `STRING` | The raw OSM way ID |
| `length_m` | `FLOAT` | Length in metres |
| `elevation_gain_m` / `elevation_loss_m` | `FLOAT` | Along the polyline in coordinate order (null until SRTM backfill) |
| `surface` | `STRING` | `unpaved`, `gravel`, `asphalt`, `dirt`, etc. |
| `highway_type` | `STRING` | OSM `highway` tag: `path`, `track`, `cycleway` |
| `coordinates` | `LIST<POINT>` | Ordered list of WGS84 points (polyline) |
| `location` | `POINT` | Representative midpoint (spatially indexed — point lists cannot be indexed, this can) |

---

### `(:Intersection)`

A node where two or more segments meet. Used as the routing graph's vertices.

| Property | Type | Description |
|---|---|---|
| `osm_node_id` | `STRING` | OSM node ID |
| `location` | `POINT` | WGS84 spatial point (for spatial queries) |

---

### `(:POI)`

A point of interest, sourced from OSM.

| Property | Type | Description |
|---|---|---|
| `osm_id` | `STRING` | OSM id, prefixed `w`/`r` for way- and relation-sourced POIs so a way id and a node id of the same number cannot collide |
| `name` | `STRING` | Display name |
| `type` | `STRING` | Anchors: `parking`, `station`. Destinations: `peak`, `saddle`, `lake`, `beach`, `bathing_water`, `waterfall`, `spring`, `cave`, `viewpoint`, `hut`, `campsite`, `chapel`, `castle` |
| `location` | `POINT` | WGS84 spatial point — for an area, the midpoint of its outline |
| `boundary` | `LIST<POINT>` | Outline of an area POI, sampled to at most 100 points; empty for a node |
| `extent_m` | `FLOAT` | How far the outline reaches from `location`; `0.0` for a node |

**Areas are not points.** 53% of POIs are mapped as closed ways or
multipolygon relations, not nodes, and for a large one the centroid is not
where the place is: Lago di Como's sits **5,122 m out on the water**, so any
proximity test against it declares that no path in the region goes near the
lake. What a walker means by "around the lake" is the shore, so an area keeps
its outline (`boundary`) and its reach (`extent_m`). Ingestion writes both; no
backend query reads them yet.

---

### `(:Region)`

A spatial bounding area (city, park, municipality) used to group trails geographically.

| Property | Type | Description |
|---|---|---|
| `name` | `STRING` | Region name |
| `min_lat` / `min_lon` / `max_lat` / `max_lon` | `FLOAT` | Numeric bounding box (queryable; a comma string is not) |

---

## Relationships

```
(:Trail)-[:COMPOSED_OF {seq: INTEGER, match_confidence: FLOAT}]->(:Segment)
```
Links a (fixture) trail to the OSM segments that make up its route, **in order**.
Created during spatial matching (proximity ≤ 20 m, plus `highway_type`/`surface`
compatibility). `seq` (0-based) makes distance-along-trail queries (e.g. "hut at
the halfway point") computable; `match_confidence` records match quality. This is
the single Trail→Segment relationship — the sources stay linked, never merged.

---

```
(:Intersection)-[:CONNECTS_TO {distance_m: FLOAT, cost_m: FLOAT,
                               elevation_gain_m: FLOAT, elevation_loss_m: FLOAT,
                               osm_way_id: STRING, surface: STRING,
                               highway_type: STRING}]->(:Intersection)
```
The routing graph: intersections are the vertices, and each edge carries the
segment data needed for cost-based pathfinding. Both directions are
materialized (unless OSM `oneway`), and each direction carries its own
`elevation_gain_m`/`elevation_loss_m` — A→B's climb is B→A's descent — so
routing can cost real climbing effort. It is kept for
`scripts.check_graph_connectivity`, which projects it — nothing in the product
walks it since A→B moved to the pack (`fix/route-on-pack`) —
`(:Segment)` nodes are NOT part of the routing
traversal; they exist for trail composition (`COMPOSED_OF`) and POI proximity
(`PASSES_BY`).

**`distance_m` and `cost_m` are not interchangeable, and confusing them is a
user-visible bug.** `distance_m` is the true length of the edge in metres.
`cost_m` is that length multiplied by how unpleasant the way is for a walker or
rider (`core/comfort.py`: `path` 1.0, `residential` 2.4, `secondary` 4.5, with
a smaller surface factor on top). Ingestion still writes `cost_m`, but nothing routes
on it since R7 — route drawing, A→B included, happens over the pack's own cost
columns (`docs/route-design.md`). It was added because
minimising raw distance returns road walks — roads are straighter (see
`docs/fragilities.md` #9, #10). **Every distance shown to a user is summed from
`distance_m`**, never from a cost. The network ingests
walkable ways only; `motorway`/`trunk`/`primary` are excluded outright rather
than priced.

---

```
(:Segment)-[:PASSES_BY]->(:POI)
```
Created when a segment's geometry comes within a configurable threshold (default: 50 m) of a POI's location.

---

```
(:Trail)-[:LOCATED_IN]->(:Region)
(:POI)-[:LOCATED_IN]->(:Region)
(:Intersection)-[:LOCATED_IN]->(:Region)
```
Created at ingestion time so regional filtering is a direct hop from the nodes
users actually filter on (trails, POIs) — not a 4-hop traversal.

---

```
(:Trail)-[:NEAR_POI]->(:POI)
```
Read by the trail templates in `queries.cypher`; nothing writes it today.

---

### Saved routes

When a user keeps a route, `save_route.cypher` writes:

```
(:Route {route_id, …card fields, run_id, saved_at})
  -[:PASSES {seq, offset_m, distance_along_m, is_start}]->(:Place {place_id, kind, name, ele_m, location})
(:Route)-[:STARTS_AT {nearest_m}]->(:Start {vertex_id, names, car_free, start_classes, reachable_<season>, location})
```

`route_id` comes from the route's geometry. The geometry itself lives in the route
document, never in the graph. `routes_by_ids` reads these nodes. `:Start` is keyed on a
pack vertex id, which changes between packs (`docs/fragilities.md` #18).

## Full Schema Diagram

```
              ┌──────────────┐
              │   :Region    │◀── LOCATED_IN ── (:Trail) (:POI) (:Intersection)
              └──────────────┘

  ┌──────────┐  COMPOSED_OF {seq}   ┌──────────────┐  PASSES_BY   ┌──────────┐
  │  :Trail  │ ───────────────────▶ │  :Segment    │ ───────────▶ │   :POI   │
  └──────────┘                      └──────────────┘              └──────────┘

  Routing graph:
  ┌──────────────┐  CONNECTS_TO {distance_m, cost_m, elevation_*}
  │:Intersection │ ─────────────────────────────────────────▶ ┌──────────────┐
  └──────────────┘                                            │:Intersection │
                                                              └──────────────┘
```

---

## Indexes & Constraints

Defined in [`backend/graph/schema.cypher`](../backend/graph/schema.cypher). Summary:

| Target | Type | Purpose |
|---|---|---|
| `Trail.id` | Uniqueness constraint | Deduplication on re-ingestion |
| `Segment.osm_way_id` | Uniqueness constraint | Deduplication |
| `Intersection.osm_node_id` | Uniqueness constraint | Deduplication |
| `POI.osm_id` | Uniqueness constraint | Deduplication |
| `Region.name`, `Route.route_id` | Uniqueness constraint | Deduplication |
| `Intersection.location` | Spatial point index | `distance()` queries |
| `POI.location` | Spatial point index | `distance()` queries |
| `Segment.location` | Spatial point index | "trails near X" queries |
| `Trail.description_embedding` | Vector index (1536-dim) | Semantic search |
| `Trail.difficulty_level`, `Trail.activity` | Range index | Filter queries |
| `Trail.total_distance_m`, `Trail.duration_hike_min`, `Trail.duration_mtb_min`, `Trail.elevation_gain_m` | Range index | Distance/time/effort range filters |
| `POI.type` | Range index | Filter queries |
| `POI.name` | Fulltext index (`poi_name_fulltext`) | Place lookup by name |
| `Route.distance_m`, `Route.score`, `Route.trailhead_id` | Range index | Saved-route filters |
| `Trailhead.trailhead_id`, `Trailhead.location` | Constraint, point index | Left from the catalogue era; nothing writes `:Trailhead` |

---

## Routing Strategy

No route is drawn or walked in the graph. Routes, A-to-B included, are drawn at ask
time over the exported pack by `shared/routes/` (`docs/route-design.md`). The graph's
3,195 POIs lack most villages and peaks, which is why A-to-B names resolve from the
pack's places first.

GDS is on no serving path. `graph_project_routing` / `graph_drop_routing` remain only
for `scripts.check_graph_connectivity`, which runs WCC to find islands (fragility #9).

Query templates: `backend/graph/queries.cypher`. Hand-written examples:
[`docs/query-examples.md`](query-examples.md).
