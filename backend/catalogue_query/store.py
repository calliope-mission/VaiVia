"""Two database readers, one authoritative PostGIS recheck and card adapter."""

from __future__ import annotations

import asyncio
import json
import re

from vaivia_routes.catalogue import content_hash
from vaivia_routes.catalogue_contract import SearchSpec, eligible
from vaivia_routes.catalogue_projection import measures

from .compiler import QueryPlan, spec_from_plan, verify_compiled
from .engine import Unavailable


def decoded(value):
    return json.loads(value) if isinstance(value, str) else value


def asyncpg_query(plan: QueryPlan) -> tuple[str, list]:
    keys = []

    def parameter(match):
        key = match[1]
        if key not in plan.parameters:
            raise ValueError("unbound compiled parameter")
        if key not in keys:
            keys.append(key)
        return "$" + str(keys.index(key) + 1)

    return re.sub(r"%\(([a-z0-9_]+)\)s", parameter, plan.query), [
        plan.parameters[k] for k in keys
    ]


class DatabaseStore:
    def __init__(
        self,
        geometry_store,
        fit_pool,
        graph,
        territory: str = "parco_dei_colli",
        *,
        readiness: dict | None = None,
        guard=None,
    ):
        self.geometry_store = geometry_store
        self.pool = geometry_store.pool
        self.fit_pool = fit_pool
        self.graph = graph
        self.territory = territory
        self.readiness = readiness or {}
        self.guard = guard

    async def context(self) -> dict:
        try:
            row = await self.pool.fetchrow(
                (
                    "SELECT r.release_id,r.registry,r.starts FROM "
                    "catalogue.active_release a\n                JOIN "
                    "catalogue.release r USING(release_id) WHERE "
                    "a.territory_id=$1"
                ),
                self.territory,
            )
            if row is None:
                raise Unavailable("no_published_release")
            rid = row["release_id"]
            if self.readiness.get("release_id") != rid:
                raise Unavailable("serving_readiness_release_mismatch")
            starts = decoded(row["starts"])
            if isinstance(starts, dict):
                starts = starts["start_points"]
            pois = await self.pool.fetch(
                (
                    "SELECT DISTINCT p AS body FROM "
                    "catalogue.release_record rr CROSS JOIN "
                    "LATERAL "
                    "jsonb_array_elements(coalesce(rr.body->'pois"
                    "','[]'::jsonb)) AS x(p) WHERE "
                    "rr.release_id=$1"
                ),
                rid,
            )
            return {
                "release_id": rid,
                "registry": decoded(row["registry"]),
                "starts": starts,
                "pois": [decoded(p["body"]) for p in pois],
                "overlap_complete": self.readiness.get("overlap_complete") is True,
            }
        except Unavailable:
            raise
        except Exception as exc:
            raise Unavailable("release_store_unavailable") from exc

    async def execute(self, plan: QueryPlan) -> list[dict]:
        try:
            if plan.arm in ("b", "c"):
                spec = verify_compiled(plan)
            elif plan.arm == "a":
                if self.guard is None:
                    raise Unavailable("guard_unavailable")
                spec = spec_from_plan(plan)
                admitted = await asyncio.to_thread(self.guard.admit, plan.query, spec)
                if admitted.parameters != plan.parameters:
                    raise Unavailable("bound_parameters_changed")
            else:
                from graph.query_loader import get_query

                if plan.arm != "baseline" or plan.query != get_query(
                    "catalogue_matches"
                ):
                    raise Unavailable("query_not_in_frozen_baseline")
                spec = None
            if spec and (
                spec.release_id != self.readiness.get("release_id")
                or spec.territory_id != self.territory
            ):
                raise Unavailable("query_outside_serving_release")
            if spec and spec.use_availability:
                stale = await self.pool.fetchval(
                    (
                        "SELECT EXISTS(SELECT 1 FROM "
                        "catalogue.release_record rr LEFT JOIN "
                        "catalogue.route_operational_status os "
                        "USING(route_id) WHERE rr.release_id=$1 AND "
                        "coalesce(os.availability,'unknown') IS "
                        "DISTINCT FROM rr.body->>'availability')"
                    ),
                    spec.release_id,
                )
                if stale:
                    raise Unavailable("availability_snapshot_changed")
            if plan.arm == "c":
                if self.fit_pool is None:
                    raise Unavailable("fit_reader_not_configured")
                query, values = asyncpg_query(plan)
                async with (
                    self.fit_pool.acquire() as conn,
                    conn.transaction(readonly=True),
                ):
                    await conn.execute("SET LOCAL statement_timeout='500ms'")
                    rows = await conn.fetch(query, *values)
                return [dict(r) for r in rows]
            if self.graph is None:
                raise Unavailable("graph_not_configured")
            if plan.arm == "a":
                if not self.readiness.get("A_S0_S5_passed"):
                    raise Unavailable("A_isolation_not_proven")
                explain = await self.graph.explain_read(plan.query, **plan.parameters)
                forbidden = (
                    "Create",
                    "Merge",
                    "Set",
                    "Delete",
                    "Procedure",
                    "LoadCSV",
                    "Administration",
                    "Schema",
                )

                def check(node):
                    if any(
                        word.lower() in node.get("operatorType", "").lower()
                        for word in forbidden
                    ):
                        raise Unavailable("explain_operator_not_allowed")
                    for child in node.get("children", []):
                        check(child)

                check(explain)
            return await self.graph.run_read(
                plan.query, timeout_s=0.5, **plan.parameters
            )
        except Unavailable:
            raise
        except Exception as exc:
            raise Unavailable("query_executor_unavailable") from exc

    async def hydrate(self, refs: list[dict], release_id: str) -> list[dict]:
        if not refs:
            return []
        try:
            rows = await self.pool.fetch(
                (
                    "SELECT rr.body,rr.record_hash,v.status,v.content_hash AS "
                    "version_content_hash,sp.value->>'review_status' AS "
                    "start_status,\n                    "
                    "coalesce(os.availability,rr.body->>'availability','unknown')"
                    " AS availability\n                FROM "
                    "catalogue.release_record rr\n                JOIN "
                    "catalogue.active_release ar ON "
                    "ar.release_id=rr.release_id\n                JOIN "
                    "catalogue.validated_route vr ON vr.route_id=rr.route_id\n   "
                    "             JOIN catalogue.route_version v ON "
                    "v.route_id=rr.route_id AND v.version=rr.version\n           "
                    "     JOIN catalogue.territory territory ON "
                    "territory.territory_id=vr.territory_id\n                "
                    "CROSS JOIN LATERAL jsonb_array_elements(territory.starts->'s"
                    "tart_points') AS sp(value)\n                LEFT JOIN "
                    "catalogue.route_operational_status os ON "
                    "os.route_id=rr.route_id\n                WHERE "
                    "rr.release_id=$1 AND rr.route_id=ANY($2::text[]) AND "
                    "sp.value->>'id'=vr.start_id\n                  AND NOT "
                    "EXISTS(SELECT 1 FROM catalogue.route_version newer WHERE "
                    "newer.route_id=v.route_id AND "
                    "newer.version>v.version)"
                ),
                release_id,
                [r["route_id"] for r in refs],
            )
            result = {}
            for row in rows:
                body = decoded(row["body"])
                if content_hash(body) != row["record_hash"]:
                    raise Unavailable("release_record_hash_mismatch")
                if body.get("content_hash") != row["version_content_hash"]:
                    raise Unavailable("route_version_content_hash_mismatch")
                body["publication_approved"] = row["status"] == "approved"
                body["revoked"] = row["status"] == "withdrawn"
                body["availability"] = row["availability"]
                body["start"]["review_status"] = row["start_status"]
                # Assessment approval is live state, not a stale projection property.
                assessments = await self.pool.fetch(
                    (
                        "SELECT character_id,body,review_status,is_current FROM "
                        "catalogue.route_assessment WHERE route_id=$1 AND "
                        "version=$2 AND "
                        "is_current"
                    ),
                    body["route_id"],
                    body["version"],
                )
                body["assessments"] = {
                    a["character_id"]: {
                        **decoded(a["body"]),
                        "review_status": a["review_status"],
                        "current": a["is_current"],
                    }
                    for a in assessments
                }
                result[(body["route_id"], body["version"])] = body
            return [result[(r["route_id"], r["version"])] for r in refs]
        except Unavailable:
            raise
        except Exception as exc:
            raise Unavailable("authoritative_hydration_failed") from exc

    async def card(self, record: dict, spec: SearchSpec) -> dict:
        if not eligible(record, spec):
            raise Unavailable("card_no_longer_approved")
        from chat.catalogue import character_card

        rows = await self.geometry_store.hydrate([record], spec.release_id)
        registry = (await self.context())["registry"]
        return character_card(
            rows[0], record, spec.character_id, registry, spec.release_id
        )


