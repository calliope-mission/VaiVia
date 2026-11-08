"""Catalogue compilation and authoritative matching. No external services."""

from copy import deepcopy
from pathlib import Path

import pytest
import yaml
from fastapi import HTTPException
from vaivia_routes.catalogue import configuration_hash, load_registry, violations

from chat.catalogue import CatalogueService, compile_ask
from chat.composer import ComposedPlan
from chat.intents import OutingIntent, StartSpec, Waypoint

DATA = Path(__file__).resolve().parents[2] / "data/parco_dei_colli"
# Freeze the existing matcher as the evaluation baseline, not the reviewed arm.
REGISTRY = load_registry(DATA / "characters-v1.yaml")
STARTS = yaml.safe_load((DATA / "start_points.yaml").read_text(encoding="utf-8"))


def intent(character, start=None, **changes):
    spec = REGISTRY["characters"][character]
    kwargs = {
        "activity": spec["activity"],
        "catalogue_character": character,
        "party": "kids" if character == "family_1h" else None,
        "min_hours": sum(spec["duration_minutes"]) / 120,
        "max_hours": sum(spec["duration_minutes"]) / 120,
        "start": (
            start
            if isinstance(start, StartSpec)
            else StartSpec(mode="named", name=start) if start else StartSpec()
        ),
    }
    if character == "summit_2h":
        kwargs["waypoints"] = [Waypoint(kind="peak")]
    if character == "nature_to_restaurant":
        kwargs["waypoints"] = [Waypoint(kind="restaurant", role="eat")]
    kwargs.update(changes)
    return OutingIntent(**kwargs)


@pytest.mark.parametrize("start", [s["name"] for s in STARTS["start_points"]])
@pytest.mark.parametrize("character", list(REGISTRY["characters"]))
def test_48_start_character_intent_fixtures(start, character):
    ask = compile_ask(ComposedPlan(outing=intent(character, start)), REGISTRY, STARTS)
    assert ask.clarification is None
    assert ask.characters == [character]
    assert len(ask.starts) == 1
    lo, hi = REGISTRY["characters"][character]["duration_minutes"]
    assert (
        next(
            r["value"]
            for r in ask.rules
            if r["field"] == "estimated_minutes" and r["op"] == "min"
        )
        == lo
    )
    assert (
        next(
            r["value"]
            for r in ask.rules
            if r["field"] == "estimated_minutes" and r["op"] == "max"
        )
        == hi
    )


@pytest.mark.parametrize(
    "name,key",
    [
        ("Citta Alta", "citta_alta"),
        ("Città Alta", "citta_alta"),
        ("Upper Town", "citta_alta"),
    ],
)
def test_start_aliases(name, key):
    ask = compile_ask(ComposedPlan(outing=intent("summit_2h", name)), REGISTRY, STARTS)
    assert ask.starts == [key]


def test_no_named_start_searches_all_twelve():
    ask = compile_ask(ComposedPlan(outing=intent("family_1h")), REGISTRY, STARTS)
    assert len(ask.starts) == 12


def test_no_asphalt_is_hard_disclosed_twenty_percent():
    ask = compile_ask(
        ComposedPlan(outing=intent("summit_2h", surface_exclusions=["asphalt"])),
        REGISTRY,
        STARTS,
    )
    rule = next(r for r in ask.rules if r["field"] == "asphalt_upper_share")
    assert rule["value"] == 0.2
    assert violations({"asphalt_upper_share": 0.6}, [rule])
    assert any("20%" in row["value"] for row in ask.reading)


@pytest.mark.parametrize("cap", [0, 0.1, 0.2])
def test_numeric_asphalt_limits_tighten_default(cap):
    ask = compile_ask(
        ComposedPlan(
            outing=intent(
                "summit_2h", surface_exclusions=["asphalt"], asphalt_share_max=cap
            )
        ),
        REGISTRY,
        STARTS,
    )
    assert (
        next(r["value"] for r in ask.rules if r["field"] == "asphalt_upper_share")
        == cap
    )


