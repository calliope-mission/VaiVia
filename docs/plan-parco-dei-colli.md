---
status: active
step: product
next: Validate the countryside revision and present the measured feasibility report for owner review before the four-start family pilot.
---

# Parco dei Colli di Bergamo — approved plan

Approved in conversation on 2026-11-03. The full approved specification is in
that conversation; this file records its implementation contract and progress.
Branch parco-dei-colli starts at d975504. Preserve the owner's CLAUDE.md edits.
No deployment, main changes, production credentials, databases or volume writes.
The requested file location overrides the usual docs/plans location; roadmap order stays.

## 1. Reuse and missing work

Reuse PBF ingestion, source_map topology/QA, pgRouting directional views,
regional POI/route-relation handling, shared assembly/geometry identity,
raster sampling, route documents and contract fixtures, structured LLM intents,
parameterized Cypher, SSE, favorites/feedback and current MapLibre cards.
The old generator/graph loader are retired and available in history. The deleted
handoff was read from history; no platform spec is present. The surface bug is
planner._violates skipping caps on the relaxed pass. Catalogue matching never relaxes.

## 2. Data sources

Versioned adoption manifest: data/parco_dei_colli/sources.yaml. OSM/Geofabrik:
ODbL, daily, topology/tags/POIs/relations/boundary. Regione protected areas:
CC BY 4.0, administrative updates, authoritative regional-park boundary. REL:
CC BY 4.0, irregular, official numbers and geometric cross-check. DUSAF 7/2021:
CC BY 4.0, editions, forest/meadow/urban cover. Actual forest-types mosaic:
CC BY 4.0, irregular, habitat detail. Regional 5 m DTM/2015: CC BY 4.0,
editions, primary verified terrain source; finer LiDAR needs individual terms
and coverage checks. Copernicus GLO-30: credited fallback. CAI Infomont: ODbL,
conditional on useful local export. Separate CAI Bergamo downloads: unclear
terms, do not ingest. Trenord GTFS: verified CC BY 4.0; ATB/TEB/valley feeds
need their own verified terms. Park/municipal cycling restrictions need current
scope/date evidence. Pin URL/licence/attribution/edition/retrieval/checksum.
No stop-only service claims; forest cover is estimated shade, not continuous shade.

## 3. Start points

Draft YAML contains the twelve requested names and observed source coordinates.
Each needs real access, legal snap within 30 m or a reviewed connector, original
and snapped point, access modes and nearest walk-accessible stop. Service is
separate from stop existence. Owner approval required before generation.
Suggestions only: San Vigilio, independent Colle Aperto, Sombreno, Mozzo,
Astino, Ranica/San Rocco. Colle Aperto currently resolves Città Alta.

## 4. Network and km report

Official regional park is primary; compare OSM area/IoU/symmetric difference,
preserve disagreements. Default buffer 2 km for start/venue approaches only.
Include connectors in every metric. Preserve tags, conditional/directional
access, barriers, unknown surfaces/difficulty, profiles/rolling gradients,
land-cover shares and official trail matches. Do not join bridges or create
junctions at mere geometric crossings. REL-only paths require topology/access review.
Before generation, report unique physical km separately in park/buffer by highway,
surface, access, difficulty, gradient, profile coverage, habitat, trail match and
component; include tag completeness and start × character feasibility. Measured network: 513.609 km inside the official park and 1,810.630 km in the
buffer, counted as unique physical ground. The old 9,238 km both-territory
figure is inapplicable.

## 5. Characters and time

