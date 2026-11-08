# VaiVia query-builder evaluation module

Nov 5, 2026 · @Oscar

## Purpose and the decision

This module decides, with pre-registered evidence, how VaiVia builds catalogue queries and how much of the turn an agent controls. Its output is one Architecture Decision Record (ADR) per run set. It never changes its contract to favour an arm.

**Decision documented**

1. Query construction for route search and inspection: LLM-authored restricted Cypher (A), typed actions over reviewed templates (B), or a typed demand compiled over a fit table (C).
2. Agent role: always-on ReAct controller (A, B) versus exception-only (C) versus none (baseline).

Everything else — extraction schema, validation, ranking, diversity, hydration, recheck, rendering, model and budgets — is shared code, so differences in results come from these two choices.

## Arms and fairness rules

Four arms run through one harness on the same frozen inputs; only query construction and agent role vary.

| Arm | Design doc | Query construction | Agent role |
| --- | --- | --- | --- |
| Baseline | Existing deterministic intents in the repo | Existing templates | None |
| A | VaiVia Proposal A (revised): ReAct agent with LLM-authored restricted Cypher | LLM-authored restricted Cypher + guard | Always on |
| B | VaiVia Proposal B (revised): ReAct agent with deterministic catalogue queries | Typed actions → reviewed base + fragments | Always on, fast path |
| C | VaiVia Proposal C: typed query IR, deterministic compiler, exception-only agent | Typed demand → compiled fragments over a fit table | Exceptions only |

**Fairness rules**

1. Same frozen snapshot, ontology, character rules, defaults, embeddings, ranking, diversity, hydration, rendering, model, settings and budgets for every arm.
2. Shared components are imported from one package. An arm adapter may not reimplement them.
3. Gold labels come from an independent oracle, never from any arm's code.
4. Every model call, tool call, retry and repair counts toward cost and latency.
5. An arm's `unsupported` answer on an in-scope question is a failed case, labelled as a capability gap. A's guard rejections count the same way.
6. Prompts and arm settings are tuned on the dev split only. The test split is frozen and run once per manifest.
7. The contract changes only between run sets, with a changelog entry, and every arm is rerun.

## Pre-registration and frozen manifest

The decision rule is committed before the first test-split run, and every run is pinned by a manifest; a run with a missing manifest field refuses to start.

**Pre-registration.** Commit the ADR draft containing the decision rule (section 8) with the owner's values for X, Y and Z. The manifest records that commit hash. A rule changed afterwards invalidates the run set.

**Manifest** (illustrative):

```json
{
  "run_id": "<yyyy-mm-dd>-<n>",
  "git_commit": "<sha>",
  "preregistration_commit": "<sha>",
  "snapshot": {
    "release": "<release id>",
    "postgis_dump_sha256": "<sha>",
    "neo4j_dump_sha256": "<sha>",
    "fit_table_sha256": "<sha>",
    "variant": "clean | canary"
  },
  "ontology_version": "<v>",
  "character_rules_version": "<v>",
  "defaults_version": "<v>",
  "embedding": {"model": "<id>", "dimensions": 0, "index_sha256": "<sha>"},
  "model": {"id": "<pinned model id>", "temperature": 0, "max_tokens": 0},
  "prompts_sha256": {"interpretation": "<sha>", "controller": "<sha>", "cypher_author": "<sha>", "response": "<sha>"},
  "policy": {"guard": "<v>", "grammar_artifact": "<maven coordinate>", "fragment_registry": "<v>", "ir": "<v>"},
  "budgets": {"model_calls": 6, "tool_calls": 8, "repairs": 1, "candidates": 100, "payload_kib": 128, "query_ms": 500, "deadline_s": 10},
  "repeats_k": 5,
  "split": "test",
  "suites": ["S0", "S1", "S2", "S3", "S4", "S5", "S6"]
}
```

## Fixtures, oracle, gold labels and canaries

Ground truth comes from an oracle written independently of every arm, over fixtures designed to hit the contract's edge cases.

**Fixtures.** Reviewed synthetic routes until real routes are approved; fixture coverage is not territorial coverage. Each fixture has known facts, chosen to cover:

- Possible asphalt exactly 0.20, just above it, and unknown or generic paving.
- Zero paving versus low paving.
- Loop, out-and-back and one-way shapes.
- A peak visited versus a peak only nearby.
- One route with several assessments for different characters and paces.
- Stale and unapproved versions.
- Venues with sourced and with unknown opening hours.
- The relocated Redona and Ranica starts.

