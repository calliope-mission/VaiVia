from itertools import product

import pytest

from vaivia_routes.catalogue import (
    time_bounds,
    walk_minutes,
    walk_sections,
)
from vaivia_routes.catalogue_contract import (
    Condition,
    SearchSpec,
    Verdict,
    classify,
    conjunction,
    disjunction,
    eligible,
    evaluate,
    negate,
    surface_verdict,
)


def route():
    return {
        "route_id": "fixture-r1",
        "version": 1,
        "release_id": "fixture-release",
        "territory_id": "parco_dei_colli",
        "publication_approved": True,
        "revoked": False,
        "availability": "open",
        "shape": "loop",
        "start": {
            "id": "fixture-start",
            "review_status": "approved",
            "serves": ["valtesse"],
            "parking": [],
        },
        "assessments": {
            "family_1h": {
                "result": "compatible",
                "review_status": "approved",
                "current": True,
                "rules": [{"status": "pass"}],
            }
        },
        "legs": [
            {
                "role": "whole",
                "distance_m": 2000,
                "ascent_m": 50,
                "est_min_adult": 40,
                "est_min_child": 60,
                "surface": {"asphalt": 0, "gravel": 2000},
                "visits": [],
                "sac_max": 1,
                "sac_unknown_m": 0,
            }
        ],
    }


def spec(conditions=()):
    return SearchSpec("family_1h", "fixture-release", conditions=conditions)


@pytest.mark.parametrize(
    "values", list(product([Verdict.PASS, Verdict.FAIL, Verdict.UNKNOWN], repeat=3))
)
def test_three_valued_logic(values):
    values = list(values)
    assert conjunction(values) == (
        Verdict.FAIL
        if Verdict.FAIL in values
        else Verdict.UNKNOWN if Verdict.UNKNOWN in values else Verdict.PASS
    )
    assert disjunction(values) == (
        Verdict.PASS
        if Verdict.PASS in values
        else Verdict.UNKNOWN if Verdict.UNKNOWN in values else Verdict.FAIL
    )
    assert negate(negate(values[0])) == values[0]


@pytest.mark.parametrize("unknown", [1, 100, 400, 1800, 2000])
def test_zero_asphalt_never_passes_untagged(unknown):
    leg = {
        "distance_m": 2000,
        "surface": {"untagged": unknown, "gravel": 2000 - unknown},
    }
    assert surface_verdict([leg], False, 0, False) == Verdict.UNKNOWN


def test_surface_boundary_and_known_fail():
    leg = {
        "distance_m": 1000,
        "surface": {"asphalt": 100, "untagged": 100, "gravel": 800},
    }
    assert surface_verdict([leg], False, 0.2, False) == Verdict.PASS
    assert surface_verdict([leg], False, 0.1, False) == Verdict.UNKNOWN
    assert surface_verdict([leg], False, 0.09, False) == Verdict.FAIL


def test_whole_and_each_leg_are_different():
    legs = [
        {"distance_m": 100, "surface": {"asphalt": 100}},
        {"distance_m": 900, "surface": {"gravel": 900}},
    ]
    assert surface_verdict(legs, False, 0.2, True) == Verdict.PASS
    assert surface_verdict(legs, False, 0.2, False) == Verdict.FAIL


def test_not_unknown_stays_unknown():
    child = Condition("surface", "possible_asphalt_share", "<=", 0, "share")
    r = route()
    r["legs"][0]["surface"] = {"untagged": 2000}
    assert (
        evaluate(r, Condition("not", logic="not", children=(child,))) == Verdict.UNKNOWN
    )


@pytest.mark.parametrize(
    "path,value",
    [
        (("revoked",), True),
        (("publication_approved",), False),
        (("release_id",), "old"),
        (("territory_id",), "lecco"),
        (("start", "review_status"), "pending"),
        (("assessments", "family_1h", "review_status"), "needs_review"),
        (("assessments", "family_1h", "result"), "incompatible"),
        (("assessments", "family_1h", "current"), False),
    ],
)
def test_mandatory_scope_cannot_be_relaxed(path, value):
    r = route()
    node = r
    for key in path[:-1]:
        node = node[key]
    node[path[-1]] = value
    assert not eligible(r, spec())
    assert classify(r, spec()) is None


def test_failed_rule_blocks_even_forged_compatible_assessment():
    r = route()
    r["assessments"]["family_1h"]["rules"] = [{"status": "fail"}]
    assert not eligible(r, spec())


def test_alternative_is_explicit_and_retains_demand():
    c = Condition("distance", "distance_m", "<=", 1000, "m")
    s = spec((c,))
    result = classify(route(), s)
    assert result["match_kind"] == "alternative"
    assert result["differences"] == [
        {"id": "distance", "status": "fail", "relaxable": True}
    ]
    assert s.conditions[0].value == 1000
    assert (
        classify(
            route(),
            spec((Condition("peak", "visits_poi", value="peak", relaxable=False),)),
        )
        is None
    )


def test_order_across_legs_and_first_visit():
    r = route()
    r["legs"][0]["role"] = "outbound"
    r["legs"][0]["visits"] = [
        {"poi_id": "f", "types": ["DrinkingWater"], "itin_pos_m": 100}
    ]
    r["legs"].append(
        {
            "role": "return",
            "visits": [{"poi_id": "p", "types": ["Playground"], "itin_pos_m": 2100}],
        }
    )
    assert (
        evaluate(
            r, Condition("order", "visits_order", value=("DrinkingWater", "Playground"))
        )
        == Verdict.PASS
    )
    assert (
        evaluate(
            r, Condition("order", "visits_order", value=("Playground", "DrinkingWater"))
        )
        == Verdict.FAIL
    )


