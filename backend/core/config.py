"""Environment-driven settings shared by ingestion, scripts, and the API."""

from functools import lru_cache
from typing import Literal

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    neo4j_uri: str = "bolt://localhost:7687"
    neo4j_user: str = "neo4j"
    neo4j_password: str = ""
    neo4j_database: str = "neo4j"

    # "minLat,minLon,maxLat,maxLon". This is the INGESTION default and nothing
    # else: what `ingestion.osm_ingest` fetches when given neither --bbox nor
    # --region, and what `scripts.smoke_graph` re-ingests. It is NOT a routing or
    # analysis bound. The one GDS projection left (scripts.check_graph_connectivity)
    # takes the graph's own extent via graph/extent.py, because this one holds
    # 31,514 of the graph's 84,137 intersections now that Bergamo is ingested
    # (docs/fragilities.md #16).
    default_bbox: str = "45.8,9.3,46.0,9.6"
    default_region_name: str = "Lecco"
    # Every region the beta covers: "Name:minLat,minLon,maxLat,maxLon;..."
    # Bergamo's box starts at the city (45.70) and runs north into the hills
    # (Parco dei Colli, Canto Alto, the Brembana/Seriana valley mouths) so the
    # plains' road grid stays out of the graph.
    regions: str = "Lecco:45.8,9.3,46.0,9.6;Bergamo:45.68,9.55,45.92,9.85"

    spatial_match_threshold_m: float = 20.0
    passes_by_threshold_m: float = 50.0
    # Trail-level NEAR_POI edges: a POI within this distance of any trail
    # segment counts as "along the trail" for search filters. 500 m because
    # area features are ingested as a single node (a lake's node sits out on
    # the water, ~400 m from its own shoreline path).
    poi_near_radius_m: float = 500.0

    # Where the route DOCUMENTS live (docs/route-document.md): the canonical
    # JSON per route, written when a drawn route is kept, which carries the
    # geometry and the profile the graph deliberately does not. Unset -> the
    # geometry endpoint returns 503, never an empty or invented shape.
    route_documents_dir: str | None = None

    # Where the exported PACK lives (docs/route-design.md): the routable
    # network as numpy arrays, one directory per pipeline build. Set -> the
    # backend loads it at startup and draws outings over it in-process.
    # Unset -> outing asks are refused in words (dev only; chat/orchestrator.py).
    pack_dir: str | None = None
    route_mode: Literal["pack", "catalogue"] = "pack"
    catalogue_territory: str = "parco_dei_colli"
    parco_database_url: str = ""
    catalogue_registry_path: str | None = None
    # Explicit local experiments; baseline and production pack stay unchanged.
    catalogue_query_builder: Literal["baseline", "a", "b", "c"] = "baseline"
    catalogue_fit_database_url: str = ""
    catalogue_readiness_path: str | None = None
    catalogue_parser_url: str = "http://127.0.0.1:55499"
    catalogue_live_enabled: bool = False
    catalogue_turn_max_cost_usd: float | None = None
    catalogue_input_usd_per_million: float | None = None
    catalogue_output_usd_per_million: float | None = None
    catalogue_embedding_usd_per_million: float | None = None
    # Production refuses to boot without a pack (deploy sets REQUIRE_PACK):
    # an on-demand product with no network is not degraded, it is down.
    require_pack: bool = False

    overpass_url: str = "https://overpass-api.de/api/interpreter"
    overpass_timeout_s: int = 120

    log_level: str = "info"

    # Which environment this process is. The production overlay sets it
    # (infra/compose.prod.yml), so a setting that is only safe in development
    # can refuse to boot there instead of being one forgotten variable away.
    vaivia_env: Literal["development", "production"] = "development"

    # The backend is not public: every request must carry this shared secret in
    # the X-Gateway-Secret header, proving it came through the Fastify gateway.
    # Empty disables the check — dev/test only; production refuses to boot.
    gateway_shared_secret: str = ""

    # LLM
    openai_api_key: str = ""
    intent_model: str = "gpt-4o-mini"
    answer_model: str = "gpt-4o-mini"
    embedding_model: str = "text-embedding-3-small"
    embedding_dimensions: int = 1536
    daily_token_quota_per_user: int = 50_000

    # Supabase Postgres (chat history, ledger, quotas)
    database_url: str = ""

    @model_validator(mode="after")
    def _production_needs_the_gateway_secret(self) -> "Settings":
        # An empty secret silently switches the gateway check off
        # (api/middleware.py). Failing to boot is the only refusal a
        # misconfigured deploy cannot ignore — the gateway does the same for
        # its own switches (gateway/src/config.ts).
        if self.vaivia_env == "production" and not self.gateway_shared_secret:
            raise ValueError(
                "GATEWAY_SHARED_SECRET must be set when VAIVIA_ENV=production — "
                "refusing to start a backend any caller could reach"
            )
        if self.catalogue_query_builder != "baseline" and (
            self.route_mode != "catalogue" or self.vaivia_env != "development"
        ):
            raise ValueError("query-builder experiments require local catalogue mode")
        if self.catalogue_live_enabled and any(
            v is None or v <= 0
            for v in (
                self.catalogue_turn_max_cost_usd,
                self.catalogue_input_usd_per_million,
                self.catalogue_output_usd_per_million,
            )
        ):
            raise ValueError(
                "live experiments require a spending cap and frozen prices"
            )
        return self

    @property
    def region_list(self) -> list[tuple[str, tuple[float, float, float, float]]]:
        """[(name, (min_lat, min_lon, max_lat, max_lon)), ...] from REGIONS."""
        out: list[tuple[str, tuple[float, float, float, float]]] = []
        for entry in self.regions.split(";"):
            entry = entry.strip()
            if not entry:
                continue
            name, _, coords = entry.partition(":")
            parts = [float(p) for p in coords.split(",")]
            if not name or len(parts) != 4:
                raise ValueError(
                    "REGIONS entries must be 'Name:minLat,minLon,maxLat,maxLon', "
                    f"got {entry!r}"
                )
            out.append((name.strip(), (parts[0], parts[1], parts[2], parts[3])))
        return out

    @property
    def bbox(self) -> tuple[float, float, float, float]:
        """(min_lat, min_lon, max_lat, max_lon) — the INGESTION bounds.

        Not the bounds of anything that reads the graph. See the note on
        `default_bbox` above; graph/extent.py is the only projection bbox
        source.
        """
        parts = [float(p) for p in self.default_bbox.split(",")]
        if len(parts) != 4:
            raise ValueError(
                "DEFAULT_BBOX must have 4 comma-separated floats, "
                f"got {self.default_bbox!r}"
            )
        return parts[0], parts[1], parts[2], parts[3]


@lru_cache
def get_settings() -> Settings:
    return Settings()
