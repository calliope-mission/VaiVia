"""Publication and request matching share strict metrics and predicates."""

from pathlib import Path

import pytest

from vaivia_routes.catalogue import (
    bike_minutes,
    catalogue_id,
    character_failures,
    content_hash,
    estimated_minutes,
    keep_distinct,
    load_registry,
    surface_facts,
    violations,
    walk_minutes,
)

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture
def registry():
    # Frozen pre-review baseline; the reviewed v2 contract has its own tests.
    return load_registry(ROOT / "data/parco_dei_colli/characters-v1.yaml")


def family():
    return {
        "activity": "walk",
        "shape": "loop",
        "distance_m": 2000,
        "ascent_m": 50,
        "descent_m": 50,
        "sac_max_rank": 1,
        "exposed": False,
        "rolling_20m_gradient_max": 0.1,
        "continuous": True,
        "loop_retrace_share": 0,
        "legal_foot_or_bike": True,
        "territory_valid": True,
        "profile_complete": True,
        "evidence_complete": True,
    }


def test_walking_formula_and_child_pace(registry):
    facts = family()
    adult = walk_minutes(2000, 50, 50, registry["time_models"]["adult_walk"])
    assert adult == pytest.approx(38)
    assert estimated_minutes(
        facts, registry["characters"]["family_1h"], registry
    ) == pytest.approx(57)
    assert walk_minutes(1000, None, 20, registry["time_models"]["adult_walk"]) is None


def test_walking_aggregation_is_independent_of_segment_splits(registry):
    model = registry["time_models"]["adult_walk"]
    assert walk_minutes(
        sum([600, 1400]), sum([50, 0]), sum([0, 50]), model
    ) == walk_minutes(2000, 50, 50, model)


@pytest.mark.parametrize(
    "field,value",
    [
        ("distance_m", 3000.01),
        ("ascent_m", 150.01),
        ("sac_max_rank", 2),
        ("sac_max_rank", None),
        ("exposed", True),
        ("exposed", None),
        ("rolling_20m_gradient_max", 0.20001),
        ("profile_complete", False),
    ],
)
def test_family_hard_rules_fail_closed(registry, field, value):
    facts = family()
    facts[field] = value
    assert character_failures(facts, registry["characters"]["family_1h"], registry)


def test_family_hard_rules_allow_valid_facts(registry):
    assert not character_failures(
        family(), registry["characters"]["family_1h"], registry
    )


def test_surface_unknown_cannot_hide_asphalt():
    facts = surface_facts(
        {"asphalt": 0.1, "paved": 0.05, "unknown": 0.1, "gravel": 0.75}
    )
    assert facts["asphalt_upper_share"] == pytest.approx(0.25)
    assert violations(
        facts, [{"field": "asphalt_upper_share", "op": "max", "value": 0.2}]
    )
    assert surface_facts({"asphalt": 0.2, "gravel": 0.8})["asphalt_upper_share"] == 0.2
    assert surface_facts({"concrete": 0.6, "gravel": 0.4})["asphalt_upper_share"] == 0
    with pytest.raises(ValueError):
        surface_facts({"gravel": 0.8})


def test_bike_direction_and_missing_gradient(registry):
    model = registry["time_models"]["bike"]
    uphill = bike_minutes(
        [{"length_m": 1000, "surface": "gravel", "gradient": 0.08}], model
    )
    downhill = bike_minutes(
        [{"length_m": 1000, "surface": "gravel", "gradient": -0.08}], model
    )
    assert uphill > downhill
    assert (
        bike_minutes([{"length_m": 1000, "surface": "gravel", "gradient": None}], model)
        is None
    )


def test_overlap_is_length_based_not_edge_count():
    a = {"route_id": "a", "score": 3, "ground": {"long": 900, "short": 100}}
    b = {"route_id": "b", "score": 2, "ground": {"long": 900, "other": 100}}
    c = {"route_id": "c", "score": 1, "ground": {"fresh": 1000}}
    assert [r["route_id"] for r in keep_distinct([b, c, a])] == ["a", "c"]


def test_identity_excludes_run_but_includes_character_and_start():
    one = catalogue_id("park", "start", "family", "geometry")
    assert one == catalogue_id("park", "start", "family", "geometry")
    assert one != catalogue_id("park", "other", "family", "geometry")
    assert one != catalogue_id("park", "start", "bike", "geometry")
    assert content_hash({"a": 1, "b": 2}) == content_hash({"b": 2, "a": 1})


def test_hash_survives_jsonb_negative_zero_normalization():
    assert content_hash({"score": -0.0}) == content_hash({"score": 0.0})


def test_mode_specific_oneway_is_a_hard_rule():
    from vaivia_routes.catalogue import direction_allowed

    assert direction_allowed({"oneway": "yes"}, "walk", False) is True
    assert direction_allowed({"oneway:foot": "yes"}, "walk", False) is False
    assert (
        direction_allowed({"oneway": "yes", "oneway:bicycle": "no"}, "bike", False)
        is True
    )
    assert direction_allowed({"oneway": "-1"}, "bike", True) is False
    assert direction_allowed({"oneway:foot": "reversible"}, "walk", True) is None


def test_config_defined_dog_and_stroller_facts_keep_unknowns():
    from vaivia_routes.catalogue import aggregate_segment_facts

    definitions = {
        "dogs": {
            "source_tag": "dog",
            "reducer": "all",
            "values": {"yes": True, "no": False},
        },
        "width": {"source_tag": "width", "numeric": True, "reducer": "min"},
    }
    segments = [
        {"snapshot": {"tags": {"dog": "yes", "width": "1.2"}}},
        {"snapshot": {"tags": {"width": "0.8"}}},
    ]
    facts = aggregate_segment_facts(segments, definitions)
    assert facts == {"dogs": None, "width": 0.8}
    segments[1]["snapshot"]["tags"]["dog"] = "no"
    assert aggregate_segment_facts(segments, definitions)["dogs"] is False
    segments[1]["snapshot"]["evidence"] = {"dogs": True}
    assert aggregate_segment_facts(segments, definitions)["dogs"] is False
    del segments[1]["snapshot"]["tags"]["dog"]
    assert aggregate_segment_facts(segments, definitions)["dogs"] is True


def test_rolling_grade_crosses_short_segment_boundaries():
    from vaivia_routes.catalogue import rolling_gradient

    assert rolling_gradient(
        {
            "distance_m": [0, 5, 10, 15, 20, 25],
            "elevation_m": [100, 100, 101, 102, 103, 104],
        }
    ) == pytest.approx(0.2)
    assert (
        rolling_gradient({"distance_m": [0, 10, 20], "elevation_m": [100, None, 103]})
        is None
    )