Versioned registry: characters.yaml. family_1h: walk, 45–75 child minutes,
loop/out-and-back <=3 km, <=150 m ascent, hardest <=T1, no exposure, <=20%
absolute rolling 20 m gradient. bike_1h: legal loop 50–70 min, hardest MTB <=1;
gravel/trail preferred, asphalt <=40% preference. summit_2h: walk 105–135 min
round trip, natural peak, hardest <=T2, prefer loop/viewpoint. nature_to_restaurant:
30–60 min outbound, <=20% possible asphalt, accessible entrance/access <=50 m,
separately reviewed return. Hard unknown evidence blocks approval, including
untagged difficulty; documented applicable defaults may establish bike permission.
Walk H=km/4; V=ascent/300+descent/500; hours=max(H,V)+min(H,V)/2; child ×1.5.
Aggregate walking components across the complete itinerary. Bike base km/h:
paved18/gravel14/ground10/unknown8; |g|<2% ×1; uphill 2–5/.75,5–10/.5,>10/.3;
downhill 2–5/1.1,5–10/.9,>10/.6; clamp 3–22. Label estimates as moving time,
excluding transport/meals/long stops. Missing elevation fails time qualification.
Owner selected 'no asphalt' <=20% with margin disclosed; stricter explicit
percentages win. Unknown/generic paved length contributes to possible asphalt.
Keep all paving separate from asphalt. Config predicates/traits support future characters.

## 6. Pipeline

One resumable command: sources/network + reports/gates → pgRouting candidates →
hard checks/reasons → nature score → diversity → factual names → HTML review →
PostGIS → approved graph release → content-aware rebuild. 16 bearings × five
duration targets, <=400 attempts/group. Target3/max4 routes/group; overlap is
shared unique physical length / shorter unique length <40%, including reversed ground.
Nature weights .35 forest/meadow, .30 known unpaved, .15 viewpoint, .20 character
POIs; visible road/asphalt penalties. Score cannot waive hard rules.
Review map/profile/metrics/surfaces/rules/evidence/highlights/warnings/credits.
Decisions carry route/version/content hash/reviewer/note; stale imports fail.
Changed content goes back to review; unchanged approvals/IDs survive. Known
failures cannot be approved; history is retained. Restaurant access is connected,
not a centroid proximity guess; return geometry and metrics remain separate.

## 7. PostGIS and graph

Add idempotent migrations after0010, preserve old oracle. Store sources,
territory/starts/characters, route identities, content versions, ordered segment
snapshots, evidence/reviews and releases. No cascade from ephemeral network IDs.
Catalogue IDs hash territory/start/character/direction-aware geometry, not run.
Catalogue documents3.0 retain geometry/metrics/profile blocks; pack2.x stays.
Route:CatalogueRoute links StartPoint, Character, POI, Area/Habitat and OfficialTrail.
Only approved releases; PostGIS geometry is authoritative. Materialize release
then atomic owned graph updates/manifest. Verify exact release/version at hydration.
Rerun is idempotent; interruptions retain old manifest; mismatches are unavailable,
never false none/mismatched geometry. Revoke known restrictions immediately.

## 8. Query builder/API

Structured English intent: character/activity, duration/basis, party/age, shape,
start/area/here, destination and explicit limits. No LLM database IDs/coordinates/
queries/templates/weights. Registry supplies character descriptions. Nominal
examples use configured bands; explicit bounds tighten them; generic approximate
time ±15%, disclosed. Time is not a distance-only filter. Named start restricts;
unspecified searches all12; near-me nearest3 from supplied location outside LLM.
Missing location asks; unsupported coverage says so. Hard filter, rank by time/
preferences/proximity, diversity <=3, authoritative recheck. None explains approved
catalogue conflicts; separate approved alternatives list every difference. Never
fill exact results with nonmatches. Keep endpoints/card adapter, add versions,
match/alternative/readback/release metadata and persisted resume; caches by version.
Favorites cannot create/approve catalogue routes. Listed hours only, else
'Opening hours unknown — check before you go'; never 'open now'.

## 9. Frontend

Same layout/styles/maps/cards/profiles/feedback/sources. Four requested English
chips. Approved minimal additions: estimated moving time/basis, venue hours,
separate return, explicit alternative labels/differences, catalogue refinements,
resume/version wiring, accurate bus/rail/unknown-service labels and location action.
Proper names retained. OSM attribution on every map; no safety/endorsement claims.

## 10. Acceptance

