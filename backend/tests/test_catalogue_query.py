"""Contract tests exercise actual normalization, arm boundaries and recheck."""

import copy
from pathlib import Path

import pytest
from vaivia_routes.catalogue import load_registry
from vaivia_routes.catalogue_contract import Condition, SearchSpec

from catalogue_query.compiler import compile_spec
from catalogue_query.engine import Engine, distinct, grounded_text
from catalogue_query.interpretation import Interpretation, normalize
from catalogue_query.model import Budget, ModelUnavailable
from catalogue_query.store import FixtureStore, asyncpg_query
from evals.fixtures import build_fixture

ROOT = Path(__file__).resolve().parents[2]


class ScriptedModel:
    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = []

    async def complete(self, stage, payload, schema, budget):
        budget.model_call(stage)
        self.calls.append((stage, payload))
        value = (
            self.answers.pop(0)
            if self.answers
            else (
                {"text": payload["sentences"][0]}
                if stage == "answer"
                else {"action": "finish"}
            )
        )
        if isinstance(value, Exception):
            raise value
        return schema.model_validate(value)


@pytest.fixture
def registry():
    return load_registry(ROOT / "data/parco_dei_colli/characters.yaml")


@pytest.fixture
def store(registry):
    return FixtureStore(build_fixture(), registry)


def demand(message, registry, **kwargs):
    starts = [
        {
            "id": "valtesse",
            "name": "Valtesse",
            "review_status": "approved",
            "aliases": [],
        },
        {
            "id": "alzano_lombardo",
            "name": "Alzano Lombardo",
            "review_status": "needs_change",
            "aliases": [],
        },
    ]
    draft = Interpretation.model_validate(
        kwargs.pop(
            "draft", {"demands": [{"party": "children", "place_phrase": "Valtesse"}]}
        )
    )
    return normalize(
        draft, message, registry, starts, [], "fixture-reviewed-v1", **kwargs
    )


@pytest.mark.parametrize(
    ("message", "field", "cap"),
    [
        ("no asphalt", "possible_asphalt_share", 0.2),
        ("0% asphalt", "possible_asphalt_share", 0),
        ("10% asphalt", "possible_asphalt_share", 0.1),
        ("no paving", "paved_share", 0),
    ],
)
def test_literal_surface_contract(message, field, cap, registry):
    result = demand(message, registry)
    assert result.outcome == "ready"
    condition = next(c for c in result.specs[0].conditions if c.attribute == field)
    assert (condition.value, condition.scope) == (cap, "every_leg")
    assert result.specs[0].conditions[0].pace == "child"


def test_refinement_retains_constraints_and_origin(registry):
    previous = demand("no asphalt", registry).specs
    refined = demand(
        "shorter, up to 2 km please",
        registry,
        previous=previous,
        turn=2,
        draft={
            "refine": True,
            "demands": [
                {
                    "conditions": [
                        {
                            "attribute": "distance_m",
                            "op": "<=",
                            "number": 2,
                            "unit": "km",
                            "evidence": "2 km",
                        }
                    ]
                }
            ],
        },
    )
    assert refined.outcome == "ready"
    assert any(
        c.attribute == "possible_asphalt_share" and c.origin == "turn:1"
        for c in refined.specs[0].conditions
    )
    assert (
        next(
            c for c in refined.specs[0].conditions if c.attribute == "distance_m"
        ).value
        == 2000
    )


def test_no_evidence_cannot_manufacture_condition(registry):
    r = demand(
        "family walk",
        registry,
        draft={
            "demands": [
                {
                    "party": "children",
                    "conditions": [
                        {"attribute": "distance_m", "number": 2000, "unit": "m"}
                    ],
                }
            ]
        },
    )
    assert r.outcome == "clarify"


@pytest.mark.parametrize(
    "draft,outcome",
    [
        ({"demands": [{"activity": "bike", "party": "children"}]}, "unsupported"),
        ({"demands": [{"party": "children", "age": 3}]}, "clarify"),
        ({"demands": [{"party": "children", "near_me": True}]}, "clarify"),
        (
            {"demands": [{"party": "children", "place_phrase": "Alzano"}]},
            "start_awaiting_review",
        ),
        (
            {"demands": [{"party": "children", "place_phrase": "Ranica"}]},
            "unknown_start",
        ),
        ({"demands": []}, "clarify"),
    ],
)
def test_clarifications_do_not_search(registry, draft, outcome):
    assert demand("an outing", registry, draft=draft).outcome == outcome


