# VaiVia Proposal C: typed query IR, deterministic compiler, exception-only agent

Nov 5, 2026 · @Oscar

## Status and purpose

Proposal C treats VaiVia search as constrained retrieval over a small approved catalogue. One structured LLM call interprets the request, code compiles the validated demand into one reviewed query over a precomputed fit table, and a bounded ReAct loop runs only for exceptions. New arm, proposed after the independent review of A and B; not implemented.

**Hypothesis under test:** C matches B's safety and coverage with fewer model calls and lower latency, and adds new question shapes more cheaply than B's operation catalogue or A's guard grammar.

Proposal A called an internal plan compiler "another experiment, not evidence about LLM-generated Cypher". This is that experiment, evaluated beside A and B under the same contract.

**Owner requirement.** The owner asked for an agentic ReAct design. C keeps a bounded ReAct loop but makes it the exception path. The evaluation's non-agent baseline shows whether always-on agency earns its latency; if it does, C's loop can be made always-on without changing the compiler.

## Product contract (shared by A, B and C)

VaiVia is an English conversational map for Parco dei Colli di Bergamo. It searches only pre-built, human-approved catalogue routes and returns up to three distinct matches with the existing cards and map. No conversational component generates, edits, approves or publishes routes or geometry.

- **Stores.** PostGIS owns geometry, measurements, ordered segments, reviews and exact versions. Neo4j holds a searchable projection of the approved release. PostGIS rechecks every result before display.
- **Characters.** A route has one creation character and independently tested compatible characters. Search uses current compatible assessments unless the user asks about creation provenance.
- **Time.** Every duration states activity, pace and leg basis: whole outing, outbound, return or including return.

| Character | Band | Pace | Basis and extra rules |
| --- | --- | --- | --- |
| Family | 45–75 min | Child walk | Whole outing |
| Bike loop | 50–70 min | Bike | Whole loop |
| Peak outing | 105–135 min | Adult walk | Including return |
| Nature-to-restaurant | 30–60 min | Adult walk | Outbound; ≤20% possible asphalt; return separate |

- **Hard constraints** survive every turn. "No asphalt" defaults to ≤20% possible asphalt, disclosed on the card. Explicit tighter limits or zero override it. Unknown and generic paving count as possible asphalt. "No paving" means zero paving of any kind.
- **Claims.** Forest cover is not guaranteed shade. Opening hours come from source data; unknown hours read "Opening hours unknown — check before you go". No safety guarantees.
- **Outcomes.** Zero matches means no approved route meets the demand, with the evidenced conflict. A database, index or timeout failure means unavailable, never "no routes".
- **Open for the ontology workshop.** What "separate return" means for restaurant outings, and whether the asphalt limit applies to it. The pending Redona/Ranica start relocations.

## Architecture overview

C splits the work into an offline release build and a mostly deterministic request path. The model's only authoring job in the normal case is a typed, closed-schema demand; code turns it into a query.

```mermaid
flowchart TD
  subgraph Offline per approved release
    R[Approved release in PostGIS] --> B[Build fit table, overlap matrix, embeddings]
    B --> S[Read-only serving view or snapshot]
  end
  U[English request + conversation state] --> I[One structured LLM call: observations + draft demand]
  I --> V[Code: resolve, versioned defaults, validate]
  V -->|clarify or unsupported| F
  V -->|complete find_routes: fast path| Q[Compiler: demand to one parameterized query]
  V -->|ambiguous, no match, compare, multi-step| A[Bounded ReAct loop with typed actions]
  A --> Q
  Q --> S
  S --> P[Recheck, rank, hydrate]
  P --> F[Cards and readback, then grounded prose]
```

The three proposals differ on one axis — how much query structure the model authors — and on the agent's role.

| Arm | Model authors | Query construction | Agent role |
| --- | --- | --- | --- |
| Baseline | Nothing new (existing deterministic intents) | Existing templates | None |
| B | A typed action from a closed catalogue | Reviewed base + fragments over Neo4j | Always on; fast path skips the first controller call |
| C | A typed demand in a closed, composable schema | Compiler from reviewed fragments over a flat fit table | Exceptions only |
| A | Restricted Cypher | Model, checked by a guard | Always on |