48 questions (four ×12 starts): approved match or honest pinned none reason,
coverage matrix reviewed by owner; at least one approved route per character
before claiming usable. Twenty variations: family synonyms/5-year-old/loop/
under60min/under2km; bike/gravel/no-asphalt20/10/0%; summit round-trip/CantoAlto/
loop/CittàAlta; restaurant45min/agriturismo/café+return; shade+near-me/missing
location; refine second shorter preserving exclusions. Threshold/unknown tests,
60%-asphalt regression, illegal direction/access, missing profiles, venue approach,
stale decision/rebuild/idempotent+interrupted sync/revocation/version mismatch,
map/card/profile identity/credits, resume/favorites/feedback/restart and pack parity.
Offline unit suites, isolated real PostGIS+Neo4j integration, Playwright local;
infra/check.sh --all; eval_catalogue offline and explicit --live-llm; golden and
7/7 adversarial clarification after prompt changes. No production/paid runs in phase0.
Targets ten warm concurrent asks: p95 cards<=5s, complete<=8s, geometry<=500ms,
graph+PostGIS<=400ms; measure and disclose actual results.

## 11. Phases, risks and gates

Isolation/sources/starts3–4d; network/elevation4–6; generation/review5–7;
storage/sync3–4; query/API4–5; UI/acceptance3–4. Total22–30 engineering days
excluding owner reviews/provider waits. Missing tags block hard evidence;
unclear licences omit enrichment; unavailable GTFS means no service claim;
short summit bands legitimately produce none; bottlenecks mean fewer choices.
Separate containers/ports/volumes/networks and conservative concurrency on laptop.
Gates: plan approved; owner reviews starts and measured network before generation;
owner reviews route versions before release. Software fixtures do not bypass gates.

## Progress

- [x] Branch created; production and owner edits preserved.
- [x] Isolated PostGIS/Neo4j stack, source manifest and reviewable starts.
- [x] Network preparation, measurements and review gate.
- [x] Initial candidate/rule/static-review/storage/sync software; expanded admin console pending.
- [x] Catalogue API and frontend integration.
- [x] Offline and isolated integration checks.
- [ ] Live model/7-case containment checks with a valid local key.
- [x] Owner network approval and eight start approvals received; retain the entire network.
- [x] Character/admin proposal, standalone ontology prompt and two ReAct design proposals prepared.
- [x] Resolve/review four relocated starts, preserve eight approvals and import the reviewed decision.
- [x] Freeze character parameters and implement expanded admin candidate/rule review after design review.
- [ ] Real catalogue generation, compatibility assessments and owner route-version review.
- [ ] Ontology workshop and independent ReAct design reviews before graph/agent changes.


## Measured preparation and remaining validation

The local network contains 20,583 source ways and 38,866 segments. Official
park area is 50.255 km² versus OSM 46.561 km²; intersection/union is 91.7035%,
with 4.190 km² symmetric difference. Both boundaries remain visible for review.
All 513.609 park km have complete terrain profiles; 2.637 buffer km have missing
profiles and cannot qualify a published route. Before/after repairs cover 307
source polygons, including an area-preserving official-boundary repair.

Missing tags affect 36,584 segment SAC grades, 36,654 MTB grades, 34,512 bicycle
permissions, 38,392 access tags and 16,146 surfaces. Missing access tags are not
an asserted prohibition; character-specific hard evidence still blocks publication
where required. Nature, road, surface, gradient, habitat, profile, trail-match and
component km are in generated/review/network.json and the review page. No real
candidate was generated before owner start/network approval.

The first Maresana church centroid, Rosciano shrine and Paladina stop suggestions
were too far from network vertices. Revised proposals are explicitly mapped
track/path or street junctions, retain the old proposals and source way IDs,
and need owner access review. The versioned YAML includes all twelve snap and
nearby stop candidates. Stop walking access and current timetables remain unknown.

Pinned OSM and Trenord cache files date from August 2026; regional vectors were
retrieved November 3 and terrain is the regional 2015 5 m edition. Those dates
remain visible; reusing an old cache does not make it current. CAI Bergamo and
basin bus feeds with unclear terms were not ingested. The isolated optional
Supabase config is provided but its full auth stack has not been started.