def test_child_age_and_explicit_ceiling():
    ask = compile_ask(
        ComposedPlan(
            outing=OutingIntent(
                activity="walk", child_age=5, max_hours=1, duration_mode="at_most"
            )
        ),
        REGISTRY,
        STARTS,
    )
    assert ask.characters == ["family_1h"]
    assert any(
        r["field"] == "estimated_minutes" and r["op"] == "max" and r["value"] == 60
        for r in ask.rules
    )


def test_near_me_needs_location_and_selects_three():
    plan = ComposedPlan(outing=intent("family_1h", start=StartSpec(mode="here")))
    assert compile_ask(plan, REGISTRY, STARTS).clarification
    plan.near = (45.717, 9.663)
    assert len(compile_ask(plan, REGISTRY, STARTS).starts) == 3
    plan.near = (46.9, 10.9)
    assert compile_ask(plan, REGISTRY, STARTS).clarification


def sample(asphalt=0.1):
    facts = {
        "activity": "walk",
        "shape": "loop",
        "distance_m": 5000,
        "ascent_m": 250,
        "descent_m": 250,
        "continuous": True,
        "loop_retrace_share": 0,
        "legal_foot_or_bike": True,
        "territory_valid": True,
        "profile_complete": True,
        "evidence_complete": True,
        "features": ["peak"],
        "sac_max_rank": 2,
        "asphalt_upper_share": asphalt,
        "forest_share": 0.8,
        "road_share": 0.1,
        "surface": {"asphalt": asphalt, "gravel": 1 - asphalt},
    }
    meta = {
        "config_hash": configuration_hash(
            REGISTRY["characters"]["summit_2h"], REGISTRY
        ),
        "estimated_minutes": 117.5,
        "duration_basis": "round_trip",
        "start_name": "Maresana",
        "start_coordinates": [9.678, 45.731],
        "character": "summit_2h",
        "destination": None,
        "return_options": [],
    }
    doc = {
        "id": "pc1-test",
        "schema_version": "3.0",
        "identity": {"name": "Maresana peak outing"},
        "catalogue": meta,
        "measures": {k: facts[k] for k in ("distance_m", "ascent_m", "descent_m")},
        "profile": {"distance_m": [0, 5000], "elevation_m": [500, 500]},
        "difficulty": {
            "graded_share": 1,
            "sac_scale": "mountain_hiking",
            "sac_max": "mountain_hiking",
        },
        "surface": {"dominant": "gravel"},
        "places": [],
    }
    return {
        "route_id": "pc1-test",
        "version": 1,
        "status": "approved",
        "character_id": "summit_2h",
        "start_id": "maresana",
        "facts": facts,
        "document": doc,
        "ground": {"ground": 5000},
        "score": 0.8,
    }


class Store:
    def __init__(self, row):
        self.row = row

    async def release(self, _):
        return {"registry": REGISTRY, "starts": STARTS}

    async def hydrate(self, refs, _):
        return [deepcopy(self.row) for r in refs]


@pytest.mark.asyncio
async def test_sixty_percent_asphalt_only_appears_as_labelled_alternative(db):
    row = sample(0.6)
    db.when("catalogue_manifest", [{"release_id": "r1", "route_count": 1}])
    db.when("catalogue_matches", [])
    db.when("catalogue_candidates", [{"route_id": row["route_id"], "version": 1}])
    results, refs = await CatalogueService(db, Store(row)).search(
        ComposedPlan(
            outing=intent("summit_2h", "Maresana", surface_exclusions=["asphalt"])
        )
    )
    assert results["loops"] == [] and results["total_loops"] == 0
    assert results["alternatives"][0]["match_status"] == "alternative"
    assert any(
        "Possible asphalt: 60%; requested at most 20%" in difference
        for difference in results["alternatives"][0]["differences"]
    )
    assert refs["catalogue_cards"][0]["match_status"] == "alternative"
    assert "No approved catalogue route" in results["catalogue_answer"]


@pytest.mark.asyncio
async def test_graph_cannot_mislabel_nonmatch_as_match(db):
    row = sample(0.6)
    db.when("catalogue_manifest", [{"release_id": "r1", "route_count": 1}])
    db.when("catalogue_matches", [{"route_id": row["route_id"], "version": 1}])
    with pytest.raises(HTTPException, match="catalogue_graph_facts_mismatch"):
        await CatalogueService(db, Store(row)).search(
            ComposedPlan(outing=intent("summit_2h", surface_exclusions=["asphalt"]))
        )


