# Parco dei Colli: local catalogue operation

The catalogue runs in isolated local services and must be enabled explicitly.
The default application path remains `ROUTE_MODE=pack`; releasing this software
to `main` does not activate a territorial catalogue. Cloudflare Pages builds the
frontend from `main` automatically. Backend deployment and catalogue publication
are separate steps in their runbooks.

The reviewed design inputs remain unchanged under
[parco-dei-colli/](parco-dei-colli/). The decision rule is committed in
[the evaluation pre-registration](adr/query-builder-preregistration.md).

## Review the starts and character settings

Run from the repository root:

```powershell
./infra/parco.ps1 admin
```

Open **http://127.0.0.1:59336**. The console shows all 48 start/character coverage
cells, the network feasibility report, and any pending relocation panels.
The console shows how many start reviews are saved, plus each saved access,
reviewer, date and note. Once an access is approved its relocation panel disappears;
the saved decision remains visible in **View saved accesses, reviewers and notes**.
Original network/start approvals are preserved.

| Relocated start ID | Requested relocation | What to check |
|---|---|---|
| monterosso | End of Via Bassani | Choose the intended branch/end and concrete trail access. |
| sorisole | Chiesa prepositurale | Confirm the proposed street/forecourt access; the church reference is about 45 m away. |
| torre_boldone | Chiesa minore di San Lorenzo, Redona | Confirm the concrete access near the church; physical municipality is Bergamo. |
| alzano_lombardo | Chiesa di San Rocco, Ranica | Confirm the concrete access; physical municipality is Ranica. |

For each pending panel, inspect the markers and source reference, select an access,
enter your reviewer name and an access note, then choose **Approve selected
start access**. An orange marker is the proposed network start; the other marker
is the landmark reference. Approval stores the selected coordinates and exact
network/proposal hash. It does not change network geometry or publish a route.
Approved accesses need no repeat review. Suggestions for extra starts
remain suggestions.

The reviewed network is kept exactly as approved, including its detached northern
component and 2 km access buffer. The original full network comparison is served
by `./infra/parco.ps1 serve-review` at
http://127.0.0.1:58667/network.html. It is an archived review snapshot; its original
start markers are not replacements for the current relocation panels.

Use **Character presets** to edit the estimated time bands, numeric hard limits,
preferences, routing costs, search targets and time-model settings. Numbers show
their units: distance is edited in km and surface/gradient shares in percent.
Expand **Search settings** or **Time models** for their controls.

Choose **Preview preset changes**, inspect the before/after values, enter your
reviewer name and a change note, then **Save these preset changes**. A preview
alone does not save. The saved version/reviewer remain visible after reloading.
Saving changes invalidates the previous feasibility report; affected existing
route assessments are withdrawn and queued for reassessment. No route is approved,
generated or published by this action. Required access/evidence checks remain fixed.
The underlying file is [characters.yaml](../data/parco_dei_colli/characters.yaml).
The saved owner revision `admin-4e412821227e` (Oscar Arroyo Vega, 8 November 2026)
retains the reviewed revision 3 protections with these tuned numeric bounds:

| Character | Estimated moving time | Principal hard limits |
|---|---|---|
| family_1h | 45-75 min at child pace | Independent walkers about 5-8; max 4 km, 100 m ascent, T1, 15% over 50 m; no exposure. |
| bike_1h | 45-80 min | Unassisted recreational MTB; legal access and park-rule evidence; loop, MTB grade max 1, gradient max 20% over 50 m. |
| summit_2h | 95-140 min including return | Reaches a mapped peak; T2 maximum; loop or out-and-back. |
| nature_to_restaurant | 30-60 min outbound | Possible asphalt max 30% outbound; connected venue access within 50 m; T2 and no exposure; independently measured legal return. |

The owner also raised the maximum search attempts per start/character to 500.
These character settings do not relax an explicit user request such as "no asphalt".
The saved feasibility decision and its exact hashes are in
[the owner review export](../data/parco_dei_colli/feasibility-review.oscar-2026-11-08.json).
All twelve start accesses are approved; Monterosso uses the selected northeast
end of Via Bassani. No start or feasibility approval is a route approval.