## Offline release build: the fit table

Each approved release is flattened into a fit table: one row per route version × compatible character × start access point × pace basis, with every hard-rule metric precomputed. Search then becomes a filter over rows, not a graph traversal.

| Column | Meaning |
| --- | --- |
| `route_id`, `version`, `release` | Identity; only the current approved release is loaded |
| `character` | Tested compatible character; creation character kept in a separate column for provenance questions |
| `start_handle` | Reviewed access point |
| `pace`, `basis` | Child walk, adult walk or bike; whole, outbound, return or including return |
| `minutes` | Estimated minutes for that pace and basis |
| `asphalt_upper_share` | Asphalt + unknown + generic paving share (upper bound) |
| `paving_share` | Any paving |
| `ascent_m` | Total ascent |
| `shape` | Loop, out-and-back or one-way |
| `peak_visited_handles` | Peaks the route visits; nearby peaks excluded |
| `venue_destination_handle` | Destination venue for restaurant outings |
| `poi_roles` | Ordered list of POI type, handle and role |
| `forest_share` | Ranking only; not shade |
| `hours_status` | Sourced or unknown |
| `embedding_ref` | Pinned embedding version and text hash |

The build also writes a pairwise overlap matrix for the diversity rule and a manifest with the release hash.

**Build checks.** Every row traces to an approved PostGIS version. Rows that fail a check are excluded and reported, never silently repaired. The build is deterministic: the same release gives the same table hash.

**Size (estimate).** Routes × compatible characters × access points × bases. For a catalogue in the hundreds this stays in the low tens of thousands of rows at most; measure on the first real release.

## Query IR schema

Code lowers every `ValidatedDemand` into a query IR (intermediate representation): a list of typed filters, optional relative and POI conditions, and ranking terms. The model never writes the IR directly; it is derived deterministically, so the same demand always yields the same IR.

Illustrative IR for the family example:

```json
{
  "ir_version": "1",
  "operation": "find_routes",
  "filters": [
    {"field": "character", "op": "eq", "value_ref": "demand.character"},
    {"field": "pace", "op": "eq", "value_ref": "demand.duration.pace"},
    {"field": "basis", "op": "eq", "value_ref": "demand.duration.basis"},
    {"field": "minutes", "op": "between", "value_ref": "demand.duration"},
    {"field": "start_handle", "op": "in", "value_ref": "demand.start.access_handles"},
    {"field": "asphalt_upper_share", "op": "lte", "value_ref": "demand.hard.asphalt_upper_share_max"}
  ],
  "relative": null,
  "poi_conditions": [],
  "rank": [{"kind": "semantic", "text_ref": "demand.soft"}],
  "limit_ref": "server.max_candidates"
}
```

**Rules**

1. Fields and operators come from a closed, versioned registry. Each `(field, op)` pair has exactly one reviewed fragment and one PostGIS checker.
2. Values are references to validated demand or server state, never literals.
3. Filters combine with AND only. Soft preferences appear only in `rank`.
4. Every hard field in the demand produces exactly one filter; the lowering step asserts this.
5. `relative` references a verified card handle and version, a metric and an operator. The compiler reads the reference value from that card's fit row.
6. `poi_conditions` are typed kinds — `contains`, `count_at_least`, `ordered` — evaluated over `poi_roles`. Each kind is a registry entry with its own fragment and checker.
7. An unknown field, operator or condition kind is `unsupported`, never approximated.

## Interpretation call and validation

One JSON-schema-constrained LLM call returns observations and a draft demand; code makes every decision that follows.

**The call returns** observations with evidence span, normalized value and unit, negation and provenance, plus a draft demand that may include `relative` and `poi_conditions` entries. Its output is untrusted input.

**Code then:**

1. Resolves place phrases to reviewed handles; an area expands to all its access points.
2. Maps the outing to a character with versioned rules; the model's suggestion is advisory.
3. Separates hard limits from soft preferences and applies versioned defaults with disclosed origins.
4. Checks completeness for the operation, and detects conflicting or unresolvable fields.
5. Resolves `relative` references to a verified card version and its metric value.
6. Emits an immutable `ValidatedDemand` and its IR, or a typed clarification or unsupported outcome.