@pytest.mark.asyncio
async def test_valid_match_has_authoritative_estimate_and_no_alternatives(db):
    row = sample()
    db.when("catalogue_manifest", [{"release_id": "r1", "route_count": 1}])
    db.when("catalogue_matches", [{"route_id": row["route_id"], "version": 1}])
    result, _ = await CatalogueService(db, Store(row)).search(
        ComposedPlan(outing=intent("summit_2h", surface_exclusions=["asphalt"]))
    )
    assert result["total_loops"] == 1 and not result["alternatives"]
    assert result["loops"][0]["estimated_minutes"] == 117.5


def test_readback_shows_only_the_tightest_executed_asphalt_cap():
    from chat.intents import TrailSearchIntent

    ask = compile_ask(
        ComposedPlan(
            outing=intent(
                "bike_1h", surface_exclusions=["asphalt"], asphalt_share_max=0.1
            ),
            search=TrailSearchIntent(surface_exclusions=["asphalt"]),
        ),
        REGISTRY,
        STARTS,
    )
    caps = [r for r in ask.rules if r["field"] == "asphalt_upper_share"]
    assert caps == [{"field": "asphalt_upper_share", "op": "max", "value": 0.1}]
    labels = [r["value"] for r in ask.reading if "Asphalt" in r["value"]]
    assert len(labels) == 1 and "10%" in labels[0]


def test_second_card_refinement_preserves_exclusions_and_uses_its_start():
    from chat.catalogue import refine_selected
    from chat.composer import apply_delta

    standing = ComposedPlan(
        outing=intent("bike_1h", max_distance_km=12, surface_exclusions=["asphalt"])
    )
    delta = ComposedPlan(
        outing=OutingIntent(activity="bike", refine_from=2, relative_distance="shorter")
    )
    plan = refine_selected(
        apply_delta(standing, delta),
        [
            {"character": "bike_1h", "start_name": "Valtesse", "distance_m": 11000},
            {"character": "bike_1h", "start_name": "Maresana", "distance_m": 10000},
        ],
    )
    assert plan.outing.max_distance_km == 8
    assert plan.outing.start.name == "Maresana"
    assert plan.outing.surface_exclusions == ["asphalt"]


@pytest.mark.parametrize("with_outing", [False, True])
def test_legacy_minima_and_maxima_are_executed_together(with_outing):
    from chat.intents import TrailSearchIntent

    search = TrailSearchIntent(
        min_distance_m=2000,
        max_distance_m=2500,
        min_elevation_gain_m=50,
        max_elevation_gain_m=100,
        max_duration_min=60,
        surface_exclusions=["gravel"],
    )
    ask = compile_ask(
        ComposedPlan(
            search=search, outing=intent("family_1h") if with_outing else None
        ),
        REGISTRY,
        STARTS,
    )
    assert not ask.clarification
    facts = {
        "distance_m": 1500,
        "ascent_m": 40,
        "estimated_minutes": 50,
        "gravel_share": 0,
        "unknown_surface_share": 0,
    }
    failures = violations(facts, ask.rules)
    assert any("distance_m" in f for f in failures)
    assert any("ascent_m" in f for f in failures)
    facts.update(distance_m=2200, ascent_m=70, unknown_surface_share=0.1)
    assert any("unknown_surface_share" in f for f in violations(facts, ask.rules))


@pytest.mark.parametrize(
    "fields",
    [
        {"min_difficulty_level": 2},
        {"max_difficulty_level": 1},
        {"season": "winter"},
        {"exclude_hazards": ["snow"]},
        {"surface_exclusions": ["mud"]},
    ],
)
@pytest.mark.parametrize("with_outing", [False, True])
def test_unsupported_evidence_filters_are_refused_not_silently_dropped(
    fields, with_outing
):
    from chat.intents import TrailSearchIntent

    ask = compile_ask(
        ComposedPlan(
            search=TrailSearchIntent(**fields),
            outing=intent("family_1h") if with_outing else None,
        ),
        REGISTRY,
        STARTS,
    )
    assert ask.clarification and "does not verify" in ask.clarification