class FixtureStore:
    """Explicit no-database test double; never wired by application settings."""

    def __init__(self, fixture: dict, registry: dict):
        self.fixture, self.registry = fixture, registry
        self.executed = []

    async def context(self):
        starts = {r["start"]["id"]: r["start"] for r in self.fixture["records"]}
        return {
            "release_id": self.fixture["release"]["release_id"],
            "registry": self.registry,
            "starts": list(starts.values()),
            "pois": self.fixture["pois"],
            "overlap_complete": True,
        }

    async def execute(self, plan):
        from vaivia_routes.catalogue_contract import classify

        self.executed.append(plan)
        spec = spec_from_plan(plan)
        return [
            c
            for r in self.fixture["records"]
            if (c := classify(r, spec)) is not None
            and (plan.arm != "baseline" or r["created_for"] == spec.character_id)
            and (plan.arm != "a" or c["match_kind"] == "strict")
        ]

    async def hydrate(self, refs, release_id):
        rows = {
            (r["route_id"], r["version"]): r
            for r in self.fixture["records"]
            if r["release_id"] == release_id
        }
        return [rows[(r["route_id"], r["version"])] for r in refs]

    async def card(self, record, spec):
        c = self.registry["characters"][spec.character_id]
        legs = (
            record["legs"][:1]
            if c["duration_basis"] == "outbound_only"
            else record["legs"]
        )
        m = measures(legs)
        pace = {"adult_walk": "adult", "child_walk": "child", "bike": "bike"}[
            c["time_model"]
        ]
        return {
            "id": record["route_id"],
            "version": record["version"],
            "name": record.get("name", record["route_id"]),
            "character": spec.character_id,
            "release_id": spec.release_id,
            "activity": c["activity"],
            "duration_basis": c["duration_basis"],
            "estimated_minutes": m["est_min_" + pace],
            **m,
        }