The operating commands and isolation settings are in docs/parco-dei-colli.md.
No deployment, branch push, main update, or production data mutation occurred.
The owner's pre-existing CLAUDE.md changes remain outside this implementation.

The live parser/7-case adversarial gate was attempted and refused by OpenAI
with expired_secret_key (401). A replacement local backend/.env key is required
before claiming the prompt gate passes. Full coverage and response-time targets
must be evaluated against the real approved catalogue after owner route review.


## Verification completed 2026-11-04

`infra/check.sh --all` passed: 470 backend, 255 pipeline, 94 shared, 44 gateway,
and 128 frontend tests, with one existing optional shared test skipped. Ruff,
Black, TypeScript and the production frontend export passed. After the last
provenance-export change, pipeline/shared tests and the real disposable
PostGIS/pgRouting/Neo4j check passed again. Its restaurant document is validated
against the 3.0 contract as well as the family document. Browser checks passed
2/2 with actual MapLibre workers; the actual network page loads all 38,866
segments and 12 unapproved starts. Offline compilation is 68/68; this is not
live model accuracy or approved catalogue coverage.

Checks also cover strict alternative labels, explicit0/10/20% asphalt limits,
unknown surfaces, retained exclusions/ceilings through refinements, sparse
request data, location persistence without exposing coordinates to the model,
active-release/version consistency, source restriction/config revocation,
entrances, return legs, unchanged/reverted rebuilds and failed graph transactions.
Ordered segment exports now retain assessment reviewer/date and expose the
current segment hashes for evidence review. Raw cache replacement archives the
prior input and does not pretend unchanged cached bytes were newly retrieved.

At the 2026-11-04 verification, start/network approval and real generation were
still pending. The current owner decisions and generation gates are below.
Owner route approval is still required before publication. Live model/containment
checks need a valid key. Real approved-catalogue coverage/performance and full
local-auth persistence/restart acceptance remain pending. No real catalogue
Route rows exist yet.


## Owner decisions and design review — 2026-11-05

The owner supplied a network-review decision from Oscar A.Vega, reviewed at
2026-11-05T08:53:37.664Z. The network is approved **as it is**, including the
northern detached component and existing buffer; do not prune Valle Imagna.
This records the supplied decision, not a completed database import.

- Network hash: `7e25f78ffb298af1ae2519a8bd1c4c4e54a0276cece8a528276c23ab2b9bfbde`.
- Report hash: `0e442a468ab803c1a30adf8f7708f8fba948a5d8c78ab3ae86ae38b0832c4e24`.
- Approved starts, note “ok”: Maresana, Via Maresana, Città Alta, Valtesse,
  Valverde, Ponteranica Alta, Rosciano and Paladina.
- Monterosso: move to the end of Via Bassani.
- Sorisole: move to Chiesa prepositurale di Sorisole.
- Torre Boldone: move to Chiesa minore di San Lorenzo a Redona.
- Alzano Lombardo: move to Chiesa di San Rocco a Ranica.

The four replacements require concrete access resolution, legal snapping and
review. Preserve the eight supplied approvals; do not treat the four changes
as approved replacement coordinates or silently alias Ranica/Redona to the old
municipal labels. Network geometry remains unchanged by this decision.

The owner requested character-driven search and parameter calibration **before
real route generation**. The admin console must retain promising failed
candidates and show every rule's threshold, actual value, pass/fail/unknown,
evidence and affected segments. Hard failures and unresolved hard evidence
still block approval. The initial generator/static review implementation is
reusable groundwork, not completion of this expanded admin requirement.

Each route retains exactly one creation character/specification. Independently
test it against other character specifications, with the correct pace and leg
scope, to derive multiple compatible characters. Compatibility does not approve
or publish a route. Route metrics, POI role relationships and grounded vector
embedding fields will be designed in a separate questions-first ontology session.
The existing single-character graph model is provisional and needs that review.