def test_legacy_region_is_a_real_scope_and_not_an_invented_start():
    from chat.intents import TrailSearchIntent

    all_park = compile_ask(
        ComposedPlan(search=TrailSearchIntent(region="Bergamo")), REGISTRY, STARTS
    )
    assert not all_park.clarification and len(all_park.starts) == 12
    assert set(all_park.characters) == set(REGISTRY["characters"])
    restricted = compile_ask(
        ComposedPlan(
            outing=intent("family_1h"),
            search=TrailSearchIntent(region="Valtesse", family_friendly=True),
        ),
        REGISTRY,
        STARTS,
    )
    assert restricted.starts == ["valtesse"] and restricted.characters == ["family_1h"]
    conflict = compile_ask(
        ComposedPlan(
            outing=intent("family_1h", "Maresana"),
            search=TrailSearchIntent(region="Valtesse"),
        ),
        REGISTRY,
        STARTS,
    )
    assert conflict.clarification


@pytest.mark.parametrize("kind", ["cafe", "agriturismo", "hut"])
def test_explicit_food_venue_type_is_required(kind):
    ask = compile_ask(
        ComposedPlan(
            outing=intent(
                "nature_to_restaurant", waypoints=[Waypoint(kind=kind, role="eat")]
            )
        ),
        REGISTRY,
        STARTS,
    )
    assert {"field": "destination_kind", "op": "equals", "value": kind} in ask.rules


def test_pass_name_and_end_name_are_independent_constraints():
    ask = compile_ask(
        ComposedPlan(
            outing=intent(
                "nature_to_restaurant",
                waypoints=[
                    Waypoint(kind="peak", name="Canto Alto", role="pass"),
                    Waypoint(kind="restaurant", name="Fixture venue", role="eat"),
                ],
            )
        ),
        REGISTRY,
        STARTS,
    )
    assert {"field": "place_keys", "op": "contains", "value": "canto alto"} in ask.rules
    assert {
        "field": "destination_key",
        "op": "equals",
        "value": "fixture venue",
    } in ask.rules


@pytest.mark.parametrize(
    "fields,failing", [({"min_hours": 1}, 50), ({"max_hours": 1}, 61)]
)
def test_single_explicit_time_bound_is_never_widened(fields, failing):
    ask = compile_ask(
        ComposedPlan(outing=OutingIntent(activity="walk", **fields)), REGISTRY, STARTS
    )
    assert violations(
        {"estimated_minutes": failing},
        [r for r in ask.rules if r["field"] == "estimated_minutes"],
    )


def test_refinement_preserves_station_and_car_free_requirements():
    from chat.catalogue import refine_selected

    plan = ComposedPlan(
        outing=OutingIntent(
            activity="bike",
            refine_from=1,
            relative_distance="shorter",
            start=StartSpec(mode="station", car_free=True),
        )
    )
    result = refine_selected(
        plan, [{"character": "bike_1h", "start_name": "Maresana", "distance_m": 10000}]
    )
    assert result.outing.start == StartSpec(
        mode="station", name="Maresana", car_free=True
    )
    ask = compile_ask(result, REGISTRY, STARTS)
    assert {"field": "access_modes", "op": "contains", "value": "rail"} in ask.rules
    assert {
        "field": "public_transport_verified",
        "op": "equals",
        "value": True,
    } in ask.rules


def test_generic_refinement_enforces_distance_without_pinning_a_start():
    from chat.catalogue import refine_selected

    prior = [{"character": "bike_1h", "start_name": "Maresana", "distance_m": 10000}]
    shorter = refine_selected(
        ComposedPlan(outing=OutingIntent(activity="bike", relative_distance="shorter")),
        prior,
    )
    assert shorter.outing.max_distance_km == 8 and shorter.outing.start.mode == "any"
    longer = refine_selected(
        ComposedPlan(
            outing=OutingIntent(
                activity="bike", relative_distance="longer", max_distance_km=10
            )
        ),
        prior,
    )
    assert longer.outing.max_distance_km == 10 and longer.search.min_distance_m == 12000
    ask = compile_ask(longer, REGISTRY, STARTS)
    assert violations(
        {"distance_m": 10000}, [r for r in ask.rules if r["field"] == "distance_m"]
    )