Walking uses `max(H,V)+min(H,V)/2` per section, with H at 4 km/h and V from
300 m/h ascent plus 500 m/h descent. Child time multiplies by 1.5. Bicycle base
speeds are 18/14/10 km/h for paved/gravel/ground; unknown surfaces retain an
8-18 km/h uncertainty interval. Both bicycle time bounds must qualify. Filters
use unrounded values. Cards label time as an estimate and round for display.
The 50 m gradient calculation uses exact windows on the frozen elevation profile;
20 m windows remain available for inspection.

Once all starts are reviewed and the parameters are right, approve the exact
feasibility report in the console. Editing a start or character invalidates this
report hash. Feasibility describes search inputs and gaps; it does not prove a
route exists. It can also be exported with `./infra/parco.ps1 feasibility`.

Feasibility statuses are derived from saved settings and data. **Search possible**
means the generator can try; it is not a matching-route count. Bicycle access/park
rules are shown as evidence needed before route approval, rather than an automatic
search blocker. A real missing search prerequisite remains **Blocked**.

Enter your reviewer name before choosing **Approve this exact feasibility report**.
Success or errors appear beside the button. A saved approval shows the reviewer/date
after reload, and the button becomes **Feasibility approval saved**. If the report
became stale, refresh and inspect it again. Changing settings requires a new review.

**Coverage** counts approved routes, separately from start reviews: `0 approved /
3 target` is expected before generation. Empty cells say **No routes generated yet**.
After feasibility approval, run the build command below and then review candidates.

## Build and review candidates

```powershell
./infra/parco.ps1 build
```

This requires the current network, starts and feasibility approvals. It runs
bounded pgRouting recipes, measures existing network segments, evaluates every
character, and retains distinct compatible candidates plus bounded evidence-needed
and promising-failure queues. It does not call an LLM or approve anything.
Future characters can reuse the registered facts, predicates, pace models and
segment aggregates through configuration. A new measurement or routing algorithm
still needs implementation and review.

The first owner-approved input build (8 November 2026) retained **194 review
candidates** across all twelve starts. Seven family candidates have no measured
hard failures and need evidence: Via Maresana 2, Sorisole 2, Valtesse 2 and
Valverde 1. The other 187 have measured hard failures. None is approved.
Start with **Character: family_1h** and **Queue: Evidence needed**. Inspect maps,
profiles and unknown rules; add supported segment attestations where appropriate.
Use **Hard failures** to inspect measured violations and mark **needs change** or
**rejected** with a note. Approval remains disabled until every rule passes.
`0 approved / 3 target` therefore remains correct after this draft build.

In the console, choose a coverage cell or the start/character/queue selectors.
Expand a character assessment to inspect every threshold, actual value, margin,
unit, verdict and evidence source. A rule click highlights its segments and
profile intervals. Restaurant cards have separate primary, return and whole-trip
views. Only one candidate map loads at a time; lists fetch groups of 20 from the server.
**Load next 20 candidates** appends the next page. Filtering happens before full
geometry/evidence is loaded. The local `/api/candidates` endpoint accepts
`offset` and `limit` (1-20) and returns `has_more` and `next_offset`.

Approval is for one exact route version and one character assessment. Every hard
rule must pass; a failed or unknown rule disables approval and is checked again
on the server. Use **needs change** or **rejected** with a note when appropriate.
A route keeps its original creation character while other characters require
separate approval. Unchanged rebuilds keep IDs, versions and approvals. Changed
facts, evidence, geometry or rules return the affected versions to review; an old
review cannot restore a superseded version.

For missing segment evidence, use **Add segment attestation**, selecting covered
segment hashes, evidence basis, the claim JSON and a note. Known restrictions
cannot be overridden by an unsupported assertion. Saving evidence immediately
invalidates affected approvals and queues reassessment. Job results are at
`/api/reassessment-jobs`. Nothing in this console publishes automatically.

## Measured calibration and publication

Publication requires at least three measured outings per character, with median
absolute time error at most 15% and no outing above 25%. Adopted proxy rules also
need the configured segment sample and a documented review. Synthetic test
measurements cannot approve territorial data.

