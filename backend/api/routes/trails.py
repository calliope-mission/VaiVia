"""Trail search and detail endpoints.

Every query runs a named template from graph/queries.cypher with parameters —
no Cypher is built from user input here or anywhere downstream.
"""

import logging

from fastapi import APIRouter, Depends, HTTPException

from api.deps import DbDep, EmbedderDep, StoreDep, UserDep
from api.models import (
    GeoJsonGeometry,
    ScoredTrail,
    SemanticSearchRequest,
    SemanticSearchResponse,
    TrailDetail,
    TrailGeoJson,
    TrailSearchRequest,
    TrailSearchResponse,
    TrailSummary,
)
from chat.orchestrator import QuotaExceeded, check_quota
from core.config import get_settings
from core.usage import Usage
from graph.trails import embedded_trail_count, search_params

logger = logging.getLogger(__name__)


def legacy_trails_only() -> None:
    if get_settings().route_mode == "catalogue":
        raise HTTPException(404, "Use chat to match approved catalogue routes")


router = APIRouter(
    prefix="/trails", tags=["trails"], dependencies=[Depends(legacy_trails_only)]
)


@router.post("/search", response_model=TrailSearchResponse)
async def search_trails(request: TrailSearchRequest, db: DbDep) -> TrailSearchResponse:
    """Structured trail search. Phase 4's TrailSearchIntent maps 1:1 onto this."""
    rows = await db.run_named(
        "search_trails", limit=request.limit, **search_params(request)
    )
    trails = [TrailSummary.model_validate(row) for row in rows]
    logger.info("trail search", extra={"results": len(trails)})
    return TrailSearchResponse(count=len(trails), trails=trails)


@router.post("/semantic-search", response_model=SemanticSearchResponse)
async def semantic_search(
    request: SemanticSearchRequest,
    db: DbDep,
    embedder: EmbedderDep,
    store: StoreDep,
    user_id: UserDep,
) -> SemanticSearchResponse:
    """Free-text similarity search over trail descriptions.

    The user's text is embedded here and passed to the vector index as a
    parameter — it never becomes Cypher. While the index is unpopulated the
    endpoint refuses with 503 rather than returning an empty list, so "not set
    up yet" can never be mistaken for "no matching trails" (docs/decisions.md).

    Embedding the query is an OpenAI call, so the user's daily cap is checked
    first, exactly as /chat checks it (429 once spent), and its tokens are
    written to the user's ledger after.
    """
    try:
        await check_quota(store, user_id)
    except QuotaExceeded as exc:
        raise HTTPException(
            status_code=429,
            detail="Daily usage limit reached. It resets at midnight UTC.",
        ) from exc
    embedded = await embedded_trail_count(db)
    if not embedded:
        raise HTTPException(
            status_code=503,
            detail=(
                "semantic search is not available yet — "
                "the vector index is unpopulated"
            ),
        )

    usage = Usage()
    [embedding] = await embedder.embed_texts([request.query], usage)
    await store.record_usage(
        user_id, None, get_settings().embedding_model, usage.input_tokens, 0
    )
    rows = await db.run_named(
        "semantic_search_trails", limit=request.limit, embedding=embedding
    )
    trails = [ScoredTrail.model_validate(dict(row)) for row in rows]
    logger.info("semantic search", extra={"results": len(trails), "embedded": embedded})
    return SemanticSearchResponse(count=len(trails), trails=trails)


@router.get("/{trail_id}", response_model=TrailDetail)
async def get_trail(trail_id: str, db: DbDep) -> TrailDetail:
    rows = await db.run_named("trail_by_id", trail_id=trail_id)
    if not rows:
        raise HTTPException(status_code=404, detail=f"trail {trail_id!r} not found")
    row = dict(rows[0])
    # OPTIONAL MATCH yields a [{name: null, type: null}] placeholder when a trail
    # passes no POI; drop those so the contract stays clean.
    row["pois"] = [p for p in row.get("pois") or [] if p.get("type")]
    return TrailDetail.model_validate(row)


@router.get("/{trail_id}/geojson", response_model=TrailGeoJson)
async def get_trail_geojson(trail_id: str, db: DbDep) -> TrailGeoJson:
    """Map payload: one MultiLineString of the trail's segments, in trail order."""
    rows = await db.run_named("trail_geometry", trail_id=trail_id)
    if not rows:
        raise HTTPException(
            status_code=404,
            detail=f"trail {trail_id!r} has no matched segments",
        )
    lines = [row["coordinates"] for row in rows if row.get("coordinates")]
    confidences = [
        row["match_confidence"]
        for row in rows
        if row.get("match_confidence") is not None
    ]
    return TrailGeoJson(
        geometry=GeoJsonGeometry(coordinates=lines),
        properties={
            "trail_id": trail_id,
            "segment_count": len(lines),
            "total_length_m": sum(row.get("length_m") or 0 for row in rows),
            "min_match_confidence": min(confidences) if confidences else None,
        },
    )
