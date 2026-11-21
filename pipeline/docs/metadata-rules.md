# Metadata rules: how attributes survive splitting and joining

> **Schema names, 2026-08-25.** The store's schemas were renamed to say
> their jobs: `curated` became **`source_map`** (vertex, edge, edge_route,
> place) with the generated-route tables moving to **`catalogue`**, and
> `public.build_run` moved to **`provenance`**. References below use the
> new names throughout, including in passages narrating v1-era events —
> read older commits with this mapping in hand.

The two operations that silently corrupt a route map are cutting ways into pieces and
merging pieces into routes. Neither has a safe default: "copy everything" on split
produces reversed inclines, and "max" on join lets 30 m of scramble label a 20 km valley
walk alpine. So every attribute is classified **once, here**, and the code in
`topology/` and `curate/aggregate.py` implements this table rather than its own judgement.
A new attribute must be added to a class before it may be loaded.

## On split (a way cut at intersections)

| class | attributes | rule |
|---|---|---|
| **Inherited** | `highway`, `surface`, `sac_scale`, `mtb:scale`, `trail_visibility`, `tracktype`, `width`, `access`, `foot`, `bicycle`, `name`, `ref`, `operator` | copied verbatim — they describe the whole way |
| **Recomputed** | `length_m`, ascent/descent, bearing, midpoint, bbox | derived from the piece's own geometry, never divided arithmetically |
| **Directional** | `oneway`, `incline` | carried *with orientation*: reversing a piece inverts them (`oneway=yes` ↔ `oneway=-1`; `incline=up` ↔ `incline=down`; `incline=12%` ↔ `incline=-12%`) |
| **Positional** | route-relation membership + ordering index | recomputed per piece — a way may join a relation midway |
| **Provenance** | `osm_way_id`, `piece_index`, `run_id`, source | stamped, so every curated row traces back |

Directional is the class that corrupts silently: a reversed piece with an uninverted
`incline` is a plausible gradient pointing the wrong way, and no count or total will ever
reveal it. Unit tests pin the inversion.

## On join (pieces merged into one route line)

| attribute | rule |
|---|---|
| `length_m` | from the merged geometry (`ST_Length` in EPSG:32632), cross-checked against the sum of pieces; mismatch beyond tolerance = gap or double-counted overlap → `qa.finding`, not a stored route |
| ascent / descent | from the **altitude profile**, never summed per piece — per-piece sums double-count at joins |
| `surface` | length-weighted **distribution** kept whole, plus a dominant value |
| `sac_scale`, `mtb:scale`, `trail_visibility` | hardest value covering **≥ 5% of the length**, not the max (`SIGNIFICANT_SHARE` in `shared/routes/vaivia_routes/document.py`) |
| access / legality | **conjunction**: one forbidding piece forbids the route |
| `name` / `ref` | ordered distinct values with their length share — "follows Sentiero 33 for 4.1 km, then 31" |
| land cover | length-weighted class shares |
| POIs | union, each positioned along the merged line (`ST_LineLocatePoint`): `(poi_id, distance_along_m, offset_m, side)` — an *ordered* section |
| provenance | the set of contributing `osm_way_id`s, kept |

Assembly itself is a check: the ordered pieces must `ST_LineMerge` to **exactly one
LineString**. A MultiLineString means a gap, which is filed as a `qa.finding` pointing at
the break — a broken route is never stored with a straight line across the hole.

### Mapped-route direction (owner-ratified 2026-08-27, `export/orientation.py`)

`edge_route` records membership, not orientation, so for a mapped route the walk is
**inferred**: an edge's direction is where its endpoints sit along its piece of the merged
line (`ST_LineLocatePoint`, modular on a closed ring so the seam edge does not read
backwards); pieces chain in member order, each facing whichever way puts its start nearest
the previous piece's end. Ascent, descent and the profile follow the walk — the inversion
the split table already specifies for directional tags. When the walk cannot be honestly
known, the climb is absent, never a direction-blind sum.

| rule | consequence |
|---|---|
| a single-line **circular** is walked either way | **two documents**, `-fwd`/`-rev`; the one climbing the steeper side is `recommended` (higher mean climbing gradient — steep up, gentle descent) |
| a **twice-walked** way (out-and-back leg) | contributes its ascent AND its descent, one per pass; the profile is absent — two passes have no honest order along a collapsed corridor |
| a **multi-piece** route at ≥ 0.9 `matched_fraction` | offered, gaps visible (`continuity`, `quality`); per-piece inferred climb |
| a multi-piece route **below 0.9** | held, not emitted — a fragment must not wear a full route's name (BI-12: 2 of 646 ways) |

## Route-relation membership (`source_map.edge_route`, written 2026-08-20)

The **Positional** row of the split table, realised. A member of an OSM route relation is
a way id, and `source_map.edge.way_id` is the same id, so the join needed no matching
algorithm — it already existed in the data and had never been written.

