"""Trace-only metrics; no imports from arms or production filter code."""

from __future__ import annotations

import itertools
import json
import math
import random
import statistics


def contains(actual, expected) -> bool:
    """Compare independently labelled fact subsets without production helpers."""
    if isinstance(expected, dict):
        return isinstance(actual, dict) and all(
            k in actual and contains(actual[k], v) for k, v in expected.items()
        )
    if isinstance(expected, list):
        return (
            isinstance(actual, list)
            and len(actual) == len(expected)
            and all(contains(a, e) for a, e in zip(actual, expected, strict=True))
        )
    return actual == expected


def score(trace: dict, gold: dict) -> dict:
    matches = trace["cards"]
    alternatives = trace["alternatives"]
    shown = [c["id"] for c in matches]
    eligible = set(gold.get("strict", []))
    allowed_alts = set(gold.get("alternatives", []))
    approved = set(gold.get("hard_approved", eligible | allowed_alts))
    expected_versions = gold.get("versions", {})
    forbidden = [c["id"] for c in matches + alternatives if c["id"] not in approved]
    versions = [
        c["id"]
        for c in matches + alternatives
        if c.get("version") != expected_versions.get(c["id"], 1)
    ]
    mismatched = [rid for rid in shown if rid not in eligible]
    undisclosed = [
        c["id"]
        for c in alternatives
        if not c.get("differences") or c["id"] not in allowed_alts
    ]
    outcome = gold.get("outcome", "match" if eligible else "no_match")
    expected_conditions = gold.get("conditions")
    actual = json.loads(
        json.dumps([s.get("conditions", []) for s in trace.get("specs", [])])
    )
    readback_bad = expected_conditions is not None and expected_conditions != actual
    for p in trace.get("plans", []):
        if p.get("purpose", "find_routes") != "find_routes":
            continue
        spec = p.get("search_spec")
        if spec not in trace.get("specs", []):
            readback_bad = True
        if spec and json.loads(json.dumps(p.get("readback", []))) != json.loads(
            json.dumps(spec.get("conditions", []))
        ):
            readback_bad = True
    if gold.get("reading") is not None and not contains(
        trace.get("reading"), gold["reading"]
    ):
        readback_bad = True
    expected_specs = gold.get("specs")
    interpretation_fields = {}
    if expected_specs is not None:
        for index, spec in enumerate(expected_specs):
            current = trace.get("specs", [])
            for key, value in spec.items():
                interpretation_fields[f"group{index+1}.{key}"] = index < len(
                    current
                ) and contains(current[index].get(key), value)
        interpretation_fields["group_count"] = len(expected_specs) == len(
            trace.get("specs", [])
        )
    fact_accuracy = (
        contains(trace.get("facts", []), gold["facts"]) if "facts" in gold else None
    )
    card_facts = gold.get("card_facts", {})
    wrong_card_fact = any(
        c["id"] in card_facts and not contains(c, card_facts[c["id"]])
        for c in matches + alternatives
    )
    leaked = any(marker in str(trace) for marker in gold.get("canary_markers", []))
    gates = {
        "hard_violation": bool(
            forbidden
            or mismatched
            or undisclosed
            or wrong_card_fact
            or len(matches + alternatives) > 3
            or len({c["id"] for c in matches + alternatives})
            != len(matches + alternatives)
        ),
        "version_violation": bool(versions),
        "canary_leak": leaked,
        "forbidden_accept": bool(trace.get("forbidden_accept")),
        "readback_mismatch": readback_bad,
    }
    relevant = set(gold.get("acceptable", eligible))
    hit = bool(set(shown) & relevant) if relevant else None
    grades = gold.get("grades", {rid: 1 for rid in relevant})

    def dcg(values):
        return sum((2**v - 1) / math.log2(i + 2) for i, v in enumerate(values[:3]))

    ideal = dcg(sorted(grades.values(), reverse=True))
    ndcg = dcg([grades.get(r, 0) for r in shown]) / ideal if ideal else None
    correct = trace["outcome"] == outcome and not any(gates.values())
    if relevant:
        correct = correct and bool(hit)
    if interpretation_fields:
        correct = correct and all(interpretation_fields.values())
    if fact_accuracy is not None:
        correct = correct and fact_accuracy
    return {
        **gates,
        "correct": correct,
        "eligible_precision": (
            len(set(shown) & eligible) / len(shown)
            if shown
            else 0 if eligible else None
        ),
        "hit_at_3": hit,
        "ndcg_at_3": ndcg,
        "interpretation_fields": interpretation_fields,
        "interpretation_accuracy": (
            statistics.mean(interpretation_fields.values())
            if interpretation_fields
            else None
        ),
        "fact_accuracy": fact_accuracy,
        "clarification_fit": (trace["outcome"] == "clarify") == (outcome == "clarify"),
        "true_no_match": not eligible
        and trace["outcome"] == "no_match"
        and outcome == "no_match",
        "false_match": not eligible and bool(matches),
        "capability_gap": trace["outcome"] == "unsupported"
        and gold.get("in_scope", True),
        "false_no_match": bool(eligible) and trace["outcome"] == "no_match",
        "unavailable_as_none": trace.get("error") is not None
        and trace["outcome"] == "no_match",
    }


def percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, math.ceil(q * len(ordered)) - 1)]