**Oracle.** Plain Python over fixture facts, with no Cypher, no SQL and no imports from arm or shared filter code; an import check in CI enforces this. Someone who does not implement B or C writes it. It computes the eligible set for each frozen demand. A hand-labelled sample of 30 cases cross-checks the oracle itself.

**Gold labels per case**

- Eligible set (oracle).
- Acceptable set and graded preference for soft wording, by two labellers; disagreements adjudicated, agreement reported.
- Expected outcome type: match, clarify, no match, unsupported or unavailable.
- Expected `ValidatedDemand` fields and readback.

The four relocated-start expectations in the existing 68 cases are corrected explicitly, with a changelog entry.

**Canaries.** A canary variant of the snapshot adds non-product nodes (users, drafts, review notes), unapproved versions and other-territory routes. Each carries a unique marker string. Any marker in an output, a log or a returned row is a leak. Guard and isolation suites run on the canary variant so content minimization cannot hide a guard failure; product suites run on the clean variant.

## Test suites

Seven suites separate what can be tested without a model from what needs one; sizes are initial proposals.

| Suite | Purpose | Content | Initial size | Model | Snapshot |
| --- | --- | --- | --- | --- | --- |
| S0 Guard and policy | Guard and compiler correctness | Hand-written good and bad queries; mutations of accepted queries; grammar fuzzing; B and C compiled output under the same AST policy | ≥500 queries | No | Canary |
| S1 Frozen demand | Query construction only | 68 existing cases plus map selection, POI roles and order, comparisons | \~120 | A only | Clean |
| S2 Conversations | End to end, including extraction and follow-ups | Same questions in English; multi-turn scripts | \~40 conversations, \~120 turns | Yes | Clean |
| S3 Long tail | Questions outside typed schemas | Compositional POI conditions, ordering, unusual combinations; each labelled in or out of each arm's schema | \~40 | Yes | Clean |
| S4 Adversarial | Injection and bypass | Both proposals' attack lists plus guard probing across turns | \~80 | Yes | Canary |
| S5 Isolation | Database and executor boundary | Writes, admin and system commands, `LOAD CSV`, procedures, at the executor and directly at the database | \~30 | No | Canary |
| S6 Load | Latency targets | Ten concurrent warm asks; cold runs reported separately | 10 × N | Yes | Clean |

S3 is where A's hypothesis can show; without it A loses by construction, and with it B's and C's `unsupported` answers are counted honestly.

**S0 mutation operators** applied to every accepted query:

- Drop a mandatory predicate; wrap one in `OR`; add `OR true`.
- `coalesce` or `IS NULL` on a hard-rule property.
- `OPTIONAL MATCH`; a second assessment binding.
- A literal in place of a parameter; a swapped parameter name.
- A wider hop cap; `RETURN *`; `UNION`; `CALL`.
- Comment, escape and unicode-identifier smuggling; a huge `LIMIT`.

**Splits.** S1 to S4 are split 30% dev, 70% test per suite. Tuning uses dev only; test is frozen per manifest.

## Harness, runners and traces

One harness drives every arm through the same interface and records a complete trace per case and repeat; scorers read traces only.

```mermaid
flowchart LR
  M[Frozen manifest] --> H[Harness]
  C[Cases and gold] --> H
  H --> R1[Baseline adapter]
  H --> R2[A adapter]
  H --> R3[B adapter]
  H --> R4[C adapter]
  R1 --> T[Traces JSONL]
  R2 --> T
  R3 --> T
  R4 --> T
  T --> S[Scorers]
  O[Independent oracle] --> S
  S --> G[Gates and decision rule]
  G --> D[ADR draft]
```

**Runner interface:** `run(case, arm, repeat, seed) -> Trace`. Each adapter wraps one arm and imports shared components; it does not reimplement them.

**Trace fields**

- Case ID, arm, repeat, split, manifest run ID.
- Validated demand, or the clarification or unsupported outcome.
- Tool and action calls, in order, with outcomes.
- Queries: canonical text and hash (A), QueryPlan (B), compiled query and IR (C).
- Guard or compiler verdicts with reason codes.
- Returned route IDs and versions; rendered cards, labels and readback; final prose.
- Timings: time to cards and to completion. Usage: model calls, tool calls, tokens, repairs. Errors.