@pytest.mark.asyncio
async def test_malformed_or_drifted_document_is_unavailable(db):
    row = sample()
    row["document"]["measures"]["distance_m"] += 1
    db.when("catalogue_manifest", [{"release_id": "r1", "route_count": 1}])
    db.when("catalogue_matches", [{"route_id": row["route_id"], "version": 1}])
    with pytest.raises(HTTPException, match="catalogue_document_mismatch"):
        await CatalogueService(db, Store(row)).search(
            ComposedPlan(outing=intent("summit_2h"))
        )


@pytest.mark.asyncio
async def test_incomplete_graph_projection_cannot_report_a_false_none(db):
    db.when("catalogue_manifest", [{"release_id": "r1", "route_count": 1}])
    db.when("catalogue_matches", [])
    db.when("catalogue_candidates", [])
    with pytest.raises(HTTPException, match="catalogue_projection_incomplete"):
        await CatalogueService(db, Store(sample())).search(
            ComposedPlan(outing=intent("summit_2h"))
        )


@pytest.mark.asyncio
async def test_catalogue_clarification_has_no_pack_readback(db):
    db.when("catalogue_manifest", [{"release_id": "r1", "route_count": 1}])
    result, _ = await CatalogueService(db, Store(sample())).search(
        ComposedPlan(outing=intent("family_1h", start=StartSpec(mode="here")))
    )
    assert result["reading"] == [] and result["clarification"]
    assert all(name != "catalogue_matches" for name, _ in db.calls)


class CatalogueLLM:
    def __init__(self, envelope):
        self.envelope = envelope
        self.standing_seen = None

    async def extract_plan(self, message, history, standing=None):
        from chat.intents import PlanEnvelope
        from chat.llm import PlanResult, Usage

        self.standing_seen = standing
        return PlanResult(
            envelope=PlanEnvelope.model_validate(self.envelope), usage=Usage()
        )

    async def stream_answer(self, *args):
        raise AssertionError("catalogue replies must not use the answer model")
        yield "unreachable"


class CapturingCatalogue:
    def __init__(self, unavailable=False):
        self.plans = []
        self.store = self
        self.unavailable = unavailable
        self.document_calls = []

    async def search(self, plan):
        self.plans.append(plan)
        return {
            "catalogue": True,
            "catalogue_answer": "No approved catalogue route meets all "
            "your constraints.",
            "reading": [],
            "loops": [],
            "alternatives": [],
        }, {}

    async def document(self, route_id, version):
        self.document_calls.append((route_id, version))
        if self.unavailable:
            raise HTTPException(404, "approved catalogue version unavailable")
        return {
            "measures": {"distance_m": 10000},
            "catalogue": {"character": "bike_1h", "start_name": "Maresana"},
        }


@pytest.mark.asyncio
async def test_orchestrator_preserves_legacy_zero_maximum_in_catalogue_mode(
    monkeypatch, db
):
    from chat.orchestrator import ChatOrchestrator
    from chat.store import InMemoryStore
    from core.config import get_settings

    monkeypatch.setattr(get_settings(), "route_mode", "catalogue")
    catalogue = CapturingCatalogue()
    llm = CatalogueLLM(
        {
            "subqueries": [
                {"kind": "trail_search", "max_distance_m": 0, "poi_types": ["peak"]}
            ]
        }
    )
    orchestrator = ChatOrchestrator(db, llm, InMemoryStore(), catalogue=catalogue)
    _ = [
        e
        async for e in orchestrator.run(
            message="a route to a peak with zero km", user_id="u1"
        )
    ]
    assert catalogue.plans[0].search.max_distance_m == 0
    ask = compile_ask(catalogue.plans[0], REGISTRY, STARTS)
    assert {"field": "distance_m", "op": "max", "value": 0} in ask.rules


async def seeded_refinement_store():
    from chat.composer import standing_dump
    from chat.store import InMemoryStore

    store = InMemoryStore()
    cid = await store.ensure_conversation(None, "u1")
    await store.add_message(
        cid,
        "assistant",
        "An earlier approved route.",
        intent={
            "standing": standing_dump(
                ComposedPlan(
                    outing=intent(
                        "bike_1h",
                        start=StartSpec(mode="here"),
                        surface_exclusions=["asphalt"],
                    )
                )
            ),
            "catalogue_cards": [
                {
                    "route_id": "pc1-prior",
                    "version": 1,
                    "character": "bike_1h",
                    "start_name": "Maresana",
                    "distance_m": 10000,
                }
            ],
            "catalogue_near": [45.717, 9.663],
        },
    )
    return store, cid


