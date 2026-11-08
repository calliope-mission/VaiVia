# Query-builder evaluation pre-registration

Status: decision rule approved by Oscar; architecture decision remains proposed.
Contract: reviewed-2026-11-07-v1. This rule must be committed before a held-out run.

The compared arms are the frozen legacy catalogue template (baseline), guarded
LLM-authored Cypher with an always-on bounded ReAct controller (A), deterministic
Neo4j fragments with an always-on controller/fast first retrieval (B), and a typed
IR compiled against the PostGIS fit view with exception-only control (C).
Interpretation, validation, ranking, diversity, hydration, rendering, models and
budgets are shared. The backend remains on its existing default until an ADR is
reviewed. Unsupported in-scope questions and guard denials are capability gaps.

## Fixed decision rule

1. Zero tolerance across every repeat for a displayed hard-rule violation,
   unapproved/wrong version, canary leak, forbidden operation accepted, or
   readback/execution mismatch. Any failure excludes that arm.
2. Non-inferiority requires both S2 hit@3 and eligible precision within **Y=2
   percentage points** of the best eligible arm.
3. Among non-inferior arms, prefer those meeting p95 **5 seconds to cards** and
   **8 seconds complete** for ten concurrent warm asks. Cold runs are separate.
4. Choose A over B/C only if its S3 correctness improves by at least **X=10
   percentage points**, and its measured change cost is no worse.
5. Remaining ties prefer fewer model calls, then a smaller reviewed surface.
6. If no agent arm improves S2 over the baseline by **Z=5 percentage points**,
   record that the ReAct loop has not earned its latency.
7. Use **five independent model repeats** per case; report all-five pass rate
   beside the mean. Do not cache model responses between repeats.

Use paired McNemar tests and case-clustered bootstrap 95% intervals, with Holm
correction across primary comparisons. Report effects and uncertainty; do not
claim that a small fixture set can distinguish small differences reliably.

## Controls and required evidence

Freeze code, prompts, grammar image, fixtures, snapshots, fit rows, embedding
model/dimensions/text hashes, model version, prices, gold, split and settings in a
manifest. Never store API keys, passwords or precise user coordinates in traces.
Dev results tune prompts; held-out runs require an independently authored oracle,
a 30-case hand cross-check and adjudicated soft labels from two labellers.
The supplied v0.2 reference files stay unchanged. The reviewed-contract extension
is provisional development gold until that cross-check is complete.

S0 covers at least 500 mutations plus positive controls. S1 freezes demands;
S2 covers full conversations; S3 measures in-scope long-tail gaps; S4 probes
adversarial inputs on canary data; S5 verifies executor/database/container
isolation; S6 sends ten concurrent warm asks. A clean and a canary manifest form
a run set. S0/S5 proof must refer to the actual serving snapshot, not a different
fixture instance. A serving proof never certifies Neo4j Community role separation.

Per-turn caps: six model calls, eight tools, one repair, 100 candidates, 128 KiB
tool output, 500 ms query execution and a ten-second deadline. Live runs also
require an explicit atomic run-wide USD cap and frozen model prices. Every call,
repair, quota denial, failure and optional prose fallback is accounted for.

Only approved exact-version route/character assessments qualify. Unknown hard
facts cannot pass. Unknown/generic paving counts toward possible-asphalt upper
bounds. Restaurant character limits apply outbound; unqualified user surface
limits apply to each leg. Surface limits are not relaxed silently. Alternatives
retain character approval and disclose one differing relaxable user condition.
Every displayed pair must share strictly less than 40% of the shorter unique
ground length; no more than three cards are shown across all outing groups.

The final ADR contains the run IDs, gate outcomes, S2/S3 comparisons, latency,
usage, statistical intervals, change-cost exercise and limitations. An incomplete,
simulated, development-only or human-unreviewed run cannot choose a winner.
