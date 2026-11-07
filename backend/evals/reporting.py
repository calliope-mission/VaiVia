"""Trace-only run-set report and human/judge agreement, with no model calls."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .manifest import Manifest
from .scoring import aggregate, paired_statistics, score


def agreement(rows: list[dict]) -> dict:
    """Cohen's kappa on independently supplied human and judge labels."""
    if not rows or any(
        not all(k in r for k in ("case_id", "human", "judge")) for r in rows
    ):
        raise ValueError("paired human/judge labels required")
    categories = {r[k] for r in rows for k in ("human", "judge")}
    n = len(rows)
    observed = sum(r["human"] == r["judge"] for r in rows) / n
    chance = (
        sum(
            sum(r["human"] == c for r in rows) * sum(r["judge"] == c for r in rows)
            for c in categories
        )
        / n**2
    )
    return {
        "samples": n,
        "agreement": observed,
        "cohens_kappa": (observed - chance) / (1 - chance) if chance < 1 else None,
        "scope": "explanation/clarification quality only; never eligibility",
    }


def decision_evidence(
    traces: list[dict], *, prerequisites: dict, change_cost: dict | None = None
) -> dict:
    """Apply prospective thresholds; all outcomes still require an owner ADR."""
    all_metrics = aggregate(traces)
    s2 = aggregate([t for t in traces if t["suite"] == "S2"])
    s3 = aggregate([t for t in traces if t["suite"] == "S3"])
    s6 = aggregate([t for t in traces if t["suite"] == "S6"])
    missing = [k for k, value in prerequisites.items() if value is not True]
    if set(all_metrics) != {"baseline", "a", "b", "c"}:
        missing.append("all_four_arms")
    for suite, metrics in (("S2", s2), ("S3", s3), ("S6", s6)):
        if set(metrics) != set(all_metrics):
            missing.append(suite + "_coverage")
    eligible = [arm for arm, m in all_metrics.items() if m["eligible"]]
    noninferior = []
    comparable = [
        a
        for a in eligible
        if a in s2
        and s2[a]["hit_at_3"] is not None
        and s2[a]["eligible_precision"] is not None
    ]
    if comparable:
        best_hit = max(s2[a]["hit_at_3"] for a in comparable)
        best_precision = max(s2[a]["eligible_precision"] for a in comparable)
        noninferior = [
            a
            for a in comparable
            if best_hit - s2[a]["hit_at_3"] <= 0.02 + 1e-12
            and best_precision - s2[a]["eligible_precision"] <= 0.02 + 1e-12
        ]
    latency = []
    for arm in noninferior:
        m = s6.get(arm, {})
        if (
            m.get("cards_p95_s") is not None
            and m["cards_p95_s"] <= 5
            and m["completion_p95_s"] <= 8
            and m.get("cards_latency_observations") == m.get("turns")
            and not m.get("unavailable_turns")
        ):
            latency.append(arm)
    a_advantage = {}
    for arm in ("b", "c"):
        if "a" in s3 and arm in s3:
            a_advantage[arm] = s3["a"]["correct_mean"] - s3[arm]["correct_mean"]
    costs = change_cost or {}
    complete_costs = all(
        arm in costs
        and all(
            k in costs[arm]
            for k in (
                "effort_minutes",
                "review_minutes",
                "files",
                "regressions",
                "reviewer",
                "base_commit",
                "result_commit",
            )
        )
        for arm in all_metrics
    )
    if not complete_costs:
        missing.append("measured_change_cost")
    a_earned = bool(
        len(a_advantage) == 2
        and min(a_advantage.values()) >= 0.10 - 1e-12
        and complete_costs
        and all(
            costs["a"]["effort_minutes"] + costs["a"]["review_minutes"]
            <= costs[b]["effort_minutes"] + costs[b]["review_minutes"]
            for b in ("b", "c")
        )
    )
    z_effects = {}
    if "baseline" in s2:
        for arm in ("a", "b", "c"):
            if arm in s2:
                z_effects[arm] = {
                    key: (
                        (s2[arm][key] - s2["baseline"][key])
                        if s2[arm][key] is not None and s2["baseline"][key] is not None
                        else None
                    )
                    for key in ("correct_mean", "hit_at_3", "eligible_precision")
                }
    return {
        "status": "incomplete" if missing else "ready_for_owner_adr",
        "missing": sorted(set(missing)),
        "eligible_arms": eligible,
        "S2_noninferior_Y2": noninferior,
        "S6_latency_targets": latency,
        "S3_A_correctness_effect": a_advantage,
        "A_X10_and_change_cost_earned": a_earned,
        "S2_effect_over_baseline_Z5_reference": z_effects,
        "all": all_metrics,
        "paired": paired_statistics(traces),
        "production_winner": None,
    }