def test_alternative_activities_form_groups(registry):
    r = demand(
        "family walk or bike ride",
        registry,
        draft={"demands": [{"party": "children"}, {"activity": "bike"}]},
    )
    assert [s.character_id for s in r.specs] == ["family_1h", "bike_1h"]


def test_parameter_binding_not_interpolation():
    spec = SearchSpec(
        "family_1h",
        "fixture-reviewed-v1",
        start_ids=("quote ' OR true",),
        conditions=(Condition("p", "visits_poi", "=", "poi-' OR true"),),
    )
    for arm in ("b", "c"):
        p = compile_spec(spec, arm)
        assert "quote ' OR true" not in p.query and "poi-' OR true" not in p.query
        if arm == "c":
            query, values = asyncpg_query(p)
            assert "%()" not in query and "quote ' OR true" not in query
            assert ["quote ' OR true"] in values


@pytest.mark.parametrize("arm", ["b", "c"])
async def test_cards_rechecked_labelled_and_diverse(store, arm):
    spec = SearchSpec(
        "family_1h",
        "fixture-reviewed-v1",
        start_label="valtesse",
        use_availability=True,
    )
    model = ScriptedModel()
    result = await Engine(store, model, arm).run("", frozen=(spec,))
    assert result.outcome == "match"
    assert 1 <= len(result.cards) <= 3
    assert all(
        c["character"] == "family_1h" and c["match_status"] == "match"
        for c in result.cards
    )
    ids = [c["id"] for c in result.cards]
    assert not {"fx-r01", "fx-r02"} <= set(ids)
    assert [s for s, _ in model.calls] == (
        ["controller", "answer"] if arm == "b" else ["answer"]
    )


async def test_zero_asphalt_regression_and_readback(store):
    spec = SearchSpec(
        "family_1h",
        "fixture-reviewed-v1",
        start_label="valtesse",
        use_availability=True,
        conditions=(
            Condition(
                "surface", "possible_asphalt_share", "<=", 0, "share", "every_leg"
            ),
        ),
    )
    result = await Engine(store, ScriptedModel(), "c").run("", frozen=(spec,))
    assert [c["id"] for c in result.cards] == ["fx-r17"]
    assert all(c["asphalt_upper_share"] == 0 for c in result.cards)
    assert any("0%" in r["value"] and "every leg" in r["value"] for r in result.reading)


async def test_no_match_is_explicit_with_alternatives(store):
    spec = SearchSpec(
        "family_1h",
        "fixture-reviewed-v1",
        start_label="citta_alta",
        use_availability=True,
        conditions=(Condition("short", "distance_m", "<=", 2000, "m"),),
    )
    result = await Engine(store, ScriptedModel(), "c").run("", frozen=(spec,))
    assert result.outcome == "no_match" and not result.cards
    assert [c["id"] for c in result.alternatives] == ["fx-r06"]
    assert result.alternatives[0]["differences"]


async def test_global_three_card_limit_across_groups(store):
    specs = tuple(
        SearchSpec(c, "fixture-reviewed-v1", use_availability=True)
        for c in ("family_1h", "bike_1h", "summit_2h", "nature_to_restaurant")
    )
    result = await Engine(store, ScriptedModel(), "c").run("", frozen=specs)
    assert len(result.cards) + len(result.alternatives) <= 3
    assert len({c["catalogue_group"] for c in result.cards}) == 3


async def test_stale_graph_is_unavailable_not_empty(store):
    async def wrong(_refs, _release):
        return []

    store.hydrate = wrong
    r = await Engine(store, None, "c").run(
        "", frozen=(SearchSpec("family_1h", "fixture-reviewed-v1"),)
    )
    assert r.outcome == "unavailable" and not r.cards