A calibration book contains `registry_hash`, `elevation_method_version`, and an
`outings` array. Each outing identifies `outing_id`, `character_id`, `route_id`,
`version`, `route_content_hash`, `observed_moving_minutes`, `measured_at`,
`reviewer`, `measurement_source`, and `time_model_version`. Use an ISO timestamp
with timezone. The CLI resolves the stored version and recomputes its estimate;
an input estimate cannot substitute for those facts. If applicable, also supply
`adopted_proxy_rules` and `proxy_validation` with the reviewed covered segments.

From `pipeline/`:

```powershell
uv run --group integration python -m catalogue.build --territory parco_dei_colli --calibration ./calibration.json
# Review generated/calibration-report.json, then import the named review decision:
uv run --group integration python -m catalogue.build --territory parco_dei_colli --calibration ./calibration.json --review-calibration ./calibration-decision.json
```

A design decision identifies `decision: approved`, `content_hash`, `reviewer`
and `reviewed_at`. Route decisions instead bind the exact assessment/content hashes
shown in the console. Do not manufacture approvals to get past a gate.

After the genuine reviews are complete:

```powershell
./infra/parco.ps1 publish -DecisionFile ./route-decisions.json
# Then, from pipeline/, for the returned immutable release ID:
uv run --group integration python -m catalogue.serving --release RELEASE_ID --build
uv run --group integration python -m catalogue.serving --release RELEASE_ID --activate PATH_TO_READINESS_JSON
uv run --group integration python -m catalogue.serving --fit-reader
```

Publishing creates immutable PostGIS records and synchronizes an isolated offline
graph builder. A changed release requires a fresh builder; it is not merged into
stale relationships. Serving uses a separately verified read-only snapshot. Local
activation checks that exact snapshot and switches the PostGIS active-release
pointer atomically. None of these commands deploys the website. A fixture proof
is rejected by both application startup and real-release activation.

If semantic ranking is wanted, `backend/scripts/embed_catalogue_release.py` first
supports a free dry run. Live embedding requires an explicit USD cap and frozen
price. It caches vectors against the factual text hash; rebuilding creates a new
immutable release containing them. Geometry and existing release facts are never
edited by an embedding job. Missing vectors produce `ranking_unavailable` and a
structured ranking fallback, never weaker eligibility.

## Isolated services and app settings

`infra/compose.parco.yml` is a standalone project with its own volumes/network.
Its PostGIS port is **55433**; the pinned Neo4j 5.26.29 builder uses HTTP **53105**
and Bolt **53106**. These replace the unavailable Windows 57474 binding.
Credentials live only in ignored `.env.parco`; start the stack with
`./infra/parco.ps1 up`. Do not combine this compose file with production overlays.

The existing default remains `ROUTE_MODE=pack`, with the legacy query path.
Experimental A/B/C are opt-in in development with `ROUTE_MODE=catalogue`,
`CATALOGUE_QUERY_BUILDER=a|b|c`, the isolated `PARCO_DATABASE_URL`,
`CATALOGUE_READINESS_PATH`, and `CATALOGUE_PARSER_URL`. C additionally needs the
restricted `CATALOGUE_FIT_DATABASE_URL`. A/B/C share validation, PostGIS hydration,
ranking, strict diversity, cards, readback, budgets and grounded rendering.
A uses the pinned parser and a deterministic product-query guard; B uses reviewed
Cypher fragments; C compiles a typed IR over the PostGIS fit view.

The graph also carries a creation-character compatibility projection so the
unchanged legacy template can be measured on the same snapshot. Its unsupported
Boolean, ordered and multi-pace requests count as capability gaps.

Live model calls are off by default. They require explicit enabling, a spending
cap, current frozen prices and locally configured valid credentials. Configure
an independent local auth/history stack with `./infra/parco.ps1 auth` if needed;
use its keys and ports, not production accounts. The backend/gateway can run on
58000/58001, and the frontend must use `NEXT_PUBLIC_ROUTE_MODE=catalogue`,
`NEXT_PUBLIC_GATEWAY_URL=http://127.0.0.1:58001` and that local Supabase instance.

## Verification and query-builder evaluation