Both proposed query approaches use a bounded ReAct reasoning/action loop:
(A) model-generated restricted Cypher behind a deterministic product/read guard;
(B) extraction and demand interpretation followed by typed actions and a
deterministic function selecting and binding reviewed catalogue queries.
This explicitly authorizes design of isolated experiment A; it does not change
the current default rule that application LLMs never generate Cypher.
Compare both with identical frozen-demand and full-English evaluation tracks.
Read-only driver mode alone does not satisfy the guard: require product-domain
validation, hard-predicate enforcement and proven database restrictions.

Review documents, all proposals rather than implemented changes:

- [Character parameters, search and admin console](parco-dei-colli/characters-and-admin-review.md).
- [Standalone ontology workshop prompt](parco-dei-colli/ontology-session-prompt.md).
- [ReAct A: LLM-generated Cypher](parco-dei-colli/react-llm-cypher-proposal.md).
- [ReAct B: deterministic catalogue queries](parco-dei-colli/react-deterministic-queries-proposal.md).

No active character config, application code, network, start coordinates,
database state or route generation was changed in this design step. Proposed
family gradient tuning and bicycle profile/slope preferences remain unapproved.
The four start corrections, character freeze and admin changes precede real
candidate generation; ontology/agent implementation awaits the separate reviews.


## Approved reviewed-design implementation — 2026-11-07

The owner approved implementation of the reconciled plan. Reviewed inputs are
route-characters-and-admin-review.md (revision 3), ontology v0.2 and its supplied
fixture/gold/reference evaluator, revised A/B, Proposal C and the evaluation
module in docs/parco-dei-colli. Preserve those inputs as authored. Their pending
or contradictory passages are superseded by these confirmed decisions:

- Unknown/generic paving counts in possible-asphalt upper bounds; no 20% coverage-floor exception.
- D5 Boolean conditions and grouped alternative activities; at most three cards total.
- Approval per exact route/character version; every hard character rule passes.
- Only independently character-approved routes may be labelled alternatives to user constraints.
- Per-section unrounded walking time; rounding only for display.
- Reviewed v3 preset: family 5–8, 100 m ascent, 15%/50 m gradient; unassisted MTB 20%/50 m; restaurant T2/no exposure.
- Strictly below 40% shorter-unique-ground overlap in generation and cards.
- Restaurant character time/asphalt limits outbound; unqualified user surface constraints on each leg.
- C's PostGIS fit table is an experiment beside baseline/A/B; no default winner.
- Pre-register X=10, Y=2, Z=5 percentage points; five repeats; zero-tolerance gates.

Implementation milestones (software completed; release and experiment gates below remain separate):

- [x] Contract reconciliation, preserved source checksums and provisional integration gold with real database parity.
- [x] Revised time/character models, assessments and per-character approvals, proposed start changes, feasibility and local admin.
- [x] Ontology projection, exact-version releases, semantic fields and runtime readiness checks.
- [x] Shared SearchSpec and execution plan, baseline adapter, B fragments and C IR/fit-view experiment.
- [x] A's pinned-parser canonical AST guard, disposable serving isolation and adversarial checks on fictional snapshots.
- [x] Shared S0–S6 runners, scoring/ADR tooling, full local checks and browser acceptance.
- [x] Owner approval of the four replacement accesses and current feasibility report.
- [ ] Territorial evidence, measured calibration and exact route/character approvals.
- [ ] Independent evaluation oracle, live English/conversation/load runs and an owner decision on the query-builder experiments.

The current implementation map, verification evidence and limits are in
[implementation-status.md](parco-dei-colli/implementation-status.md). Use the
[operating guide](parco-dei-colli.md) for the console and commands. Earlier dated
sections above remain historical records; their former pending implementation
items are superseded by this status.

The original reference evaluator was reproduced at 35/35 during planning. Those
are synthetic design tests, not real graph execution or territorial coverage.
The cached graph image is Neo4j Community 5.26.29. Human start replacement,
segment evidence/proxy validation, measured-outing calibration and route-version
approval remain genuine publication gates. No fixture approval can bypass them.
Live runs require explicit live mode, a spending limit and valid credentials.