| decision | rule | why |
|---|---|---|
| shape | a **link table**, never a column on `edge` | 5,295 edges belong to more than one relation; a column would pick one and discard the rest |
| grain | one row per (edge, relation, member position) | a way may appear **twice in one relation** (140 cases: an out-and-back leg), so (edge, relation) is not a key |
| the relation's tags | **not copied** — `staging.osm_relation` stays the source of truth | a second copy is a second thing to keep in step; the same argument that keeps edge tags in `tags` |
| all pieces of a member | every piece of a member way joins the route | the relation is a claim about the **way**; pieces are an artefact of noding |
| ordering | `member_index` (position in the relation) + `piece_index` (position along the way) | that is the order OSM stated |
| direction | **not resolved here** | a member way can be walked backwards along the route; resolving that is assembly's job, above. Store provenance, derive direction later |
| nested relations | **skipped, and counted** | 16 exist, all superroutes listing their stages. The stages are relations in their own right and join on their own; flattening the parent would make every stage's edges appear twice under two names |
| node members | skipped | 2,639 of them: guideposts and summits, not network |

### What it produced, against the 2026-08-19 network

| | |
|---|---|
| relations joined | **752 of 752** |
| distinct member ways in the network | 10,246 of 15,392 |
| links written | 25,719 |
| edges carrying a route | 17,118 (**2,469.5 km** of 9,238.0) |
| edges with no `name` of their own that now carry a route's | **10,361** |
| routes that merge into a single line | 621 of 752 |

The 5,146 member ways the network does not hold are outside both region bboxes or were
excluded by `load/legality.py` — expected, and the reason `qa.v_route_coverage` exists:
`matched_fraction` near 1 is a route clipped at the edge of coverage, near 0 is a route
this network cannot hold. Twenty-seven sit below 0.2, led by BI-12 (Trieste–Savona) at
0.003. **A route generator must filter on that number**; a "route" of two matched ways out
of 646 is a fragment with a famous name.

**Settled on 2026-08-26: a relation is a naming and QA layer, not a published route.**
The fragment problem is structural, not per-route — of the 751 relations emitted as
documents, 187 carried a quality warning, 56 were under 500 m, 131 came out in more than
one piece. So the catalogue publishes `generated` routes only
(`vaivia_routes.document.PUBLISHED_KINDS`, read by the emitter),
and `export.route_documents` withdraws by default. Nothing here changes: `edge_route` is
still written, still names 10,361 otherwise-nameless edges, and still feeds `qa.v_route*`.
The relation says what a stretch of network is CALLED; it was never able to say where a
walk begins and ends.

### The link describes ONE build of the network

`edge_route` holds `edge_id`s, so it is true only of the network that produced them.
`build_network` (which replaces the network) and `topology/repair` (which splits and
deletes edges) both **clear** the table and say so; `curate.routes --check` reports
staleness by comparing the network run ids recorded in `build_run` against the run ids now
in `source_map.edge`. An empty table is visibly missing, a partly-stale one lies — which is
`source_map.vertex_degree`'s lesson, applied before it could be repeated.

## Elevation (`source_map.vertex.elevation_m`, `source_map.edge.profile_m`, written 2026-08-20)

Copernicus GLO-30, sampled onto the network. Two decisions, both measured rather than
assumed, because both defaults are wrong here.

### Bilinear, not nearest-neighbour

OSM points sit a median **9.4 m** apart and the DEM cell is **30 m**: the network is
sampled three times finer than the raster it reads. Nearest-neighbour therefore returns the
same cell value several points running and then jumps a whole cell. Over 33,023 consecutive
point pairs:

| sampling | median \|dz\| | p90 \|dz\| | pairs implying >100% slope | ascent over the sample |
|---|---|---|---|---|
| nearest | 0.024 m | 8.61 m | 1,926 (5.83%) | 42,014 m |
| **bilinear** | 1.049 m | 4.13 m | 38 (0.12%) | **28,610 m** |

A median of 24 mm punctuated by 8 m steps is a staircase, not a hillside, and summing the
positive part of a staircase **invents 47% of the climb**. This is the same family as the
`ST_Dimension` and CTE traps below: the reading is plausible, cheap and wrong.

### No noise threshold — and that was measured too

The obvious next move is to discard small `dz` as DEM noise. Binning the same pairs by
point spacing says not to:

| dx band | pairs | median \|dz\| | median slope |
|---|---|---|---|
| 0–2 m | 790 | 0.12 m | 9.4% |
| 2–5 m | 5,976 | 0.50 m | 14.1% |
| 5–10 m | 10,056 | 0.93 m | 12.8% |
| 10–20 m | 9,850 | 1.46 m | 10.7% |
| 20–30 m | 3,431 | 2.09 m | 8.6% |

