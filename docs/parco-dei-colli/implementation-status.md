# Parco dei Colli implementation status — 2026-11-07

The approved software is implemented on `parco-dei-colli`. The catalogue remains
unpublished pending actual start, evidence, calibration and route reviews. The
owner's existing edits to `CLAUDE.md` are outside this work. `main` and vaivia.dev
have not been changed or deployed.

The [operating guide](../parco-dei-colli.md) describes the commands and review
workflow. The local console is **http://127.0.0.1:59336**; restart it with
`./infra/parco.ps1 admin` if it is no longer running.

## Implemented

| Part | Result and principal entry points |
|---|---|
| Inputs and network | Existing PostGIS ingestion, regional terrain/overlays, network report and provenance are reused. The owner's exact network approval and eight start approvals are imported. The four requested replacement accesses have concrete mapped proposals, separate landmark references and review panels. See `data/parco_dei_colli/` and `pipeline/catalogue/relocations.py`. |
| Characters and generation | Reviewed revision 3 is in `characters.yaml`; legacy defaults are archived separately. Section-based unrounded walking/child/bicycle estimates, exact gradient windows, conservative possible-asphalt bounds, bounded pgRouting recipes, connected destinations, measured return legs and strict diversity are implemented. Each route retains its creation character and receives independent assessments for other characters. See `shared/routes/vaivia_routes/catalogue.py` and `pipeline/catalogue/generate.py`. |
| Admin and approval | The console has 48 coverage cells, feasibility, paginated candidate queues, maps/profiles, per-rule measured values/thresholds/units/evidence, clickable failure locations, segment attestations and reassessment jobs. Failed/unknown hard rules block approval on both client and server. Approval binds an exact route version and character assessment; stale reviews cannot restore superseded versions. See `pipeline/catalogue/admin.py`, `assessments.py` and `store.py`. |
| Publication and ontology | PostGIS stores ordered legs/segments, immutable releases, metrics, provenance and current approval state. Idempotent Neo4j projection separates creation and approved compatibility, visits/proximity/design destinations, ordered POI visits, trails, habitats and starts. Geometry stays in PostGIS. Factual embedding fields/cache/version checks and an explicitly budgeted embedding command are provided. Migrations are `0011`–`0018`; see `publication.py`, `sync_reviewed.py` and `catalogue_projection.py`. |
| Query experiments | A uses model-authored Cypher with a deterministic pinned-parser product guard and server EXPLAIN; B uses reviewed deterministic Cypher fragments; C compiles typed IR to a restricted PostGIS fit view. All share typed demand interpretation, Boolean/leg/pace semantics, current PostGIS rechecks, ranking, diversity, a total three-card cap, explicit alternatives and code-grounded readback. All agent loops have shared call, repair, payload, time and spending limits. See `backend/catalogue_query/`. |
| Serving and UI | A separate read-only, internal-only graph snapshot must pass readiness checks. C's reader has only the fit-view privileges. Experimental app use is opt-in; the default pack path is retained. Existing cards/maps support the English examples, exact version/character views, separate returns, sourced venue hours, grouped results and explicit nonmatches. Fixture readiness is rejected by application startup and real-release activation. |
| Evaluation | The frozen baseline and A/B/C share S0–S6 interfaces, manifests, traces, paired statistics, gates, pass-five calculations, cost accounting and ADR reports. Model/price/source/artifact pins and independently reviewed held-out labels are enforced. Warm-ups and cold failures are retained separately. Nothing chooses a default winner automatically. See `backend/evals/` and the committed [pre-registration](../adr/query-builder-preregistration.md). |

## Verification