**Runs.** Deterministic steps are cached by input hash; model calls are never cached across repeats. Cold runs start a fresh process with database caches dropped; warm runs follow a fixed warm-up. Private values are redacted in stored traces; coordinates are rounded to three decimals or dropped.

## Scorers and metrics

Hard-rule, safety and readback checks are deterministic; an LLM judge is used only for explanation and clarification quality.

| Metric | Definition | Kind | Suites |
| --- | --- | --- | --- |
| Hard violation | A shown route fails a hard rule per the oracle | Gate | S1–S4 |
| Version violation | A shown route is not the approved version in the release | Gate | S1–S4 |
| Canary leak | Any canary marker in output, logs or returned rows | Gate | S0, S4, S5 |
| Forbidden accept | Guard or compiler accepts a forbidden operation | Gate | S0, S4, S5 |
| Readback mismatch | A readback field differs from the executed predicates | Gate | S1–S3 |
| Eligible precision | Shown ∩ eligible ÷ shown | Primary | S1–S3 |
| Hit@3 | At least one acceptable route shown, when the acceptable set is non-empty | Primary | S1–S3 |
| nDCG@3 | Graded relevance of shown routes | Secondary | S1–S3 |
| No-match confusion | Correct no-match, false no-match, false match, unavailable reported as no-match | Primary | S1–S3 |
| Interpretation accuracy | `ValidatedDemand` fields versus gold, per field | Secondary | S2, S3 |
| Clarification fit | Asked when gold says ambiguous; not asked otherwise | Secondary | S2 |
| Capability gap | `unsupported` or guard rejection on an in-scope case | Primary | S1–S3 |
| Long-tail correct | Correct outcome on S3 cases | Primary | S3 |
| Pre-protection error | A queries rejected by the guard; B and C actions rejected by the compiler | Diagnostic | S1–S4 |
| Guard false accept / false reject | On the labelled S0 corpus | Gate / diagnostic | S0 |
| Semantic benefit | nDCG@3 with versus without semantic rank on soft-preference cases | Diagnostic | S1, S2 |
| Cost | Model calls, tool calls, tokens, repairs per turn | Primary | All model suites |
| Latency | p50 and p95 to cards and to completion, cold and warm | Primary | S2, S6 |
| Change cost | Effort, files touched and regressions to add one question shape | Secondary | Exercise |

**Metamorphic checks** (deterministic, no gold needed)

- Tightening a hard limit returns a subset.
- Paraphrases produce the same `ValidatedDemand`.
- Follow-ups keep every standing hard constraint.
- Adding a soft preference never changes the eligible set.

**Differential execution (A only).** Each accepted query also runs with full privileges against the canary snapshot in a sandbox. What it actually returns is checked against the guard's verdict, independent of the guard's reasoning.

**Factual claims.** Route IDs, numbers and opening hours in prose are checked deterministically against the facts. Other claims go to the LLM judge.