`|dz|` scales with distance and **never plateaus** — 0.12 m at sub-2 m spacing, not the
~1 m a noise floor would leave behind — and the median implied slope holds at 9–14% across
every band, which is what a mountain path is. There is nothing to threshold away, so a
threshold would only delete real terrain. (Under nearest-neighbour the same table is
bimodal. That bimodality *was* the artefact, and choosing bilinear removed it at the
source rather than filtering it afterwards.)

### Absolute accuracy: judge it on saddles, never on peaks

| class | n | mean bias | median bias | median \|err\| |
|---|---|---|---|---|
| saddle | 160 | +0.5 m | +0.2 m | **4.1 m** |
| peak | 385 | −23.3 m | −11.0 m | 11.5 m |
| viewpoint | 11 | −14.3 m | −8.3 m | 8.3 m |

A 30 m cell averages a summit with the slopes falling away from it, so sharp convex
features read low **by design**. Saddles sit on gentle ground and are the honest test; the
DEM passes it at ~4 m. Trails run on slopes, so 4 m is the figure that describes this
network — but **a peak's elevation must come from its `ele` tag, never from the DEM**.

### What is stored, and why the profile and not just the summary

| field | rule |
|---|---|
| `source_map.vertex.elevation_m` | one authoritative value per vertex — the routing graph is vertex-based and `elevation_change` on a routing edge is a difference of two of these |
| `source_map.edge.profile_m` | one sample per point of `geom`, in geometry order. `array_length` **must** equal `ST_NPoints(geom)`; the sampler refuses to write climb if it does not |
| `source_map.edge.ascent_m` / `descent_m` | **Directional**, in the same sense as `oneway` and `incline`: measured along the stored geometry, so reversing a piece **swaps them** |

The profile is kept, not just its summary, because the "on join" rule above requires a
route's ascent to come from the altitude profile — so the profile has to survive assembly.
Concatenating two edges concatenates two real profiles.

**A gap makes the climb unknown, not smaller.** 57 vertices sit north of 46.0001 where the
single GLO-30 tile ends (the loader keeps a whole way that touches a region bbox, so ways
spill past it). One missing sample and the edge's `ascent_m` is NULL — 75 edges, 56.8 km.
Summing the covered part would report a smaller climb with nothing to say it was partial,
which is the failure the 503-not-empty rule exists to prevent.

### What it produced

101,951 edges profiled, 101,876 with climb; 80,056 vertices from 192 m to 2,396 m;
**592,685 m of ascent and 555,837 m of descent** across 9,238 km.

Two independent checks that it is not merely self-consistent. Sentiero 33, Pasturo to
Grignone, reads 9.27 km and **1,827 m of ascent, 649 m to 2,393 m** — Pasturo sits at
~640 m and the Grignone summit is 2,410 m, so the real gain is ~1,770 m against a measured
net of 1,744 m. And the steepest edges in the network, found purely from the DEM, are
Ferrata Maurizio, Canalone Belasa, Canale dei Camosci and Cresta OSA — every one of them
already tagged `sac_scale=alpine_hiking` or harder by a mapper who never saw this raster.

### An aggregate over `edge_route` must collapse the link first

`source_map.edge_route` is keyed on `(edge_id, rel_id, member_index)` so a way listed twice in
one relation keeps both visits. That grain is right for the link and **wrong for any
aggregate over edges**: `qa.v_route` summed length per link and so counted 123 edges twice
across 20 relations, reporting the Dorsale Orobica Lecchese as 44.17 km against an actual
41.13. Join through `SELECT DISTINCT rel_id, edge_id` before summing anything (`sql/0009`).
The tell was that the edge COUNT was right — it was already `count(DISTINCT edge_id)` —
while the kilometres beside it were not.

## Places snapped to the network (`source_map.place`, written 2026-08-20)

POIs, settlements and transit stops attached to the routing graph. One row per feature,
carrying the vertex it snapped to, how far that was, and whether a walk can begin there.

### No threshold, deliberately

The distance is stored and nothing is dropped for being far. "How close must a car park be
to count as a trailhead" is a product decision, and a build step that silently discards the
ones beyond 50 m has made it where nobody can see it — the argument `docs/route-pipeline.md`
already settled for the off-road score ("descriptive, not a filter"). Consumers filter on
`distance_m`. There is consequently no tolerance to justify from a histogram, because there
is no tolerance.

### Nearest vertex, not nearest edge

A place is attached so a route can **start** there, and a route starts at a routing vertex.
The other question — which places a route **passes** — is deliberately not answered here:
the "on join" rule above settles it at assembly, positioning each POI along the *merged*
line with `ST_LineLocatePoint`. Precomputing a place-to-edge table would answer it with a
radius nobody chose, and it is not small: 66,572 pairs at 25 m, 116,855 at 50 m.

### Search planar, measure geodesic