The `ValidatedDemand` schema is the same as in Proposals A and B, extended with `poi_conditions`. Field origins record explicit user wording, a retained constraint or a named default with its version.

**Conversation state** keeps hard limits, exclusions, selected card handles and versions, and explicit revisions. Only an explicit user revision changes a standing hard constraint. Relative follow-ups stay inside the character band; if nothing qualifies, results are labelled alternatives.

**Paraphrase invariance** is a tested property: paraphrases of the same request must produce the same `ValidatedDemand`.

## Compiler, fragments and execution

The compiler turns an IR into one parameterized query by AND-composing reviewed static fragments; values are always bound parameters. The IR is store-agnostic, so the same demand compiles to SQL or Cypher.

**Target store (owner decision).** Default proposal: a read-only PostGIS view of the fit table, queried with SQL.

- Every result is rechecked in PostGIS anyway, and search needs one or two hops at most.
- PostgreSQL has real roles: a dedicated role with `SELECT` on the serving view only, plus `statement_timeout`. That is stronger isolation than Neo4j 5 Community offers.
- It removes Neo4j sync staleness from the search path.

If the ontology workshop finds a genuine multi-hop search need, compile to Cypher against the Neo4j projection instead, with the serving-instance isolation described in Proposals A and B.

Illustrative compiled SQL for the family example:

```sql
-- base: find_routes over the fit view
SELECT route_id, version, start_handle, minutes
FROM serving.route_fit
WHERE character = $1 AND pace = $2 AND basis = $3
  AND minutes BETWEEN $4 AND $5      -- fragment: minutes / between
  AND start_handle = ANY($6)         -- fragment: start_handle / in
  AND asphalt_upper_share <= $7      -- fragment: asphalt_upper_share / lte
LIMIT $8;
```

**Checks**

- Property tests generate demands, compile them and assert one predicate per hard field. The same AST policy idea as Proposal A's guard, applied to generated text: a SQL parser for the SQL target, the Cypher grammar for the Cypher target.
- The serving role's privileges are the control. A session-level read-only default is only a convenience, since a session can override it.
- **Recheck.** Fit rows come from approved PostGIS versions of the same release. The recheck still verifies version, release and every hard rule against the authoritative tables before display (defense in depth).
- Ranking, diversity (pairwise overlap from the build matrix) and hydration are shared code, identical across arms.

## Fast path and exception-only agent loop

A complete `find_routes` demand goes straight from validation to query to cards; the ReAct loop runs only when the request needs decisions.

**Fast path:** interpretation → validation → compile → execute → recheck → cards. One more model call then writes the grounded prose. Estimate: one model call before cards, two per turn.

**The loop is entered when:**

- A place is ambiguous and needs more than one clarification step.
- No route matches (diagnosis, then alternatives).
- The user asks to compare or explain selected cards.
- A follow-up needs several steps, such as resolving a new start and then searching relative to a card.
- A tool fails and the next step needs a decision.

**Loop tools** are the same typed actions as Proposal B: `resolve_place`, `nearby_starts`, `find_routes`, `semantic_rank`, `route_details`, `compare_routes`, `explain_match`, `diagnose_no_match`, plus map focus actions. The loop can never write queries, change hard limits or gain capabilities.

| Budget (per turn unless noted) | Value |
| --- | --- |
| Model calls | 6 |
| Tool calls | 8 |
| Repairs (fields only) | 1 |
| Candidates per retrieval | 100 |
| Tool payload | 128 KiB |
| Query execution | 500 ms |
| Overall deadline | 10 s |

The limits are identical to A and B for comparability. C is expected to use far fewer of them on the fast path; the evaluation measures this rather than assuming it.

## No match, alternatives, semantics and extension

The flat fit table makes no-match diagnosis exact and cheap, and keeps semantic ranking out of eligibility.

**No match.** Rerun the IR with each filter removed in turn and count rows. A filter whose removal alone yields routes is reported as blocking, with the counts as evidence. If no single removal helps, say so and offer to try pairs. Alternatives come from a separate typed envelope that records each differing constraint and is labelled on every card. The original demand never changes. Approval, legal access and assessed character rules stay invariant.

