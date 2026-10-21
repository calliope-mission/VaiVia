"""Intent schema: the containment boundary must hold at the type level."""

import pytest
from pydantic import ValidationError

from chat.intents import (
    ClarifyIntent,
    OutingIntent,
    PlanEnvelope,
    SemanticThemeIntent,
    StartSpec,
    TrailSearchIntent,
    to_strict_schema,
)


def test_plan_envelope_discriminates_each_subquery():
    envelope = PlanEnvelope.model_validate(
        {
            "subqueries": [
                {"kind": "trail_search", "activity": "hike"},
                {"kind": "semantic_theme", "text": "panoramic ridge"},
                {"kind": "outing", "activity": "hike"},
            ]
        }
    )
    kinds = [type(s) for s in envelope.subqueries]
    assert kinds == [TrailSearchIntent, SemanticThemeIntent, OutingIntent]


def test_a_route_carries_only_names_either_one_absent():
    """A route is the model's A-to-B shape: two place names, either absent
    ("a route to Canto Alto" has no start). No query, no id, no geometry —
    the composer draws it as an outing over the pack."""
    envelope = PlanEnvelope.model_validate(
        {"subqueries": [{"kind": "route", "start": None, "end": "Canto Alto"}]}
    )
    route = envelope.subqueries[0]
    assert route.kind == "route" and route.start is None
    assert set(type(route).model_fields) == {"kind", "start", "end", "max_distance_m"}


def test_outing_discriminates_and_cannot_smuggle_geometry():
    """The Phase 12 boundary rule: no field carries a query, template, id,
    coordinate or weight — injected ones must not survive validation."""
    envelope = PlanEnvelope.model_validate(
        {
            "subqueries": [
                {
                    "kind": "outing",
                    "activity": "bike",
                    "party": "kids",
                    "waypoints": [{"kind": "lake", "name": None, "role": "bathe"}],
                    "start": {"mode": "here", "max_drive_min": 60},
                    "lat": 45.85,
                    "lon": 9.39,
                    "edge_id": 4711,
                    "cost_weight": 0.5,
                    "template": "route_gds_dijkstra",
                }
            ]
        }
    )
    o = envelope.subqueries[0]
    assert isinstance(o, OutingIntent)
    for name in ("lat", "lon", "edge_id", "cost_weight", "template"):
        assert not hasattr(o, name)
    field_names = set(OutingIntent.model_fields) | set(StartSpec.model_fields)
    banned = {"lat", "lon", "coordinate", "template", "query", "id", "weight"}
    assert not (field_names & banned)


def test_plan_rejects_unknown_subquery_kind():
    with pytest.raises(ValidationError):
        PlanEnvelope.model_validate({"subqueries": [{"kind": "raw_cypher"}]})


def test_plan_subquery_cannot_smuggle_extra_fields():
    envelope = PlanEnvelope.model_validate(
        {
            "subqueries": [
                {
                    "kind": "semantic_theme",
                    "text": "lakeside",
                    "cypher": "MATCH (n) DETACH DELETE n",
                    "template": "search_trails",
                }
            ]
        }
    )
    subquery = envelope.subqueries[0]
    assert not hasattr(subquery, "cypher")
    assert not hasattr(subquery, "template")
    assert set(subquery.model_dump()) == {"kind", "text"}


def test_plan_strict_schema_is_openai_safe():
    import json

    serialized = json.dumps(to_strict_schema(PlanEnvelope))
    assert "oneOf" not in serialized
    assert "discriminator" not in serialized
    assert "anyOf" in serialized


def test_unknown_intent_kind_is_rejected():
    with pytest.raises(ValidationError):
        PlanEnvelope.model_validate({"subqueries": [{"kind": "drop_database"}]})


def test_model_cannot_smuggle_extra_fields():
    """An injected 'cypher' or 'query' field must not survive validation."""
    envelope = PlanEnvelope.model_validate(
        {
            "subqueries": [
                {
                    "kind": "trail_search",
                    "activity": "mtb",
                    "cypher": "MATCH (n) DETACH DELETE n",
                    "query": "anything",
                }
            ]
        }
    )
    [intent] = envelope.subqueries
    assert not hasattr(intent, "cypher")
    assert not hasattr(intent, "query")
    assert intent.model_dump().keys() == TrailSearchIntent().model_dump().keys()


def test_invalid_difficulty_is_rejected():
    with pytest.raises(ValidationError):
        TrailSearchIntent(max_difficulty_level=7)


def test_unknown_poi_type_is_rejected():
    with pytest.raises(ValidationError):
        TrailSearchIntent(poi_types=["casino"])


def test_negative_distance_is_rejected():
    with pytest.raises(ValidationError):
        TrailSearchIntent(min_distance_m=-1)


def test_clarify_requires_a_question():
    with pytest.raises(ValidationError):
        ClarifyIntent()


def test_strict_schema_marks_every_property_required_and_closed():
    schema = to_strict_schema(PlanEnvelope)

    def check(node):
        if isinstance(node, dict):
            if "properties" in node:
                assert node["additionalProperties"] is False
                assert set(node["required"]) == set(node["properties"])
            for value in node.values():
                check(value)
        elif isinstance(node, list):
            for item in node:
                check(item)

    check(schema)