```powershell
& 'C:/Program Files/Git/bin/bash.exe' infra/check.sh --all
./infra/parco.ps1 check-reviewed
# From backend/:
uv run python -m evals.policy --parser http://127.0.0.1:55499 --output ../data/parco_dei_colli/generated/evals/S0.json
uv run python -m scripts.check_catalogue_isolation
uv run python -m evals.harness --help
uv run python -m evals.reporting --help
```

`check-reviewed` uses the explicitly labelled disposable fixture graph and a
fresh, owned temporary PostGIS database. The fixture graph runs on 53101/53102;
the parser on 55499. Existing tests set these in ignored
`generated/integration-runtime.json`. `check_catalogue_publication.py` separately
checks all four candidate recipes through versioned approval and publication in
an owned disposable database, including stale-review rejection and unique trail
length. Both keep the real network and route tables unchanged.

To prepare an actual database/serving runtime for fictional experiments, run from
`pipeline/`:

```powershell
uv run --group integration python ../backend/scripts/prepare_catalogue_eval.py --variant clean --build-serving
uv run --group integration python ../backend/scripts/prepare_catalogue_eval.py --variant canary --build-serving
```

They print local runtime paths and create owned `vaivia_parco_eval_*` databases
and internal-only containers. Canary data is fictional. From `backend/`, exercise
real query execution, PostGIS hydration and cards without paid calls using:

```powershell
uv run python -m scripts.check_catalogue_eval_runtime --runtime PATH_TO_RUNTIME_JSON
```

This is scripted-author integration evidence, not LLM accuracy. Remove only its
owned services with `prepare_catalogue_eval.py --cleanup PATH_TO_RUNTIME_JSON`
using the pipeline integration environment; review artifacts are retained.

The harness freezes code/source hashes, artifacts, gold, model/settings/prices,
embedding index, budgets, split and the pre-registration commit before running.
Start from `backend/evals/manifest.example.json`, replacing artifact paths, the
release/model IDs, oracle metadata and current prices. The zero prices deliberately
prevent a live run; `freeze` fills code/prompt/gold/artifact hashes.
`freeze --input ... --cases ... --output ...` writes a complete manifest;
`run --manifest ... --cases ... --fixture-simulation` is a development-only
plumbing run. `run --live --runtime ... --max-cost-usd ...` is explicit and uses
an atomic run-wide spending ledger, including warm-up calls. Five repeats and
ten concurrent warm asks are supported. Warm-up usage and cold outcomes are
separate from measured warm results. Traces contain validated specs, queries,
plans, readback, facts, usage, denials, retries and timings; no private reasoning.

S0/S5 are standalone guard/isolation commands; S1-S4/S6 use the shared runner.
`evals.reporting score` rescans traces against gold; `report` combines run sets,
gates, comparisons, paired statistics, quality-judge agreement and measured
change-cost inputs into an ADR draft. It never selects a production winner.
The final S5 qualification still requires a real reviewed serving snapshot;
fixture readiness does not satisfy that release gate.

The supplied ontology reference remains unchanged and separately reproducible.
Our integration gold is provisional development evidence. Held-out runs refuse
to start without an independently reviewed oracle, a 30-case hand cross-check
and adjudicated soft labels. S2/S3 English accuracy, calibrated explanation
judging, change cost, and live S6 latency still need those inputs and explicit
live-call configuration. The approved thresholds are X=10, Y=2, Z=5 percentage
points; warm targets are p95 5 seconds to cards and 8 seconds complete. Neo4j
Community system reads are guarded in code; its single database is not described
as providing enterprise role isolation.

The 48 start/example questions plus 20 variations live in
`backend/fixtures/catalogue_questions.json`. Offline checks validate compilation;
real coverage and latency require genuinely approved catalogue routes. Browser
checks run the exported app and MapLibre with mocked auth/SSE/route endpoints:
`CATALOGUE_BROWSER_FIXTURE=1`, a loopback `E2E_BASE_URL`, then
`npx playwright test e2e/catalogue.spec.ts`. The local admin has its own non-writing
browser test enabled with `CATALOGUE_ADMIN_BROWSER=1`.
