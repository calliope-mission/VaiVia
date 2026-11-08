"""Request/response models. These are the backend's contract with the gateway.

Distances are metres and durations minutes throughout (schema.cypher
conventions); the frontend converts for display.
"""

from typing import Annotated, Literal

from pydantic import BaseModel, Field

Activity = Literal["mtb", "hike", "mixed"]
# What a user can ask to pass or reach. Deliberately a subset of the POI types
# in the graph: `parking` is ingested as a route ANCHOR (somewhere to leave the
# car) and nobody asks for a walk past a car park, so it is not offered here.
# See ingestion/osm_extract.py POI_TAG_MAP and docs/route-pipeline.md.
PoiType = Literal[
    "lake",
    "hut",
    "campsite",
    "station",
    "bathing_water",
    "viewpoint",
    "peak",
    "saddle",
    "beach",
    "spring",
    "cave",
    "waterfall",
    "chapel",
    "castle",
    "ruins",
    "picnic_site",
]
Season = Literal["spring", "summer", "autumn", "winter"]

# What an OUTING waypoint may be (docs/route-design.md). A superset of
# PoiType: the pack planner draws past cultural and lodging places the
# trail-search templates never filter on. Kept separate so trail_search's
# vocabulary — and the graph indexes behind it — do not silently widen.
PoiKind = Literal[
    "restaurant",
    "cafe",
    "lake",
    "hut",
    "campsite",
    "station",
    "bathing_water",
    "viewpoint",
    "peak",
    "saddle",
    "beach",
    "spring",
    "cave",
    "waterfall",
    "chapel",
    "castle",
    "ruins",
    "picnic_site",
    "church",
    "museum",
    "monument",
    "agriturismo",
    "river_access",
]


class PoiRef(BaseModel):
    name: str | None = None
    type: str


class TrailSummary(BaseModel):
    id: str
    name: str
    activity: str
    difficulty: str
    difficulty_level: int
    difficulty_notes: str | None = None
    landscape_description: str | None = None
    total_distance_m: float
    elevation_gain_m: float | None = None
    elevation_loss_m: float | None = None
    duration_hike_min: int | None = None
    duration_mtb_min: int | None = None
    best_seasons: list[str] = Field(default_factory=list)
    seasonal_hazards: list[str] = Field(default_factory=list)
    pois: list[PoiRef] = Field(default_factory=list)


class TrailDetail(TrailSummary):
    description: str | None = None


class TrailSearchRequest(BaseModel):
    """Mirrors the Phase 4 TrailSearchIntent: the chat layer fills this in."""

    activity: Activity | None = None
    min_difficulty_level: Annotated[int, Field(ge=1, le=4)] | None = None
    max_difficulty_level: Annotated[int, Field(ge=1, le=4)] | None = None
    min_distance_m: Annotated[float, Field(ge=0)] | None = None
    max_distance_m: Annotated[float, Field(ge=0)] | None = None
    min_elevation_gain_m: Annotated[float, Field(ge=0)] | None = None
    max_elevation_gain_m: Annotated[float, Field(ge=0)] | None = None
    poi_types: list[PoiType] = Field(default_factory=list)
    surface_exclusions: list[str] = Field(default_factory=list)
    season: Season | None = None
    exclude_hazards: list[str] = Field(default_factory=list)
    region: str | None = None
    limit: Annotated[int, Field(ge=1, le=50)] = 10


class TrailSearchResponse(BaseModel):
    count: int
    trails: list[TrailSummary]


class SemanticSearchRequest(BaseModel):
    query: Annotated[str, Field(min_length=3, max_length=500)]
    limit: Annotated[int, Field(ge=1, le=20)] = 5


class ScoredTrail(TrailSummary):
    score: float


class SemanticSearchResponse(BaseModel):
    count: int
    trails: list[ScoredTrail]


class GeoJsonGeometry(BaseModel):
    type: Literal["MultiLineString"] = "MultiLineString"
    coordinates: list[list[list[float]]]  # [[[lon, lat], ...], ...]


class TrailGeoJson(BaseModel):
    """GeoJSON Feature — the map payload for one trail."""

    type: Literal["Feature"] = "Feature"
    geometry: GeoJsonGeometry
    properties: dict[str, object]


class GeoJsonLineString(BaseModel):
    """A single ring. A route is one continuous line, unlike a trail,
    which is a MultiLineString of the segments it is composed of."""

    type: Literal["LineString"] = "LineString"
    coordinates: list[list[float]]  # [[lon, lat], ...]


class RouteGeoJson(BaseModel):
    """GeoJSON Feature — the map payload for one saved route."""

    type: Literal["Feature"] = "Feature"
    geometry: GeoJsonLineString
    properties: dict[str, object]


class RouteProfile(BaseModel):
    """The altitude profile: two parallel arrays, cumulative metres and
    heights, exactly as the route document carries them."""

    distance_m: list[float]
    elevation_m: list[float]


class RouteDetail(BaseModel):
    """The expandable card's payload — what the route document knows beyond
    the map shape. profile_quality is 'ok' when the profile is a true
    along-route measure, 'approximate' when it is a concatenation across the
    gaps of a multi-piece route, and absent when there is no profile at all.
    """

    route_id: str
    kind: str | None
    shape: str | None
    profile: RouteProfile | None
    profile_quality: Literal["ok", "approximate"] | None
    measures: dict[str, float | None]
    continuity: dict[str, object]
    surface: dict[str, object]
    #: The document's difficulty block WHOLE — grade, exigent grade, the
    #: distribution, and the rule that produced the number, because the rule
    #: ships with the figure so nobody has to guess how it was derived.
    difficulty: dict[str, object] | None
    #: Carried, never filtered on: warnings, matched_fraction, unprofiled
    #: edges. A quarantined route never reaches a card, but an emitted
    #: warning belongs on the card that shows the route.
    quality: dict[str, object] | None
    places: list[dict[str, object]]
    attribution: str


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded"]
    database: Literal["up", "down"]
    #: The loaded pack's run_id — the network outings are drawn over.
    #: None when no pack is mounted (dev only; outing asks are refused).
    pack: str | None = None
