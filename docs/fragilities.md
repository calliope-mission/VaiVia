# Fragilities & Mitigations

Known failure modes and the rule each one taught. Each entry: what broke or can break, and what came out of it. Numbers are stable because code cites them; closed entries are kept short.

---

## 1. The Geometry Matching Problem

> Applies to the synthetic `(:Trail)` fixture only; no Trailforks data is used (#4).

**The issue:** Trailforks and OSM represent the same physical trail using different coordinate sets. GPS drift between the two sources is typically 5–30 metres but can exceed 100 metres in dense forest or steep canyon terrain where satellite signal is weak.

**What breaks if you ignore it:** Attempting to merge nodes by coordinate equality will result in near-zero matches. Attempting to merge by exact geometry overlap will produce incorrect links and phantom duplicate nodes.

**Our mitigation:** Spatial proximity matching with a configurable threshold (default: 20 m). The ordered `[:COMPOSED_OF {seq, match_confidence}]` relationship records the association without claiming the nodes are identical. The threshold is exposed as `SPATIAL_MATCH_THRESHOLD_M` in `.env` so operators can tune it per region.

**Residual risk:** At 20 m, parallel trails (e.g., a hiking path and a bike trail 15 m apart) may be incorrectly linked. Mitigation: combine proximity with `highway_type` and `surface` compatibility checks before creating `[:COMPOSED_OF]`; `match_confidence` records how strong each match was.

---

## 2. OSM Segment Fragmentation

> Closed with the Trailforks layer. **The rule that stays:** OSM segments carry no trail
> name; never filter a trail by name on `(:Segment)`. Route names come from relations in
> the pipeline (`source_map.edge_route`).

---

## 3. Neo4j Routing Performance

> Closed: no route is walked in Neo4j any more (`docs/route-design.md`). **The rule that
> stays:** every traversal is bounded (`*..100` is blocked by the guard tests in
> `tests/test_query_loader.py`), and anything heavier than a lookup belongs to the pack
> planner.

---

## 4. Trailforks Access Is Licensing-Blocked, Not Just Rate-Limited

**The issue:** Trailforks data cannot be used at all without an approved API key and, because VaiVia is commercial and AI-driven, prior written consent from Outside. Their Data Use Policy allows access only via the API; the Outside Terms of Use restrict the Services to personal, noncommercial use and separately name "development of any software program" and AI use as requiring written consent. Rate limits are a real but *secondary* concern — they only start to matter after the licensing question is answered. See `docs/licensing.md` for the quoted terms and the options.

**Current state (verified 2026-10-20):** nothing has ever been fetched from Trailforks. `ingestion/trailforks_ingest.py::fetch_live()` raises `NotImplementedError`, there is no Trailforks HTTP client, and `fixtures/trailforks_cache/` does not exist. `fixtures/trailforks_mock.json` is synthetic — hand-authored prose over geometry traced from ingested OSM ways — so it carries no Trailforks content.

**Our mitigation:** `--mock` is the only working path and must stay that way until licensing is resolved. Note that the Outside ToU also prohibits automated collection, so scraping is not a fallback.

**Not yet built** (deliberately, pending that decision): rate-limit backoff, bbox-chunked region ingestion, and the response cache. Earlier revisions of this document described all three as existing mitigations; they do not exist.

---

## 5. OSM Data Staleness

**The issue:** OSM is community-edited and changes continuously. A trail that was open last month may be rerouted or closed this month.

**Our mitigation:**

- The ingestion pipeline is designed to be re-run incrementally. Re-running `osm_ingest.py` will `MERGE` on `osm_way_id`, updating changed properties without duplicating nodes.
- No scheduled re-ingestion and no removal of deleted OSM ways; not planned. The pipeline reloads its extract into PostGIS, and the pack is re-exported from it.

---

## 6. Elevation Data Gap

**The issue:** OSM segments contain elevation data (`ele` tag) inconsistently. Many segments have no elevation at all.

**What breaks:** `elevation_gain_m`/`elevation_loss_m` on `[:CONNECTS_TO]` are null.

**Our mitigation:** the pipeline samples the Copernicus GLO-30 terrain model into PostGIS and the pack (`pipeline/docs/metadata-rules.md`, "Elevation"). Routes and cards use that. The Neo4j edges stay null; nothing reads them.

---

## 7. Vector Index Cold Start

**The issue:** Semantic search requires that `Trail.description_embedding` is populated for all `(:Trail)` nodes. On a fresh ingestion, embeddings are absent.

**Our mitigation:** Embedding generation is a separate job (`scripts/embed_trails.py`). The API degrades — semantic search endpoints return a `503` with a clear message when the vector index is not yet populated, rather than returning empty or incorrect results.

---

## 8. Over-Constrained Filters From Unstated Preferences

**The issue:** Strict structured outputs require every intent field to be present, which pressures the model into inventing a value where the user implied none. `activity` is the sharp edge: the search template treats `mixed` trails as matching *any* activity (`$activity IS NULL OR t.activity = $activity OR t.activity = 'mixed'`), so a `mixed` **filter** is strictly narrower than null — it matches only trails tagged both, while null matches those and everything else. A model reaching for `mixed` to mean "no preference" therefore gets *fewer* results than no filter at all, often zero. Found by the golden eval: "stroller friendly path open year round" returned nothing, and "chestnut forest and gravel by the water" excluded the one trail whose description names chestnut forest, because an unstated activity had been guessed as `hike`.

**Our mitigation:** Two layers. The plan prompt states when to leave `activity` null and that `mixed` is not a stand-in for an unstated activity. Independently, `chat/composer.py::sanitize()` maps `activity="mixed"` to `None` in Python, alongside the existing scrub of vacuous `0` bounds — the boundary must not depend on model compliance. A genuine "suitable for both" ask searches slightly wider as a result, which degrades gracefully where the alternative returned nothing. The same failure shape should be suspected for any future enum filter whose "both/either" value is not a wildcard in the template.

---

## 9. The Routing Network Is Fragmented (ingestion excludes roads)

**The issue:** The Overpass ingestion query matches only `highway~path|track|cycleway|footway|bridleway`. Real trail networks connect *through* roads — a path ends at a lane, you walk 200 m, the next path starts. Without those ways the graph shatters into islands.

Measured on Lecco, 2026-08-17 (`scripts/check_graph_connectivity.py`):

- 15,438 intersections in **1,627 connected components**
- Largest component holds **31.7%** of the network
- The Lecco waterfront — where the frontend map opens — sits on an island of **14 intersections**
- Ingested: 11,292 ways. Excluded by the filter: **11,326 ways** (`service` 4,097, `residential` 2,839, `unclassified` 2,112, `steps` 639, `secondary` 617, `tertiary` 597, `pedestrian` 344). Roughly half the network is missing, and it is the connective half.

**Why it went unnoticed:** point-to-point routing was verified on a POI pair that happened to share a component (a 223 m route), and every trail in the mock fixture was *built* by tracing existing ways, so it was connected by construction. Nothing exercised two arbitrary points.

**Consequences:** routing between arbitrary points usually fails; loop construction fails almost entirely (0/10 loops from the Lecco waterfront, 3/10 from inside the largest component, all about 50% retraced). A user reading "no route found" is being told their request was unreasonable when the truth is the graph is missing its middle.

**FIXED 2026-08-17.** `WALKABLE_HIGHWAYS` in `ingestion/overpass_client.py` now also ingests `steps|pedestrian|living_street|residential|unclassified|service|tertiary|secondary`, anchored so `service` cannot match `services` nor `secondary` match `secondary_link`. `motorway|trunk|primary` stay excluded — routing a walker onto those is wrong and often illegal. Re-ingesting Lecco:

| | before | after |
|---|---|---|
| Routing edges | 31,676 | 71,593 |
| Connected components | 1,627 | **171** |
| Largest component | 31.7% | **98.1%** |
| Loops routed (10 km, from the waterfront) | 0/10 | **10/10** |
| Retraced fraction of best loop | n/a (none) | **9.3%** |

Trail-to-segment matching is unaffected: `COMPATIBLE_HIGHWAYS` in `spatial_match.py` still refuses to compose a `(:Trail)` out of residential streets.

---

## 10. Routing Optimises For Distance, So It Prefers Roads

> Closed by R7: nothing routes on `cost_m` now; the pack's cost columns carry the
> calibration (`docs/route-design.md`).

Distance-weighted routing returned loops about 83% asphalt, because roads are
straighter. Weighting by `cost_m = distance_m × highway penalty × surface penalty`
(`core/comfort.py`) raised the off-road share of 10 km loops from about 17% to 61%.
**The rule that stays:** a penalised cost is in no real unit. Every distance shown to a
user is summed from true lengths, never from a cost.

---

## 11. Re-segmentation Orphans CONNECTS_TO Edges

**The issue:** Segment ids are `{way_id}#{piece_num}`, and pieces are cut wherever a node is shared by two or more ways. Widening the ingestion filter (#9) changed those cut points, so a way previously stored as one edge `123#0` spanning A→C became `123#0` (A→B) plus `123#1` (B→C). `MERGE_CONNECTS_TO` matches on both endpoints *and* `osm_way_id`, so it created the new A→B edge rather than updating the old A→C one — which survived, unreferenced and never rewritten.

Re-ingesting both regions left **5,489 stale edges**. They were invisible until `cost_m` was added, because a stale edge looks exactly like a fresh one apart from the properties it never received. Given the projection coalesces a missing `cost_m` to a mid-range penalty, those stale *path* edges were being priced at 2.0 instead of 1.0 — biasing routing against precisely the trails the app exists to find.

**Cleaned, not fixed.** The stale edges were deleted (`cost_m IS NULL` identified them exactly) and connectivity was unchanged before and after — 171 components, 98.1% largest — confirming they were pure redundancy. But ingestion is supposed to be idempotent, and this makes it so only while the filter is stable. A proper fix removes a way's existing `CONNECTS_TO` edges before writing its new ones. Until then, **any change to the ingestion filter or the segmentation rule must be followed by deleting orphaned edges**, and the general lesson holds for any property added to `CONNECTS_TO`: regions not re-ingested keep NULL for it, and because region bboxes overlap, a re-ingested region's projection still picks up its neighbour's stale edges.

---

---

## 12. A Defaulted `highway` Tag Put Lake Shores In The Routing Graph

**The issue:** POIs are now fetched with `out geom` rather than `out center`,
because an area needs its outline (see `(:POI)` in `docs/architecture.md`).
With `out geom` a lake or car-park outline arrives as a way carrying **geometry and a
node list — exactly like a path**. `osm_extract.extract` told routing ways from
POIs by shape (`"geometry" in e`), so the outlines fell through into the
routing branch, where

    highway_type=tags.get("highway", "path")

silently called them paths. **1,673 lake and parking outlines entered the
routing graph as walkable ways**, and the router was free to send a walker
across open water.

No test caught it. Every unit test passed throughout, because none fed a POI
way and a routing way through `extract` together; there is now one that does.
It surfaced only because the boundary count came back as 12 where ~1,686 was
expected, and chasing that discrepancy found it.

**Our mitigation:** The two are now told apart by **tags, not shape** — a
routing way must have a `highway` tag, an area POI must not. The mirror-image
trap is worth naming: testing for the *absence* of a node list would have
excluded every POI way, which is exactly why only the 12 relations got
boundaries on the first attempt.

Cleanup was surgical rather than a wipe. Of 2,242 suspect segments, 2,237
claimed `"path"` from the 1,673 outlines and 5 claimed `"service"` from a
single way — a genuine parking aisle that is legitimately both a road and a
POI. Deleting all 2,242 would have removed real road; only the 2,237 were
deleted, and segments returned to 104,812.

**The lesson to keep:** `tags.get("highway", "path")` is a dangerous default.
Silently naming an untagged way a path is what turned a filter bug into
routable water instead of a loud failure at ingestion. The default is now gone:
a way with no `highway` tag is logged and skipped, so the line that decides
what a segment *is* can no longer invent it. A test pins that too.

## 13. RLS Policies Without Grants Read As Working, Because The Platform Was Granting For Us

**Risk:** The browser reads `conversations` and `messages` directly from
Supabase under the select-only policies in migration `0001`. That migration
enables RLS and writes one policy per table — and never grants `select` on any
of them. It worked against the hosted project because Supabase used to expose
entities created in `public` to `anon`, `authenticated` and `service_role`
automatically.

**That default is gone.** New projects revoke by default, and the CLI's
`auto_expose_new_tables` escape hatch is documented as removed on **2026-10-30**.
So a migration that has been verified live against one project would have failed
against the next one created — most likely the production project, on the day it
was created, with:

    42501  permission denied for table conversations

which reads like a policy bug and is not one. **A policy can only narrow a
privilege that already exists**; with no grant there is nothing for it to
narrow, and the two failure modes look nothing alike from the client: a missing
policy returns an empty list, a missing grant returns an error.

It surfaced on the first run of the local stack, where the new default is
already in force — which is the argument for developing against a real local
instance rather than a bypass. `GATEWAY_DEV_NO_AUTH` would never have found it,
because with auth off the browser never reads as `authenticated` at all.

**Our mitigation:** Migration `0002_data_api_grants.sql` grants `select` to
`anon` and `authenticated` explicitly, so the privilege no longer depends on a
platform default. `anon` is included deliberately: the policies are
`auth.uid() = user_id`, so an anonymous caller matches no row and reads zero of
them — the behaviour verified against the hosted project. Confidentiality is
RLS's job; the grant only decides whether the table is addressable. Writes are
unaffected — they go through the backend, which connects as the owner.

**The lesson to keep:** when a security control is verified live and passes,
check *which layer* actually granted the access it was narrowing. A platform
default that silently does half the work is indistinguishable from a migration
that does all of it, right up until the default changes.

## 14. A Prompt Rule Naming A Forbidden Source Is An Instruction To Use It

**Risk:** The answer prompt carried a linking rule from the Trailforks era:
*"When a trail has a `trailforks_url`, cite it as a markdown link on the trail's
name. Never link a trail that has no `trailforks_url`."* Catalogue routes carry
no such field, so by the rule's own terms none of them should have been linked.

The first live smoke against the pipeline catalogue (2026-08-21) produced this:

> The loop to [Corno dell'Arco](https://www.trailforks.com) is approximately
> 11.0 km with an ascent of 1,049 m…

Every one of the five routes, linked to a bare `trailforks.com`. The rule's
negative half did not hold; naming the domain was enough to make the model
reach for it. And the routes are OSM-derived and ODbL — sending a walker to a
commercial site we have no agreement with, over data that is not theirs, is a
misattribution as well as a dead link.

**Why it matters beyond the one domain:** an invented URL about a real mountain
is worse than no URL. It looks authoritative, it survives being screenshotted,
and nothing downstream checks it.

**Our mitigation:** two layers, and the code is the one that counts.
`chat/sanitize.py` strips links from the answer *stream* — markdown links keep
their label, bare URLs go — and the prompt rule now forbids links outright
instead of describing when to write one. Stripping mid-stream is the fiddly
part, because `[Name](url)` arrives token by token and no single chunk holds
the whole link: `strip_links_stream` holds back the tail that could still grow
into one and releases it as soon as it cannot, so the answer still streams.

**The lesson to keep:** this is the Cypher boundary's rule applied to prose. A
constraint that matters is enforced in Python, not requested in a prompt — and
a prompt that mentions a forbidden thing at all is a prompt that suggests it.

## 15. Read-Only Cypher On Community: What Actually Enforces It (measured 2026-08-21)

**Risk:** the LLM never writes Cypher (`docs/decisions.md`), but every read the
backend runs relies on these controls, so they have to actually hold. Neo4j
**5.26.29 Community** has no RBAC (`SHOW ROLES` → *"Unsupported administration command"*) and no per-procedure
`GRANT EXECUTE`, so "read-only" cannot be granted. It must be built, and each layer
was probed live rather than assumed.

**What holds (verified):**

- **Driver `RoutingControl.READ` is a real control.** A write under read routing is
  rejected with `Neo.ClientError.Statement.AccessMode` ("Writing in read access mode
  not allowed"). This is the load-bearing result.
- **Read mode also stops the APOC write-bypass.** `apoc.cypher.doIt` and
  `apoc.cypher.runWrite` are mode WRITE and execute an arbitrary Cypher *string*, which
  defeats any static "no CREATE/DELETE" check on the outer query. Under READ routing,
  `CALL apoc.cypher.doIt("CREATE (:X) RETURN 1", {})` is rejected with the same
  AccessMode error and **zero nodes land**. So read mode + the generated-query rule
  "ban `CALL` outright" are two independent layers over the same hole.

**What held only after it was actually sent (resolved 2026-08-21):**

- **A client-supplied transaction timeout now bites, and it took two corrections to
  get an honest measurement of it.** The first probe reported that
  `execute_query(..., timeout=2.0)` ran an expensive read unbounded, and concluded the
  server setting was the only control. Both halves of that probe were wrong.

  *The timeout was never sent.* `execute_query` merges its `**kwargs` into the Cypher
  **parameters**, so `timeout=2.0` arrived as an unused `$timeout` and no client timeout
  was applied at all. A real one travels inside the query object — `Query(text,
  timeout=...)` — which is what `Neo4jClient.run_read` builds now
  (`backend/graph/neo4j_client.py`, pinned in `tests/test_neo4j_client.py`).

  *And the expensive read was not expensive.* A three-way cartesian product over the
  84k intersections returns in 0.05 s with 595,608,748,359,353: the planner multiplies
  the counts rather than walking the rows. A timeout probe measures nothing against a
  query the database never runs.

  Re-run against half a billion non-optimisable iterations
  (`uv run python -m scripts.probe_read_timeout`), with the container's
  `db.transaction.timeout = 10s`:

  | read | client timeout | outcome |
  |---|---|---|
  | `RETURN 1` | 10 s | ok, 0.01 s |
  | 5e8 iterations with a predicate | **2 s** | **killed at 2.66 s**, `Neo.ClientError.Transaction.TransactionTimedOutClientConfiguration` |
  | the same | none | killed at 11.77 s by the server setting |

  So both layers work and the client hint is the tighter one — the error code names the
  client configuration as the cause. Two caveats to keep. The cap is **approximate**:
  the check runs at a transaction poll interval, so 2 s became 2.66 s and 10 s became
  11.77 s; treat it as "within a second or so", never as a deadline. And the server
  setting is still the one that cannot be forgotten, because it is what bounds a read
  whose caller passed no timeout — which is every read that does not go through
  `run_read`.

**The lesson to keep:** on Community, every "read-only" layer is something you build and
must test empirically — the write-rejection was real, the timeout was theatre until the
server setting backed it. Probe, do not assume, and pin the probe's result where the next
person will read it.

## 16. A GDS Projection Built From The App's Configured Bbox Analyses A Third Of The Graph

> Closed by R7 for routing. The rule stays for `scripts.check_graph_connectivity`, the
> one GDS caller left.

Every GDS algorithm runs over a projection built from a bbox. `settings.default_bbox`
is one Lecco-shaped rectangle that covered 31,514 of 84,137 intersections once Bergamo
was ingested. Four callers took it and silently analysed a third of the network:
nothing errored, the numbers were simply about less than anyone thought.

**The rule:** a projection bbox comes from the query or from the graph
(`graph/extent.py::projection_bbox`), never from `settings.default_bbox`, which is the
ingestion default and nothing else. When a value bounds an analysis, it has to come
from the thing being analysed.

## 17. A Point Index Cannot Serve `point.distance` Between Two Properties (measured 2026-08-27)

A (now deleted) trailhead script snapped anchors with
`point.distance(p.location, i.location) <= $snap_m`, and the plan for it was a
`NodeByLabelScan` over all 84,137 intersections **per anchor** — 167k dbHits
each — despite `inter_location` being a POINT index, ONLINE, on exactly that
property. The script had been "fixed" for this once already by cutting the work
into batches of 25 against the server's 10 s transaction timeout, sized to a
measured per-anchor cost. The graph then grew, the margin evaporated, and the
first batch died. Batching was treating the symptom of a plan that never used
the index at all.

The planner says why when asked for a hint:
`USING INDEX i:Intersection(location)` is rejected with *"the comparison cannot
be performed between two property values"*. A distance predicate is
index-servable only when the reference side is a literal, a parameter, or a
**bound variable** — `p.location` inline is a property access, not a bound
variable. The fix is one line before the subquery:

    WITH p, p.location AS anchor
    CALL (p, anchor) {
      MATCH (i:Intersection)
      WHERE point.distance(anchor, i.location) <= $snap_m
      ...

Same predicate, same results, `NodeIndexSeekByRange` at ~30 dbHits per anchor:
all 1,547 anchors snap in one 0.77 s transaction, and the batching apparatus
was deleted rather than retuned.

The trap has a twin that makes it easy to misdiagnose: `SCORE_ACCESS` in the
same script also compares two properties and its plan **does** seek the index —
the planner manages the rewrite in some shapes (an aggregate over the
neighbourhood) and not in others (`ORDER BY distance LIMIT 1`). So "it profiled
fine over there" proves nothing about the query here.

**The rule:** any spatial predicate that matters gets a `PROFILE` before it
ships, and the thing to look for is the seek — `NodeIndexSeekByRange` — not the
runtime. A label scan under a warm cache on today's graph is fast enough to
pass every test and die two regions later; the plan, unlike the timing, tells
you which one you wrote. When the plan scans, bind the reference point to a
variable first.

---

## 18. A Saved Route Outlives The Pack That Drew It, And Vertex Ids Do Not

**Risk:** a favourited route writes `(:Start {vertex_id})` into Neo4j
(`graph/save_route.cypher`, `save_route_start`). `vertex_id` is an index into
the PACK's vertex array, and pack vertex ids are not stable across rebuilds —
`docs/decisions.md` says route ids come from geometry, which is why a route **id** is derived
from geometry and never from a vertex. The `:Start` node is the one place a
raw vertex id was allowed to persist.

Nothing errors when the pack is rebuilt. The `:Start` node still exists, still
carries a `location` point and a name, and `MERGE` on `vertex_id` will happily
match it from the new pack — where that index now means a different junction,
possibly in a different valley. The saved route then reports a start it does
not have, and a second favourite drawn from the new pack merges INTO the stale
node and inherits its names and season flags.

**Why it has not bitten:** `location`, `names`, `car_free` and the season flags
are written `ON CREATE` only, so today the first pack to save a given
`vertex_id` wins and later packs silently agree with it. That is the bug, not
the protection.

**The rule:** the pack's `run_id` is part of a start's identity. A `:Start`
merged from pack A must not match one merged from pack B — either key the node
on `(run_id, vertex_id)`, or key it on the geometry the way routes already are.
Until that lands, a pack rebuild means the `:Start` nodes are stale and should
be dropped and re-derived from the saved documents, which carry the coordinates
rather than the index.

Related: the review bundle rule in `docs/decisions.md` exists for the same class of
problem — an artefact that lags its source is worse than none, because it looks
current.


## Catalogue release consistency

Catalogue mode must use the isolated PostGIS and Neo4j settings together. A changed, withdrawn or missing approved version returns unavailable instead of a false none or another version’s geometry. Unknown hard evidence blocks approval; surface unknowns count against explicit asphalt/paving limits. Live prompt validation currently needs a replacement for the expired local model key. See [catalogue operation](parco-dei-colli.md).