async def test_revoked_after_query_is_unavailable(store):
    original = store.hydrate

    async def revoke(refs, rid):
        rows = copy.deepcopy(await original(refs, rid))
        rows[0]["revoked"] = True
        return rows

    store.hydrate = revoke
    r = await Engine(store, None, "c").run(
        "", frozen=(SearchSpec("family_1h", "fixture-reviewed-v1"),)
    )
    assert r.outcome == "unavailable"


async def test_interpretation_failure_is_unavailable(store):
    result = await Engine(store, ScriptedModel(ModelUnavailable("provider")), "b").run(
        "hello"
    )
    assert result.outcome == "unavailable" and not store.executed


def test_overlap_exact_threshold_and_unknown():
    a = {"route_id": "a", "overlaps": {"b": 0.4}}
    b = {"route_id": "b", "overlaps": {}}
    assert not distinct(a, [b], complete=True)
    a["overlaps"]["b"] = 0.399999
    assert distinct(a, [b], complete=True)
    assert not distinct({"route_id": "c"}, [b], complete=False)


@pytest.mark.parametrize(
    "text",
    ["This is safe", "The venue is open", "https://x.example", "It takes 9999 minutes"],
)
def test_prose_never_adds_claims(text):
    assert not grounded_text(text, [{"id": "r1", "estimated_minutes": 60}])


def test_no_live_call_without_budget_prices():
    with pytest.raises(ModelUnavailable, match="frozen_prices"):
        Budget().model_call("author", live=True)
    with pytest.raises(ModelUnavailable, match="spending_limit"):
        Budget(
            max_cost_usd=0.001, input_usd_per_million=10, output_usd_per_million=10
        ).model_call("author", live=True)


@pytest.mark.parametrize("arm", ["b", "c"])
@pytest.mark.parametrize(
    "preference", ["closest_time", "easiest", "most_woodland", "least_road"]
)
def test_plan_seal_preserves_complete_demand(arm, preference):
    from dataclasses import replace

    from catalogue_query.compiler import verify_compiled

    spec = SearchSpec("family_1h", "fixture-reviewed-v1", preference=preference)
    plan = compile_spec(spec, arm)
    assert verify_compiled(plan) == spec
    with pytest.raises(ValueError, match="hash mismatch"):
        verify_compiled(
            replace(
                plan,
                search_spec={
                    **spec.as_dict(),
                    "preference": (
                        "easiest" if preference != "easiest" else "least_road"
                    ),
                },
            )
        )


def test_target_duration_is_applied_in_code(registry):
    r = demand(
        "a 2-hour peak outing",
        registry,
        draft={
            "demands": [
                {
                    "destination": "peak",
                    "conditions": [
                        {
                            "attribute": "est_min",
                            "number": 2,
                            "unit": "h",
                            "duration_kind": "target",
                            "evidence": "2-hour",
                        }
                    ],
                }
            ]
        },
    )
    assert r.outcome == "ready"
    assert [c.value for c in r.specs[0].conditions if c.attribute == "est_min"] == [
        (105, 135),
        (90, 150),
    ]


async def test_relative_reference_checks_live_approval_before_using_metric(store):
    spec = SearchSpec("family_1h", "fixture-reviewed-v1", start_label="valtesse")
    first = await Engine(store, None, "c").run("", frozen=(spec,), query_only=True)
    assert first.cards
    selected = first.cards[0]
    record = next(
        r for r in store.fixture["records"] if r["route_id"] == selected["id"]
    )
    record["revoked"] = True
    model = ScriptedModel(
        {"demands": [{"relative_card": 1, "relative_metric": "distance_m"}]}
    )
    result = await Engine(store, model, "c").run(
        "shorter than the first one", previous=first.specs, previous_cards=first.cards
    )
    assert result.outcome == "unavailable" and not result.cards
    assert [stage for stage, _ in model.calls] == ["interpretation"]


def test_inspection_separates_destination_nearby_and_listed_hours(store, registry):
    from catalogue_query.facts import inspect

    record = next(
        r
        for r in store.fixture["records"]
        if r["created_for"] == "nature_to_restaurant" and r.get("target")
    )
    context = {"pois": store.fixture["pois"], "registry": registry}
    data, text = inspect(
        record, ["destination", "opening_hours", "creation", "compatibility"], context
    )
    assert data["destination"]["target"] == record["target"]
    assert "Named outing goal:" in text
    assert data["opening_hours"]["live_opening_verified"] is False
    assert "is open" not in text.lower()
    assert "created_for" in data["creation"]
    assert "approved_compatible" in data["compatibility"]