| Check | Evidence |
|---|---|
| Full repository check | `infra/check.sh --all`: **1,143 passed**, one optional shared test skipped: backend 532, pipeline 277, shared 162, gateway 44, frontend 128. Ruff, Black, TypeScript and the production frontend export passed. |
| Browser | **3/3 passed**: two catalogue tests exercise the exported frontend and real MapLibre workers with mocked auth/SSE/route endpoints; one admin test uses a fictional failed candidate, checks disabled approval and return-leg highlighting, and prohibits all writes. |
| Owner's ontology reference | **35/35 passed**, unchanged Python fixture/reference evaluator. These are not executions of the document's Cypher against Neo4j. |
| Reviewed database contract | **22/22 passed** against actual pinned Neo4j and disposable PostGIS: shared predicates, B/C full result sets, guarded A strict result sets, fixture canaries and unchanged baseline positive control. Expectations are provisional development gold; the R21 label correction is recorded in `backend/evals/cases/CHANGELOG.md`. |
| Publication integration | Four fictional character recipes passed through candidate measurement, exact-version review, calibration gates and immutable publication. Idempotent graph loading is checked separately by the database contract integration. Checks include rejected hard failures/stale approvals and official trail length counted over unique ground. Temporary databases/roles are removed by the check. |
| Guard and isolation | S0 passes **24 positive controls, 726 adversarial queries and 990 compiler checks**, with zero failures and the pinned 5.26.29 grammar. S5 passes all 11 checks on the disposable fictional canary snapshot, including write denial, transaction timeout, no plugins/CSV/egress and read-only root. Neo4j Community system reads require the deterministic guard; enterprise role isolation is not claimed. This fixture S5 result does **not** qualify the final release gate. |
| Full stores/cards integration | **22/22 measured cases passed for each of A/B/C**, with identical selected cards after fixed warm-ups. Three of 132 warm-up requests returned unavailable (cold A: R06, R17, R18); those outcomes are retained separately. A previous concurrent run also failed at R03, as described below. This uses a scripted query author, not a paid LLM or an English-accuracy benchmark. |

Local logs and immutable fixture exports are under ignored
`data/parco_dei_colli/generated/`. Re-run commands are in the operating guide.
No paid model or embedding calls were made in this implementation run. The
retained canary evaluation database/role and its owned serving containers were
removed after verification; logs and logical exports remain. The local admin,
reviewed territorial database, fixture graph and parser remain available.

## Current territorial state and next actions

The real network hash remains
`7e25f78ffb298af1ae2519a8bd1c4c4e54a0276cece8a528276c23ab2b9bfbde`.
The detached northern component and buffer remain as approved. There are eight
approved starts and four pending replacement accesses: Monterosso/Via Bassani,
Sorisole church, San Lorenzo in Redona, and San Rocco in Ranica. The physical
municipalities of Redona and Ranica are retained separately from the historical
start IDs. The real catalogue has **zero route versions**; test recipes and
approvals are confined to fictional temporary databases.

1. Review the four access panels in the console, then inspect character settings
   and approve the exact feasibility report. Existing eight start approvals do
   not need repeating.
2. Run the candidate build. Review missing evidence and promising failures;
   provide documented segment evidence where appropriate. Hard failures remain
   rejected until their actual cause is resolved.
3. Collect at least three measured outings per character and validate any adopted
   proxy rules. Review calibration and approve individual route/character versions.
4. Publish a local immutable release, verify its separate serving snapshot and
   activate it locally using the guide. These steps do not deploy the website.
5. Supply an independently reviewed evaluation oracle and explicit live model/
   price/spending configuration before English, conversation and load experiments.
   Compare baseline/A/B/C on the same frozen artifacts, then make the owner ADR.

## Limits that remain visible

The target is warm p95 of 5 seconds to cards and 8 seconds complete, within the
10-second turn budget. A full stores/cards run hit an unavailable response in
A during concurrent repository verification. The isolated R03 rerun passed, but
its two A warm-up requests took **7.7 and 7.2 seconds**. This does not establish
the latency target; cold failures and load results must count in evaluation.
The final full rerun passed all 22 measured cases per arm; R03's second A warm-up
then took 2.0 seconds. Three other cold A warm-ups returned unavailable. All
earlier failures and timings remain in the local logs. The timeout was not
converted to a no-match or removed by raising the budget.

The original 35 synthetic questions and our 22 database cases do not establish
territorial coverage, live interpretation accuracy, full ontology-question
coverage or production latency. The 48 start/example cases and 20 variations
are present, but their real route coverage needs approved territorial routes.
S2/S3 and live S6, independent oracle review, explanation judging and measured
change-cost evidence remain unexecuted. There is no selected query-builder winner.

Semantic vectors are supported but have not been purchased/generated. Missing
vectors produce an explicit structured-ranking fallback. Unknown access, grades,
transport walking connections, opening hours and source licensing remain unknown
where evidence is absent; unknown hard evidence cannot qualify a route. New
characters can reuse registered measurements and routing recipes through config;
a new fact, predicate or routing algorithm needs corresponding implementation.

Availability filtering remains the reviewed optional flag, disabled by default;
when enabled it requires an operator-recorded open status. It is not silently
substituted for the owner's closure policy. Closed labels and stale approval/
version checks remain separate from that option.