Candidate selection uses the KNN operator against a GiST index on
`ST_Transform(geom, 32632)`; the stored distance is `ST_Distance(::geography, ::geography)`,
the same true-metres measure as every `qa.finding`. Mixing would leave one number in the
store meaning "metres in UTM" and its neighbour "metres on the ellipsoid".

This is a second index on the same geometry and it earns its space. The `::geography`
indexes from 0004 serve a **range** predicate (`ST_DWithin`) well and a **nearest
neighbour over polygons** badly: 7,471 car parks resolve in **2.6 s** through the planar
index and did not finish in four minutes through a geography range join. The two indexes
answer different questions.

Polygons are measured whole — 7,280 of 7,471 car parks, 376 of 377 lakes and 66 of 74 huts
are areas — so a car park 60 m across that touches a lane is 0 m from the network, not 30.
`place.geom` is `ST_PointOnSurface`, a marker for drawing, never for measuring; a centroid
would fall outside a C-shaped car park.

### What the distances say

| kind | n | p50 | p90 | max | is_start |
|---|---|---|---|---|---|
| parking | 7,471 | 6.2 m | 36.5 m | 143 m | yes |
| hut | 74 | 6.3 m | 22.7 m | 88 m | no |
| stop (GTFS) | 17 | 11.5 m | 20.6 m | 31 m | yes |
| village | 157 | 24.1 m | 52.5 m | 250 m | yes |
| urban exit | 5,221 | 0 m | 0 m | 0 m | 2,231 of them (see below) |
| chapel | 1,179 | 12.0 m | 70.5 m | 423 m | no |
| **peak** | 405 | **55.0 m** | **319.6 m** | **1,124 m** | no |

**A far snap is usually not a bad snap.** Every hut is within 88 m of a path and every car
park within 143 m, which is what those things are. Peaks are the outlier and correctly so:
Corna del Colonnello sits 1,124 m from the nearest way because no path goes there. For a
summit, `distance_m` is the column that separates a walk from a scramble — a coverage fact
like the 370 islands, not a defect.

### Verdicts are recorded, not applied

`is_start` and `start_note` come from `curate/anchors.py`, in the same shape as
`load/legality.py`: a verdict plus the reason it went that way. 8,258 of 12,476 places can
begin a walk, on 6,112 distinct vertices — several car parks routinely snap to one lane
end, and that vertex is one trailhead, not four. The rest carry their reason: 1,179 "a
chapel is passed, not started from", 999 "a residential area is a polygon, not a point a
walk begins at", 405 "a summit is a destination, not a trailhead".

### The repair history is in the store, not in a note (2026-08-23)

`qa.finding` keeps every run's findings, so what the repair passes did is a query rather
than something somebody wrote down afterwards:

| rule | first run | now |
|---|---|---|
| degenerate | 488 | 0 |
| gap_dangle_edge | 92 | 0 |
| gap_dangle_junction | 15 | 0 |
| gap_dangle_pair | 9 | 0 |
| island | 389 | 370 |
| overlap | 128 | **164** |

Overlap is the one that moved the wrong way, and it is the queue that stays open because
no rule can close it. `notebooks/state.ipynb` draws this.

**The 2 m tolerance binds two of the four repair rules, not all four.**
`gap_dangle_pair` and `gap_dangle_junction` MOVE an endpoint, and neither exceeds it
(max 1.96 m and 1.98 m). `gap_dangle_edge` splits an edge at a point and `degenerate`
collapses a sub-metre one; neither moves anything, so their `start_moved_m` /
`end_moved_m` measure the piece that resulted — up to 989 m and 267 m. Read across all
four, `qa.v_fix` appears to say a repair moved ground 555 m, which never happened. The
review bundle's blanket "nothing should have moved more than the 2 m tolerance" is true
of the snaps and misleading over the other two.

### Urban exits: the 999 rejections, answered (2026-08-22)

"A residential area is a polygon, not a point a walk begins at" is right about the polygon
and wrong about the walk — people start from where they live. The polygon has no sensible
single point, but the places the **network leaves it** are points, they are few, and they
are what "start from the village" means on the ground.

An urban exit is a vertex inside a residential polygon with a foot-routable edge whose far
end is outside **every** such polygon. "Outside this one" would also catch the boundary
between two adjoining neighbourhoods, which is a street corner rather than a way out of
town. One row per vertex, carrying its best way out: a vertex with both a path and a lane
leaving it is a trail start, not a road start.

What leaves decides, and both verdicts are recorded as everything here is:

| way out | exits | verdict |
|---|---|---|
| path | 905 | starts a walk |
| footway | 535 | starts a walk |
| track | 461 | starts a walk |
| cycleway | 254 | starts a walk |
| steps | 76 | starts a walk |
| unclassified | 1,202 | "leaving on a unclassified is the town continuing" |
| residential | 735 | the town continuing |
| service | 544 | the town continuing |
| tertiary / secondary / other | ~750 | the town continuing |