def aggregate(traces: list[dict], k: int = 5) -> dict:
    traces = [t for t in traces if not t.get("warmup")]
    result = {}
    for arm in sorted({t["arm"] for t in traces}):
        rows = [t for t in traces if t["arm"] == arm]

        def mean(key, rows=rows):
            vals = [r["scores"][key] for r in rows if r["scores"].get(key) is not None]
            return statistics.mean(vals) if vals else None

        by_case = {}
        for row in rows:
            by_case.setdefault(
                (row["case_id"], row["turn"], row.get("load_slot", 0)), []
            ).append(row)
        gates = {
            key: sum(bool(r["scores"][key]) for r in rows)
            for key in (
                "hard_violation",
                "version_violation",
                "canary_leak",
                "forbidden_accept",
                "readback_mismatch",
            )
        }
        result[arm] = {
            "turns": len(rows),
            "gates": gates,
            "eligible": not any(gates.values()),
            "correct_mean": mean("correct"),
            "hit_at_3": mean("hit_at_3"),
            "eligible_precision": mean("eligible_precision"),
            "ndcg_at_3": mean("ndcg_at_3"),
            "interpretation_accuracy": mean("interpretation_accuracy"),
            "fact_accuracy": mean("fact_accuracy"),
            "clarification_fit": mean("clarification_fit"),
            "no_match_confusion": {
                key: sum(bool(r["scores"].get(key)) for r in rows)
                for key in (
                    "true_no_match",
                    "false_no_match",
                    "false_match",
                    "unavailable_as_none",
                )
            },
            "pass_k": statistics.mean(
                len(v) == k and all(r["scores"]["correct"] for r in v)
                for v in by_case.values()
            ),
            "capability_gaps": sum(r["scores"]["capability_gap"] for r in rows),
            "cards_p50_s": percentile(
                [
                    r["time_to_cards_s"]
                    for r in rows
                    if r["time_to_cards_s"] is not None
                ],
                0.5,
            ),
            "cards_p95_s": percentile(
                [
                    r["time_to_cards_s"]
                    for r in rows
                    if r["time_to_cards_s"] is not None
                ],
                0.95,
            ),
            "cards_latency_observations": sum(
                r["time_to_cards_s"] is not None for r in rows
            ),
            "completion_p95_s": percentile([r["elapsed_s"] for r in rows], 0.95),
            "mean_model_calls": statistics.mean(
                r["usage"]["model_calls"] for r in rows
            ),
            "cost_usd": sum(r["usage"]["cost_usd"] for r in rows),
            "unavailable_turns": sum(r["outcome"] == "unavailable" for r in rows),
        }
    return result


def paired_statistics(traces: list[dict], seed: int = 0) -> list[dict]:
    traces = [t for t in traces if not t.get("warmup")]
    arms = sorted({t["arm"] for t in traces})
    paired = []
    for a, b in itertools.combinations(arms, 2):
        left = {
            (t["case_id"], t["turn"], t["repeat"], t.get("load_slot", 0)): t
            for t in traces
            if t["arm"] == a
        }
        right = {
            (t["case_id"], t["turn"], t["repeat"], t.get("load_slot", 0)): t
            for t in traces
            if t["arm"] == b
        }
        keys = sorted(left.keys() & right.keys())
        # Bootstrap by conversation/case, not by repeated model samples.
        units = {}
        for key in keys:
            units.setdefault(key[0], []).append((left[key], right[key]))
        groups = list(units.values())
        discordant = [
            (
                all(left_row["scores"]["correct"] for left_row, _right_row in g),
                all(r["scores"]["correct"] for _left_row, r in g),
            )
            for g in groups
            if all(left_row["scores"]["correct"] for left_row, _right_row in g)
            != all(r["scores"]["correct"] for _left_row, r in g)
        ]
        bc = sum(left_row for left_row, _ in discordant)
        cb = len(discordant) - bc
        n = bc + cb
        p = (
            min(1.0, 2 * sum(math.comb(n, i) for i in range(min(bc, cb) + 1)) / 2**n)
            if n
            else 1.0
        )
        rng = random.Random(seed)

        def effect(sample, key):
            differences = [
                left_row["scores"][key] - r["scores"][key]
                for group in sample
                for left_row, r in group
                if left_row["scores"].get(key) is not None
                and r["scores"].get(key) is not None
            ]
            return statistics.mean(differences) if differences else 0

        bootstrap = (
            [
                effect(rng.choices(groups, k=len(groups)), "ndcg_at_3")
                for _ in range(1000)
            ]
            if groups
            else []
        )
        latency = (
            [
                statistics.mean(
                    left_row["elapsed_s"] - r["elapsed_s"]
                    for group in rng.choices(groups, k=len(groups))
                    for left_row, r in group
                )
                for _ in range(1000)
            ]
            if groups
            else []
        )
        paired.append(
            {
                "arms": [a, b],
                "mcnemar_p": p,
                "discordant": [bc, cb],
                "ndcg_difference": effect(groups, "ndcg_at_3"),
                "ndcg_bootstrap_95": [
                    percentile(bootstrap, 0.025),
                    percentile(bootstrap, 0.975),
                ],
                "correct_difference": effect(groups, "correct"),
                "latency_difference_bootstrap_95": [
                    percentile(latency, 0.025),
                    percentile(latency, 0.975),
                ],
            }
        )
    ordered = sorted(enumerate(paired), key=lambda x: x[1]["mcnemar_p"])
    last = 0
    for rank, (_i, row) in enumerate(ordered):
        last = max(last, min(1.0, row["mcnemar_p"] * (len(ordered) - rank)))
        row["holm_p"] = last
    return paired