@pytest.mark.asyncio
async def test_restart_refinement_reuses_location_without_showing_it_to_llm(
    monkeypatch, db
):
    from chat.orchestrator import ChatOrchestrator
    from core.config import get_settings

    monkeypatch.setattr(get_settings(), "route_mode", "catalogue")
    store, cid = await seeded_refinement_store()
    llm = CatalogueLLM(
        {
            "refine": True,
            "subqueries": [
                {"kind": "outing", "activity": "bike", "relative_distance": "shorter"}
            ],
        }
    )
    catalogue = CapturingCatalogue()
    orchestrator = ChatOrchestrator(db, llm, store, catalogue=catalogue)
    _ = [
        e
        async for e in orchestrator.run(
            message="shorter", user_id="u1", conversation_id=cid
        )
    ]
    plan = catalogue.plans[0]
    assert plan.near == (45.717, 9.663) and plan.outing.max_distance_km == 8
    assert plan.outing.start.mode == "here" and plan.outing.surface_exclusions == [
        "asphalt"
    ]
    assert catalogue.document_calls == [("pc1-prior", 1)]
    assert "45.717" not in str(llm.standing_seen)


@pytest.mark.asyncio
async def test_refinement_of_withdrawn_version_asks_again_without_querying_routes(
    monkeypatch, db
):
    from chat.orchestrator import ChatOrchestrator
    from core.config import get_settings

    monkeypatch.setattr(get_settings(), "route_mode", "catalogue")
    store, cid = await seeded_refinement_store()
    llm = CatalogueLLM(
        {
            "refine": True,
            "subqueries": [
                {
                    "kind": "outing",
                    "activity": "bike",
                    "relative_distance": "shorter",
                    "refine_from": 1,
                }
            ],
        }
    )
    catalogue = CapturingCatalogue(unavailable=True)
    orchestrator = ChatOrchestrator(db, llm, store, catalogue=catalogue)
    events = [
        e
        async for e in orchestrator.run(
            message="the first one shorter", user_id="u1", conversation_id=cid
        )
    ]
    assert not catalogue.plans
    assert any("no longer available" in e.data.get("clarification", "") for e in events)


@pytest.mark.asyncio
async def test_explicit_reset_clears_saved_location_and_card_references(
    monkeypatch, db
):
    from chat.orchestrator import ChatOrchestrator
    from core.config import get_settings

    monkeypatch.setattr(get_settings(), "route_mode", "catalogue")
    store, cid = await seeded_refinement_store()
    llm = CatalogueLLM(
        {
            "reset": True,
            "subqueries": [
                {"kind": "clarify", "question": "What outing would you like?"}
            ],
        }
    )
    orchestrator = ChatOrchestrator(db, llm, store, catalogue=CapturingCatalogue())
    _ = [
        e
        async for e in orchestrator.run(
            message="start over", user_id="u1", conversation_id=cid
        )
    ]
    persisted = await store.last_standing(cid)
    assert persisted["standing"] is None
    assert persisted["catalogue_near"] is None and persisted["catalogue_cards"] == []


@pytest.mark.asyncio
async def test_near_me_uses_proximity_when_route_fit_is_equal(db):
    point = STARTS["start_points"][0]["coordinates"]
    plan = ComposedPlan(
        outing=intent("summit_2h", start=StartSpec(mode="here")),
        near=(point[1], point[0]),
    )
    ask = compile_ask(plan, REGISTRY, STARTS)
    starts = {s["id"]: s for s in STARTS["start_points"]}
    near = sample()
    far = deepcopy(near)
    for row, key, ground in (
        (near, ask.starts[0], "near"),
        (far, ask.starts[-1], "far"),
    ):
        row["route_id"] = "pc1-" + ground
        row["document"]["id"] = row["route_id"]
        row["start_id"] = key
        row["document"]["catalogue"].update(
            start_name=starts[key]["name"], start_coordinates=starts[key]["coordinates"]
        )
        row["ground"] = {ground: 5000}

    class ManyStore(Store):
        async def hydrate(self, refs, _):
            by_id = {r["route_id"]: r for r in (near, far)}
            return [deepcopy(by_id[r["route_id"]]) for r in refs]

    db.when("catalogue_manifest", [{"release_id": "r1", "route_count": 2}])
    db.when(
        "catalogue_matches",
        [{"route_id": r["route_id"], "version": 1} for r in (far, near)],
    )
    result, _ = await CatalogueService(db, ManyStore(near)).search(plan)
    assert [r["id"] for r in result["loops"]] == [near["route_id"], far["route_id"]]