5,221 exits, of which **2,231 begin a walk** — 2,216 of those on the main network, 15 on
islands. Start vertices went from 6,112 to **8,110**. No motorway or trunk appears at all,
so "you cannot walk out onto an SS" needed no rule.

`qa.v_urban_exit` is the review surface: colour by `exit_class` and the question "is this
really where a walk starts" is one look. The lane exits are kept, not dropped, so flipping
that product decision is a one-word change with the evidence already on screen.

Naming is the same unsolved problem as the car parks: 21 of 999 residential areas carry a
name, so most exits are unnamed rather than invented.

**86 start vertices are not on the main component.** A trailhead on an island is a place
you can begin and get nowhere, which is worth seeing before any route is generated from it.
`qa.v_start` carries `component_id` so the filter is a comparison.

Naming is left undone on purpose: `qa.v_start.names` is whatever the anchors actually
carry, which for car parks is usually nothing. `docs/route-pipeline.md` records that only
37 of 266 trailheads had a name and that naming one from a nearby feature is unsolved —
inventing "the car park below Grignone" is a decision nobody has made yet.

**Recount, 2026-08-23.** The 86 figure above predates the urban exits: over the current
8,110 start vertices it is **99 on an island, 8,011 on the main component**. The 86 stands
as what that pass measured; the number to filter on is the live one, which is why the view
carries `component_id` rather than a stored verdict.

### Ends are not modelled here

This section classifies **starts**. Ends are settled by `docs/route-document.md`, "The
start/end contract" (schema 2.0): reachability is a property of a *terminal* (one or two
per route, by shape), interest a property of a *turnaround*. The schema's `terminals`
block is the contract. Still open: `anchors.py::DESTINATION_NOT_START` should derive from
`destinations.py::INTEREST` (they disagree only on `picnic_site`).

## Generated routes (`catalogue.route` + `catalogue.route_edge`, written 2026-08-20; retired as a product in R7 — the tables are the pack engine's parity oracle and these rules run in `shared/routes/vaivia_routes`)

The "on join" table above finally executes here, along a **walked edge sequence** —
which edge, in what order, in which direction (`route_edge.forward`). Everything reads
that sequence; nothing is spatially matched, so the provider spike's corridor artefact
(a 6 m slip flipping a verdict) cannot occur.

| rule | how it lands |
|---|---|
| directional attributes | an edge walked backwards **swaps** ascent/descent and **reverses** its profile — the `oneway`/`incline` inversion, applied |
| difficulty | hardest `sac_scale` covering ≥ 5% of the walked length |
| MTB | the access **conjunction**: one forbidding walked edge forbids; grade by the ≥ 5% rule over `mtb:scale`; nothing walked = unknown, never yes |
| climb | absent is not zero: one unprofiled edge makes the route's climb null |
| retrace | metres walked more than once / total, direction-blind |
| score | **descriptive, never a filter** — off-road 0.5, loop shape 0.3, length fit 0.2, weights as parameters |

**Character and exigent, both carried (owner rule 2026-08-20).** When segments disagree,
a joined attribute takes the **most demanding** value: a loop with one segment not for
bikes is not for bikes, and the hardest metre walked is the hardest metre walked, however
short. So every route carries two grades — `sac_scale` (character: hardest grade covering
≥ 5%, the label it wears) and `sac_max` (exigent: hardest graded metre, what you must
handle) — plus `graded_share`, because the median route is graded on only 16% of its
metres and an "ungraded" without that number reads as a failed join. The MTB conjunction
now reports its **blocked metres**: failing on 6 m of steps and failing on 1.6 km of
private road must not read identically as "no".

**Activities are construction, not filters.** An `mtb` catalogue is drawn over
`routable_bike` edges only, so every mtb loop is bike-legal **by construction** — the
router detours around forbidden segments instead of a verdict flagging them afterwards.
Measured on the second catalogue: 54 of 54 mtb loops at 0 blocked metres, and 18 asks
produced the same ground as an existing fully-legal foot loop and folded into it by the
geometry-derived id — a fully bike-legal foot loop IS the mtb loop over that ground.

**The route id derives from the ground** (`shared/routes/vaivia_routes/ids.py`): coordinates rounded to
5 decimals (~1.1 m), direction-normalised, hashed. A weld moving an endpoint 40 cm
cannot rename a route (a comment would orphan — docs/social-layer.md); a real reroute
is a NEW route. Never a sequence number, a `run_id`, or a vertex id — vertex ids do not
survive a rebuild.

**Routes are not just loops (owner, 2026-08-20).** The second shape is the
out-and-back: start → an INTERESTING place → back, with the return leg soft-penalising
the out leg so it differs where the ground allows and honestly retraces where the valley
allows one way. Destination choice is `vaivia_routes/destinations.py`: v0 interest weights
(peaks and viewpoints at the top — the owner's own examples; springs and picnic sites
are waypoints, not destinations), a heavy named-bonus, and a deliberately generous
crow-flies band because measured wander (walked/crow) spans 1.4–3.3 in these mountains —
the score's length-fit term judges the actual routed distance, not the band. Two things
fall out: **generated routes get names** ("To Rifugio Elisa" — destination naming is
free where trailhead naming is unsolved), and the catalogue replaces per
**(activity, shape)** — loops and destination routes are siblings the same way foot and
mtb are.

