"""FastAPI application — internal service behind the Fastify gateway.

Run from backend/:  uv run uvicorn api.main:app --reload
Never publish this port: the gateway is the only public ingress (docs/plan.md).
"""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from api.middleware import GatewayTrustMiddleware, RequestContextMiddleware
from api.models import HealthResponse
from api.routes import chat, favorites, feedback, routing, trails
from core.config import get_settings
from core.logging import configure_logging
from core.pg import asyncpg_ssl
from graph.neo4j_client import Neo4jClient

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    configure_logging(settings.log_level)
    # Tests inject a fake client before startup; only own the connection if we
    # opened it ourselves.
    owns_client = getattr(app.state, "db", None) is None
    if owns_client:
        if (
            settings.catalogue_query_builder != "baseline"
            and settings.catalogue_readiness_path
        ):
            import asyncio
            from pathlib import Path

            from catalogue_query.serving import ServingGraph

            app.state.db = await asyncio.to_thread(
                ServingGraph, Path(settings.catalogue_readiness_path)
            )
        else:
            app.state.db = Neo4jClient()
        await app.state.db.connect()
        logger.info("backend started", extra={"neo4j_uri": settings.neo4j_uri})

    if getattr(app.state, "llm", None) is None:
        from chat.llm import OpenAIClient

        app.state.llm = OpenAIClient()
    if getattr(app.state, "embedder", None) is None:
        from core.embeddings import OpenAIEmbedder

        app.state.embedder = OpenAIEmbedder()
    owns_pool = False
    if getattr(app.state, "store", None) is None:
        # Postgres store is wired when DATABASE_URL is set; without it, history
        # and the cost ledger live in memory (dev only — quotas reset on restart).
        if settings.database_url:
            import asyncpg

            from chat.store import PostgresStore

            # statement_cache_size=0 keeps this working if DATABASE_URL is ever
            # pointed at the pooler's transaction mode (6543), where prepared
            # statements are not safe across pooled connections.
            app.state.pg_pool = await asyncpg.create_pool(
                settings.database_url,
                ssl=asyncpg_ssl(settings.database_url),
                statement_cache_size=0,
                min_size=1,
                max_size=5,
            )
            owns_pool = True
            app.state.store = PostgresStore(app.state.pg_pool)
            logger.info("chat history and quotas backed by Postgres")
        else:
            from chat.store import InMemoryStore

            logger.warning("DATABASE_URL unset — chat history and quotas are in-memory")
            app.state.store = InMemoryStore()

    # Favorites follow the same split as the chat store: Postgres when it is
    # there, a real-but-unpersisted double when it is not (dev only).
    if getattr(app.state, "favorites", None) is None:
        if getattr(app.state, "pg_pool", None) is not None:
            app.state.favorites = favorites.PostgresFavorites(app.state.pg_pool)
        else:
            app.state.favorites = favorites.InMemoryFavorites()

    owns_catalogue_pool = False
    if (
        settings.route_mode == "catalogue"
        and getattr(app.state, "catalogue", None) is None
    ):
        from urllib.parse import urlparse

        import asyncpg

        from chat.catalogue import CatalogueService, CatalogueStore

        target = urlparse(settings.parco_database_url)
        if (
            target.path != "/vaivia_parco"
            or target.hostname not in ("localhost", "127.0.0.1", "vaivia-parco-postgis")
            or (target.hostname != "vaivia-parco-postgis" and target.port != 55433)
        ):
            raise RuntimeError(
                "catalogue mode requires the explicit isolated PARCO_DATABASE_URL"
            )
        app.state.catalogue_pool = await asyncpg.create_pool(
            settings.parco_database_url,
            min_size=1,
            max_size=5,
            server_settings={
                "default_transaction_read_only": "on",
                "statement_timeout": "3000",
            },
        )
        owns_catalogue_pool = True
        app.state.catalogue = CatalogueService(
            app.state.db,
            CatalogueStore(app.state.catalogue_pool),
            settings.catalogue_territory,
        )

    owns_fit_pool = False
    if settings.catalogue_query_builder != "baseline":
        import json
        from pathlib import Path
        from urllib.parse import urlparse

        from vaivia_routes.catalogue import content_hash

        from catalogue_query.guard import CypherGuard
        from catalogue_query.store import DatabaseStore

        if not settings.catalogue_readiness_path:
            raise RuntimeError(
                "experimental catalogue needs a verified readiness report"
            )
        import asyncio

        report = json.loads(
            await asyncio.to_thread(
                Path(settings.catalogue_readiness_path).read_text, encoding="utf-8"
            )
        )
        readiness = report.get("body", {})
        if report.get("content_hash") != content_hash(readiness):
            raise RuntimeError("catalogue readiness report hash mismatch")
        if settings.catalogue_query_builder == "a" and not readiness.get(
            "A_S0_S5_passed"
        ):
            raise RuntimeError(
                "A requires successful parser and serving-isolation gates"
            )
        fit_pool = None
        if settings.catalogue_query_builder == "c":
            target = urlparse(settings.catalogue_fit_database_url)
            if (
                target.hostname
                not in ("localhost", "127.0.0.1", "vaivia-parco-postgis")
                or target.path != "/vaivia_parco"
                or (target.hostname != "vaivia-parco-postgis" and target.port != 55433)
            ):
                raise RuntimeError("C requires the isolated fit-view reader URL")
            import asyncpg

            fit_pool = await asyncpg.create_pool(
                settings.catalogue_fit_database_url,
                min_size=1,
                max_size=5,
                server_settings={
                    "default_transaction_read_only": "on",
                    "statement_timeout": "500",
                },
            )
            from catalogue_query.privileges import FIT_READER_CHECK

            allowed = await fit_pool.fetchval(FIT_READER_CHECK)
            if not allowed:
                await fit_pool.close()
                raise RuntimeError("C fit reader has excessive or missing privileges")
            owns_fit_pool = True
            app.state.catalogue_fit_pool = fit_pool
        elif (
            not getattr(app.state.db, "metadata", {}).get("transport") == "docker-exec"
        ):
            graph_target = urlparse(settings.neo4j_uri)
            if (
                graph_target.hostname
                not in ("localhost", "127.0.0.1", "vaivia-parco-serving-neo4j")
                or graph_target.port == 7687
                and graph_target.hostname != "vaivia-parco-serving-neo4j"
            ):
                raise RuntimeError("A/B require an explicit isolated serving graph")
        app.state.catalogue_query_store = DatabaseStore(
            app.state.catalogue.store,
            fit_pool,
            app.state.db,
            settings.catalogue_territory,
            readiness=readiness,
            guard=CypherGuard(settings.catalogue_parser_url),
        )
        app.state.catalogue_guard = CypherGuard(settings.catalogue_parser_url)

    # The pack: the routable network the planner draws over. Loading
    # validates every invariant, so a backend that boots is one that routes;
    # production (REQUIRE_PACK) refuses to boot without one — an on-demand
    # product with no network is down, not degraded.
    if settings.route_mode == "pack" and getattr(app.state, "planner", None) is None:
        if settings.pack_dir:
            from chat.pack_state import load_planner

            app.state.planner = load_planner(settings.pack_dir)
        elif settings.require_pack:
            raise RuntimeError(
                "REQUIRE_PACK is set but PACK_DIR is not — refusing to boot "
                "without the routable network"
            )
        else:
            app.state.planner = None
            logger.warning("PACK_DIR unset — outing asks are refused (dev only)")

    # Feedback rides the same pool for the same reason.
    if getattr(app.state, "feedback", None) is None:
        if getattr(app.state, "pg_pool", None) is not None:
            app.state.feedback = feedback.PostgresFeedback(app.state.pg_pool)
        else:
            app.state.feedback = feedback.InMemoryFeedback()

    try:
        yield
    finally:
        if owns_fit_pool:
            await app.state.catalogue_fit_pool.close()
        if owns_catalogue_pool:
            await app.state.catalogue_pool.close()
            app.state.catalogue = None
        if owns_pool:
            await app.state.pg_pool.close()
        if owns_client:
            await app.state.db.close()


app = FastAPI(
    title="VaiVia backend",
    version="0.1.0",
    summary="Graph query service for trail search and routing",
    lifespan=lifespan,
)

# Order matters: the outermost middleware is added last, so request-id context
# exists before the gateway check can log a rejection.
app.add_middleware(GatewayTrustMiddleware)
app.add_middleware(RequestContextMiddleware)

app.include_router(trails.router)
# favorites before routing: /routes/favorites must not be read as a route id.
app.include_router(favorites.router)
app.include_router(routing.router)
app.include_router(chat.router)
app.include_router(feedback.router)


@app.get("/healthz", response_model=HealthResponse, tags=["ops"])
async def healthz() -> HealthResponse:
    """Liveness + database reachability. Public (no gateway secret required)."""
    planner = getattr(app.state, "planner", None)
    pack_run_id = planner.run_id if planner else None
    try:
        await app.state.db.run_named("healthcheck")
    except Exception:
        logger.exception("healthcheck failed")
        return HealthResponse(status="degraded", database="down", pack=pack_run_id)
    return HealthResponse(status="ok", database="up", pack=pack_run_id)
