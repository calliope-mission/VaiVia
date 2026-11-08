"""Family countryside limits, directional access and loop fallback policy."""

from copy import deepcopy
from pathlib import Path

import pytest
from vaivia_routes.catalogue import assess_character, load_registry

from catalogue.countryside import aggregate
from catalogue.family_search import ordered_anchors


@pytest.fixture
def registry():
    return load_registry(
        Path(__file__).resolve().parents[2] / "data/parco_dei_colli/characters.yaml"
    )


def part(
    length,
    green=0,
    street=0,
    unknown=0,
    *,
    forward=True,
    crossing=False,
    direct=False,
    intervals=None,
):
    return {
        "length_m": length,
        "green_m": green,
        "street_m": street,
        "unknown_m": unknown,
        "forward": forward,
        "mapped_crossing": crossing,
        "direct_street": direct,
        "street_intervals": (
            intervals if intervals is not None else [[0, 1]] if street else []
        ),
    }


def assess(parts, registry):
    facts = {
        "shape": "loop",
        "distance_m": sum(p["length_m"] for p in parts),
        "ascent_m": 0,
        "sac_max_rank": 1,
        "exposed": False,
        "rolling_50m_gradient_max": 0.01,
        "continuous": True,
        "legal_foot_or_bike": True,
        "territory_valid": True,
        "profile_complete": True,
        "loop_retrace_share": 0,
        "out_and_back_highlight_verified": True,
    }
    facts["walk_sections"] = [
        {"distance_m": facts["distance_m"], "ascent_m": 0, "descent_m": 0}
    ]
    facts.update(aggregate(parts, context_id="synthetic-test-only"))
    return assess_character(facts, "family_1h", registry)


def verdict(body, field):
    return next(r["status"] for r in body["rules"] if r["field"] == field)


def test_paved_park_path_has_no_asphalt_requirement(registry):
    assert assess([part(2400, green=2400)], registry)["result"] == "compatible"
    assert not any(
        r["field"] == "asphalt_upper_share"
        for r in registry["characters"]["family_1h"]["rules"]
    )


def test_street_only_fails_even_with_easy_terrain_and_time(registry):
    body = assess([part(2400, street=2400, direct=True)], registry)
    assert verdict(body, "estimated_minutes_max") == "pass"
    assert verdict(body, "nature_share_lower") == "fail"
    assert verdict(body, "street_share_upper") == "fail"
    assert verdict(body, "street_length_upper_m") == "fail"


def test_both_street_limits_are_required_and_caps_have_no_margin(registry):
    assert (
        assess(
            [
                part(200, street=200, direct=True),
                part(2000, green=2000),
                part(200, street=200, direct=True),
            ],
            registry,
        )["result"]
        == "compatible"
    )
    over = assess(
        [
            part(200.001, street=200.001, direct=True),
            part(2000, green=2000),
            part(200, street=200, direct=True),
        ],
        registry,
    )
    assert verdict(over, "street_share_upper") == "pass"
    assert verdict(over, "street_length_upper_m") == "fail"
    short = assess(
        [
            part(150, street=150, direct=True),
            part(700, green=700),
            part(150, street=150, direct=True),
        ],
        registry,
    )
    assert verdict(short, "street_length_upper_m") == "pass"
    assert verdict(short, "street_share_upper") == "fail"


def test_nature_minimum_is_a_hard_rule(registry):
    assert (
        verdict(assess([part(2400, green=1680)], registry), "nature_share_lower")
        == "pass"
    )
    assert (
        verdict(assess([part(2400, green=1679.99)], registry), "nature_share_lower")
        == "fail"
    )


def test_missing_context_never_establishes_compliance(registry):
    assert assess([part(2400, unknown=2400)], registry)["result"] != "compatible"
    missing = aggregate([{"length_m": 2400, "missing": True}], context_id="missing")
    assert missing["nature_share_lower"] is None
    assert missing["street_share_upper"] is None


def test_out_and_back_counts_start_access_in_both_directions():
    parts = [
        part(100, street=100, direct=True),
        part(1000, green=1000),
        part(1000, green=1000, forward=False),
        part(100, street=100, direct=True, forward=False),
    ]
    facts = aggregate(parts, context_id="fixture")
    assert facts["street_length_upper_m"] == 200
    assert facts["street_access_only"] is True
    assert facts["street_share_upper"] == pytest.approx(200 / 2200)


def test_midroute_street_is_not_an_access_connector(registry):
    parts = [
        part(1190, green=1190),
        part(20, street=20, direct=True),
        part(1190, green=1190),
    ]
    assert verdict(assess(parts, registry), "street_access_only") == "fail"
    parts[1]["mapped_crossing"] = True
    parts[1]["direct_street"] = False
    body = assess(parts, registry)
    assert verdict(body, "street_access_only") == "pass"
    assert body["result"] == "compatible"