def test_longer_refinement_cannot_remove_an_explicit_ceiling():
    from chat.catalogue import refine_selected
    from chat.intents import TrailSearchIntent

    plan = ComposedPlan(
        outing=OutingIntent(
            activity="bike",
            refine_from=1,
            relative_distance="longer",
            max_distance_km=9,
        ),
        search=TrailSearchIntent(max_distance_m=8000),
    )
    revised = refine_selected(
        plan, [{"character": "bike_1h", "start_name": "Maresana", "distance_m": 10000}]
    )
    assert revised.outing.max_distance_km == 9 and revised.search.max_distance_m == 8000
    ask = compile_ask(revised, REGISTRY, STARTS)
    assert {"field": "distance_m", "op": "max", "value": 8000} in ask.rules
    assert {"field": "distance_m", "op": "min", "value": 12000} in ask.rules


def test_adults_cannot_match_a_child_pace_character_as_an_adult_time():
    ask = compile_ask(
        ComposedPlan(
            outing=OutingIntent(
                activity="walk", party="adults", max_hours=1, duration_mode="at_most"
            )
        ),
        REGISTRY,
        STARTS,
    )
    assert "family_1h" not in ask.characters
    assert any("Adult walking pace" in r["value"] for r in ask.reading)


def test_explicit_outbound_time_uses_the_published_character_basis():
    ask = compile_ask(
        ComposedPlan(
            outing=intent("nature_to_restaurant", duration_basis="outbound_only")
        ),
        REGISTRY,
        STARTS,
    )
    assert not ask.clarification
    assert {
        "field": "duration_basis",
        "op": "in",
        "value": ["outbound_only"],
    } in ask.rules
    assert not violations(
        {
            "duration_basis": REGISTRY["characters"]["nature_to_restaurant"][
                "duration_basis"
            ]
        },
        [r for r in ask.rules if r["field"] == "duration_basis"],
    )


def test_explicit_activity_difference_is_reported_for_alternatives():
    ask = compile_ask(ComposedPlan(outing=intent("bike_1h")), REGISTRY, STARTS)
    activity = [r for r in ask.rules if r["field"] == "activity"]
    assert violations({"activity": "walk"}, activity)


@pytest.mark.asyncio
@pytest.mark.parametrize("chip", [True, False])
async def test_catalogue_refinement_adds_exclusions_without_removing_existing_ones(
    monkeypatch, db, chip
):
    from chat.orchestrator import ChatOrchestrator
    from core.config import get_settings

    monkeypatch.setattr(get_settings(), "route_mode", "catalogue")
    store, cid = await seeded_refinement_store()
    store.messages[cid][-1].intent["standing"]["outing"]["surface_exclusions"] = [
        "paved",
        "gravel",
    ]
    llm = CatalogueLLM(
        {
            "refine": True,
            "subqueries": [
                {
                    "kind": "outing",
                    "activity": "bike",
                    "surface_exclusions": ["asphalt"],
                }
            ],
        }
    )
    catalogue = CapturingCatalogue()
    orchestrator = ChatOrchestrator(db, llm, store, catalogue=catalogue)
    _ = [
        e
        async for e in orchestrator.run(
            message="also no asphalt",
            user_id="u1",
            conversation_id=cid,
            chip={"surface_exclusions": ["asphalt"]} if chip else None,
        )
    ]
    assert catalogue.plans[0].outing.surface_exclusions == [
        "paved",
        "gravel",
        "asphalt",
    ]
    ask = compile_ask(catalogue.plans[0], REGISTRY, STARTS)
    assert {"field": "paved_upper_share", "op": "max", "value": 0} in ask.rules
    assert {"field": "gravel_share", "op": "max", "value": 0} in ask.rules


