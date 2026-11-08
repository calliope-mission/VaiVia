"""Publication gates and review maintenance must not manufacture evidence."""

from pathlib import Path

import pytest
from vaivia_routes.catalogue import content_hash, load_registry

from catalogue.calibration import validate
from catalogue.publication import leg_facts, surface_metres
from catalogue.store import persist


@pytest.fixture
def registry():
    return load_registry(
        Path(__file__).resolve().parents[2] / "data/parco_dei_colli/characters.yaml"
    )


def book(registry):
    return {
        "registry_hash": content_hash(registry),
        "elevation_method_version": registry["elevation_method_version"],
        "outings": [
            {
                "outing_id": f"fixture-{char}-{i}",
                "character_id": char,
                "route_content_hash": "synthetic-test-only",
                "measured_at": "2026-11-07T10:00:00Z",
                "reviewer": "Fixture reviewer",
                "measurement_source": "synthetic unit-test values, not field evidence",
                "time_model_version": registry["time_model_version"],
                "observed_moving_minutes": 60,
                "estimated_unrounded_minutes": 60,
            }
            for char in registry["characters"]
            for i in range(3)
        ],
    }


def test_calibration_accepts_complete_and_exact_versions(registry):
    assert len(validate(book(registry), registry)["results"]) == 4


@pytest.mark.parametrize(
    "mutation", ["missing", "outlier", "median", "version", "proxy"]
)
def test_calibration_blocks_insufficient_or_bad_evidence(registry, mutation):
    data = book(registry)
    if mutation == "missing":
        data["outings"].pop()
    if mutation == "outlier":
        data["outings"][0]["estimated_unrounded_minutes"] = 76
    if mutation == "median":
        for row in data["outings"]:
            row["estimated_unrounded_minutes"] = 70
    if mutation == "version":
        data["registry_hash"] = "old"
    if mutation == "proxy":
        data["adopted_proxy_rules"] = ["missing-sac-proxy"]
    with pytest.raises(ValueError):
        validate(data, registry)


def test_single_reassessment_never_withdraws_other_routes():
    class NoWrites:
        def execute(self, *_args):
            raise AssertionError("partial rebuild must not issue global withdrawal")

    assert persist(NoWrites(), [], "fixture", complete_build=False) == {
        "unchanged": 0,
        "needs_review": 0,
    }


def test_surface_normalization_keeps_uncertainty():
    m = surface_metres(
        {"asphalt": 0.1, "paved": 0.2, "concrete": 0.1, "ground": 0.2, "unknown": 0.4},
        1000,
    )
    assert m == {
        "asphalt": 100,
        "paved_generic": 200,
        "paved_other": 100,
        "ground": 200,
        "untagged": 400,
        "gravel": 0,
    }


def test_leg_uses_current_section_times_and_full_bike_range(registry):
    facts = {
        "distance_m": 2000,
        "ascent_m": 0,
        "descent_m": 0,
        "surface": {"unknown": 1},
        "walk_sections": [{"distance_m": 2000, "ascent_m": 0, "descent_m": 0}],
        "bike_samples": [{"length_m": 2000, "gradient": 0, "surface": None}],
    }
    leg = leg_facts(facts, "outbound", registry)
    assert leg["est_min_adult"] == 30
    assert leg["est_min_child"] == 45
    assert leg["est_min_bike_min"] < leg["est_min_bike_max"]
    assert leg["sac_unknown_m"] == 2000


@pytest.mark.parametrize("activity", ["walk", "bike"])
@pytest.mark.parametrize("evidence_value", [None, False, True])
def test_conditional_and_barrier_access_survive_character_changes(
    activity, evidence_value
):
    from vaivia_routes.catalogue import segment_legality

    tags = {"access:conditional": "no @ (winter)", "bicycle": "yes"}
    evidence = {
        "conditionals_resolved": evidence_value,
        "park_cycling_rules_verified": True,
    }
    assert segment_legality(tags, True, evidence, activity, True) == evidence_value
    evidence["conditionals_resolved"] = True
    assert (
        segment_legality(
            tags, True, evidence, activity, True, barrier_clear=evidence_value
        )
        == evidence_value
    )


def test_calibration_recomputes_from_stored_facts(registry):
    from catalogue.calibration import measured_book

    class Cursor:
        def fetchone(self):
            return (
                "actual-hash",
                {
                    "distance_m": 2000,
                    "walk_sections": [
                        {"distance_m": 2000, "ascent_m": 0, "descent_m": 0}
                    ],
                },
            )

    class Connection:
        def execute(self, *_args):
            return Cursor()

    data = book(registry)
    data["outings"] = [
        {
            **data["outings"][0],
            "route_id": "fixture",
            "version": 1,
            "route_content_hash": "actual-hash",
            "estimated_unrounded_minutes": 45,
        }
    ]
    assert (
        measured_book(Connection(), data, registry)["outings"][0][
            "estimated_unrounded_minutes"
        ]
        == 45
    )
    data["outings"][0]["estimated_unrounded_minutes"] = 44
    with pytest.raises(ValueError, match="disagrees"):
        measured_book(Connection(), data, registry)


def test_gradient_windows_use_exact_length_and_both_endpoints():
    from vaivia_routes.catalogue import gradient_windows

    profile = {"distance_m": [0, 40, 60, 100], "elevation_m": [0, 0, 20, 20]}
    windows = gradient_windows(profile, 50)
    assert max(w["absolute_gradient"] for w in windows) == 0.4
    assert all(w["end_m"] - w["start_m"] == 50 for w in windows)
    dense = {
        "distance_m": [0, 20, 40, 50, 60, 80, 100],
        "elevation_m": [0, 0, 0, 10, 20, 20, 20],
    }
    assert max(w["absolute_gradient"] for w in gradient_windows(dense, 50)) == 0.4