async def test_start_inspection_does_not_expose_coordinates_or_query_names(store):
    model = ScriptedModel({"operation": "start_facts"})
    result = await Engine(store, model, "c").run(
        "Which starts have transport information?"
    )
    assert result.outcome == "facts" and not result.cards and not result.plans
    assert "start_id" not in result.text and "coordinates" not in result.text
    assert "timetables" in result.text


def test_model_clarification_cannot_add_opening_or_route_claims(registry):
    result = demand(
        "something else",
        registry,
        draft={
            "operation": "clarify",
            "clarification": "The venue is open and the route is safe",
        },
    )
    assert result.outcome == "clarify"
    assert "is open" not in result.message and "safe" not in result.message


def test_fixture_serving_proof_is_rejected_by_application(tmp_path):
    import json

    from vaivia_routes.catalogue import content_hash

    from catalogue_query.serving import proof

    body = {
        "release_id": "fixture-reviewed-v1",
        "S0_passed": True,
        "S5_passed": True,
        "scope": "fixture-evaluation-only",
    }
    path = tmp_path / "readiness.json"
    path.write_text(
        json.dumps({"body": body, "content_hash": content_hash(body)}), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="forbidden in the application"):
        proof(path)


def test_followup_retains_soft_semantic_preference_without_changing_eligibility(
    registry,
):
    first = demand(
        "a peaceful outing with kids",
        registry,
        draft={
            "demands": [
                {"party": "children", "semantic_preference": "peaceful woodland"}
            ]
        },
    ).specs
    result = demand("shorter please", registry, previous=first, draft={"demands": [{}]})
    assert result.outcome == "ready"
    assert result.specs[0].semantic_preference == "peaceful woodland"
    assert result.semantic_texts == ("peaceful woodland",)


def test_destination_followup_is_never_silently_lost(registry):
    previous = demand("a family walk", registry).specs
    result = demand(
        "include a peak",
        registry,
        previous=previous,
        turn=2,
        draft={"demands": [{"party": "children", "destination": "peak"}]},
    )
    assert result.outcome == "ready"
    goal = next(c for c in result.specs[0].conditions if c.id == "turn2.destination")
    assert (
        goal.attribute == "visits_type" and goal.value == "Peak" and not goal.relaxable
    )


def test_goal_is_distinct_from_a_visit_or_nearby_poi(store):
    from vaivia_routes.catalogue_contract import Verdict, evaluate

    record = copy.deepcopy(store.fixture["records"][0])
    record["target"] = None
    record["legs"][0]["visits"].append(
        {"poi_id": "test-peak", "types": ["Peak"], "pos_m": 10, "itin_pos_m": 10}
    )
    assert (
        evaluate(record, Condition("visit", "visits_type", value="Peak"))
        == Verdict.PASS
    )
    assert (
        evaluate(
            record,
            Condition(
                "goal", "target_type", value="Peak", scope="itinerary", relaxable=False
            ),
        )
        == Verdict.FAIL
    )


def test_near_me_without_a_reviewed_start_cannot_search_the_whole_territory(registry):
    result = demand(
        "a family walk near me",
        registry,
        near_start_ids=(),
        draft={"demands": [{"party": "children", "near_me": True}]},
    )
    assert result.outcome == "no_match" and not result.specs
    assert "within 10 km" in result.message


def test_alternative_copy_states_the_recorded_surface_difference(store):
    from catalogue_query.engine import difference_text

    record = copy.deepcopy(store.fixture["records"][0])
    record["legs"][0]["surface"] = {
        "asphalt": record["legs"][0]["distance_m"] * 0.6,
        "gravel": record["legs"][0]["distance_m"] * 0.4,
    }
    text = difference_text(
        record,
        Condition("s", "possible_asphalt_share", "<=", 0.2, "share", scope="every_leg"),
        "fail",
    )
    assert "60%" in text and "20%" in text and "requested" in text
