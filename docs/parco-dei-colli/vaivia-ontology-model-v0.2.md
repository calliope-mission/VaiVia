# VaiVia graph ontology v0.2 — Parco dei Colli di Bergamo

2026-11-06 · proposal for review, not a final schema

v0.2 keeps the v0.1 schema: 14 node labels and 18 relationship types. It closes the six gaps from the review by adding:

- a search spec that states the meaning of a request;
- one shared eligibility filter;
- three-valued evaluation for missing data;
- itinerary positions, so order can be checked across legs;
- a single time source per release;
- walking access for parking.

The design was tested with 35 gold cases on hypothetical fixture data, and all pass. The tests ran on a Python reference evaluator. No Neo4j instance is reachable from this workspace, so the Cypher in this document has not been executed yet.

Q1–Q28 are the brief's question families; X1–X4 were added on 2026-11-06. Both lists are in Appendix A, and the character rules are in Appendix B.

## Changes from v0.1

| Gap | Change | Proven by |
| --- | --- | --- |
| Inconsistent eligibility (Q11/Q12 skipped availability; Q25 ignored the user's cap) | One mandatory prefix for every recommendation query. Strict matches and near-misses come from the same compiled query, so user caps apply to both. | G01, G03, G09 |
| Request meaning | A validated search spec: conditions with AND/OR/NOT, units, scope, requirement vs preference, origin and relaxability. | G09, G13, G24–G26 |
| Missing data | Every condition evaluates to pass, fail or unknown, and only pass matches. A surface limit is unknown when more than 20% of a leg is untagged. | G02, G19b, G21 |
| Order across legs | `VISITS.itin_pos_m` gives the position along the whole itinerary. "A before B" compares first visits. | G10, G11, G11b |
| Time consistency | Times are derived per release from frozen measures with one time model. Filters, cards, explanations and embeddings all read the same properties. | All find cases |
| Parking access | NEAR carries walking distance and verification; Parking carries access. A strict parking condition needs both. | G19, G19b, G19c |
| search_names | Contents defined for Municipality and Trail, including trail refs. | G29 |
| Cosine function | The review says it needs Neo4j ≥5.18. Activation now checks the function exists. | — |

## Scope

**Selection only.** In conversation, VaiVia only selects approved catalogue routes. New routes come from the offline pipeline: designed, checked automatically, reviewed by a human. This follows the brief: the LLM never creates or edits geometry, and the graph is never an online route builder.

An unmet request gets an honest no-match. It can also be logged as a coverage gap for the offline pipeline, outside the graph.

**Multiple demands (proposed D5; needs your confirmation).**

| The user says | Reading | Gold |
| --- | --- | --- |
| Several conditions in one request ("a playground and a fountain") | One search, conditions joined with AND | G09 |
| "or" between conditions ("a fountain or a playground") | One search with an OR group | G24 |
| "not", "avoid", "without" | One search with a NOT condition | G25 |
| "or" between activities or characters ("a family walk or a bike ride") | Alternatives: separate searches shown as separate groups | G26 |
| A later turn changes a condition ("absolutely 0%") | Refine the current spec. Same attribute and scope replaces; a new attribute adds. | G13 |
| A later turn changes only the start ("what about from Sorisole?") | Refine: keep the other conditions, replace the start | — |

**Defaults still assumed** (unconfirmed):

- **F1:** ±25% on target durations; caps ("within", "under", "back in") are hard upper limits.
- **F3:** never relax envelope rules, approval, territory, access or availability; "few" = 1–2 results.
- **F4:** the open/closed label is operator-set, per route, and feature-flagged.

## What lives where

| Layer | Holds | Never holds |
| --- | --- | --- |
| PostGIS (authoritative) | Network, ordered segments, geometry, elevation profiles, per-segment tags and evidence, review decisions, assessment history, all route versions | — |
| Neo4j (projection of the active release) | Released route versions, legs, frozen measures, release-derived times, current assessments and rule results, starts, POIs, trails, habitat classes, derived relationships, embeddings | Geometry, segments, network, history, unapproved routes |
| App session | The current search spec (conditions with origin and relaxation state), displayed lists per turn, referents, hidden routes, layers and focus, history stack, pinned release_id, user location | Anything written back as a geographic fact |

## Diagram

The structure is unchanged from v0.1. New properties are listed in the dictionaries below.

```mermaid
flowchart LR
  REL[Release]
  R[Route]
  RV[RouteVersion]
  L[Leg]
  CH[Character]
  A[Assessment]
  RR[RuleResult]
  SL[StartLabel]
  SP[StartPoint]
  M[Municipality]
  P["POI<br/>Peak, Viewpoint, FoodVenue, DrinkingWater,<br/>Toilets, Bench, Playground, Parking, TransitStop"]
  PA[POIAccess]
  T[Trail]
  H[Habitat]

  RV -->|VERSION_OF| R
  RV -->|CREATED_FOR| CH
  RV -->|HAS_ASSESSMENT| A
  A -->|FOR_CHARACTER| CH
  A -->|HAS_RULE_RESULT| RR
  RV -->|HAS_LEG| L
  RV -->|STARTS_AT| SP
  RV -->|TARGETS| P
  L -->|ENDS_AT| SP
  L -->|ENDS_AT| PA
  L -->|VISITS| P
  L -->|PASSES_NEAR| P
  RV -->|USES_TRAIL| T
  RV -->|CROSSES_HABITAT| H
  RV -->|OVERLAPS| RV
  SP -->|SERVES| SL
  SP -->|LOCATED_IN| M
  SP -->|NEAR| P
  P -->|HAS_ACCESS| PA
```

`Release` is a single metadata node (the active release); it has no edges.

## Request meaning: the search spec

Every request is turned into a search spec before any query runs. The spec is validated, then passed to either agent:

- The product-operation agent fills reviewed templates from it.
- The Cypher agent writes the query body after the guard's mandatory prefix.

Both agents get the same spec, schema and data. Utterance → spec can be scored separately from spec → routes, so a wrong answer shows which step failed.

Example: the spec after turn 2 of chain A (gold case G13).

```json
{
  "intent": "find",
  "character_id": "nature_to_restaurant",
  "start_label": "valverde",
  "conditions": [
    {"id": "cap", "attribute": "est_min", "pace": "adult", "scope": "outbound",
     "op": "<=", "value": 45, "unit": "min", "kind": "cap", "origin": "turn:1"},
    {"id": "asphalt", "attribute": "possible_asphalt_share", "scope": "every_leg",
     "op": "<=", "value": 0, "unit": "share", "origin": "turn:2"}
  ],
  "preference": null,
  "exclude_route_ids": [],
  "release_id": "<pinned>"
}
```

The rules:

- **Requirement vs preference.** `conditions` are requirements: all must pass. `preference` only orders results; options are `closest_time` (default), `easiest`, `most_woodland`, `least_road`.
- **Logic.** The top-level list is AND. Groups are written `{"any": […]}` and `{"not": {…}}`.
- **Units.** Values are normalised before validation: km → m, hours → min, % → share (0–1).
- **Time words.** "A 2-hour hike" is a target with the ±25% margin (D1). "Within", "under", "back in" are caps (F1 default).
- **Provenance.** Every condition has an `id`, an `origin` (a user turn, a character default or a product default) and `relaxable` (true by default).
- **Validation.** The validator rejects unknown attributes, missing units and suitability with no character behind it (stroller, dog, history), returning `unsupported` (G27).

Condition vocabulary:

| Attribute | Parameters | Reads | Scopes (default first) | Unknown when | Relaxable |
| --- | --- | --- | --- | --- | --- |
| est_min | pace (adult/child/bike), op (between, <=), kind (target/cap) | Leg.est_min_<pace>; whole = sum of legs | whole, outbound, return | No model for the pace (bike today) | Yes |
| distance_m | op <= | RouteVersion.distance_m | whole | Never | Yes |
| possible_asphalt_share | op <=, value 0–1 | Leg surface metres | every_leg, whole, outbound, return | Untagged share on a leg > 20% | Yes |
| paved_share | op <=, value 0–1 | Leg surface metres | every_leg, whole, outbound, return | Untagged share on a leg > 20% | Yes |
| visits_type | poi_type | Leg-VISITS->POI label | any_leg, outbound, return | Never: no mapped visit = fail, answered as "none mapped" | Yes |
| visits_poi | poi_id | Leg-VISITS->POI | any_leg | Never | No, when it is the named goal (G04) |
| visits_order | first, then (types or POI ids) | VISITS.itin_pos_m | Itinerary | Never: a missing visit = fail | Yes |
| uses_trail | ref | USES_TRAIL (shared_m ≥ min_shared_m) | whole | Never | Yes |
| start_parking | — | StartPoint-NEAR->Parking, access, walk | start | Access unknown, or walk not computed or not verified | Yes |
| max_sac, max_mtb (stricter than the character) | grade | Leg.sac_max, sac_unknown_m (MTB likewise) | every_leg | Unknown metres not resolved by a reviewer | No (safety) |

## Shared eligibility filters

Three profiles. A spec cannot remove a profile's filters.

| Profile | Used by | Mandatory filters |
| --- | --- | --- |
| RECOMMEND | find, refine, alternatives, "shorter but…" | `revoked = false`; availability open when the flag is on; StartPoint approved and SERVES the label (if a label is given); current Assessment for the character with `envelope_pass = true` |
| NEAR_MISS | The same compiled query as RECOMMEND | All RECOMMEND filters, plus every non-relaxed user condition |
| FACT | POI click, "does it end at…", "which starts by bus" | `revoked = false` only. Closed routes are included and labelled; no suitability claim |

Every recommendation query has the same shape. One compiled query returns strict matches and near-misses together, so both pass the same filters and the user's caps:

```cypher
// 1. Mandatory prefix (RECOMMEND), injected by the guard.
MATCH (rv:RouteVersion)-[:VERSION_OF]->(r:Route)
WHERE rv.revoked = false
  AND ($use_availability = false OR r.availability = 'open')
MATCH (rv)-[:STARTS_AT]->(sp:StartPoint {review_status: 'approved'})
WHERE $label_id IS NULL OR EXISTS { (sp)-[:SERVES]->(:StartLabel {label_id: $label_id}) }
MATCH (rv)-[:HAS_ASSESSMENT]->(a:Assessment {character_id: $character_id})
WHERE a.envelope_pass = true
WITH rv, sp, a

// 2. One status per spec condition, compiled from the spec (here: G13).
WITH rv, sp, a,
     CASE WHEN [(rv)-[:HAS_LEG]->(o:Leg {role: 'outbound'}) | o.est_min_adult][0] <= $cap_min
          THEN 'pass' ELSE 'fail' END AS s_cap,
     [(rv)-[:HAS_LEG]->(l:Leg) |
        CASE WHEN l.possible_asphalt_share > $asphalt_max THEN 'fail'
             WHEN l.untagged_surface_share > $max_untagged THEN 'unknown'
             ELSE 'pass' END] AS asphalt_per_leg
WITH rv, sp, a, s_cap,
     CASE WHEN 'fail' IN asphalt_per_leg THEN 'fail'
          WHEN 'unknown' IN asphalt_per_leg THEN 'unknown'
          ELSE 'pass' END AS s_asphalt

// 3. Differences = character rules not passed + spec conditions not passed.
WITH rv, sp,
     [(a)-[:HAS_RULE_RESULT]->(x:RuleResult) WHERE x.status <> 'pass' |
        {id: x.rule_id, status: x.status, relaxable: x.kind = 'shape' AND x.status = 'fail'}]
     + [d IN [{id: 'cap', status: s_cap, relaxable: true},
              {id: 'asphalt', status: s_asphalt, relaxable: true}] WHERE d.status <> 'pass'] AS diffs
WHERE size(diffs) = 0 OR (size(diffs) = 1 AND diffs[0].relaxable)
RETURN rv.route_version_id AS route,
       CASE size(diffs) WHEN 0 THEN 'strict' ELSE 'near_miss' END AS match_kind,
       diffs, sp.start_id AS start
```

**Guard rule.** A query from the Cypher agent must start with the prefix exactly, after whitespace normalisation, and must be read-only. Product templates embed the same prefix.

**Outcomes** (the app decides from the rows):

| Outcome | When | What the user sees |
| --- | --- | --- |
| ok | ≥3 strict | Up to 3 cards, pairwise overlap ≤ θ |
| few | 1–2 strict | The cards, plus an offer to relax, naming the near-misses |
| relaxed | 0 strict, ≥1 near-miss | Near-misses labelled as relaxed, each with its one difference, stated before the cards. The session keeps the user's original condition (F3). |
| no_match | Nothing | An honest reason from the blocking rules, e.g. "no bike time model yet" (G21) |
| start_awaiting_review | No approved start serves the label | "The Alzano start is awaiting review" (G17), never "no routes" |
| unknown_start | Label not in the catalogue | Outside the park's starts (G28) |
| unsupported | No character covers the suitability asked for | No suitability claim (G27) |
| ranking_unavailable | Vector index not ONLINE | Structured results with an explicit note, never "no match" |

A near-miss has exactly one difference, and that difference must be relaxable. An unknown on a character rule is never relaxable, because unknown is not compatible (brief). An unknown on a user condition can be offered, with disclosure ("surface unknown on 90%", G02).

## Missing data: three-valued evaluation

Each rule and condition evaluates to pass, fail or unknown, and only pass matches. OR, AND and NOT follow three-valued logic: NOT unknown stays unknown.

| Fact | Fail when | Unknown when |
| --- | --- | --- |
| Surface limits | Known asphalt (or paving) share on a leg exceeds the limit | No fail, but more than 20% of that leg is untagged |
| SAC / MTB grade, bike legality, exposure | A known value breaks the limit | Any unknown metres not resolved by a reviewer (D2) |
| Time | Outside the window | No model for that pace (bike today, so bike_1h cannot pass: G21) |
| POI visits, trail use | No mapped visit or shared length | Never; the answer says "none mapped" |
| Parking at the start | Private or customers-only access, or a verified walk > 300 m | Access untagged, or walk not computed or not verified |

**This amends D3 and needs your confirmation.** Untagged metres still never count as asphalt. But a fully untagged leg can no longer show "0% asphalt": the limit is unknown, not a match. The options:

| Option | Rule | Effect |
| --- | --- | --- |
| A | The brief's original rule: untagged counts as possible asphalt | Strictest; "0%" will rarely match until reviewers resolve surfaces |
| B (recommended) | D3 plus a coverage floor: unknown when untagged > 20% of a leg | Honest about missing data; the 20% needs calibration on real coverage |
| C | D3 as decided, with disclosure only | The review's gap: a fully untagged route "proves" 0% |

## Order along the itinerary

`VISITS.itin_pos_m` is the position along the whole itinerary: the distance of earlier legs (in `Leg.seq` order) plus `pos_m`. It is equivalent to comparing `Leg.seq` first, then `pos_m`. It is derived at each release from frozen leg distances.

"A before B" means the first visit to an A comes before the first visit to a B. The request also needs both visits, as separate conditions, so a route with neither A nor B counts as missing three things, not one (G10). G11 checks a fountain on the outbound leg before a playground on the return leg, which a same-leg check misses.

```cypher
CALL {
  WITH rv
  OPTIONAL MATCH (rv)-[:HAS_LEG]->(:Leg)-[v:VISITS]->(:Playground)
  RETURN min(v.itin_pos_m) AS first_a
}
CALL {
  WITH rv
  OPTIONAL MATCH (rv)-[:HAS_LEG]->(:Leg)-[v:VISITS]->(:Viewpoint)
  RETURN min(v.itin_pos_m) AS first_b
}
WITH rv, sp, a, CASE WHEN first_a < first_b THEN 'pass' ELSE 'fail' END AS s_order
```

A null comparison falls through to `'fail'`, so a missing visit fails the order condition.

## Times: one model per release

- **Frozen per version:** distance, ascent, descent, altitudes, surface metres, difficulty metres, gradients.
- **Derived per release:** `est_min_adult`, `est_min_child` and `est_min_bike` on each Leg, computed with `Release.time_model_version`. Each leg is rounded half-up to whole minutes; the whole-itinerary time is the sum of its legs. `est_min_bike` stays null until a bicycle model exists.
- **One source.** Filters, ranking, cards, explanations and `search_text` all read these Leg properties. `Assessment.est_min` is a copy for explanations; activation fails if it differs from the matching Leg value.
- **Model change.** A new time model means a new release: recompute times, re-run assessments, regenerate `search_text`, which changes its hash and triggers re-embedding.

## Parking and other start facilities

- **NEAR** (StartPoint → POI) carries straight_m, walk_network_m (null = not computed) and walk_path_verified.
- **Parking** carries access (yes, permissive, customers, private, or null for untagged) and fee.
- **Strict "parking at the start" passes** when some mapped parking has access yes or permissive and a verified walk ≤ 300 m. The 300 m is proposed.
- **Fact answers** still give straight-line proximity, disclosed as such: "mapped parking 90 m away; access and walking route not verified" (G19b).
- **TransitStop** uses the same walk fields and never claims service or timetables (G20).

## search_names

`search_names` is one `|`-separated string per node, generated at sync. The full-text index folds accents.

| Label | Contents | Example |
| --- | --- | --- |
| StartLabel | Display name, spelling variants | `Città Alta\|Citta Alta` |
| Municipality | Official name, common short form | `Alzano Lombardo\|Alzano` |
| Trail | Ref, "sentiero <ref>", "trail <ref>", "path <ref>", official name if any | `533\|sentiero 533\|trail 533\|path 533` |
| POI | OSM name, alt_name, name:it | `Canto Alto` |

Aliases never cross places: Ranica gets no "Alzano". "Alzano" resolves to the municipality and the start label (G29). The label's pending or approved start then explains the Ranica access (G17).

```cypher
CREATE FULLTEXT INDEX place_names IF NOT EXISTS
FOR (n:StartLabel|Municipality|Trail|POI) ON EACH [n.search_names]
OPTIONS {indexConfig: {`fulltext.analyzer`: 'standard-folding'}}
```

Confirm the analyzer name with `CALL db.index.fulltext.listAvailableAnalyzers()` before creating the index. The reference evaluator matches folded aliases exactly; Neo4j's full-text search is token-based, so G29 should be re-run there.

## Node dictionary

| Label | Key | Cardinality / invariant | Main properties | Serves |
| --- | --- | --- | --- | --- |
| Release | release_id | Exactly 1 (the active release) | published_at, time_model_version, input snapshot versions, embedding_version, embedding_index, route_version_count | Pinning, time source, index readiness |
| Route | route_id (opaque, stable, never reused) | 1 per released route | creation_character_id, availability (open/closed), availability_set_by, availability_set_at, availability_note | X4 |
| RouteVersion | `route_id@version` | Exactly 1 per Route in the graph; content immutable | version, content_hash, approved_at, revoked, shape, rollups (see Measures), evidence_doc_id, input snapshot versions, search and embedding fields | All find, compare, explain |
| Leg | `route_version_id:role` | 1 (whole) or 2 (outbound, return) | role, seq, measures, release-derived times | Q8, Q9, Q12, X2, D4 |
| Character | character_id | 4 today | name, active, active_rule_pack_version, pace, time_scope, time_band_lo_min, time_band_hi_min | Q16, Q17 |
| Assessment | hash(version, character, rule pack, pace, scope, time model) | ≤1 per (RouteVersion, Character); only current ones projected | character_id, rule_pack_version, time_model_version, pace, leg_scope, est_min (copy), result, envelope_pass, assessed_at | Q16, Q17, Q25, all find |
| RuleResult | `assessment_id:rule_id` | 1..n per Assessment | rule_id, kind (envelope/shape), leg_scope, status, measured_num, measured_text, limit_num, limit_text, unit, evidence_source | Q16, Q22, Q25 |
| StartLabel | label_id | 12 today | name, search_names, status (active/awaiting_start) | Baseline, Q19 |
| StartPoint | start_id | ≥0 per label | name, location, elevation_m, review_status (approved/pending), requested_for (label ids, pending only), requested_description, source | Q18–Q20, X1 |
| Municipality | ISTAT code | As needed | name, search_names, source, source_date | Q19 |
| POI (+ sublabels) | `source:type/id` | One per source object; several sublabels allowed | name, search_names, location, source, source_date. Peak: ele_m, ele_source. FoodVenue: opening_hours_text, opening_hours_source_date, cuisine. Parking: access, fee | Q6–Q13, Q20, Q21, Q26, X1–X3 |
| POIAccess | access_id | 0..n per POI | location, kind, evidence, verified | Q9, Q13 |
| Trail | regional dataset id | As in source | ref, network, name, search_names, source, source_date | Q15 |
| Habitat | one per class | One per land-cover or forest class | class, group, source, source_date | Q4, Q14 |

## Relationship dictionary

| Type | From → To | Cardinality | Properties | Meaning | Serves |
| --- | --- | --- | --- | --- | --- |
| VERSION_OF | RouteVersion → Route | Exactly 1 each way | — | Released content of a stable route | X4 |
| CREATED_FOR | RouteVersion → Character | Exactly 1 | spec_version | Why it was generated | Q17 |
| HAS_ASSESSMENT | RouteVersion → Assessment | ≤1 per character | — | Current compatibility | Q16 |
| FOR_CHARACTER | Assessment → Character | Exactly 1 | — | Which character was tested | Q16 |
| HAS_RULE_RESULT | Assessment → RuleResult | 1..n | — | Per-rule outcome | Q22, Q25 |
| HAS_LEG | RouteVersion → Leg | 1..2 | — | Ordered parts | Q8, D4 |
| STARTS_AT | RouteVersion → StartPoint | Exactly 1 | — | Where the itinerary begins | Baseline |
| ENDS_AT | Leg → StartPoint or POIAccess | Exactly 1 per leg | network_to_target_m | Where a leg ends | Q9 |
| TARGETS | RouteVersion → POI | 0..1 (1 for summit_2h, nature_to_restaurant) | — | Design goal, not an endpoint | Q6, Q7, Q23 |
| VISITS | Leg → POI | 0..n, one per pass | pos_m, itin_pos_m, pass_no, approach, spur_m, evidence | Reached on the leg | Q11, Q12, Q21, X2 |
| PASSES_NEAR | Leg → POI | 0..1 per pair; never with VISITS on that pair | pos_m, straight_m, detour_network_m (null = not computed), access_verified | Close, not reached | Q13, Q21 |
| USES_TRAIL | RouteVersion → Trail | Only when shared_m ≥ min_shared_m | shared_m, share | Follows an official trail | Q15 |
| CROSSES_HABITAT | RouteVersion → Habitat | Shares plus unknown sum to 1 | length_m, share | Land cover along the route | Q4, Q14 |
| OVERLAPS | RouteVersion → RouteVersion | Once per pair | shared_m, share_a, share_b | Shared path | Distinct cards, Q24 |
| SERVES | StartPoint → StartLabel | 1..n per active label | kind (inside/cross_boundary), note, reviewed_at | Reviewed service of a label | Baseline, Q19 |
| LOCATED_IN | StartPoint → Municipality | Exactly 1 | — | Containment | Q19 |
| NEAR | StartPoint → POI | 0..n within r_start | straight_m, walk_network_m, walk_path_verified | A mapped facility near a start | Q20, X1 |
| HAS_ACCESS | POI → POIAccess | 0..n | — | Entrance or access point | Q9, Q13 |

## Measures

Measures live on Leg; RouteVersion holds whole-itinerary rollups.

| Property | Unit / values | Rollup | Lifecycle | Unknown |
| --- | --- | --- | --- | --- |
| distance_m | m | Sum | Frozen | — |
| ascent_m, descent_m | m | Sum | Frozen | — |
| min_alt_m, max_alt_m | m | Min / max | Frozen | — |
| est_min_adult, est_min_child | min, rounded half-up per leg | Sum of legs | Per release (time model) | — |
| est_min_bike | min | Sum | Per release | Null until a bike model exists |
| surf_asphalt_m, surf_paved_other_m, surf_paved_generic_m, surf_gravel_m, surf_natural_m, surf_untagged_m | m; the six sum to distance_m | Sum | Frozen | surf_untagged_m |
| possible_asphalt_share | (asphalt + paved_generic) / distance | Recompute | Frozen | Untagged excluded (D3) |
| paved_share | (asphalt + paved_other + paved_generic) / distance | Recompute | Frozen | Untagged excluded (D3) |
| untagged_surface_share | untagged / distance | Recompute | Frozen | Drives the coverage floor |
| sac_max, sac_unknown_m, sac_reviewed_m | T1–T6; m | Max; sum | Frozen | Null if nothing tagged |
| mtb_max, mtb_unknown_m | 0–6; m | Max; sum | Frozen | — |
| bike_legal_m, bike_not_legal_m, bike_access_unknown_m | m | Sum | Frozen | — |
| exposure | none / present / unknown | Worst | Frozen | unknown |
| max_gradient_pct, max_descent_pct | % over a 100 m window | Max | Frozen | — |
| steepest_from_m, steepest_to_m | m along leg / itinerary | Of the steepest window | Frozen | — |
| motor_road_m, road_adjacent_m | m | Sum | Frozen | — |

Null means not computed or not applicable; `_unknown_m` means computed but data absent. Unknown is never stored as 0.

## Identity, versions, approval, revocation

- **Identity.** route_id is opaque, stable and never reused.
- **Versions.** version increments on any change to segments, legs, start, target or venue access. content_hash covers those plus the attribute snapshot used at review.
- **Rebuilt each release** from its input snapshots: VISITS (including itin_pos_m), PASSES_NEAR, NEAR, USES_TRAIL, CROSSES_HABITAT, OVERLAPS, and all times.
- **Approval.** Only approved versions are projected; compatibility never approves.
- **Revocation.** Urgent revocation sets `revoked = true` at once; the version is removed at the next release.
- **Closed vs revoked.** Closed (X4) is temporary and on Route; revoked withdraws one version.
- **Assessments.** Only current assessments are projected; history stays in PostGIS.
- **Invalidation triggers:** a new rule pack, a time-model change, a new version, a reviewer-evidence change, or an input change that affects a rule.

## Sync and release contract

1. PostGIS exports a release document.
2. MERGE by keys. Abort if a RouteVersion key exists with a different content_hash.
3. Recompute times with the release's time model. Replace assessments, rule results and rebuilt relationships.
4. Remove what the release no longer contains.
5. Regenerate embeddings where search_text_hash or embedding_version changed.
6. Run the invariant and readiness checks; activate only if all pass.
7. Re-running the same document changes nothing.

Atomic switch: a second database and alias swap where the edition allows; otherwise a short read freeze reported as "catalogue updating".

Invariants checked before activation (new ones marked v0.2):

- Each RouteVersion has exactly 1 VERSION_OF, STARTS_AT and CREATED_FOR, and 1–2 HAS_LEG. Leg distances and surface metres sum correctly.
- STARTS_AT points to an approved StartPoint that SERVES ≥1 label.
- No (Leg, POI) pair has both VISITS and PASSES_NEAR.
- outbound_return: the outbound leg ENDS_AT a verified POIAccess ≤ 50 m from the TARGETS venue.
- summit_2h creations TARGET a Peak the version VISITS.
- ≤1 Assessment per (RouteVersion, Character).
- **v0.2:** `Assessment.est_min` equals the Leg time for its pace and scope under `Release.time_model_version`.
- **v0.2:** `itin_pos_m` = earlier legs' distance + `pos_m`.
- **v0.2:** `SHOW FUNCTIONS YIELD name WHERE name = 'vector.similarity.cosine'` returns a row. The review says this needs Neo4j ≥5.18; I could not confirm the version in the Cypher Manual pages I opened.
- Every RouteVersion has an embedding of the release's embedding_version, with matching dimensions, and the index is ONLINE.

## Semantic search

Unchanged from v0.1 except as noted.

- **Vectors only on RouteVersion.** Fields: search_text, search_text_version, search_text_hash, `embedding_v1`, embedding_model, embedding_dimensions, embedding_version, embedded_at.
- **search_text** is generated from approved facts only, using the release-derived times. It excludes suitability, opening hours, availability, and adjectives no rule backs.
- **One vector index per embedding version.** `Release.embedding_index` names the one to use, so vectors are never mixed.
- **Ranking runs only inside the eligible set** from the compiled query above. The default is exact cosine; ANN uses bounded over-fetch with an exact fallback, and filtered recall is measured against exact on the gold queries.
- **Similarity only orders.** An index that is not ONLINE returns `ranking_unavailable`, never "no match".

```cypher
CREATE VECTOR INDEX rv_emb_v1 IF NOT EXISTS
FOR (rv:RouteVersion) ON rv.embedding_v1
OPTIONS {indexConfig: {`vector.dimensions`: $dims, `vector.similarity_function`: 'cosine'}}
```

## Fact queries (FACT profile)

**POI click, visits vs passes near (Q21).** Closed routes are listed and labelled; revoked versions never appear.

```cypher
MATCH (p:POI {poi_id: $poi_id})
CALL {
  WITH p
  MATCH (p)<-[:VISITS]-(:Leg)<-[:HAS_LEG]-(rv:RouteVersion)-[:VERSION_OF]->(r:Route)
  WHERE rv.revoked = false
  RETURN collect(DISTINCT {route: rv.route_version_id, availability: r.availability}) AS visiting
}
CALL {
  WITH p, visiting
  MATCH (p)<-[n:PASSES_NEAR]-(:Leg)<-[:HAS_LEG]-(rv:RouteVersion)
  WHERE rv.revoked = false AND NOT rv.route_version_id IN [v IN visiting | v.route]
  RETURN collect(DISTINCT {route: rv.route_version_id, straight_m: n.straight_m}) AS passing_near
}
RETURN visiting, passing_near
```

**Ends at the venue or passes near it (Q9).**

```cypher
MATCH (rv:RouteVersion {route_version_id: $rv_id})-[:HAS_LEG]->(out:Leg {role: 'outbound'})
WHERE rv.revoked = false
MATCH (v:POI {poi_id: $venue_id})
OPTIONAL MATCH (out)-[e:ENDS_AT]->(:POIAccess)<-[:HAS_ACCESS]-(v)
OPTIONAL MATCH (out)-[n:PASSES_NEAR]->(v)
RETURN e IS NOT NULL AS ends_at_venue, e.network_to_target_m AS to_entrance_m,
       n.straight_m AS nearest_straight_m, n.detour_network_m AS detour_m
```

## Gold tests

The fixture holds 15 hypothetical routes, 7 starts and 14 POIs. Times are derived with the brief's formula at load, as a release would.

All 35 cases pass. The expected lists were written by hand first. The one first-run mismatch was an error in my expectation, not the rules: G23 missed that the fixture route's 18% gradient breaks the 15% placeholder family ceiling.

| Area | Cases | What they show |
| --- | --- | --- |
| Shared filters | G01, G09, G18 | Closed and revoked routes never reach cards; facts list closed routes, labelled |
| Near-misses keep user caps | G03, G04, G12, G13 | Only one relaxable difference; a named peak is never relaxed |
| Missing data | G02, G19b, G21 | Untagged surface, unverified parking and the missing bike model give unknown, not a match |
| Order across legs | G10, G11, G11b | First-visit order along the itinerary, including outbound before return |
| Scope and units | G13, G14 | Every-leg limits; cobbles count as paving, not asphalt |
| AND / OR / NOT / alternatives | G09, G24, G25, G26 | The D5 readings |
| Starts and names | G05, G07, G17, G28, G29 | Maresana ≠ Via Maresana; Alzano is pending review; aliases don't cross to Ranica |
| Facts | G15–G16b, G20, G23 | End vs pass near, sourced or unknown hours, stops without service claims, creation vs fit |

To run the same set on Neo4j: load `fixture.json` into a 5.18+ instance and compile each spec into the query shape above. The returned strict and near-miss lists must equal those in `gold_cases.json`.

## Open decisions

- **D3 amendment:** option A, B or C above. B is proposed, with a 20% floor.
- **D5:** reading of multiple demands, as tabled above.
- **F1, F3, F4:** defaults still unconfirmed.
- **Parameters:** visit and nearness radii; θ = 0.6 for distinct cards; min_shared_m = 100; parking walk 300 m; family gradient ceiling (15% is a placeholder).
- **Rankings:** the order for "easiest" (fixture uses SAC grade, then ascent, then gradient, then time), and for Q14's two objectives.
- **Bicycle time model:** without it no bike_1h route can pass (G21), so Q5 is blocked.
- **"Trattoria":** any food venue (the fixture's reading) or a name/cuisine match.
- **Neo4j:** confirm ≥5.18 and the edition.

## Appendix A: question coverage

Status: **Gold** = a passing gold case; **Schema** = supported by the schema but no gold case yet; **Blocked** = waiting on a model or data; **By design** = an honest refusal or session-only.

| # | Question (short) | Schema elements | Gold | Status |
| --- | --- | --- | --- | --- |
| Base | 4 asks × 12 starts | StartLabel, SERVES, Assessment, time conditions | G01, G05, G07, G17, G21 | Gold (bike blocked) |
| Q1 | 5-year-old from Città Alta, under 2 km | family_1h, distance cap, near-miss | G03 | Gold |
| Q2 | No asphalt → absolutely 0% | possible_asphalt_share, refine | G02, G13 | Gold |
| Q3 | No paving incl. concrete, cobbles | paved_share, every leg | G14 | Gold |
| Q4 | Shady and quiet | CROSSES_HABITAT (evidenced), road_adjacent_m (proxy) | — | Schema |
| Q5 | Legal gravel bike loop, no difficult descents | bike_1h, max_descent_pct, surf_gravel_m | — | Blocked (bike model) |
| Q6 | Reach Canto Alto, back in 2 h | visits_poi, cap | G04 | Gold |
| Q7 | Peaks from Maresana within 2 h | group by visited Peak | G06 | Gold |
| Q8 | Trattoria within 45 min, way back | outbound cap, return Leg | G12 | Gold |
| Q9 | Ends at restaurant or passes near | ENDS_AT vs PASSES_NEAR | G15, G15b | Gold |
| Q10 | Open on Sunday? | opening_hours_text, source date | G16, G16b | Gold |
| Q11 | Playground and fountain | visits_type × 2 (AND) | G09 | Gold |
| Q12 | Playground before viewpoint | itin_pos_m | G10, G11, G11b | Gold |
| Q13 | How far off is the fountain; reachable? | PASSES_NEAR straight_m, detour_network_m | (pattern of G15) | Schema |
| Q14 | Most woodland, least road | forest share, motor_road_m preferences | — | Schema; order open |
| Q15 | Only trail 533 | USES_TRAIL, search_names | G08, G29 | Gold |
| Q16 | Other activities, why | Assessment, RuleResult | G23 | Gold |
| Q17 | Created for families or also fits | CREATED_FOR vs Assessment | G23 | Gold |
| Q18 | Near me | StartPoint.location point index | — | Schema |
| Q19 | From Alzano (Ranica access) | SERVES, requested_for, search_names | G17, G29 | Gold |
| Q20 | Starts reachable by bus | NEAR TransitStop, walk fields | G20 | Gold |
| Q21 | POI click: visits vs near | VISITS, PASSES_NEAR, FACT profile | G18, G18b | Gold |
| Q22 | Steepest section, why T2 | steepest_from/to_m, sac_max, RuleResult | — | Schema |
| Q23 | Shorter, keep peak and asphalt limit | exclude_route_ids, visits_poi, distance cap | — | Schema |
| Q24 | Compare two | Leg measures, OVERLAPS | — | Schema |
| Q25 | None match: nearest and differences | Compiled query, one difference | G02, G03, G14 | Gold |
| Q26 | What makes it panoramic | Viewpoint/Peak visits, max_alt_m, vectors | — | Schema |
| Q27 | Dog / stroller / history | Validator → unsupported | G27 | By design |
| Q28 | Hide, focus, water stops, go back | Session state | — | By design |
| X1 | Parking at the start | NEAR walk fields, Parking.access | G19, G19b, G19c | Gold |
| X2 | Toilets, water, services en route | visits_type | G09, G24, G25 | Gold (water only) |
| X3 | Easiest way up Canto Alto | Ranking preference | G22 | Gold |
| X4 | Open/closed label | Route.availability, flag | G01, G18 | Gold |

## Appendix B: character rules

From the brief, pending calibration. The kind column is this proposal's split: envelope rules are never relaxed and must pass for a route to be shown at all; shape rules may appear as a single near-miss difference.

| Character | Rule | Kind |
| --- | --- | --- |
| family_1h | 45–75 child-paced minutes, whole | Shape |
| family_1h | Loop or short out-and-back; ≤3 km; ≤150 m ascent | Shape |
| family_1h | Maximum T1; no exposure; reviewed gradient ceiling (15% placeholder) | Envelope |
| bike_1h | 50–70 bicycle minutes, whole (no model yet) | Shape |
| bike_1h | Loop | Shape |
| bike_1h | Legal for bicycles; MTB scale ≤1 | Envelope |
| bike_1h | Gravel/trail preferred; ≤40% asphalt | Preference |
| summit_2h | 105–135 adult minutes including return | Shape |
| summit_2h | Reaches a natural peak (TARGETS a Peak it VISITS) | Shape |
| summit_2h | Maximum T2 | Envelope |
| summit_2h | Loop or viewpoint preferred | Preference |
| nature_to_restaurant | 30–60 adult minutes outbound | Shape |
| nature_to_restaurant | ≤20% possible asphalt, outbound | Shape |
| nature_to_restaurant | Verified, connected venue entrance within 50 m | Envelope (access) |
| nature_to_restaurant | Return separately described and reviewed | Shape |

Time model: H = km/4; V = ascent/300 + descent/500; hours = max(H, V) + min(H, V)/2. Child = adult × 1.5. Bicycle depends on surface and gradient (not yet defined).

The twelve start labels:

- **Approved (8, inferred: the brief names only the four relocations):** Maresana, Via Maresana, Città Alta, Valtesse, Valverde, Ponteranica Alta, Rosciano, Paladina.
- **Awaiting review (4 relocations):** Monterosso → end of Via Bassani; Sorisole → Chiesa prepositurale; Torre Boldone → Chiesa minore di San Lorenzo a Redona; Alzano Lombardo → Chiesa di San Rocco a Ranica.