**Calibrated, not guessed:** the via-ring radius started at target/3.6 (equilateral
arithmetic); the first catalogue measured median actual/target at 1.43, and the constant
is now target/5.0 — bringing the median to 1.05–1.25. Same discipline as the 2 m weld
tolerance.

Loop legs soft-penalise already-walked edges (×3 cost), never exclude them: walking back
the same valley is sometimes the only way home, and `retrace_share` reports what
happened rather than hiding it.

## Where an operation runs

If it is naturally **one SQL statement over a table** — noding, snapping, line-merging,
`ST_LineLocatePoint`, raster sampling at scale — it is PostGIS. If it needs **branching
per feature, a unit test, or a plot** — dangle classification, tolerance choice from a
near-miss histogram, profile summarising — it is Python via GeoPandas/Shapely. Nothing is
implemented by hand that either layer already provides: the vertex-distance and
bounding-box workarounds in `backend/core/geo.py` and `backend/graph/route_context.py`
exist only because neither PostGIS nor Shapely was available there, and they are exactly
what this stack retires.

## QA loop

Detectors write `qa.finding` (one rule = one QGIS layer, geometry per finding). Repairs
are automated per rule, write `qa.fix` with before/after geometry, honour `--dry-run`, and
take tolerances from measured distributions (the near-miss histogram), never from guesses.

### Measured, not guessed: the 2 m tolerance

`topology/histogram.py` plots, for every loose end, the distance to the nearest edge it is
not joined to. Over the two provinces: **14,769 loose ends**, and the distribution *peaks
at 6–8 m*, decaying to 100 m. That shape is the answer — the bulk are **real dead ends**
(spurs, driveways, paths stopping near a road), not defects. Only the small population
below ~2 m sits before the rise, where "near another line" is not explainable as a genuine
ending.

So the tolerance is **2 m**, catching 231 of 14,769 (1.6%). At 5 m it would touch 1,180
and at 10 m 3,036 — both deep inside the real-dead-end population, welding junctions that
do not exist. Re-run the histogram after any change to the network before moving it.

### What the 231 actually are — reconciled 2026-08-19

The histogram counts loose ends with *something* within the tolerance. That is not the
same as counting gaps, and the difference is most of them:

| | loose ends |
|---|---|
| within 2 m of an edge they are not joined to | **231** |
| ...whose own edge ends at a junction under 2 m away — a **stub**, not a gap | 129 |
| ...genuinely near something they should meet | 102 |

A stub is a short edge hanging off a junction. Its far end is a dangle, and the *other*
edges at that junction are, trivially, within 2 m of it — so it registers as a near miss
against its own neighbourhood. Nothing is broken there.

Reconciling the remaining 102 against the detectors is what found the missing rule. The
pair rule needs both ends to be dangles; the edge rule excludes anything within tolerance
of an edge's start or end, to avoid double-reporting the pair case. Between them they
could not see **a loose end stopping just short of an existing junction** — the third
class, now `gap_dangle_junction`. Fifteen of them, invisible until the arithmetic was
made to add up.

The lesson is the reconciliation itself: a detector suite is only trustworthy once the
measure and the rules are shown to account for the same population.

### Repairs: what each rule does, and two ways to get it wrong

`topology/repair.py` consumes the **findings of the latest QA run**, not a fresh scan, so
what was judged in QGIS is exactly what is changed. Every change writes `qa.fix` with
before/after geometry (`qa.v_fix` is the layer), and `--dry-run` writes nothing.

| rule | repair |
|---|---|
| `gap_dangle_pair` | weld the two ends; the lower `vertex_id` stays put |
| `gap_dangle_junction` | weld the end onto the junction; the junction never moves |
| `gap_dangle_edge` | split the target edge at the loose end, which becomes the shared vertex |
| `degenerate` | self-loop → **split** at the midpoint; sub-metre edge → **collapse** |
| `island`, `overlap` | not repaired: one is a coverage fact, the other needs judgement per case |

Both halves of the degenerate rule were wrong on the first run, and both failures are the
same mistake — treating a defect in the ROUTING GRAPH as a defect in the GROUND:

- **A self-loop is real.** A loop trail or a roundabout mapped as one closed way has
  `source = target`, which no shortest path can enter. Deleting them removed **26.3 km of
  network**, the longest a 640 m loop way. They are split at the midpoint instead.
- **A sub-metre edge carries no ground but a real connection.** Deleting 245 of them
  severed the joins they carried and created **129 new loose ends**. They are collapsed —
  weld the two ends, and the edge disappears without disconnecting its neighbours.

