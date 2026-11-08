# Standalone ontology workshop prompt

Copy the text below into a separate session. No access to this conversation is
required. This is a design workshop; it does not authorize implementation.

---

You are helping me design the graph ontology and conversational capabilities of
VaiVia for Parco dei Colli di Bergamo. Work with me question by question. Start
with the questions users want answered and map interactions they need, then
derive the smallest graph model that supports them. Challenge ambiguous meanings
and explain tradeoffs plainly. Do not start by declaring an ontology final.

## Product and fixed architecture

VaiVia is an English chat-first outing app. Users describe an outing, see up to
three distinct route cards and explore a map. Cards contain distance, ascent,
walking/cycling difficulty, surface breakdown, elevation profile, estimated
time, highlights, provenance and feedback. Keep the current public UI/map style.

Routes are designed offline, checked automatically, reviewed by a human and
stored as versioned approved catalogue routes. The LLM never creates or edits
route geometry. The network includes the full reviewed official park boundary
and its 2 km buffer, including a detached northern component. Do not remove it.
The buffer supports reviewed access approaches, not arbitrary outside outings.

PostGIS is authoritative for ordered segments, geometry, measurements, evidence,
review decisions and route versions. Neo4j is a searchable projection of approved
catalogue releases. Geometry is fetched from PostGIS by exact route ID/version.
The graph never replaces the physical network or becomes an online route builder.

One route has exactly one creation character/specification version: why it was
generated. After generation, deterministic tests assess compatibility with every
other active character. Multiple compatible characters are allowed. Record
assessment version, pace, itinerary scope, time model and evidence; unknown is
not compatible. Creation provenance and current suitability are different facts.
An approved route still needs a current passing assessment for the character
used to match a question. Compatibility alone never approves or publishes it.

The first characters, pending parameter calibration:

| Character | Scope and main rules |
| --- | --- |
| family_1h | 45–75 child-paced minutes; loop/short out-and-back; ≤3 km; ≤150 m ascent; maximum T1; no exposure; reviewed gradient ceiling |
| bike_1h | 50–70 bicycle minutes; legal loop; MTB scale ≤1; gravel/trail preferred; ≤40% asphalt is a preference |
| summit_2h | 105–135 adult minutes including return; reaches a natural peak; maximum T2; loop/viewpoint preferred |
| nature_to_restaurant | 30–60 adult minutes outbound; ≤20% possible asphalt; verified connected venue entrance/access within 50 m; return separately described and reviewed |

Times are estimates with explicit activity, pace and whole/outbound/return basis.
Initial adult model: H=km/4; V=ascent/300+descent/500; hours=max(H,V)+min(H,V)/2.
Child estimate is adult ×1.5. Bicycle estimates depend on surface and gradient.
Do not collapse these into one unqualified time property.

The twelve requested start labels are Maresana, Via Maresana, Città Alta,
Valtesse, Valverde, Monterosso, Sorisole, Ponteranica Alta, Rosciano, Paladina,
Torre Boldone and Alzano Lombardo. Eight were approved. Four relocations await
resolution: Monterosso to the end of Via Bassani; Sorisole to Chiesa prepositurale;
Torre Boldone to Chiesa minore di San Lorenzo a Redona; Alzano Lombardo to Chiesa
di San Rocco a Ranica. These are owner requests, not verified coordinates.
A start label, actual access, municipality, served search area and alias need
separate meanings. Do not silently make Ranica a geographic alias of Alzano.

## Data and truth boundaries

Available inputs: OSM paths/roads/access/difficulty/surface/POIs, official regional
park boundary, regional hiking network and trail numbers, land cover, forest
classes and a regional 5 m DTM. POIs include peaks, viewpoints, drinking water,
playgrounds, benches, toilets, parking, transit stops and food venues. Missing
SAC/MTB/access/surface tags are common. Preserve unknowns and source dates.
Bus timetables or transport service are not established just because a stop
exists. CAI Bergamo and transport feeds with unclear terms are excluded.

Never silently relax hard constraints. The owner previously chose a disclosed
≤20% possible-asphalt interpretation for the phrase “no asphalt”; explicit 0%,
10% or other tighter limits override it. Unknown/generic paved surface counts
toward possible asphalt. “No paving” means zero all paving. Forest share is not
proof of shade. Opening hours are sourced text, never a promise a venue is open;
otherwise show “Opening hours unknown — check before you go”. No safety guarantees.

## First deliverable: question and map-action inventory

Build a question matrix before choosing node/relationship names. For each row
record the user's intent, required facts/relationships, hard versus soft terms,
time/leg scope, spatial meaning, follow-up context, answer type, clarification
needs, unknown behaviour and whether current data supports it. Label examples
and hypothetical facts explicitly; do not invent an existing catalogue route.

Include the four questions from each of the twelve starts (48 baseline cases):
“A 1-hour walk with kids”, “A 1-hour bike ride”, “A 2-hour hike to a peak” and
“A nature walk to a restaurant”, each with “from <start>”. Empty approved
coverage is a legitimate result with an honest reason.

Extend with at least these question families and conversational map actions:

