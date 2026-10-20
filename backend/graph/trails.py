"""The trail templates' shared inputs: one field list for `search_trails`,
read by the /trails endpoint and the chat orchestrator alike, and the
503-until-populated check (docs/decisions.md, Graph)."""

from __future__ import annotations

from typing import Any

from graph.neo4j_client import Neo4jClient

#: The filters `search_trails` takes. TrailSearchRequest and TrailSearchIntent
#: name them the same, so one list serves both.
SEARCH_FIELDS = (
    "activity",
    "min_difficulty_level",
    "max_difficulty_level",
    "min_distance_m",
    "max_distance_m",
    "min_elevation_gain_m",
    "max_elevation_gain_m",
    "poi_types",
    "surface_exclusions",
    "season",
    "exclude_hazards",
    "region",
)
_LISTS = {"poi_types", "surface_exclusions", "exclude_hazards"}


def search_params(source: Any, **overrides: Any) -> dict[str, Any]:
    """`search_trails` parameters from a request or an intent."""
    params = {
        name: list(value) if name in _LISTS else value
        for name in SEARCH_FIELDS
        for value in (getattr(source, name),)
    }
    params.update(overrides)
    return params


async def embedded_trail_count(db: Neo4jClient) -> int:
    """How many trails carry an embedding; 0 means semantic search is down."""
    status = await db.run_named("count_embedded_trails")
    return status[0]["embedded"] if status else 0