def test_ambiguous_roadside_piece_needs_evidence(registry):
    body = assess(
        [part(2400, green=2376, street=24, intervals=[[0.495, 0.505]])], registry
    )
    assert verdict(body, "street_access_only") == "unknown"
    assert body["result"] == "evidence_needed"


def test_nature_and_roads_are_not_the_same_as_paving():
    facts = aggregate(
        [part(2400, green=2160, street=240, intervals=[[0, 0.1]], direct=True)],
        context_id="fixture",
    )
    assert facts["nature_share_lower"] == 0.9
    assert facts["street_share_upper"] == 0.1


def test_anchor_order_is_deterministic_and_spreads_cells():
    rows = [(1, 25, 0, 0), (2, 25, 1, 1), (3, 25, 200, 200), (4, 30, 400, 400)]
    assert ordered_anchors(rows, [50, 60], 4) == ordered_anchors(
        list(reversed(rows)), [50, 60], 4
    )
    assert 3 in ordered_anchors(rows, [50], 4)


@pytest.mark.parametrize("loops_qualify", [False, True])
def test_highlight_fallback_only_after_no_qualifying_loop(
    monkeypatch, registry, loops_qualify
):
    import catalogue.family_search as search
    import catalogue.generate as generation

    registry = deepcopy(registry)
    registry["defaults"]["maximum_attempts"] = 10

    class Cursor:
        def fetchall(self):
            return [(2, 25, 100, 100)]

        def fetchone(self):
            return ("unchanged-network", [])

    class Connection:
        def execute(self, *_args):
            return Cursor()

    monkeypatch.setattr(search, "prepare_graph", lambda *_: {"context_id": "fixture"})
    monkeypatch.setattr(search, "latest_rejections", lambda *_: set())
    monkeypatch.setattr(search, "path", lambda _c, a, b, _p: [(100 + b, True)])
    monkeypatch.setattr(
        search,
        "promising",
        lambda row, _r: row["document"]["shape"] == "loop" and loops_qualify,
    )
    monkeypatch.setattr(
        generation, "select_distinct", lambda rows, maximum, *_a, **_kw: rows[:maximum]
    )

    def measured(_c, _s, _key, _spec, _reg, sequence, shape, destination):
        return {
            "route_id": shape,
            "facts": {},
            "score": 0,
            "checks": [],
            "document": {"shape": shape, "catalogue": {}},
        }

    monkeypatch.setattr(generation, "build_candidate", measured)
    monkeypatch.setattr(search, "assess_character", lambda *_: {"rules": []})

    def highlights(*_args):
        assert (
            not loops_qualify
        ), "Highlight fallback must not run when a loop qualified"
        return [{"id": "fixture-poi", "name": "Mapped playground", "vertex": 2}]

    monkeypatch.setattr(generation, "waypoints", highlights)
    rows = list(
        search.candidates(
            Connection(),
            {"id": "fixture_start", "network_vertex": 1},
            "family_1h",
            registry["characters"]["family_1h"],
            registry,
        )
    )
    shapes = [r["document"]["shape"] for r in rows]
    assert ("out_and_back" in shapes) is not loops_qualify
    if not loops_qualify:
        back = next(r for r in rows if r["document"]["shape"] == "out_and_back")
        assert back["document"]["catalogue"]["loop_search"]["bounded"]
        assert (
            "No qualifying loop found in this search"
            in back["document"]["catalogue"]["loop_search"]["reason"]
        )


def test_interval_partition_unions_overlaps_and_removes_streets():
    from catalogue.countryside import partition

    green, street, unknown = partition(
        [[0, 0.6], [0.4, 1]], [[0.2, 0.3]], [[0, 0.5], [0.5, 1]]
    )
    assert sum(b - a for a, b in green) == pytest.approx(0.9)
    assert sum(b - a for a, b in street) == pytest.approx(0.1)
    assert unknown == []


def test_green_evidence_cannot_also_be_unknown_after_clipping():
    from catalogue.countryside import partition

    green, street, unknown = partition(
        [[0, 0.933]], [[0.933, 1]], [[0, 0.5], [0.5000000001, 0.9]]
    )
    assert sum(b - a for a, b in green + street + unknown) == pytest.approx(1)
    assert unknown == []


def test_ambiguous_closed_source_is_unknown_except_proven_street():
    from catalogue.countryside import partition

    assert partition(None, None, [[0, 1]]) == ([], [], [[0, 1]])
    green, street, unknown = partition(None, None, None, direct_street=True)
    assert green == [] and street == [[0, 1]] and unknown == []