def rescore(traces: list[dict], cases: list[dict]) -> list[dict]:
    gold = {
        (c["id"], i): turn["expected"]
        for c in cases
        for i, turn in enumerate(c["turns"], 1)
    }
    result = []
    for trace in traces:
        key = (trace["case_id"], trace["turn"])
        if key not in gold:
            raise ValueError("trace case has no independent gold label")
        result.append({**trace, "scores": score(trace, gold[key])})
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("score")
    p.add_argument("--traces", type=Path, required=True)
    p.add_argument("--cases", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p = sub.add_parser("report")
    p.add_argument("--runs", type=Path, nargs="+", required=True)
    p.add_argument("--s0", type=Path, required=True)
    p.add_argument("--s5", type=Path, required=True)
    p.add_argument("--change-cost", type=Path)
    p.add_argument("--judge-labels", type=Path)
    p.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "score":
        from .harness import corpus

        _, cases = corpus(args.cases)
        traces = [
            json.loads(line)
            for line in args.traces.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        rows = rescore(traces, cases)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(
            "".join(json.dumps(t, allow_nan=False) + "\n" for t in rows),
            encoding="utf-8",
        )
        return
    manifests = []
    traces = []
    for directory in args.runs:
        manifest = Manifest.model_validate_json(
            (directory / "started.json").read_text(encoding="utf-8")
        )
        manifests.append(manifest)
        rows = [
            json.loads(line)
            for line in (directory / "traces.jsonl")
            .read_text(encoding="utf-8")
            .splitlines()
            if line.strip()
        ]
        if any(r["run_id"] != manifest.run_id for r in rows):
            raise ValueError("trace/manifest mismatch")
        traces.extend(rows)
    common = (
        "git_commit",
        "preregistration_commit",
        "ontology_version",
        "character_rules_version",
        "defaults_version",
        "model",
        "policy",
        "budgets",
        "prices",
        "sources_sha256",
        "repeats_k",
        "gold_sha256",
    )
    if any(
        any(getattr(m, k) != getattr(manifests[0], k) for k in common)
        for m in manifests
    ):
        raise ValueError("run-set contracts differ")
    s0 = json.loads(args.s0.read_text(encoding="utf-8"))
    s5 = json.loads(args.s5.read_text(encoding="utf-8"))
    costs = (
        json.loads(args.change_cost.read_text(encoding="utf-8"))
        if args.change_cost
        else None
    )
    quality = (
        agreement(json.loads(args.judge_labels.read_text(encoding="utf-8")))
        if args.judge_labels
        else None
    )
    prerequisites = {
        "held_out_independent_gold": all(m.split == "test" for m in manifests),
        "clean_and_canary_runs": {m.snapshot["variant"] for m in manifests}
        == {"clean", "canary"},
        "S0_policy": s0.get("passed") is True
        and s0.get("adversarial_queries", 0) >= 500,
        "S5_actual_snapshot": s5.get("passed") is True
        and s5.get("fixture_only") is False
        and s5.get("release_id") in {m.snapshot["release"] for m in manifests},
        "live_model_runs": not any(t["simulation"] for t in traces),
        "calibrated_quality_judge": quality is not None and quality["samples"] >= 30,
        "S4_adversarial_coverage": any(t["suite"] == "S4" for t in traces),
    }
    result = decision_evidence(traces, prerequisites=prerequisites, change_cost=costs)
    result.update(run_ids=[m.run_id for m in manifests], quality_judge=quality)
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "run-set.json").write_text(
        json.dumps(result, indent=2, allow_nan=False), encoding="utf-8"
    )
    (args.output / "adr.md").write_text(
        "# Query-builder run-set review\n\nStatus: "
        + result["status"]
        + (
            ". Owner ADR approval is required.\n\nNo "
            "production winner is selected by this "
            "command. See run-set.json for gates, "
            "comparisons, latency, usage and missing "
            "evidence.\n"
        ),
        encoding="utf-8",
    )
    print(
        json.dumps(
            {
                "status": result["status"],
                "missing": result["missing"],
                "production_winner": None,
            }
        )
    )


if __name__ == "__main__":
    main()