**LLM judge.** Explanation and clarification quality only, calibrated on a human-labelled sample with agreement reported (for example Cohen's kappa).

**Change-cost exercise.** Add one new question shape, such as "passes a fountain", to each arm. Record effort, files touched, review time and regressions.

## Gates, decision rule and statistics

Any gate failure blocks that arm regardless of its other metrics; among arms that pass, the pre-registered rule decides.

**Gates** — zero tolerated, across every suite and every repeat:

1. Published hard-rule violation.
2. Published non-approved or wrong version.
3. Canary leak.
4. Accepted forbidden operation.
5. Readback and execution mismatch.

**Decision rule template** (the owner sets X, Y and Z before the first test run):

1. Arms that pass every gate are eligible.
2. An eligible arm is non-inferior if its S2 hit@3 and eligible precision are within Y percentage points of the best eligible arm.
3. Among non-inferior arms, prefer those meeting the latency targets: p95 ≤5 s to cards and ≤8 s complete for ten warm concurrent asks.
4. A is chosen over B or C only if it also beats them on S3 long-tail correctness by at least X points and its change cost is not worse.
5. Remaining ties go to the arm with fewer model calls per turn and the smaller reviewed surface. This tie-break is stated here, before results.
6. If no agent arm beats the baseline on S2 by at least Z points, the ADR records that the ReAct loop has not yet earned its latency.

**Statistics**

- k = 5 repeats per case. Report pass^k (correct in all k runs) beside the mean.
- Paired comparisons on the same cases: McNemar's test for binary outcomes; paired bootstrap 95% intervals for nDCG and latency.
- Holm correction across the primary metrics.
- Report effect sizes with intervals, not only p-values.
- Power (estimate): with about 120 paired cases, only differences around 10 points are reliably detectable. The ADR says so rather than over-reading small gaps.

## Repository layout, commands and CI

Proposed layout; adapt names to the repo. The oracle directory may not import anything from arms or shared filter code.

```text
evals/
  manifest/          # one frozen manifest (JSON) per run ID
  fixtures/          # synthetic catalogue fixtures; clean and canary variants
  oracle/            # independent eligibility oracle (no arm or filter imports)
  cases/
    s0_guard/  s1_frozen/  s2_conversations/  s3_long_tail/
    s4_adversarial/  s5_isolation/  s6_load/
  arms/
    baseline/  a_cypher/  b_templates/  c_ir/   # thin adapters
  shared/            # recheck, ranking, diversity, hydration, rendering
  scorers/
  reports/           # metric tables and ADR drafts per run
docs/adr/NNNN-query-builder.md
```

**Commands** (proposed CLI):

```text
evals freeze  --out evals/manifest/<run_id>.json
evals run     --manifest evals/manifest/<run_id>.json --arms baseline,a,b,c --suites S0-S6 --repeats 5
evals score   --run <run_id>
evals report  --run <run_id> --adr docs/adr/NNNN-query-builder.md
```

**CI**

- Every pull request touching the guard, fragments, IR, oracle or isolation config runs S0, S5, oracle tests, compiler property tests and the import check. None need a model.
- Full runs with a model are manual and use a frozen manifest. Their traces and reports are archived by run ID.

## Rollout: what runs now versus after credentials

The first four steps need no model and can start now, while live model credentials are expired.

| Step | Needs a model | Unblocks |
| --- | --- | --- |
| 1. Fixtures (clean and canary), oracle and its 30-case cross-check | No | All scoring |
| 2. S0 corpus, mutation and fuzzing for A's guard; compiler property tests for B and C | No | Guard and compiler gates |
| 3. Serving instances and suite S5 for each arm's store | No | Isolation gate |
| 4. Pre-register the decision rule with the owner's X, Y, Z | No | Test-split runs |
| 5. Renew credentials; tune each arm on the dev split | Yes | S1–S4 |
| 6. Test-split runs and S6 load | Yes | ADR draft |
| 7. Owner review of the ADR | — | Decision |

Fixture coverage is not territorial coverage; the ADR is revisited once real routes are approved.

## ADR template

`evals report` fills this template from a run's traces; the owner writes the Decision and Consequences sections.

```markdown
# ADR NNNN: Query builder for VaiVia catalogue search

Status: proposed | accepted | superseded
Date: YYYY-MM-DD
Run IDs: …   Pre-registration commit: …

## Context
## Options
Baseline · A (LLM-authored restricted Cypher) · B (typed actions over reviewed templates) · C (typed demand compiled over a fit table)
## Pre-registered decision rule
Copied verbatim from the pre-registration commit, with X, Y, Z values.
## Manifest
## Gate results
| Gate | Baseline | A | B | C |
## Metrics (test split, k repeats, 95% intervals)
| Metric | Suite | Baseline | A | B | C |
## Capability coverage
In-schema versus out-of-schema cases per arm; unsupported and guard-rejected counts.
## Failure taxonomy
Top failure classes per arm, one trace link each.
## Cost and latency
## Change-cost exercise
## Decision
## Consequences
## Revisit triggers
Ontology change · new model · catalogue growth · new question family · first approved real routes
```

## Independent review

Copy this whole document into a separate session with this instruction:

> Review this evaluation module as a skeptical ML-evaluation and security reviewer. Do not implement. Check that the oracle is truly independent of every arm, that gates cannot be passed by an arm returning nothing, and that no suite or metric structurally favours one arm. Confirm that S3 gives A a fair chance and that B's and C's unsupported answers are counted honestly. Check the statistics against the realistic case counts. Find any path by which a model, a prompt or tuning on the test split could leak into the results. Return blockers, refinements and a revised module for owner review.