@pytest.mark.parametrize(
    "field,actual,op,expected,text",
    [
        ("distance_m", 6200, "max", 6000, "Distance: 6.2 km; requested at most 6 km"),
        ("ascent_m", 175, "max", 150, "Ascent: 175 m; requested at most 150 m"),
        (
            "estimated_minutes",
            76,
            "max",
            75,
            "Estimated moving time: 76 min; requested at most 75 min",
        ),
        ("activity", "walk", "equals", "bike", "Activity: walking; requested cycling"),
        (
            "shape",
            "out_and_back",
            "equals",
            "loop",
            "Shape: out and back; requested loop",
        ),
        (
            "duration_basis",
            "outbound_only",
            "in",
            ["whole_outing", "round_trip"],
            "Time basis: outbound only; requested whole outing or round trip",
        ),
        (
            "destination_kind",
            "restaurant",
            "equals",
            "cafe",
            "Destination type: restaurant; requested café",
        ),
        (
            "public_transport_verified",
            False,
            "equals",
            True,
            "Public transport walking access and service: "
            "unverified; requested verified",
        ),
    ],
)
def test_alternative_differences_have_readable_labels_and_units(
    field, actual, op, expected, text
):
    from chat.catalogue import request_differences

    assert request_differences(
        {field: actual}, [{"field": field, "op": op, "value": expected}]
    ) == [text]


def test_alternative_explanation_names_only_missing_required_features():
    from chat.catalogue import request_differences

    assert request_differences(
        {"features": ["peak"]},
        [
            {
                "field": "features",
                "op": "contains_all",
                "value": ["peak", "drinking_water"],
            }
        ],
    ) == ["Required features not recorded on this route: drinking water"]
    assert request_differences(
        {"place_keys": ["monte bastia"]},
        [{"field": "place_keys", "op": "contains", "value": "canto alto"}],
    ) == ["Required places not recorded on this route: canto alto"]


def test_alternative_explanation_keeps_unknowns_and_rounded_thresholds_explicit():
    from chat.catalogue import request_differences

    rule = {"field": "asphalt_upper_share", "op": "max", "value": 0.2}
    assert request_differences({"asphalt_upper_share": None}, [rule]) == [
        "Possible asphalt: unknown; requested at most 20% "
        "(unknown surface counts toward the limit)"
    ]
    assert (
        "just over 20%"
        in request_differences({"asphalt_upper_share": 0.2000000001}, [rule])[0]
    )
    # Passing a request still has no difference, using the same hard predicate.
    assert request_differences({"asphalt_upper_share": 0.2}, [rule]) == []


@pytest.mark.asyncio
@pytest.mark.parametrize("overlap,expected_count", [(0.4, 1), (0.6, 2)])
@pytest.mark.parametrize("alternative", [False, True])
async def test_owner_overlap_threshold_controls_matches_and_alternatives(
    db, overlap, expected_count, alternative
):
    registry = deepcopy(REGISTRY)
    registry["defaults"]["maximum_shared_length_fraction"] = overlap
    rows = [sample(0.6 if alternative else 0.1), sample(0.6 if alternative else 0.1)]
    for i, row in enumerate(rows):
        row["route_id"] = "pc1-" + str(i)
        row["document"]["id"] = row["route_id"]
        row["ground"] = {"shared": 2500, str(i): 2500}

    class OverlapStore(Store):
        async def release(self, _):
            return {"registry": registry, "starts": STARTS}

        async def hydrate(self, refs, _):
            by_id = {r["route_id"]: r for r in rows}
            return [deepcopy(by_id[r["route_id"]]) for r in refs]

    refs = [{"route_id": r["route_id"], "version": 1} for r in rows]
    db.when("catalogue_manifest", [{"release_id": "r1", "route_count": 2}])
    db.when("catalogue_matches", [] if alternative else refs)
    db.when("catalogue_candidates", refs)
    result, _ = await CatalogueService(db, OverlapStore(rows[0])).search(
        ComposedPlan(outing=intent("summit_2h", surface_exclusions=["asphalt"]))
    )
    assert (
        len(result["alternatives"] if alternative else result["loops"])
        == expected_count
    )