## Local admin review fixes — 2026-11-08

All twelve owner start decisions are now present in the isolated PostGIS store
and local reviewed YAML, including the four replacement access notes. The real
network is unchanged. These are start approvals, separate from route approvals.

- [x] Reproduce the feasibility submission failure: parallel floating-point SUMs changed the report hash between reads.
- [x] Use exact numeric network sums and deterministic character ordering; expose persisted report approval without changing its content hash.
- [x] Separate candidate-search prerequisites from route-level bicycle evidence; hard legality and park-rule checks remain required for approval.
- [x] Add validated preset editing, unit labels, change previews, exact-version saves, operator history and reassessment of affected routes.
- [x] Show saved start decisions, inline submission errors and explicit empty route coverage.
- [x] Verify 450 pipeline/shared tests (one optional skip), five non-writing browser cases and the real disposable PostGIS HTTP save/reassessment/approval path.

The local console is restarted with the fix; existing tabs must reload for the
new review token and controls. The owner's CLAUDE.md and reviewed start YAML are
preserved. No territorial route or feasibility approval was invented by tests.
The operating guide explains the preset/save/feasibility/build sequence.


## Owner parameter and feasibility approval — 2026-11-08

Oscar Arroyo Vega saved revision `admin-4e412821227e` and approved the matching
feasibility report at `2026-11-08T14:34:20.277+00:00`. All twelve starts are
approved, including the northeast Via Bassani access selected for Monterosso.
The approved network remains unchanged. The genuine database decision is exported
in `data/parco_dei_colli/feasibility-review.oscar-2026-11-08.json`.

Owner tuning: family maximum distance 4,000 m; bike 45-80 estimated minutes;
summit 95-140 estimated minutes; restaurant possible-asphalt cap 30% outbound;
maximum attempts 500. Time models and required evidence/access protections are
unchanged. Explicit user constraints continue to apply independently.

- [x] Freeze the genuine reviewed starts, character configuration and feasibility hashes.
- [x] Correct a real-data surface precision failure using original measured lengths, without cap margins or normalization of rounded card shares.
- [x] Verify 453 pipeline/shared tests (one optional skip); compare original and cached directional routing costs and core crossing order on the actual isolated network.
- [x] Complete the first territorial candidate build and inspect the stored review queues.
- [ ] Owner evidence, measured calibration and exact route/character decisions before publication.

The offline build uses four searches in parallel over one exported PostgreSQL
snapshot, stages measured proposals locally and applies the existing deterministic
selection/persistence path. It checks that the reviewed input files and database
evidence/catalogue state have not changed before committing. All retained routes
enter review; this operation creates no route approval, graph release or deployment.


## First territorial candidate review set — 2026-11-08

Run `parco-build-1d231ba83aeb` completed all 48 start/character searches and
considered 5,581 proposals (including repeated geometries). The frozen owner
inputs still matched before persistence. PostGIS contains 194 version-1 routes,
all `needs_review`, with 776 current character assessments. Stored content and
assessment hashes were independently recomputed; all geometries are valid.
The exact owner feasibility approval remains current.

| Creation character | Retained review candidates |
|---|---:|
| family_1h | 54 |
| bike_1h | 48 |
| summit_2h | 44 |
| nature_to_restaurant | 48 |

Seven candidates pass measured creation-character limits but need evidence:
Via Maresana 2, Sorisole 2, Valtesse 2 and Valverde 1, all `family_1h`. The other
187 have measured hard failures and remain inspection/tuning candidates. No
character assessment is fully compatible or approved. Common failures include
estimated duration, gradient and park/access-buffer traversal; missing evidence
includes difficulty, exposure, access and restaurant return legality. These are
review findings, not permission to weaken limits or attest unknown facts.

