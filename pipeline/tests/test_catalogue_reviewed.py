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


def test_catalogue_surface_metrics_use_lengths_before_display_rounding():
    from types import SimpleNamespace

    from vaivia_routes.catalogue import surface_facts, violations
    from vaivia_routes.document import Span, shares

    from catalogue.generate import surface_distribution

    lengths = dict(
        zip(
            (
                "asphalt",
                "cobblestone",
                "concrete",
                "grass_paver",
                "gravel",
                "ground",
                "paved",
                "paving_stones",
                "sett",
                "unhewn_cobblestone",
                "unknown",
            ),
            (4495, 114, 11, 8, 68, 2844, 4, 625, 51, 168, 1611),
            strict=True,
        )
    )
    rounded = shares(Span(key, length) for key, length in lengths.items())
    assert sum(rounded.values()) == pytest.approx(0.9999)
    exact = surface_distribution(
        [
            SimpleNamespace(surface=key, length_m=length)
            for key, length in lengths.items()
        ]
    )
    assert sum(exact.values()) == pytest.approx(1)
    facts = surface_facts(exact)
    assert facts["asphalt_share"] == pytest.approx(4495 / 9999)
    assert facts["asphalt_upper_share"] == pytest.approx(
        (4495 + 4 + 8 + 168 + 1611) / 9999
    )
    near_cap = surface_distribution(
        [
            SimpleNamespace(surface="asphalt", length_m=200.001),
            SimpleNamespace(surface="ground", length_m=799.999),
        ]
    )
    assert exact["unknown"] > 0
    assert violations(
        surface_facts(near_cap),
        [{"field": "asphalt_upper_share", "op": "max", "value": 0.2}],
    )


@pytest.mark.parametrize("change_evidence", [False, True])
def test_repeated_recipes_reuse_measurements_but_refresh_changed_evidence(
    monkeypatch, change_evidence
):
    import catalogue.generate as generation

    class Source:
        calls = 0
        epoch = 0

        def execute(self, *_args):
            self.calls += 1
            self.epoch = int(change_evidence and self.calls >= 3)
            return self

        def fetchone(self):
            return "reviewed-network", [{"revision": self.epoch}]

    source = Source()
    built = []

    def measure(*_args):
        built.append(source.epoch)
        return {"facts": {"revision": source.epoch}}

    monkeypatch.setattr(
        generation,
        "waypoints",
        lambda *_: [{"id": "venue", "vertex": 2, "coordinates": [9, 45]}],
    )
    monkeypatch.setattr(generation, "leg", lambda *_: [(99, True)])
    monkeypatch.setattr(generation, "build_candidate", measure)
    spec = {
        "activity": "walk",
        "duration_minutes": [30, 60],
        "time_model": "adult_walk",
        "rules": [
            {"field": "shape", "op": "equals", "value": "one_way"},
            {"field": "food_destination", "op": "equals", "value": True},
        ],
    }
    registry = {
        "defaults": {"duration_targets": 1, "bearings": 4, "maximum_attempts": 4}
    }
    result = list(
        generation.candidates(
            source,
            {"network_vertex": 1, "coordinates": [9, 45]},
            "nature_to_restaurant",
            spec,
            registry,
        )
    )
    assert len(result) == 4
    assert built == ([0, 1] if change_evidence else [0])
    assert [row["facts"]["revision"] for row in result] == (
        [0, 0, 1, 1] if change_evidence else [0, 0, 0, 0]
    )
    result[0]["facts"]["revision"] = 999
    assert result[1]["facts"]["revision"] == 0
