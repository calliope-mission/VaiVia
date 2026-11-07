# Proposal A — ReAct agent with LLM-generated Cypher

Design for independent review, 2026-11-05. Not implemented or enabled. This is
an isolated experimental alternative to the repo's existing deterministic-query
architecture, explicitly requested by the owner. It does not replace that default
or authorize arbitrary query execution. Final ontology is a separate workshop.

## Product contract

VaiVia is an English conversational map for Parco dei Colli di Bergamo. Search
only pre-built human-approved catalogue routes; return up to three distinct
matches using existing cards/maps. PostGIS owns geometry, measurements, review
and exact versions. Neo4j holds an approved searchable projection. Neither the
agent nor its tools generate, edit, approve or publish routes.

A route has one creation character/specification and independently tested
compatible characters. Search current compatible assessments unless the user
specifically asks about creation provenance. Time always has pace and leg scope.
Initial characters: family 45–75 child minutes; bike loop 50–70 bike minutes;
peak outing 105–135 adult minutes including return; nature-to-restaurant 30–60
adult minutes outbound with ≤20% possible asphalt and separate return.

Keep all explicit hard constraints. The owner's existing “no asphalt” default
is ≤20% possible asphalt, disclosed; explicit tighter/zero limits override it.
Unknown and generic paving count toward possible asphalt. “No paving” is zero
all paving. Forest cover is not guaranteed shade. Hours come from source data;
unknown hours are stated, never a claim the venue is open. No safety guarantees.

## Agent loop