The console now filters and paginates in PostGIS before loading geometry and
rule bodies. Coverage uses compact current-assessment counts. On this actual
review set, first browser load fell from 63.4 to 5.25 seconds; coverage took about
0.1 seconds and the filtered two-route Via Maresana queue about 0.2 seconds.
Browser checks confirmed page appending, maps after rendering, profiles,
attribution, saved owner approval and disabled approval for unresolved rules.

Validation: 456 pipeline/shared tests passed with one optional skip, six
non-writing browser cases passed, and owned disposable PostGIS checks verified
pagination/filtering/counts plus preset saves, reassessment, unchanged approvals,
stale-review rejection and publication gates. The real catalogue was read-only
during these checks. No route was approved and no release was published.
The 48 generation searches are not 48 live English-query acceptance tests;
question coverage and latency still require a genuinely approved serving release.


## Approved countryside family revision — 2026-11-08

The owner rejected all seven family candidates (eight saved review events).
Approved revision: paved park paths are allowed; whole-outing green share at least
70%; street walking at most both 20% and 400 m; street walking is short access,
with crossings identified separately; loops first, out-and-back only after no
qualifying loop was found and with a mapped worthwhile highlight. Keep the
existing child time, ascent, distance, difficulty, exposure and gradient limits.

- [x] Add a versioned, provenance-bearing countryside context without changing approved network geometry or starts.
- [x] Measure green unions and street exposure independently of paving; unknown context cannot prove compliance.
- [x] Add the approved family hard rules and deterministic green-anchor/loop-first search within the existing attempt budget.
- [x] Preserve rejection history across versions and hide rejected routes from pending evidence queues.
- [x] Show the selected character first and concise countryside metrics in the console.
- [x] Validate unit, disposable PostGIS and browser scenarios; prepare the updated feasibility report.
- [ ] Owner reviews the new feasibility report before the family-only pilot at Via Maresana, Sorisole, Valtesse and Valverde (up to two promising candidates per start).
- [ ] Owner accepts pilot quality before expansion. No automatic route approval or publication.

Implementation notes: new context tables are additive in migration 0019. Adopted
DUSAF woodland/meadow/parks and forest polygons are subdivided and unioned, then
projected into disjoint source-line intervals; actual-data validation identified
floating overlay subtraction as unsuitable for these length budgets. Street
corridors use a conservative same-level 10 m buffer, with explicit motor-vehicle
prohibition respected for service/unclassified park ways. Old prototypes remain
immutable but do not match the current measurement definition. All seven rejected
routes are regression negatives. The real network/start/review snapshot is checked
before and after context preparation. No pilot generation runs before the new
exact feasibility approval; no approval is manufactured from plan acceptance.


Validation for this revision: 310 pipeline, 162 shared (one optional skip), 532
backend and 128 frontend unit tests pass; lint, type checking and the production
frontend build pass. Eight synthetic admin browser scenarios and a read-only
browser check against the actual catalogue pass. Owned disposable PostGIS checks
exercise countryside classification, loop/fallback routing, review persistence
and publication gates without creating real approvals. All seven owner-rejected
routes fail the new family rules when remeasured against the current context.
The reviewed ontology documents, fixture, gold cases and reference evaluator are
unchanged. The query-builder synthetic benchmark now pins its own preset registry,
separate from territorial tuning, and includes that file in frozen source hashes.

Prepared context: `context-4a98482d2b87c597a169b20c`, 38,866 original segments;
559.844 km of proved green context, 1,589.710 km of known street context and
3.311 km unknown, over the complete 2,405.851 km source extract. These are context
measurement totals, not park-only route coverage or an expanded routing area.
The park/buffer domain and all twelve approved starts remain unchanged.

The new feasibility hash is
`cc6d46949dbe1782996d8dd33a869b87cd570ae2b0178e35c0480c6c4a764530`.
It is `needs_review`; the earlier owner approval does not apply. The real database
still contains 194 draft route versions, seven family rejections and eight human
review events, with zero approved routes/assessments. The pending family evidence
queue is empty because its seven former candidates were rejected. Next: owner
reviews the updated report at the existing local console, then the gated
four-start pilot can run. No real pilot, release, deployment or main-branch change
was performed for this revision.