@pytest.mark.parametrize(
    "parking,status",
    [
        (
            {"access": "yes", "walk_network_m": 300, "walk_path_verified": True},
            Verdict.PASS,
        ),
        (
            {"access": "private", "walk_network_m": 10, "walk_path_verified": True},
            Verdict.FAIL,
        ),
        ({"access": "yes", "walk_network_m": 10}, Verdict.UNKNOWN),
        (
            {"access": None, "walk_network_m": 10, "walk_path_verified": True},
            Verdict.UNKNOWN,
        ),
    ],
)
def test_parking_requires_both_permission_and_verified_walk(parking, status):
    r = route()
    r["start"]["parking"] = [parking]
    assert evaluate(r, Condition("parking", "start_parking")) == status


@pytest.mark.parametrize(
    "data",
    [
        {"id": "x", "attribute": "distance_m", "value": 2, "unit": "km"},
        {"id": "x", "attribute": "distance_m", "value": float("nan"), "unit": "m"},
        {
            "id": "x",
            "attribute": "possible_asphalt_share",
            "op": ">=",
            "value": 0.9,
            "unit": "share",
        },
        {"id": "x", "attribute": "password", "value": "x"},
        {"id": "x", "logic": "not", "children": []},
    ],
)
def test_closed_condition_schema(data):
    with pytest.raises(ValueError):
        Condition.from_dict(data)


def test_section_model_is_unrounded_and_nonadditive():
    model = {"flat_kmh": 4, "ascent_mh": 300, "descent_mh": 500}
    sections = walk_sections(
        {"distance_m": [0, 3000, 4000, 5000], "elevation_m": [0, 0, 300, 0]}
    )
    total = sum(
        walk_minutes(s["distance_m"], s["ascent_m"], s["descent_m"], model)
        for s in sections
    )
    assert total == pytest.approx(156)
    assert walk_minutes(5000, 300, 300, model) == pytest.approx(133.5)
    registry = {
        "time_models": {
            "adult_walk": {**model, "aggregation": "per_section"},
            "child_walk": {"base": "adult_walk", "multiplier": 1.5},
        }
    }
    assert time_bounds(
        {"walk_sections": sections}, {"time_model": "child_walk"}, registry
    ) == pytest.approx((234, 234))


def test_missing_profile_cannot_qualify_sections():
    assert walk_sections({"distance_m": [0, 10], "elevation_m": [10, None]}) is None
    registry = {"time_models": {"adult_walk": {"aggregation": "per_section"}}}
    assert time_bounds({"distance_m": 1}, {"time_model": "adult_walk"}, registry) == (
        None,
        None,
    )


def test_unknown_bicycle_surface_has_two_bounds():
    model = {
        "flat_kmh": {"paved": 18, "gravel": 14, "ground": 10, "unknown": 8},
        "minimum_kmh": 3,
        "maximum_kmh": 22,
        "unknown_flat_kmh_bounds": [8, 18],
    }
    facts = {"bike_samples": [{"length_m": 12000, "gradient": 0, "surface": None}]}
    low, high = time_bounds(
        facts, {"time_model": "bike"}, {"time_models": {"bike": model}}
    )
    assert low == pytest.approx(40)
    assert high == pytest.approx(90)


def test_reviewed_registry_is_separate_from_frozen_baseline():
    from pathlib import Path

    from vaivia_routes.catalogue import load_registry

    registry = load_registry(
        Path(__file__).resolve().parents[3] / "data/parco_dei_colli/characters.yaml"
    )
    assert registry["schema_version"] == 2
    assert registry["time_models"]["adult_walk"]["aggregation"] == "per_section"
    family = registry["characters"]["family_1h"]
    assert next(r["value"] for r in family["rules"] if r["field"] == "ascent_m") == 100
    assert (
        next(
            r["value"]
            for r in family["rules"]
            if r["field"] == "rolling_50m_gradient_max"
        )
        == 0.15
    )
    assert registry["time_models"]["bike"]["unknown_flat_kmh_bounds"] == [8, 18]


@pytest.mark.parametrize(
    "op,value,status",
    [
        ("between", [60, 70], Verdict.UNKNOWN),
        ("between", [50, 70], Verdict.PASS),
        ("<=", 60, Verdict.UNKNOWN),
        ("<=", 70, Verdict.PASS),
        (">=", 60, Verdict.UNKNOWN),
        (">=", 70, Verdict.FAIL),
    ],
)
def test_duration_condition_uses_full_bicycle_interval(op, value, status):
    record = route()
    record["legs"][0].update(est_min_bike=66, est_min_bike_min=58, est_min_bike_max=66)
    assert (
        evaluate(record, Condition("time", "est_min", op, value, "min", pace="bike"))
        == status
    )


def test_and_group_cannot_hide_two_failed_requirements_as_one_alternative():
    from vaivia_routes.catalogue_contract import classify

    record = route()
    spec = SearchSpec(
        "family_1h",
        record["release_id"],
        conditions=(
            Condition(
                "both",
                logic="all",
                children=(
                    Condition("d", "distance_m", "<=", 1, "m"),
                    Condition("t", "est_min", "<=", 1, "min"),
                ),
            ),
        ),
    )
    assert len(spec.conditions) == 2
    assert classify(record, spec) is None


@pytest.mark.parametrize(
    "attribute,scope,unit,value",
    [
        ("est_min", "any_leg", "min", 60),
        ("visits_type", "every_leg", None, "DrinkingWater"),
    ],
)
def test_unregistered_quantification_is_rejected_instead_of_ignored(
    attribute, scope, unit, value
):
    with pytest.raises(ValueError):
        Condition("x", attribute, value=value, unit=unit, scope=scope).validate()