Only a zero-length ring is deleted, and it connects nothing to nothing by construction.

A weld can collapse an edge that was not in the pass's first snapshot, so the degenerate
rule re-selects until a pass changes nothing. A split refuses to cut closer than a metre
from an end, because doing so manufactures the very degenerate edge it would then have to
clean up.

### The 2026-08-19 pass, in numbers

Against the two provinces, on 101,870 edges and 9,238 km:

| rule | before | after |
|---|---|---|
| `gap_dangle_pair` | 9 | 0 |
| `gap_dangle_edge` | 92 | 0 |
| `gap_dangle_junction` | 15 | 0 |
| `degenerate` | 488 | 0 |
| `island` | 389 | 370 |
| `overlap` | 128 (972.6 m) | 164 (1,168.5 m) |

Loose ends 14,769 → 14,586; components 407 → 387; **total length unchanged at 9,238.0 km**,
which is the check that matters — a repair pass that changes the length of the network has
either invented ground or thrown some away.

Overlap is the one number that moved the wrong way: 36 more findings and 196 m more shared
geometry. Welding two near-duplicate ways together makes the duplication measurable where
before it was two lines with a gap between them. Not repaired automatically, so it sits in
`qa.v_overlap` for judgement.

### A matview that lied

`source_map.vertex_degree` is materialised, every detector reads it, and 0004 said
`build_network.py` refreshed it after a rebuild. It did not. A rebuilt network was
therefore measured with the *previous* network's degrees: the same 101,870 edges reported
9 dangle pairs before a rebuild and 19 after, with nothing changed in between. Repairs
chosen from those numbers would weld vertices picked off a graph that no longer existed.

The refresh now happens where the comment always claimed it did, and `topology/qa.py`
refuses to run when the matview's row count does not match `source_map.vertex` — the cheapest
possible detection of a class of error that is otherwise silent.

### Two PostGIS traps found building these detectors

Both read naturally and are quietly wrong — the same family as the per-node radius that
cost 14 s a route in the old graph.

- **`ST_Dimension` of an empty geometry returns the dimension of its TYPE.**
  `ST_Dimension(LINESTRING EMPTY)` is `1`, not `-1`, so testing `= 1` to find line-on-line
  overlaps matched every bbox-overlapping pair that does not intersect at all: **51,905
  phantoms against 146 real overlaps**. Measure the shared *length* instead, which is also
  the honest measure of the defect.
- **A CTE has no indexes.** `WITH dangles AS (...) FROM dangles a JOIN dangles b ON
  ST_DWithin(...)` degrades to a nested loop over every pair — 14,769² geography distances,
  killed after ten minutes. Join the indexed relation directly and filter on `degree`
  inside the join: same result in 21 s. Related: a `::geography` predicate needs a
  `gist((geom::geography))` index; a plain geometry index cannot serve it.

## The v2 additions (2026-08-25)

Four rules landed with the schema rename, each with its measurement:

**Urban fabric is measured, not inferred from highway class.**
`source_map.edge.urban_m` is the edge's metres inside the union of the 999
residential polygons (UTM32, computed by `curate/urban.py`, re-run after any
rebuild like every derived layer; NULL means not measured for this build —
absent is not zero). Measured over 101,951 edges the share is **bimodal**:
58% of edges at exactly 0, 35% at ≥99.9%, only ~7% anywhere between — an
edge is in town or it is not. `qa.v_network.urban_class` cuts in the valleys
(0 / 50% / 99%). 2,014.6 of 9,238.0 km run through fabric. The
planner's urban-exposure rule (`backend/chat/planner.py`) reads this column, never
`off_road_share`,
which is a highway-class heuristic that cannot tell a park path from an
alley.

**Every start carries its arrival class.** `source_map.place.start_class`
(`parking | station | bus_stop | urban_exit | settlement | campsite |
other`), derived in `curate/anchors.py::start_class` beside the other
verdicts and pure-tested. Rail reads `station` however it was proven — a
station POI or a rail GTFS stop — so a factory filter cannot answer
differently by door of proof. Live: 7,471 parking, 5,221 urban exits, 2,037
settlements, 53 stations, 13 campsites; `qa.v_start.arrival_class` styles it.

**A weld must stay on its own level.** The gap repairs weld on 2 m geodesic
proximity, and a bridge deck passes within 2 m horizontally of the road
beneath it. `topology/levels.py` (layer + bridge + tunnel, OSM defaults)
guards every weld: ends at different levels are **refused** and stay in the
finding queue as the grade separations they are; the finding notes now carry
each side's level so the refusal is legible in QGIS. This is the noding
rule ("never join a 2D crossing") applied to the repair pass, which had
been the one place it did not hold.

