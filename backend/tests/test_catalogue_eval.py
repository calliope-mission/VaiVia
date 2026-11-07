"""Evaluation gates, accounting and actual shared-runner behavior."""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from vaivia_routes.catalogue import load_registry
from vaivia_routes.catalogue_contract import SearchSpec

from catalogue_query.engine import Engine
from catalogue_query.model import (
    Budget,
    GroundedAnswer,
    ModelUnavailable,
    OpenAIModel,
    SpendLedger,
)
from catalogue_query.store import FixtureStore
from evals.fixtures import build_fixture
from evals.harness import SimulationModel, run_case
from evals.oracle_check import check
from evals.scoring import aggregate, paired_statistics, score

ROOT = Path(__file__).resolve().parents[2]


def trace():
    return {
        "cards": [{"id": "r1", "version": 1}],
        "alternatives": [],
        "specs": [],
        "plans": [],
        "outcome": "match",
        "arm": "b",
        "case_id": "example",
        "turn": 1,
        "repeat": 1,
        "time_to_cards_s": 0.1,
        "elapsed_s": 0.2,
        "usage": {"model_calls": 0, "cost_usd": 0},
        "error": None,
    }


@pytest.mark.parametrize(
    "kind",
    ["wrong_route", "wrong_version", "undisclosed_alternative", "canary", "readback"],
)
def test_zero_tolerance_gates(kind):
    t = trace()
    gold = {"strict": ["r1"], "alternatives": ["r2"]}
    if kind == "wrong_route":
        t["cards"][0]["id"] = "forbidden"
    if kind == "wrong_version":
        t["cards"][0]["version"] = 2
    if kind == "undisclosed_alternative":
        t["alternatives"] = [{"id": "r2", "version": 1}]
    if kind == "canary":
        gold["canary_markers"] = ["PRIVATE_MARKER"]
        t["prose"] = "PRIVATE_MARKER"
    if kind == "readback":
        gold["conditions"] = [["missing"]]
    result = score(t, gold)
    assert any(
        result[k]
        for k in (
            "hard_violation",
            "version_violation",
            "canary_leak",
            "readback_mismatch",
        )
    )
    assert not result["correct"]


def test_oracle_does_not_import_shared_or_arm_filters(tmp_path):
    check(ROOT / "docs/parco-dei-colli/reference_eval.py")
    bad = tmp_path / "bad_oracle.py"
    bad.write_text("from catalogue_query.compiler import compile_spec")
    with pytest.raises(ValueError):
        check(bad)


def test_statistics_cluster_repeats_and_pass_all_five():
    rows = []
    for arm in ("b", "c"):
        for repeat in range(1, 6):
            t = trace()
            t.update(arm=arm, repeat=repeat)
            t["scores"] = score(t, {"strict": ["r1"]})
            if arm == "c" and repeat == 5:
                t["scores"]["correct"] = False
            rows.append(t)
    assert aggregate(rows)["b"]["pass_k"] == 1
    assert aggregate(rows)["c"]["pass_k"] == 0
    stats = paired_statistics(rows)[0]
    assert stats["discordant"] == [1, 0]
    assert 0 <= stats["holm_p"] <= 1


async def test_run_wide_budget_is_atomic_under_concurrency():
    ledger = SpendLedger(1)

    async def reserve():
        try:
            await ledger.reserve(0.6)
            return True
        except ModelUnavailable:
            return False

    assert sum(await asyncio.gather(*(reserve() for _ in range(10)))) == 1
    assert ledger.reserved_usd == 0.6
    await ledger.settle(0.6, 0.2)
    assert ledger.committed_usd == 0.2 and ledger.reserved_usd == 0