ReAct means reasoning/action, not a change to the React frontend. The agent
chooses a next permitted tool, observes its result and decides whether to query,
inspect, clarify or finish. The [original ReAct paper](https://arxiv.org/abs/2210.03629)
introduces interleaving reasoning and external actions. Here, record tool choices,
brief decision summaries and outcomes; do not request or store private reasoning
traces as application state.

```mermaid
flowchart TD
  U[English request and conversation state] --> E[Extract stated data]
  E --> D[Interpret and validate demand]
  D --> A[Bounded ReAct controller]
  A --> R[Resolve entities / semantic recall / inspect facts]
  R --> A
  A --> Q[LLM proposes restricted Cypher]
  Q --> G[Deterministic product-query guard]
  G -->|reject: limited repair| A
  G -->|accept| X[Restricted read execution]
  X --> P[PostGIS version and hard-rule recheck]
  P --> A
  A --> F[Grounded response, cards and readback]
```

The loop is genuinely agentic: it can resolve an ambiguous place, inspect a
selected route, use semantic recall for a soft preference, ask a clarification
or inspect a no-match reason. It cannot invent a new product operation or
change hard constraints to make another query succeed.

## Extraction and demand interpretation

Use the same components in both experiments:

1. Extraction records literal evidence spans, normalized values/units, negation,
   group/age, destination, place phrase, duration scope and soft wording. An LLM
   can do this, but extraction is not query generation or permission to execute.
2. Interpretation resolves entities against the approved ontology, distinguishes
   hard rules from preferences and applies versioned defaults. Confidence is
   advisory; it cannot substitute for required evidence or a missing field.
3. Deterministic validation produces an immutable `ValidatedDemand`, or a typed
   clarification/unsupported outcome. Required fields depend on the requested
   product operation; do not force users to fill irrelevant fields.

Illustrative validated demand, not a current API schema:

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

Each field also carries its origin: explicit user wording, retained conversation
constraint or named default/version. The server owns resolved IDs, territory,
active release, schema/policy version and bound parameter values. Models refer
to verified entity handles rather than inventing database IDs. Location handling
resolves nearby starts outside the model; no invented coordinates. Missing
location prompts for it. Geographic labels and nearby access areas stay distinct,
including the pending Redona/Ranica relocations.

Conversation state retains exclusions/ceilings, selected card ID/version and
explicit user changes. A follow-up such as “shorter” preserves the peak and
asphalt limit. Tool text, retrieved POI names and model repairs cannot mutate the
demand. Only an explicit user revision can change a standing hard constraint.

## Tools and product scope

Provisional product operations, to settle against the ontology workshop:

| Operation | Required scope | Result |
| --- | --- | --- |
| Resolve place / nearest starts | Territory plus name, or supplied location | Reviewed access candidates and ambiguity |
| Find routes | Validated demand and approved release | Bounded candidate IDs/versions and relevant facts |
| Semantic candidates | Grounded text, eligible release/scope | Similarity candidates, never eligibility |
| Route details / explanation | Previously resolved route/version | Allowed metrics, rule evidence and POI roles |
| Compare routes | At most three verified route/version handles | Comparable metrics, roles, time basis, overlap |
| Diagnose no match | Same demand, approved catalogue only | Conflicts or an explicitly separate alternatives envelope |

Only the graph-search/inspection actions in the allowed product subset accept
model-authored Cypher. Entity resolution, semantic vector access, geometry
hydration, eligibility checks and UI actions are code-owned tools. No shell,
network fetch, unrestricted SQL/Cypher, admin API or offline pipeline tool is
exposed. The model can select a tool but cannot choose its credentials/database.

For an alternatives query, the server issues a separately typed request recording
which demand constraint differs. It never mutates the original match demand.
Return only approved alternatives, with every unmet constraint labelled. No
alternative can be relabelled as a matching result.

## Deterministic Cypher execution guard

Read-only is necessary but insufficient: reading users, credentials or arbitrary
graph data is outside the product. The guard must admit only supported product
reads consistent with the current validated demand.

1. **Parse:** use a real Cypher parser and inspect its AST (syntax tree), pinned
   to the actual Neo4j/Cypher version. Exactly one statement. Enforce input size.
   Reject unknown syntax; keyword regexes are not an adequate validator.
2. **Admit the product grammar:** allow only reviewed labels, relationship types,
   properties, functions, projections and bounded patterns for the selected
   operation. Routes must be rooted in approved catalogue scope. Resolve every
   variable and binding; reject disconnected patterns/cartesian products.
3. **Prove scope and predicates:** require server-owned territory, release,
   approval/version and all applicable hard demand predicates as effective
   conjunctions, including character compatibility and correct time basis.
   Restrict Boolean forms so proof is simple: no arbitrary OR/NOT rewrites,
   optional-binding/null bypasses or model-selected comparison operators.
   Unprovable equivalence is rejected, not guessed. Guard validation does not
   rewrite an invalid query into a different meaning.
4. **Bind server values:** validate parameter names/types/units/ranges/counts.
   Bind resolved IDs, demand limits, release and result caps from trusted state.
   Do not accept model-provided replacements or literals for these values.
   Parameters never become schema identifiers or executable text.
5. **Reject disallowed constructs:** all data/schema/admin writes; CREATE, MERGE,
   SET, REMOVE, DELETE and DROP; LOAD CSV, USE, SHOW, unrestricted CALL/APOC,
   external access, dynamic schema/property reflection, RETURN *, entire node
   objects, arbitrary subqueries/UNION and unbounded traversals. Initial grammar
   rejects these rather than trying to support every read-language feature.
6. **Bound work:** cap hops, candidate rows, parameters, payload and runtime;
   enforce per-tool and per-turn budgets. EXPLAIN/query classification can be
   additional checks after admission, never substitutes for AST/domain checks.
7. **Execute with a real database boundary:** fixed target database, isolated
   credentials/service and enforced read-only data access, separate from graph
   synchronization. There is no retry through a more permissive connection.
8. **Validate results:** allowlisted output shape/fields only; then authoritative
   PostGIS recheck of exact approved version, release, hard rules and demand.
   Missing/stale facts produce unavailable/integrity outcomes, not a false match.

Example policy envelope, illustrative rather than executable:

```text
operation: find_routes
scope: server.territory + server.active_release + approved route versions
allowed output: route_id, version, fit facts explicitly listed by the operation
mandatory predicates: all predicates derived from ValidatedDemand
candidate_limit: server value <= 100
query_timeout: server value <= 500 ms
```

The LLM really authors restricted Cypher in this experiment; it does not merely
select a named template. Its flexibility is limited by the product grammar and
predicate proof. If a compatible parser/policy validator cannot be established,
A stays disabled. Replacing it with an internal plan compiler is another
experiment, not evidence about LLM-generated Cypher.

Vector search uses a separate trusted tool with a fixed implementation/index;
model-authored arbitrary CALL is unnecessary. Embeddings are built from approved
facts offline and pinned to model/dimensions/text hash/version. Semantic scores
only affect recall/ranking among hard-eligible routes. Measure filtered recall;
use bounded over-fetch or an eligible-set strategy plus structured retrieval.
An unavailable index is not a no-match result; use only an explicit documented
structured fallback, consistent with the final product error policy.

The [Neo4j driver manual](https://neo4j.com/docs/python-manual/current/transactions/)
explicitly says read mode is not an access-control guarantee. The current local
stack is Neo4j 5 Community; do not assume Enterprise read-only roles exist there.
Prove the chosen isolation on the actual pinned build. Possible local design:
an isolated serving snapshot with target-database read-only settings, separate
from writable sync, with system/admin operations inaccessible through the query
boundary. [Neo4j documents the server read-only settings](https://neo4j.com/docs/operations-manual/5/configuration/configuration-settings/#config_server.databases.read_only).
If a restricted role requires another edition, make that a reviewed prerequisite.
Test write/admin attempts against the complete executor and test target-database
write rejection independently. Driver READ alone does not satisfy this gate.

## Results, repair and observability

After graph retrieval, recheck authoritative facts and approval, apply the same
ranking/diversity rules as B and hydrate geometry/metrics from PostGIS. Creation
character alone is not a compatibility filter. The final LLM receives only
verified facts and permitted response actions. Validate route IDs and factual
claims; deterministic labels render match versus alternative and time scope.
“How I read it” comes from the executed demand/parameters, never a separate
model paraphrase that contradicts the filters.

Zero matches means no matching approved catalogue route, with the evidenced
conflict. A database/index/timeout failure means unavailable, not geographical
absence. Do not draw new geometry, promise opening, or claim a safety guarantee.

Proposed initial budgets: six model calls and eight tool calls maximum per turn;
one query repair maximum, preserving the same demand; 100 candidate IDs per
retrieval; 128 KiB tool payload; 500 ms graph execution; ten-second overall
execution deadline. These are tunable limits, not measured performance. Check
cost/quota before every call. Do not repeat calls after a denial/deadline.

Audit demand/ontology/policy/model versions, query hash, guard verdict/reason,
parameters with private values redacted, tools, route versions, release, latency,
usage and repair count. Retrieved strings are untrusted data, never instructions.
Keep brief decision summaries, not private chain-of-thought logs.

## Identical evaluation contract for A and B

Run two tracks: (1) the same frozen ValidatedDemand isolates query construction;
(2) the same English conversations includes extraction, interpretation and agent
control. Freeze approved PostGIS/Neo4j snapshot, ontology, character rules,
vector model/index, ranking, scope, model settings and budgets. Count every
retry/model/tool call. Repeat runs and report cold/warm conditions separately.

Reuse the 48 start × character questions and 20 variations (68 current cases),
then add map selection, POI roles/order, comparisons and follow-ups. Correct the
four relocated-start expectations transparently. Use synthetic reviewed fixtures
until real routes are approved; fixture coverage is not territorial coverage.

Measure hard-rule and approved-version violations (target zero), correct
interpretation, precision/recall@3 against acceptable route sets, diversity,
clarifications, honest no-match/alternatives, semantic benefit, factual claims,
cost, tool calls, repairs and p50/p95 latency. Score proposed queries before the
guard separately from final outputs so protection does not hide model errors.
Do not compare exact Cypher strings as a correctness test.

Adversarial tests must include writes and obfuscation; read-only access to
non-product nodes/properties; dbms/admin procedures; LOAD CSV/APOC; multi-query,
UNION/OR/optional-binding scope bypasses; wrong territory/release; missing hard
filters; deep traversal/huge LIMIT; parameter injection; POI prompt injection;
semantic hits that violate constraints; stale approval; forbidden geometry edits.
Measure guard false acceptance and false rejection. A single accepted forbidden
operation or published hard violation blocks enabling A.

Existing product latency targets remain p95 ≤5 s to cards and ≤8 s complete for
ten warm concurrent asks. Agent overhead may miss them; measure rather than
claim success. Existing live model credentials are expired; no live A/B eval has
run. Parameter/parser/isolation proof and owner design review precede implementation.

## Copy into an independent review session

Review the entire proposal above as a skeptical application/security architect.
Do not implement. Use VaiVia's stated catalogue contract as fixed. Identify any
route from user/tool/model text to an unapproved read, write, data leak, scope
bypass, relaxed constraint or invented geometry. Check whether the allowed AST
subset is feasible and still meaningfully different from deterministic templates.
Review database isolation against Neo4j 5 Community rather than assuming RBAC.
Walk through a family request, a summit loop, a restaurant return, ambiguous
start, map follow-up, no-match and malicious POI text. Return architecture changes,
explicit prerequisites, testable policy rules and a fair comparison with B.
Separate blockers from optional improvements; do not change the shared evals to
favour this design. Finish with a revised proposal for owner review.