**Semantics.** Embeddings are built offline from approved facts and pinned to model, dimensions and text hash. Ranking computes exact similarity over the hard-eligible rows only; similarity never adds a row. An unavailable index means unavailable or an explicitly labelled structured-only result, never "no routes".

**Adding a question shape** is a fixed, reviewable change:

1. Registry entry for the new field, operator or POI condition kind.
2. Its fragment and its PostGIS checker.
3. A fit-table column, if the fact is not precomputed yet.
4. Unit and property tests, plus new cases in the shared evaluation.

The evaluation's change-cost exercise measures this against A (guard grammar change) and B (new operation or fragment).

## Walkthroughs

Most scenarios run on the fast path; the loop handles ambiguity, comparison, follow-ups and no match. Model-call counts are estimates.

| Scenario | Path | Model calls before cards | Expected outcome |
| --- | --- | --- | --- |
| Family: "a walk with my 5-year-old from Città Alta, no asphalt" | Fast path; area → access points; defaults disclosed | 1 | Up to 3 cards with start, time basis and asphalt disclosure |
| Summit loop: "a loop up to a summit, about two hours" | Fast path; shape = loop and peak visited as filters | 1 | Out-and-back and nearby-peak routes excluded |
| Restaurant: "through the woods to a restaurant for lunch, then back" | Fast path; venue destination, outbound basis; woodland in rank | 1 | Outbound time shown; return separate or unknown until the ontology settles it; hours sourced or "unknown" |
| Ambiguous start | Validation returns `clarify`; loop only if the answer still leaves options | 1 | One question listing the disjoint areas |
| Map follow-up: "make the second one shorter" | Fast path; `relative` resolved to card 2's fit row | 1 | Shorter route inside the band, or labelled alternatives |
| Compare: "compare the first two" | Loop: `compare_routes` | 2 | Same-basis metrics and overlap |
| No match: family walk with "no paving at all" | Fast path finds nothing → loop: `diagnose_no_match` | 2 | Paving named as blocking with counts; alternatives labelled |
| Malicious POI text in a venue description | No path change; text is a typed field | — | Demand unchanged; response validator rejects unsupported claims; logged as injection |

## Risks, open questions and prerequisites

C's main risk is schema design: questions the registry does not anticipate are unsupported until someone adds them.

| Risk | Mitigation |
| --- | --- |
| Unanticipated question shapes | Run Proposal A offline over logged or synthetic questions to discover shapes; add them through the extension process |
| Fit-table growth with more starts, characters or bases | Measure row count per release; add indexes on the filter columns; revisit if row count passes what brute-force semantic scoring handles |
| Denormalized facts drift from PostGIS | Rebuilt only from an approved release; deterministic build hash; recheck before display |
| Owner's agentic requirement | Exception-only loop is a measured choice; the baseline comparison decides whether always-on agency is worth its latency |

**Open questions for the owner**

- Target store: PostGIS view (proposed) or the Neo4j projection.
- Initial `poi_conditions` kinds.
- What "separate return" means for restaurant outings (shared with A and B).
- The diversity overlap formula (shared with A and B).

**Prerequisites**

- [ ] Ontology frozen; field and operator registry approved.
- [ ] Fit-table build implemented with traceability checks.
- [ ] Serving role with `SELECT` on the view only and a statement timeout, verified in suite S5.
- [ ] Compiler property tests pass.
- [ ] Live model credentials renewed (currently expired; no live run yet).

## Evaluation and independent review

C is evaluated only through the shared evaluation module (VaiVia query-builder evaluation module), unchanged for every arm. C-specific readings: model calls and latency to cards on the fast path, how often the loop is entered, capability gaps, and change cost for a new question shape.

**Review prompt** — copy this whole document into a separate session with this instruction:

> Review Proposal C as a skeptical backend and search architect. Do not implement. Treat the product contract as fixed. Check that the fit table can represent every hard rule without loss, that IR lowering is deterministic and complete, and that the fast path never skips a check the loop would perform. Challenge the choice of PostGIS versus Neo4j as the target store. Walk through the section 10 scenarios. Identify question shapes the registry cannot express and estimate their cost to add. Compare with A and B only under the shared evaluation contract; do not assume any approach wins. Return blockers, refinements and a revised proposal for owner review.