1. “A walk with a 5-year-old from Città Alta, under 2 km.”
2. “No asphalt.” Then “Actually, absolutely 0%.” Preserve the updated constraint.
3. “No paved paths, including concrete or cobbles.”
4. “Something shady and quiet.” Which parts are evidenced and which are proxies?
5. “A legal bike loop on gravel, with no difficult descents.”
6. “Reach Canto Alto and be back in two hours.” Do not confuse summit and endpoint.
7. “Which peaks can I visit from Maresana within two hours including return?”
8. “A walk to a trattoria within 45 minutes, then show the way back.”
9. “Does the second route end at the restaurant or just pass nearby?”
10. “Is that venue open on Sunday?” Handle unknown/currentness honestly.
11. “Pass a playground and a fountain, not just either one.”
12. “Visit the playground before the viewpoint.” Do we store order along the route?
13. “How far off the route is that fountain, and can I actually reach it?”
14. “Which route has the most woodland and the least road walking?”
15. “Show only routes using official trail 533.” Treat the number as an example.
16. “Which other activities does this route qualify for, and why?”
17. “Was this route created for families, or does it also fit families?”
18. “Near me.” Use a supplied test location; missing location must prompt for it.
19. “From Alzano.” Resolve the relocated Ranica access transparently.
20. “Which starts can I reach by bus?” Stop existence is not a timetable.
21. Click a POI: “Which approved routes visit this?” Contrast with passing nearby.
22. Click a route: “Show its steepest section and why it is T2.”
23. “Make the second route shorter but keep the peak and asphalt limit.” Choose
    another approved route; do not edit the selected geometry.
24. “Compare these two: child time, ascent, surfaces, return and overlap.”
25. “None match? Show the nearest options and exactly what differs.”
26. “What makes this one panoramic?” Separate observed viewpoints from semantics.
27. “A dog-friendly / stroller / history outing.” No suitability claim until its
    own rules, data and assessments exist.
28. “Hide this route”, “focus the peak”, “show water stops” and “go back to the
    previous selection”. Distinguish transient map state from geographic facts.

Ask me which additional questions matter. Resolve a few consequential ambiguities
at a time; do not give me a long questionnaire before showing useful examples.

## Ontology workshop requirements

Once we agree on the question inventory, propose and compare representations for:

- Stable route identity, exact content version, approval/release and revocation.
  Decide what belongs in nodes, properties and offline evidence documents.
- Creation character versus multiple compatible characters, rule-pack versions,
  assessment context, invalidation and human approval. Consider assessment nodes
  versus relationship properties; justify the choice with actual questions.
- Route distance, ascent/descent, altitude, SAC/MTB difficulty and unknown coverage,
  surface shares, adult/child/cycling time and leg scope. State units and reducers.
- Route versus outing versus outbound/return leg. Avoid multiplying routes just
  to represent a meal stop, but preserve exact separately assessed itineraries.
- StartPoint versus neighbourhood/municipality/Area; geographic membership,
  proximity, aliases and explicit service of a nearby search area.
- POI identity and types: Peak, food venue, viewpoint, playground, water, transit.
  A peak is a POI subtype. One POI can have several supported roles.
- Relationships such as STARTS_AT, ENDS_AT, TARGETS, VISITS and PASSES_NEAR, with
  precise definitions. These names are proposals, not a fixed schema. A peak
  target on a loop is not its endpoint. Nearness does not prove accessible access.
- Distance along a route, visit order, network detour versus straight-line
  distance, entrance evidence and separate POI accesses where needed.
- Habitat/Area and official Trail relationships with length/share and provenance.
- Conversation-selected routes, filters, comparisons and map selection state;
  decide what belongs in session state rather than the territory graph.

Give cardinalities, stable identifiers, units, null/unknown semantics, sources,
version rules and ownership for every proposed field. Prefer derivable metrics
in the approved PostGIS document and a consistent searchable graph projection.
Every model element must support a question or an operational invariant.

## Required semantic search design

Include embedding fields and vector indexes, not merely a future placeholder.
Choose which entities benefit: approved route versions first, then useful POIs
or other entities if a question justifies them. Propose grounded search_text,
embedding, embedding_model, embedding_dimensions, embedding_version,
search_text_hash, source provenance and catalogue release/version metadata.
Pin model/dimensions with each index; do not mix incompatible embeddings.

Generate text only from sourced/approved attributes and measured relationships.
Exclude invented highlights, unsupported suitability and live opening claims.
Define offline embedding generation, regeneration triggers, stale-vector handling,
withdrawal and index-readiness checks during idempotent release/sync.

Use structured hard filtering plus vector recall/ranking. Explain how to avoid
losing valid results when global nearest neighbours are all ineligible: measure
filtered recall, use bounded over-fetch or an eligible-set strategy, and retain
structured search. Similarity can never bypass approval, territory, time,
access, character compatibility or an explicit exclusion. An unavailable index
must be distinguishable from no matching route. Any structured-only fallback
must be explicit and consistent with the product's error policy.

## Final deliverables from this session

1. Agreed question/map-action matrix and a clear supported/deferred boundary.
2. A Mermaid graph diagram, node/relationship dictionary, cardinalities and
   property/unit/unknown catalogue, with decisions justified by question rows.
3. Illustrative graph facts and parameterized read-query examples for find,
   compare, POI/peak roles, follow-ups, hard constraints and honest no-match.
4. Embedding/index design and source-of-truth, version, approval and sync contract.
5. Gold evaluation cases: acceptable route IDs or outcome classes, explanations,
   clarification and constraint carry-over. Use fixtures until real approved
   routes exist; do not invent coverage.
6. Remaining decisions and a minimal implementation sequence after design review.

Both query approaches will use a bounded ReAct agent loop: one generates Cypher
inside a deterministic read/product guard; the other selects deterministic
product operations whose fields populate reviewed parameterized templates.
Do not settle their comparison by assuming one ontology only one can use. Give
both the same approved schema, data and supported product questions.

Start by presenting a small sample of the question matrix and the most important
semantic ambiguities. Continue interactively; do not implement or import data.
