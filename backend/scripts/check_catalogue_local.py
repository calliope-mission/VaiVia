"""Real local PostGIS/pgRouting/Neo4j catalogue contract check.

Creates a disposable database on the isolated port, and only fixture-owned graph
nodes. No production connection is accepted; fixture data is removed in finally.
Run from backend with the root .env.parco values in the environment.
"""

from __future__ import annotations

import asyncio
import base64
import copy
import json
import os
import sys
import urllib.request
import uuid
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlparse, urlunparse

import asyncpg
import httpx
import psycopg
from neo4j import AsyncGraphDatabase
from psycopg import sql
from psycopg.types.json import Jsonb
from vaivia_routes.catalogue import content_hash, load_registry

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pipeline"))


def graph_tx(statements: list[dict]) -> dict:
    password = os.environ["PARCO_NEO4J_PASSWORD"]
    auth = base64.b64encode(("neo4j:" + password).encode()).decode()
    request = urllib.request.Request(
        "http://127.0.0.1:57474/db/neo4j/tx/commit",
        data=json.dumps({"statements": statements}).encode(),
        headers={"Content-Type": "application/json", "Authorization": "Basic " + auth},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


async def exercise(
    test_url: str, territory: str, registry: dict, release_id: str, expected: dict
) -> None:
    from api.main import app
    from chat.catalogue import CatalogueService, CatalogueStore
    from chat.composer import ComposedPlan
    from chat.intents import OutingIntent, StartSpec
    from core.config import get_settings
    from graph.query_loader import get_query

    pool = await asyncpg.create_pool(test_url, min_size=1, max_size=2)
    driver = AsyncGraphDatabase.driver(
        "bolt://127.0.0.1:57687", auth=("neo4j", os.environ["PARCO_NEO4J_PASSWORD"])
    )

    class Graph:
        async def run_named(self, name, **params):
            records, _, _ = await driver.execute_query(
                get_query(name), params, database_="neo4j", routing_="r"
            )
            return [record.data() for record in records]

    service = CatalogueService(Graph(), CatalogueStore(pool), territory)
    plan = ComposedPlan(
        outing=OutingIntent(
            activity="walk",
            party="kids",
            catalogue_character="family_1h",
            min_hours=1,
            max_hours=1,
            surface_exclusions=["asphalt"],
            start=StartSpec(mode="named", name="Fixture start"),
        )
    )
    try:
        result, _ = await service.search(plan)
        assert result["total_loops"] == 1 and not result["alternatives"], result
        rid = result["loops"][0]["id"]
        settings = get_settings()
        with (
            patch.object(settings, "route_mode", "catalogue"),
            patch.object(settings, "gateway_shared_secret", ""),
        ):
            app.state.catalogue = service
            app.state.db = Graph()
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                geo = await client.get(f"/routes/{rid}/geojson?version=1")
                assert geo.status_code == 200, geo.text
                assert geo.json()["properties"]["route_id"] == rid
                detail = await client.get(f"/routes/{rid}/detail?version=1")
                assert detail.status_code == 200, detail.text
                assert detail.json()["profile_quality"] == "ok"
                hydration = await client.get("/routes/by-ids", params={"ids": rid})
                assert hydration.status_code == 200, hydration.text
                assert hydration.json()["routes"][0]["version"] == 1
            app.state.catalogue = None
        from catalogue import store
        from catalogue.sync import sync

        with psycopg.connect(test_url) as conn:
            rows = store.latest(conn)
            original = rows[0]
            segment_rows = conn.execute(
                "SELECT seq,segment_hash,forward,snapshot FROM catalogue.route_segment"
                " WHERE route_id=%s AND version=1 ORDER BY seq",
                (rid,),
            ).fetchall()
            candidate = {
                **original,
                "segments": [
                    {"seq": i, "segment_hash": h, "forward": f, "snapshot": s}
                    for i, h, f, s in segment_rows
                ],
            }
            assert store.candidate_hash(candidate) == store.candidate_hash(expected), {
                k: (expected[k], candidate[k])
                for k in ("facts", "document", "ground", "checks", "segments", "score")
                if content_hash(expected[k]) != content_hash(candidate[k])
            }
            assert store.persist(conn, [candidate], "fixture-repeat")["unchanged"] == 1
            changed = copy.deepcopy(candidate)
            changed["facts"].update(
                asphalt_upper_share=0.6,
                asphalt_share=0.6,
                paved_share=0.6,
                paved_upper_share=0.6,
            )
            changed["facts"]["surface"] = {"asphalt": 0.6, "gravel": 0.4}
            changed["document"]["surface"]["distribution"] = changed["facts"]["surface"]
            assert store.persist(conn, [changed], "fixture-change")["needs_review"] == 1
            conn.commit()
        try:
            await service.search(plan)
        except Exception as exc:
            assert getattr(exc, "status_code", None) == 503, exc
        else:
            raise AssertionError("stale graph version was served")
        with psycopg.connect(test_url) as conn:
            row = store.latest(conn)[0]
            store.import_decisions(
                conn,
                {
                    "reviewer": "Automated fixture only",
                    "reviewed_at": "2026-11-03T00:00:00Z",
                    "decisions": [
                        {
                            "route_id": rid,
                            "version": row["version"],
                            "content_hash": row["content_hash"],
                            "decision": "approved",
                            "note": "Synthetic fixture, never a real route approval",
                        }
                    ],
                },
                registry,
            )
            release = store.make_release(
                conn,
                registry,
                {
                    "start_points": [
                        {
                            "id": "fixture",
                            "name": "Fixture start",
                            "coordinates": [9.65, 45.73],
                            "aliases": [],
                        }
                    ]
                },
                [],
            )
            conn.commit()
            with patch("catalogue.sync.TERRITORY", territory):
                sync(conn, release)
        result, refs = await service.search(plan)
        assert result["total_loops"] == 0 and len(result["alternatives"]) == 1
        assert refs["catalogue_cards"][0]["match_status"] == "alternative"
        assert any("60%" in s for s in result["alternatives"][0]["differences"])
        with psycopg.connect(test_url) as conn:
            assert (
                store.persist(conn, [candidate], "fixture-revert")["needs_review"] == 1
            )
            assert store.latest(conn)[0]["version"] == 3
        print(
            "PASS real graph filters, PostGIS hydration/API geometry/profile, unchanged"
            " rebuild, changed review, stale-version refusal, 60% asphalt alternative"
            " and reverted-content version"
        )
    finally:
        await pool.close()
        await driver.close()


def main() -> None:
    from catalogue import config, generate, network, store
    from catalogue import sync as sync_module
    from catalogue.generate import build_candidate, candidates, leg, waypoints
    from catalogue.sync import sync

    base = config.database_url()  # Validates host, port and isolated database name.
    parts = urlparse(base)
    name = "vaivia_parco_test_" + uuid.uuid4().hex[:10]
    test_url = urlunparse(parts._replace(path="/" + name))
    territory = "fixture_" + uuid.uuid4().hex[:12]
    with psycopg.connect(base, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    scope = ExitStack()
    for module in (network, store, generate, sync_module):
        scope.enter_context(patch.object(module, "TERRITORY", territory))
    try:
        with patch("catalogue.config.database_url", lambda: test_url):
            network.migrate()
            network.migrate()
        full_registry = load_registry(ROOT / "data/parco_dei_colli/characters.yaml")
        registry = copy.deepcopy(full_registry)
        registry["characters"] = {"family_1h": registry["characters"]["family_1h"]}
        starts = {
            "start_points": [
                {
                    "id": "fixture",
                    "name": "Fixture start",
                    "coordinates": [9.65, 45.73],
                    "aliases": [],
                }
            ]
        }
        with psycopg.connect(test_url) as conn:
            conn.execute(
                (
                    "INSERT INTO "
                    "catalogue.territory(territory_id,name,geom,r"
                    "egistry,starts,run_id) "
                    "VALUES(%s,'Fixture',ST_Multi(ST_MakeEnvelope"
                    "(9.64,45.72,9.68,45.75,4326)),%s,%s,'fixture"
                    "')"
                ),
                (territory, Jsonb(registry), Jsonb(starts)),
            )
            coords = [(9.65, 45.73), (9.658, 45.73), (9.658, 45.734), (9.65, 45.734)]
            for idx, (lon, lat) in enumerate(coords, 1):
                conn.execute(
                    "INSERT INTO source_map.vertex(vertex_id,geom,run_id) OVERRIDING"
                    " SYSTEM VALUE"
                    " VALUES(%s,ST_SetSRID(ST_Point(%s,%s),4326),'fixture')",
                    (idx, lon, lat),
                )
            for idx in range(4):
                a = idx + 1
                b = (idx + 1) % 4 + 1
                geom = {
                    "type": "LineString",
                    "coordinates": [coords[idx], coords[(idx + 1) % 4]],
                }
                tags = {
                    "highway": "path",
                    "surface": "gravel",
                    "sac_scale": "hiking",
                    "bicycle": "yes",
                    "mtb:scale": "0",
                }
                length = conn.execute(
                    "SELECT"
                    " ST_Length(ST_SetSRID(ST_GeomFromGeoJSON(%s),4326)::geography)",
                    (Jsonb(geom),),
                ).fetchone()[0]
                conn.execute(
                    "INSERT INTO"
                    " source_map.edge(edge_id,way_id,piece_index,source,target,geom,"
                    "length_m,tags,routable_foot,routable_bike,regions,run_id)"
                    " OVERRIDING SYSTEM VALUE"
                    " VALUES(%s,%s,0,%s,%s,ST_SetSRID(ST_GeomFromGeoJSON(%s),4326),"
                    "%s,%s,true,true,ARRAY['Fixture'],'fixture')",
                    (a, a, a, b, Jsonb(geom), length, Jsonb(tags)),
                )
                # Consistent heights provide a qualifying family loop and a
                # 30–60 min nature detour to vertex 4 on the same tiny network.
                heights = [100, 150, 200, 150, 100]
                up = max(0, heights[idx + 1] - heights[idx])
                down = max(0, heights[idx] - heights[idx + 1])
                metrics = {
                    "ascent_m": up,
                    "descent_m": down,
                    "profile_complete": True,
                    "rolling_20m_gradient_max": 0,
                    "forest_share": 0.5,
                    "meadow_share": 0.5,
                }
                samples = {
                    "distance_m": [0, length],
                    "elevation_m": heights[idx : idx + 2],
                    "bike_samples": [
                        {
                            "length_m": length,
                            "gradient": (up - down) / length,
                            "surface": "gravel",
                        }
                    ],
                }
                fingerprint = content_hash(geom)
                conn.execute(
                    "INSERT INTO catalogue.edge_annotation" " VALUES(%s,%s,%s,%s,%s)",
                    (territory, a, fingerprint, Jsonb(metrics), Jsonb(samples)),
                )
                conn.execute(
                    "INSERT INTO catalogue.segment_evidence"
                    " VALUES(%s,%s,%s,'Automated fixture',now())",
                    (territory, fingerprint, Jsonb({"exposed": False})),
                )
            start = {
                **starts["start_points"][0],
                "network_vertex": 1,
                "access_modes": ["on_foot"],
            }
            # Real pgRouting queries (not a manually supplied walked sequence).
            assert leg(conn, "walk", 1, 4, set()) == [(4, False)]
            assert leg(conn, "walk", 1, 4, {4}) == [(1, True), (2, True), (3, True)]
            original_tags = conn.execute(
                "SELECT tags FROM source_map.edge WHERE edge_id=4"
            ).fetchone()[0]
            conn.execute(
                "UPDATE source_map.edge SET tags=tags || %s WHERE edge_id=4",
                (Jsonb({"oneway:bicycle": "yes", "oneway:foot": "yes"}),),
            )
            assert leg(conn, "bike", 1, 4, set()) == [(1, True), (2, True), (3, True)]
            assert leg(conn, "walk", 1, 4, set()) == [(1, True), (2, True), (3, True)]
            assert leg(conn, "bike", 4, 1, set()) == [(4, True)]
            conn.execute(
                "UPDATE source_map.edge SET tags=tags || %s WHERE edge_id=4",
                (Jsonb({"surface": "asphalt", "highway": "residential"}),),
            )
            # Ignore one-way for this cost test so only the nature preference
            # makes the gravel detour win over the short paved road.
            conn.execute(
                "UPDATE source_map.edge SET tags=tags - 'oneway:foot' "
                "- 'oneway:bicycle' WHERE edge_id=4"
            )
            assert leg(
                conn,
                "walk",
                1,
                4,
                set(),
                {"road_multiplier": 4, "asphalt_multiplier": 6},
            ) == [(1, True), (2, True), (3, True)]
            conn.execute(
                "UPDATE source_map.edge SET tags=%s WHERE edge_id=4",
                (Jsonb(original_tags),),
            )

            # A venue polygon needs a real mapped entrance on the network.
            # A nearby polygon with no entrance must not qualify by centroid.
            for osm_id, tag, poi_type, geom in [
                (
                    991,
                    {"amenity": "restaurant", "opening_hours": "Mo-Fr 12:00-14:00"},
                    "restaurant",
                    {
                        "type": "Polygon",
                        "coordinates": [
                            [
                                [9.6498, 45.7338],
                                [9.6502, 45.7338],
                                [9.6502, 45.7342],
                                [9.6498, 45.7342],
                                [9.6498, 45.7338],
                            ]
                        ],
                    },
                ),
                (
                    992,
                    {"entrance": "main"},
                    "entrance",
                    {"type": "Point", "coordinates": coords[3]},
                ),
                (
                    993,
                    {"amenity": "restaurant"},
                    "restaurant",
                    {
                        "type": "Polygon",
                        "coordinates": [
                            [
                                [9.6578, 45.7338],
                                [9.6582, 45.7338],
                                [9.6582, 45.7342],
                                [9.6578, 45.7342],
                                [9.6578, 45.7338],
                            ]
                        ],
                    },
                ),
            ]:
                conn.execute(
                    (
                        "INSERT INTO "
                        "staging.osm_poi(osm_type,osm_id,poi_type,nam"
                        "e,tags,geom,regions,run_id) "
                        "VALUES(%s,%s,%s,%s,%s,ST_SetSRID(ST_GeomFrom"
                        "GeoJSON(%s),4326),ARRAY['Fixture'],'fixture'"
                        ")"
                    ),
                    (
                        "n" if poi_type == "entrance" else "w",
                        osm_id,
                        poi_type,
                        "Fixture venue",
                        Jsonb(tag),
                        Jsonb(geom),
                    ),
                )
            venues = waypoints(conn, "venue")
            assert [v["id"] for v in venues] == ["w991"], venues
            recipe_registry = {
                **full_registry,
                "defaults": {
                    **full_registry["defaults"],
                    "duration_targets": 1,
                    "bearings": 2,
                    "maximum_attempts": 4,
                },
            }
            restaurant_routes = list(
                candidates(
                    conn,
                    start,
                    "nature_to_restaurant",
                    full_registry["characters"]["nature_to_restaurant"],
                    recipe_registry,
                )
            )
            qualified = [r for r in restaurant_routes if not r["checks"]]
            assert qualified, [
                {
                    "checks": r["checks"],
                    "minutes": r["document"]["catalogue"]["estimated_minutes"],
                    "segments": len(r["segments"]),
                }
                for r in restaurant_routes
            ]
            restaurant = qualified[0]
            assert len(restaurant["segments"]) == 3
            outbound = restaurant["document"]
            assert outbound["catalogue"]["destination"]["id"] == "w991"
            assert (
                outbound["catalogue"]["destination"]["tags"]["opening_hours"]
                == "Mo-Fr 12:00-14:00"
            )
            assert 30 <= outbound["catalogue"]["estimated_minutes"] <= 60
            returned = outbound["catalogue"]["return_options"][0]
            assert returned["geometry"]["coordinates"][0] == list(coords[3])
            assert returned["geometry"]["coordinates"][-1] == list(coords[0])
            assert (
                returned["measures"]["distance_m"] < outbound["measures"]["distance_m"]
            )
            assert all(returned["hard_rule_results"].values())
            print(
                "PASS actual directed pgRouting, nature-biased alternatives, "
                "polygon entrance and separate measured return"
            )
            candidate = build_candidate(
                conn,
                start,
                "family_1h",
                registry["characters"]["family_1h"],
                registry,
                [(i, True) for i in range(1, 5)],
                "loop",
                None,
            )
            assert candidate["checks"] == [], candidate["checks"]
            assert (
                candidate["segments"][0]["snapshot"]["evidence"]["reviewer"]
                == "Automated fixture"
            )
            assert candidate["segments"][0]["snapshot"]["evidence"]["reviewed_at"]
            from jsonschema import Draft202012Validator

            schema = json.loads(
                (
                    ROOT / "pipeline/schemas/catalogue-route-document.schema.json"
                ).read_text()
            )
            Draft202012Validator(schema).validate(candidate["document"])
            Draft202012Validator(schema).validate(outbound)
            # Namespace synthetic POIs before graph publication; no real OSM
            # identity can be overwritten by this disposable fixture.
            for place in candidate["document"]["places"]:
                place["id"] = territory + ":" + place["id"]
            store.persist(conn, [candidate], "fixture")
            row = store.latest(conn)[0]
            stale = {
                "reviewer": "Automated fixture",
                "reviewed_at": "2026-11-03T00:00:00Z",
                "decisions": [
                    {
                        "route_id": row["route_id"],
                        "version": 999,
                        "content_hash": row["content_hash"],
                        "decision": "approved",
                    }
                ],
            }
            try:
                store.import_decisions(conn, stale, registry)
            except ValueError:
                pass
            else:
                raise AssertionError("stale review accepted")
            stale["decisions"][0]["version"] = 1
            store.import_decisions(conn, stale, registry)
            conn.execute(
                "INSERT INTO staging.osm_way(way_id,tags,geom,regions,"
                "routable_foot,routable_bike,run_id) SELECT way_id,tags,geom,regions,"
                "routable_foot,routable_bike,'fixture' FROM source_map.edge"
            )
            assert store.withdraw_network_changes(conn) == 0
            for probe in ("restriction", "removed_way"):
                conn.execute("SAVEPOINT source_change")
                if probe == "restriction":
                    conn.execute(
                        "UPDATE staging.osm_way SET tags=tags || %s WHERE way_id=1",
                        (Jsonb({"foot": "no"}),),
                    )
                else:
                    conn.execute("DELETE FROM staging.osm_way WHERE way_id=1")
                assert store.withdraw_network_changes(conn) == 1
                assert store.latest(conn)[0]["status"] == "withdrawn"
                conn.execute("ROLLBACK TO SAVEPOINT source_change")
                conn.execute("RELEASE SAVEPOINT source_change")
            conn.execute("SAVEPOINT config_change")
            altered = copy.deepcopy(registry)
            altered["characters"]["family_1h"]["duration_minutes"] = [45, 60]
            assert store.withdraw_config_changes(conn, altered) == 1
            assert store.latest(conn)[0]["status"] == "withdrawn"
            conn.execute("ROLLBACK TO SAVEPOINT config_change")
            conn.execute("RELEASE SAVEPOINT config_change")
            assert store.latest(conn)[0]["status"] == "approved"
            print("PASS source restriction/removal and changed-character revocation")
            release = store.make_release(conn, registry, starts, [])
            conn.commit()
            with patch("catalogue.sync.TERRITORY", territory):
                sync(conn, release)
                sync(conn, release)
        # Pipeline core.py and backend core/ are separate projects. Drop only
        # the migration import before loading the backend package in this check.
        sys.modules.pop("core", None)
        sys.path.remove(str(ROOT / "pipeline"))
        sys.path.append(str(ROOT / "pipeline"))
        sys.path.insert(0, str(ROOT / "backend"))
        asyncio.run(exercise(test_url, territory, registry, release, candidate))
        # Neo4j must roll back all statements when a later statement fails.
        result = graph_tx(
            [
                {
                    "statement": "CREATE (:CatalogueRollbackFixture {id:$id})",
                    "parameters": {"id": territory},
                },
                {"statement": "CALL nonexistent_fixture_procedure()", "parameters": {}},
            ]
        )
        assert result.get("errors")
        check = graph_tx(
            [
                {
                    "statement": (
                        "MATCH(n:CatalogueRollbackFixture {id:$id}) RETURN count(n)"
                    ),
                    "parameters": {"id": territory},
                }
            ]
        )
        assert check["results"][0]["data"][0]["row"][0] == 0
        print("PASS idempotent schema replay and atomic failed Neo4j transaction")
    finally:
        scope.close()
        result = graph_tx(
            [
                {
                    "statement": (
                        "MATCH(r:CatalogueRoute {territory_id:$territory}) DETACH"
                        " DELETE r"
                    ),
                    "parameters": {"territory": territory},
                },
                {
                    "statement": (
                        "MATCH(m:CatalogueManifest {territory_id:$territory}) DETACH"
                        " DELETE m"
                    ),
                    "parameters": {"territory": territory},
                },
                {
                    "statement": (
                        "MATCH(s:StartPoint {start_id:'fixture'}) WHERE NOT"
                        " (s)<-[:STARTS_AT]-() DELETE s"
                    ),
                    "parameters": {},
                },
                {
                    "statement": (
                        "MATCH(p:POI) WHERE p.osm_id STARTS WITH $prefix AND NOT"
                        " (p)<-[:PASSES_BY|ENDS_AT]-() DELETE p"
                    ),
                    "parameters": {"prefix": territory + ":"},
                },
                {
                    "statement": (
                        "MATCH(a:Area {area_id:$id}) WHERE NOT"
                        " (a)<-[:IN_AREA]-() DELETE a"
                    ),
                    "parameters": {"id": territory},
                },
            ]
        )
        if result.get("errors"):
            raise RuntimeError("fixture cleanup failed")
        with psycopg.connect(base, autocommit=True) as admin:
            if not name.startswith("vaivia_parco_test_"):
                raise AssertionError("invalid temporary database")
            admin.execute(
                sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name))
            )


if __name__ == "__main__":
    main()
