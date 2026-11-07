# Proposal B — ReAct agent with deterministic catalogue queries

Design for independent review, 2026-11-05. Not implemented as an agent or enabled.
Reuse existing structured intents, parameterized query infrastructure, catalogue
matching and route hydration. Final ontology and agent design need review first.
This document is self-contained for a separate review session.

## Product contract

VaiVia is an English conversational map for Parco dei Colli di Bergamo. It
retrieves pre-built human-approved catalogue routes and draws up to three
distinct results with the current cards/map. PostGIS owns geometry, measurements,
ordered segments, reviews and exact versions; Neo4j projects approved catalogue
releases for search. No conversational tool generates or edits geometry.

A route has exactly one creation character/specification and can pass independent
compatibility tests for others. Search current compatibility unless the question
specifically asks about creation provenance. Time includes activity, pace and
whole/outbound/return basis. Initial characters: family 45–75 child minutes;
bike loop 50–70 bike minutes; peak outing 105–135 adult minutes including return;
nature-to-restaurant 30–60 adult minutes outbound, ≤20% possible asphalt, separate
return. Character parameters remain under review before route generation.

Keep all hard constraints. The owner's current “no asphalt” interpretation is
≤20% possible asphalt, visibly disclosed; explicit tighter limits/zero override
it. Unknown/generic paving counts toward possible asphalt. “No paving” means
zero all paving. Forest share is not proof of continuous shade. Show sourced
opening hours or “Opening hours unknown — check before you go”; never promise
opening or safety. The graph and semantic similarity never override these rules.

## Agent loop and responsibility boundary

