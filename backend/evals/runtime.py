"""Explicit isolated runtime for live evaluation, never production defaults."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from urllib.parse import urlparse

import asyncpg
from vaivia_routes.catalogue import content_hash

from catalogue_query.guard import CypherGuard
from catalogue_query.store import DatabaseStore
from chat.catalogue import CatalogueStore


def isolated_url(variable: str) -> str:
    if not variable.startswith("PARCO_"):
        raise ValueError("explicit Parco credential variable " "required")
    value = os.environ.get(variable, "")
    p = urlparse(value)
    if (
        p.hostname not in ("localhost", "127.0.0.1")
        or p.port != 55433
        or not (p.path == "/vaivia_parco" or p.path.startswith("/vaivia_parco_eval_"))
    ):
        raise ValueError("evaluation requires an isolated PostGIS database")
    return value


async def open_runtime(path: Path, manifest):
    data = json.loads(await asyncio.to_thread(path.read_text, encoding="utf-8"))
    if data.get("credential_file"):
        private = (path.parent / data["credential_file"]).resolve()
        if (
            private.parent != path.parent.resolve()
            or data.get("scope") != "fixture-evaluation-only"
        ):
            raise ValueError("explicit local fixture credential file required")
        values = json.loads(
            await asyncio.to_thread(private.read_text, encoding="utf-8")
        )
        for key in (data["geometry_database_env"], data["fit_database_env"]):
            if not key.startswith("PARCO_EVAL_"):
                raise ValueError("fixture-only credential variable required")
            os.environ[key] = values[key]
    if data.get("snapshot_variant", "clean") != manifest.snapshot["variant"]:
        raise ValueError("runtime snapshot variant differs from manifest")
    proof = json.loads(
        await asyncio.to_thread(
            Path(data["readiness_path"]).read_text, encoding="utf-8"
        )
    )
    body = proof["body"]
    if (
        content_hash(body) != proof["content_hash"]
        or body["release_id"] != manifest.snapshot["release"]
    ):
        raise ValueError("runtime readiness does not match the frozen release")
    if not body.get("S0_passed") or not body.get("S5_passed"):
        raise ValueError("live evaluation needs verified guard and serving isolation")
    resources = []
    try:
        pool = await asyncpg.create_pool(
            isolated_url(data["geometry_database_env"]),
            min_size=1,
            max_size=5,
            server_settings={
                "default_transaction_read_only": "on",
                "statement_timeout": "500",
            },
        )
        resources.append(pool)
        fit = await asyncpg.create_pool(
            isolated_url(data["fit_database_env"]),
            min_size=1,
            max_size=10,
            server_settings={
                "default_transaction_read_only": "on",
                "statement_timeout": "500",
            },
        )
        resources.append(fit)
        from catalogue_query.privileges import FIT_READER_CHECK

        allowed = await fit.fetchval(FIT_READER_CHECK)
        if not allowed:
            raise ValueError("fit reader has excessive/missing privileges")
        from catalogue_query.serving import ServingGraph

        graph = await asyncio.to_thread(
            ServingGraph,
            Path(data["readiness_path"]),
            allow_fixture=manifest.snapshot["release"].startswith("fixture-"),
        )
        resources.append(graph)
        await graph.connect()
        metadata = await graph.run_read(
            "MATCH (r:Release) RETURN r.release_id AS "
            "release_id,r.projection_hash AS "
            "projection_hash"
        )
        if metadata != [
            {
                "release_id": body["release_id"],
                "projection_hash": body["projection_hash"],
            }
        ]:
            raise ValueError("serving graph differs from readiness " "proof")
        guard = CypherGuard(data["parser_url"])
        return (
            DatabaseStore(
                CatalogueStore(pool), fit, graph, readiness=body, guard=guard
            ),
            guard,
            resources,
        )
    except BaseException:
        for resource in reversed(resources):
            await resource.close()
        raise