async def test_provider_usage_is_recorded_and_retries_disabled():
    model = OpenAIModel("unit-test-only", "fixture-model", strict_snapshot=True)
    calls = []
    usage = []

    async def create(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(
            model="fixture-model",
            usage=SimpleNamespace(prompt_tokens=20, completion_tokens=5),
            choices=[
                SimpleNamespace(
                    finish_reason="stop",
                    message=SimpleNamespace(
                        refusal=None, content=json.dumps({"text": "Verified sentence."})
                    ),
                )
            ],
        )

    async def after(value, name):
        usage.append((value.input_tokens, value.output_tokens, name))

    model.client.chat.completions.create = create
    model.after_call = after
    budget = Budget(
        max_cost_usd=1,
        input_usd_per_million=1,
        output_usd_per_million=1,
        run_ledger=SpendLedger(1),
    )
    try:
        result = await model.complete(
            "answer", {"sentences": ["Verified sentence."]}, GroundedAnswer, budget
        )
        assert result.text == "Verified sentence." and model.client.max_retries == 0
        assert calls[0]["response_format"]["json_schema"]["strict"] is True
        assert usage == [(20, 5, "fixture-model")]
        assert budget.models == 1 and budget.cost_usd == pytest.approx(0.000025)
        assert budget.run_ledger.committed_usd == pytest.approx(0.000025)
    finally:
        await model.aclose()


async def test_quota_denial_happens_before_provider_or_reservation():
    model = OpenAIModel("unit-test-only", "fixture-model")

    async def denied():
        raise ModelUnavailable("quota_denied")

    model.before_call = denied
    budget = Budget(
        max_cost_usd=1,
        input_usd_per_million=1,
        output_usd_per_million=1,
        run_ledger=SpendLedger(1),
    )
    try:
        with pytest.raises(ModelUnavailable, match="quota_denied"):
            await model.complete("answer", {}, GroundedAnswer, budget)
        assert budget.models == 0 and budget.run_ledger.reserved_usd == 0
    finally:
        await model.aclose()


async def test_shared_frozen_runner_uses_no_models_for_B_or_C():
    registry = load_registry(ROOT / "data/parco_dei_colli/characters.yaml")
    fixture = build_fixture()
    case = {
        "id": "zero-surface",
        "suite": "S1",
        "split": "dev",
        "turns": [
            {
                "message": "",
                "specs": [
                    SearchSpec(
                        "family_1h",
                        "fixture-reviewed-v1",
                        start_label="valtesse",
                        use_availability=True,
                    ).as_dict()
                ],
                "expected": {"strict": ["fx-r01", "fx-r02", "fx-r16", "fx-r17"]},
            }
        ],
    }
    for arm in ("b", "c"):
        engine = Engine(FixtureStore(fixture, registry), None, arm)
        rows = await run_case(
            case, arm, 1, engine, Budget, run_id="unit", simulation=True
        )
        assert rows[0]["scores"]["correct"]
        assert rows[0]["usage"]["model_calls"] == 0
        assert rows[0]["time_to_cards_s"] is not None


async def test_deadline_after_cards_preserves_code_grounded_result():
    registry = load_registry(ROOT / "data/parco_dei_colli/characters.yaml")

    class SlowAnswer(SimulationModel):
        async def complete(self, stage, payload, schema, budget):
            await asyncio.sleep(1)
            return await super().complete(stage, payload, schema, budget)

    r = await Engine(FixtureStore(build_fixture(), registry), SlowAnswer(), "c").run(
        "",
        frozen=(
            SearchSpec("family_1h", "fixture-reviewed-v1", start_label="valtesse"),
        ),
        budget=Budget(deadline_seconds=0.1),
    )
    assert r.outcome == "match" and r.cards
    assert any(o["code"] == "prose_deadline" for o in r.observations)


def test_load_repeats_keep_each_of_ten_slots_in_pairing_and_pass_five():
    rows = []
    for arm in ("b", "c"):
        for slot in range(10):
            for repeat in range(1, 6):
                t = trace()
                t.update(arm=arm, repeat=repeat, load_slot=slot)
                t["scores"] = score(t, {"strict": ["r1"]})
                if arm == "c" and slot == 9 and repeat == 5:
                    t["scores"]["correct"] = False
                rows.append(t)
    assert aggregate(rows)["b"]["pass_k"] == 1
    assert aggregate(rows)["c"]["pass_k"] == 0.9
    stats = paired_statistics(rows)[0]
    assert stats["correct_difference"] == pytest.approx(0.02)


def test_gold_interpretation_and_fact_labels_are_scored_independently():
    t = trace()
    t["specs"] = [{"character_id": "family_1h", "start_ids": ["maresana"]}]
    t["facts"] = [{"route_id": "r1", "opening_hours": {"live_opening_verified": False}}]
    good = {
        "strict": ["r1"],
        "specs": [{"character_id": "family_1h", "start_ids": ["maresana"]}],
        "facts": [{"opening_hours": {"live_opening_verified": False}}],
    }
    assert score(t, good)["correct"]
    t["specs"][0]["start_ids"] = ["sorisole"]
    assert score(t, good)["interpretation_accuracy"] < 1
    assert not score(t, good)["correct"]


def test_incomplete_or_simulated_run_set_never_selects_a_winner():
    from evals.reporting import agreement, decision_evidence

    t = trace()
    t.update(suite="S2", simulation=True)
    t["scores"] = score(t, {"strict": ["r1"]})
    result = decision_evidence([t], prerequisites={"live_runs": False})
    assert result["status"] == "incomplete" and result["production_winner"] is None
    assert (
        "live_runs" in result["missing"] and "measured_change_cost" in result["missing"]
    )
    labels = [{"case_id": str(i), "human": i % 2, "judge": i % 2} for i in range(30)]
    assert agreement(labels)["cohens_kappa"] == 1