This is a ReAct reasoning/action agent, not a change to the React frontend.
The [original ReAct paper](https://arxiv.org/abs/2210.03629) interleaves reasoning
with external actions. Here the controller chooses tools, observes results,
resolves ambiguity and can change its retrieval strategy within the demand.
Record tool decisions and brief summaries, not private chain-of-thought traces.

```mermaid
flowchart TD
  U[English request and conversation state] --> E[Extract stated data]
  E --> I[Interpret demand and resolve entities]
  I --> V[Deterministic demand validation]
  V --> A[Bounded ReAct controller]
  A --> T[Choose typed product action]
  T --> C[Deterministic completeness and template selection]
  C -->|missing / unsupported| A
  C --> Q[Bind values to reviewed query]
  Q --> X[Restricted execution and authoritative recheck]
  X --> A
  A --> F[Grounded response, cards and readback]
```

The agent can resolve “Città Alta”, ask which place is intended, use semantic
recall for woodland wording, compare selected routes or inspect a no-match
reason. It cannot write Cypher, select a raw internal query name, alter the
supported query catalogue, change hard limits or gain new capabilities.
A fixed single function call without tool observations would not satisfy the
requested agentic design.

## Layer 1 — extract data

Produce typed observations grounded in the English question: place phrase,
activity, duration and scope, party/age, peak/venue destination, shape, exclusions,
explicit numerical bounds, soft preferences and follow-up references. Record
the evidence span, normalized units, negation and provenance of each value.
An LLM may extract these observations. Treat its output as untrusted input.

For “a walk with my 5-year-old from Città Alta, no asphalt”, extraction identifies
walking, age 5, named start and the exclusion phrase. It does not invent route
IDs, coordinates, opening hours or a duration the user never stated.

## Layer 2 — interpret demand

Combine observations with retained conversation constraints and reviewed policy:
map the outing to a character if justified; distinguish hard limits from soft
preferences; resolve places/POIs; choose pace and leg basis; apply explicit,
versioned defaults. If a family request uses its default duration band, disclose
that origin. If the scope is ambiguous, clarify rather than silently choosing
outbound versus round-trip. Confidence is advisory, not evidence of correctness.

Server validation produces an immutable `ValidatedDemand` or a typed clarification
or unsupported outcome. Keep field origins: explicit user phrase, retained
constraint or default/version. Server-owned values include active territory,
release, reviewed start IDs, schema/policy version and max result count.
Location resolves to nearest reviewed starts outside the model; missing location
prompts for it. Never invent coordinates or silently alias Ranica to Alzano.

Illustrative validated demand, not the current API schema:

```json
{
  "operation": "find_routes",
  "activity": "walk",
  "character": "family_1h",
  "party": {"kind": "children", "age_years": 5},
  "duration": {"min_minutes": 45, "max_minutes": 75,
    "pace": "child_walk", "basis": "whole_outing"},
  "start": {"kind": "named", "phrase": "Città Alta"},
  "hard": {"asphalt_upper_share_max": 0.2},
  "soft": ["woodland"],
  "interpretation_notes": ["No asphalt: up to 20% possible asphalt"]
}
```

Conversation state retains selected card ID/version, exclusions, ceilings,
destination and explicit user revisions. “Make the second one shorter” retains
its peak/asphalt requirements and selects another approved route. Retrieved
text and tool observations cannot silently rewrite the standing demand.

## Layer 3 — deterministic query builder

The agent chooses a public typed product action. Python checks its fields,
selects a reviewed internal template and binds validated values. This is the
function boundary requested by the owner: enough required values must exist
before filling one of the catalogue queries. No text-to-Cypher step exists.

Proposed operation catalogue, subject to ontology review:

| Public action | Required inputs / defaults | Internal query family | Outcome |
| --- | --- | --- | --- |
| Resolve place | Place phrase, territory | Reviewed start/area/POI lookup | Resolved handles or ambiguity |
| Nearby starts | Supplied location; server count cap | Reviewed spatial start lookup | Nearby access candidates, not inferred service |
| Find routes | Character or activity; defined duration policy/basis where filtering by time; start mode; hard limits | Approved compatible route search | Bounded candidates with fit facts |
| Semantic candidates | Grounded text, approved scope and embedding version | Code-owned vector retrieval | Similarity recall, not eligibility |
| Route details | Verified route/version handle | Approved detail/evidence projection | Metrics, POIs, rule assessments |
| Compare routes | Two or three verified handles | Comparison projection | Same-basis metrics and differences |
| Explain match | Verified route/version plus executed demand | Rule/fact explanation | Evidence for match or conflict |
| Diagnose no match | Original demand and approved snapshot | Bounded conflict/alternative queries | Honest cause and explicitly separate alternatives |

Required fields are operation-specific. Missing start can explicitly mean all
reviewed starts, with that default in the readback. A nearest-start request
requires a real location. A comparison requires verified selected handles.
Activity-only discovery need not invent a duration: it uses an explicitly
supported discovery operation or asks a clarification. Unknown required time
basis, unresolved conflicting places or missing evidence is not silently filled.

Compiler contract, pseudocode:

```python
# Model emits ProductAction, never query text or internal template names.
def compile_action(action, demand, server_scope):
    validate_action_schema(action)
    require_permitted_operation(action, demand)
    require_complete_fields(action, demand)
    require_no_constraint_relaxation(action, demand)
    template = reviewed_registry.select(action.kind, demand.filter_shape)
    params = build_typed_parameters(demand, server_scope)
    validate_parameters(template, params)
    return QueryPlan(template=template, parameters=params,
                     demand_hash=demand.hash, scope=server_scope)
```

Templates live in reviewed `.cypher` files and execute with actual bound
parameters, never string substitution. Template selection is deterministic from
typed action and supported field shape; it is not a model-authored template ID.
For combinatorial filters, use reviewed optional parameter predicates or fixed
reviewed fragments with full test coverage, not arbitrary model expressions.
Unknown fields/unsupported combinations return typed unsupported/clarify results;
there is no fallback to generated Cypher. Changes to the query catalogue require
normal code review and evaluation.

`QueryPlan` records the exact template version, applied predicates, parameters,
release and demand hash so “How I read it” reflects execution. Separate requests
asking about creation character use creation provenance; ordinary suitability
search uses tested compatible characters and the matching time context.

## Agent tools, semantics and execution

Expose only the typed actions above plus small permitted map actions such as
focus a verified route or POI. The model has no direct database credential,
unrestricted query, shell, network fetch, admin, approval or route-building tool.
UI selection is transient session state, not a new territory fact.

Semantic retrieval is a code-owned tool using a fixed index and embedding
contract, built offline from sourced approved attributes. Pin model, dimensions,
text hash, embedding and release versions. Measure filtered recall; use bounded
over-fetch/eligible-set strategy plus structured retrieval. Similarity can
improve soft recall/rank but cannot waive hard constraints or make unknown
suitability true. An unavailable index is distinct from no matching route;
any structured-only fallback must be explicit in the product error policy.

Every template enforces product domain, approval, territory/release and version
scope. Validate template ASTs in build-time checks against the allowed schema,
read operations, bounded traversals, field projections and result limits. At
runtime permit only loaded reviewed templates and typed parameters. Values
remain data; no dynamic labels, property names, query expressions or raw IDs
from the model become executable syntax.

Use a fixed database and restricted serving access separate from sync/admin.
The [Neo4j driver documentation](https://neo4j.com/docs/python-manual/current/transactions/)
says READ mode is not an access-control guarantee; enforce actual database
restrictions. The current local stack is Neo4j 5 Community: validate server
read-only serving-snapshot settings rather than assuming Enterprise roles.
If a different edition/role is required, review it explicitly. Verify writes
fail at the target database and admin/system operations cannot enter the product
executor. [Read-only settings are documented here](https://neo4j.com/docs/operations-manual/5/configuration/configuration-settings/#config_server.databases.read_only).

Graph results undergo the same authoritative PostGIS approval/version/release,
hard-rule and demand checks as A. Retrieve geometry and displayed measurements
from that exact version. Apply common ranking and <40% shorter-unique-ground
overlap policy; return up to three matches. A hydration/integrity failure means
unavailable, not an empty catalogue result.

## No match, explanations and stopping

Use code-owned diagnosis to identify which approved-catalogue constraints cannot
be jointly met. Return evidence-backed conflict reasons. To inspect alternatives,
create a separate typed alternatives envelope that records the differing user
constraints; never modify the original demand. Approval, legal access and the
route's assessed character hard rules remain publication invariants. If proposing
a different character or time scope, label that difference explicitly.

The final LLM explains only verified facts and allowed actions. Validate IDs and
claims. Deterministic rendering owns match/alternative labels, exact differences,
estimated-time basis, unknown hours and “How I read it” from the executed demand.
It cannot turn a nearby POI into a visit or a peak target into the endpoint.

Proposed budgets, identical to A: maximum six model calls and eight tool calls
per turn, one repair maximum, 100 candidate IDs per retrieval, 128 KiB payload,
500 ms graph execution and ten-second overall deadline. B repairs missing/invalid
fields or action selection, never Cypher. Check quota before every model call.
Timeouts/provider failures are unavailable outcomes, not “no routes exist”.

Log demand/template/ontology/policy/model versions, redacted parameters, tool
choices, release, returned route versions, timing, usage and repair count.
Retrieved POI/venue text is untrusted data, not instructions. Do not log private
chain-of-thought. The agent cannot call a more permissive fallback after denial.

## Identical evaluation contract for A and B

Two tracks: (1) identical frozen ValidatedDemand isolates query construction;
(2) identical English conversations includes extraction, interpretation and
agent control. Freeze approved PostGIS/Neo4j snapshot, ontology, character rules,
vector model/index, ranking, scope, model settings and budgets. Count all repairs,
retries and model/tool calls; repeat runs and distinguish cold/warm conditions.

Reuse the 48 start × character questions plus 20 variations (68 existing cases),
then add map selection, POI roles/order, comparisons and follow-ups. Correct the
four relocated-start expectations explicitly. Until real routes are approved,
use reviewed synthetic fixtures and do not claim territorial coverage.

Measure hard-rule and approved-version violations (zero required), correct
interpretation, precision/recall@3 against acceptable routes, diversity,
clarifications, honest no-match/alternatives, semantic benefit, factual claims,
cost, tool calls, repairs and p50/p95 latency. Evaluate proposed actions/plans
before protection separately from final user output. Compare route outcomes,
not exact Cypher strings. B's unsupported operation is a capability gap, not a
successful answer; measure that honestly alongside A's guard rejections.

Adversarial tests: write/obfuscated query requests, raw query/template names in
fields, non-product reads, dbms/admin/APOC/LOAD CSV, wrong release/territory,
missing hard limits, parameter/schema injection, huge limits, POI prompt
injection, ineligible vector hits, stale approval, malicious map handles and
requests to edit geometry. Also measure legitimate requests rejected because
B lacks a needed product operation. Any forbidden operation accepted or hard
violation published blocks enabling the design.

Existing targets: p95 ≤5 s to cards, ≤8 s complete for ten warm concurrent asks.
ReAct overhead must be measured. Live model credentials are currently expired;
no live A/B comparison has run. Offline fixtures do not prove model accuracy.

## Recommendation and independent review prompt

B is the proposed production default because the query surface is reviewable
and it builds on existing structured intents/templates. That is a design
hypothesis, not a measured victory. Test whether its operation catalogue can
support the question matrix without a proliferation of brittle templates.
Keep A as an isolated comparison until guard feasibility and shared evals justify
any wider use. Both designs await owner review before implementation.

Copy this whole document into a separate session and use this instruction:

Review this ReAct proposal as a skeptical conversational-product/backend
architect. Do not implement. Check whether extraction and interpretation are
separate enough, field completeness is explicit, hard constraints survive
follow-ups, and template selection is actually deterministic. Walk through a
family request, peak loop, restaurant outbound/return, ambiguous start, map
comparison, semantic preference and honest no-match. Find capability gaps and
unnecessary agent steps. Propose the smallest typed operation catalogue that
supports the agreed questions, with example fields, templates and error outcomes.
Challenge the restriction/version/evidence boundaries and injection handling.
Compare with LLM-generated Cypher using exactly the shared evaluation contract;
do not assume either approach wins. Return blockers, refinements and a revised
proposal for owner review.