**The 2 m tolerance holds on Bergamo's own evidence.** The near-miss
measurement is region-scopeable now (`topology.qa --measure --region
Bergamo`, via `vertex_degree.regions`, aggregated from incident edges).
Measured 2026-08-25 on the repaired network: Bergamo 57 of 8,985 loose ends
within 2 m (0.6%), Lecco 31 of 6,190 (0.5%), both distributions rising
smoothly through 5 and 10 m with no cliff below 2 m — the same shape the
two-province histogram had. Retained; re-measure after any change to the
network, as ever.

## The parametric factory (2026-08-25; retired in R7 — the three shapes live on in `vaivia_routes.draw`, and the flags below were `generate.py`'s)

Three shapes now, all over our own edges, all directed:

- **`loop`** — the via-ring construction, unchanged.
- **`destination`** — out to a ranked interesting place, home by an
  alternative line where the ground allows (the out leg ×3-penalised on
  return). `retrace_share` reports what the valley permitted.
- **`out_and_back`** — STRICT: home on exactly the outbound edges, built by
  reversing the outbound steps (`assemble.strict_return`), never by a second
  routing that happens to agree. On the repeat-visit measure a perfect
  out-and-back reads retrace 0.5 — every metre out is walked again coming
  home — and for this shape that is a statement, not a measurement. Product
  bands enforced at persistence: one way 2–20 km, total
  4–40 km. The outbound leg routes over the two-way subset, because on a
  directed graph the reverse of a oneway step is not a way home.

**The legs run `directed := true` over `catalogue.v_edges_foot/bike`** —
oneway, `oneway:bicycle` and implied roundabout oneway honoured; the
penalty inflates both directions' costs but never resurrects a `-1`.

**The parameter surface** (all null-idiom — an unstated filter filters
nothing; every drop is counted and reported, because a drop is a coverage
fact): `--start-class`, `--car-free-only`, `--region`, `--max-sac-exigent`
(the EXIGENT grade, never the character label), `--max-ascent`,
`--max-retrace`, `--max-urban-share`.

**The urban rule, measured**: `urban_share` = walked metres inside
residential fabric over total (reversal-invariant; one unmeasured edge
makes it unknown, never smaller). Over the 228-route corpus: median 0.29,
p95 0.66, then a thin tail to 0.92 of unnamed town walks. The default cap
is **0.8** — "more than four fifths of the walk inside fabric is a town
walk, not an outing" — pruning that tail and nothing else, with rejects
printed per reason. sql/v2/0008 carries the measurement beside the column.


## Parco validated catalogue

`catalogue.build` adds the reviewed source/start/network and route-version/release stages without changing the pack exporter. Polygon normalization records findings and before/after fixes. Native DTM nodata remains unknown. Geometry IDs exclude sampling points and run IDs; content hashes include metrics, source/evidence and character/time configuration. Only exact current reviews can approve; known hard failures cannot be waived. See [catalogue operation](../../docs/parco-dei-colli.md).

Catalogue surface proportions are measured from original segment lengths with
`math.fsum`, before card rounding. Display shares rounded to four decimals may
sum to 0.9999 and cannot prove a hard surface cap. Unknown surfaces remain in the
possible-asphalt upper bound; do not normalize rounded shares or add a cap margin.

Offline generation and reassessment use transaction-local custom query plans so
PostGIS folds the bound route geometry once for nearby-POI predicates. Routing
costs, buffer membership and exact ordered core crossings are cached only in
connection-local temporary tables. Costs retain the original multiplication order
and prohibited directions remain negative. Repeated recipes reuse measurements
only while the reviewed network and segment-evidence fingerprint remain current.
These caches change neither candidate parameters nor eligibility rules.

Review coverage reads compact current-assessment counts. Candidate listing filters
and pages stable route IDs before loading geometry, segment snapshots and rule
evidence; a default page contains at most 20 routes. All selection values remain
bound parameters, and review decisions still bind the exact version/hash.


Countryside context is an immutable derived release keyed by the approved network,
pinned layer/source fingerprint and classification definition. It never rewrites
network geometry or the original review. Subdivide large land-cover polygons
before spatial joins. Project clipped pieces to ordered source-line intervals,
union those intervals and partition green/street/unknown lengths in one dimension;
subtracting near-coincident clipped lines with floating-point coordinates can
otherwise count the same metres twice. Ambiguous closed/self-crossing projections
remain unknown. Green plus known street plus unknown cannot exceed source length.
Unknown context does not become zero exposure or positive green evidence.

Family costs guide search with the configured child pace, while complete-route
section times remain authoritative. Loops are searched before highlighted
out-and-backs; raw diagnostic failures do not become promising matches. Partial
pilot persistence must use `complete_build=False`. A rejection is carried as a
negative review status across versions of the same route/character without adding
or rewriting any human review event. Pending result queues exclude rejected and
withdrawn assessments. Current-preset search diagnostics belong in build counts,
not the hashed feasibility input report, so a completed search cannot invalidate
its own prior approval.
