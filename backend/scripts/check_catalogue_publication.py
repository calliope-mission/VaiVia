"""Exercise candidate-to-release writes in an owned disposable PostGIS database.

Every coordinate, approval and measurement here is fictional test evidence. The
real Parco catalogue and reviewed network are read-only to this check.
Run from pipeline with the integration group; see the local operating guide.
"""

from __future__ import annotations

import json
import os
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlparse, urlunparse

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pipeline"))

from catalogue.assessments import current_assessments, review  # noqa: E402
from catalogue.calibration import measured_book, validate  # noqa: E402
from catalogue.config import load_local_environment, reviewed_hash  # noqa: E402
from catalogue.feasibility import approve, report  # noqa: E402
from catalogue.generate import build_candidate, waypoints  # noqa: E402
from catalogue.publication import make_release  # noqa: E402
from catalogue.store import candidate_hash, latest, persist  # noqa: E402
from vaivia_routes.catalogue import (  # noqa: E402
    assess_character,
    content_hash,
    estimated_minutes,
    load_registry,
)  # noqa: E402

REVIEWER = "SYNTHETIC TEST ONLY; not field evidence or owner approval"
WHEN = datetime.now(UTC).isoformat()


def point(conn, xy):
    return json.loads(
        conn.execute(
            "SELECT ST_AsGeoJSON(ST_Transform(ST_SetSRID(ST_Point(%s,%s),32632),4326))",
            xy,
        ).fetchone()[0]
    )["coordinates"]


def add_edge(conn, a, b, rise, grade, index, run, extra_tags=None):
    coords = [point(conn, a), point(conn, b)]
    vertices = []
    for c in coords:
        row = conn.execute(
            (
                "SELECT vertex_id FROM source_map.vertex "
                "WHERE geom=ST_SetSRID(ST_Point(%s,%s),4326)"
            ),
            c,
        ).fetchone()
        if row:
            vertices.append(row[0])
        else:
            vertices.append(
                conn.execute(
                    (
                        "INSERT INTO "
                        "source_map.vertex(geom,component_id,run_id) "
                        "VALUES(ST_SetSRID(ST_Point(%s,%s),4326),1,%s"
                        ") RETURNING vertex_id"
                    ),
                    (*c, run),
                ).fetchone()[0]
            )
    geometry = {"type": "LineString", "coordinates": coords}
    tags = {
        "highway": "track",
        "surface": "gravel",
        "foot": "yes",
        "bicycle": "yes",
        "sac_scale": grade,
        "mtb:scale": "0",
    }
    tags.update(extra_tags or {})
    way = 900000 + index
    conn.execute(
        (
            "INSERT INTO staging.osm_way "
            "VALUES(%s,%s,ST_SetSRID(ST_GeomFromGeoJSON(%"
            "s),4326),ARRAY['fixture'],true,true,NULL,%s)"
        ),
        (way, Jsonb(tags), Jsonb(geometry), run),
    )
    length = conn.execute(
        "SELECT ST_Length(ST_Transform(ST_SetSRID(ST_GeomFromGeoJSON(%s),4326),32632))",
        (Jsonb(geometry),),
    ).fetchone()[0]
    edge = conn.execute(
        (
            "INSERT INTO "
            "source_map.edge(way_id,piece_index,source,ta"
            "rget,geom,length_m,tags,routable_foot,routab"
            "le_bike,regions,run_id) "
            "VALUES(%s,0,%s,%s,ST_SetSRID(ST_GeomFromGeoJ"
            "SON(%s),4326),%s,%s,true,true,ARRAY['fixture"
            "'],%s) RETURNING edge_id"
        ),
        (way, *vertices, Jsonb(geometry), length, Jsonb(tags), run),
    ).fetchone()[0]
    fingerprint = content_hash([geometry, tags])
    metrics = {
        "ascent_m": max(0, rise),
        "descent_m": max(0, -rise),
        "profile_complete": True,
        "forest_share": 0.8,
        "meadow_share": 0.2,
        "official_trails": (
            [
                {
                    "id": "fixture-rel-534",
                    "ref": "534",
                    "name": "Fictional official trail",
                }
            ]
            if grade == "mountain_hiking"
            else []
        ),
    }
    samples = {
        "distance_m": [0, length / 2, length],
        "elevation_m": [100, 100 + rise / 2, 100 + rise],
        "bike_samples": [
            {"length_m": length, "gradient": rise / length, "surface": "gravel"}
        ],
    }
    conn.execute(
        "INSERT INTO catalogue.edge_annotation VALUES('parco_dei_colli',%s,%s,%s,%s)",
        (edge, fingerprint, Jsonb(metrics), Jsonb(samples)),
    )
    conn.execute(
        "INSERT INTO catalogue.segment_evidence VALUES('parco_dei_colli',%s,%s,%s,%s)",
        (
            fingerprint,
            Jsonb({"exposed": False, "park_cycling_rules_verified": True}),
            REVIEWER,
            WHEN,
        ),
    )
    return edge, vertices, coords


def add_poi(conn, pid, kind, xy, run):
    coords = point(conn, xy)
    tags = (
        {"natural": "peak"}
        if kind == "peak"
        else (
            {"leisure": "playground"}
            if kind == "playground"
            else {"amenity": "restaurant", "opening_hours": "Mo-Fr 12:00-14:00"}
        )
    )
    conn.execute(
        (
            "INSERT INTO staging.osm_poi "
            "VALUES('n',%s,%s,%s,NULL,%s,ST_SetSRID(ST_Po"
            "int(%s,%s),4326),ARRAY['fixture'],%s)"
        ),
        (pid, kind, "Fictional " + kind, Jsonb(tags), *coords, run),
    )


def decision(row, assessment):
    return {
        "assessment_id": assessment["assessment_id"],
        "assessment_hash": assessment["body"]["assessment_hash"],
        "content_hash": row["content_hash"],
        "decision": "approved",
        "note": REVIEWER,
    }


def exercise_countryside_context(conn, registry, run):
    from catalogue.countryside import current, prepare

    source = {
        "id": "fictional-context",
        "adoption": "adopted",
        "licence": "SYNTHETIC TEST INPUT ONLY",
        "sha256": "0" * 64,
    }
    conn.execute("UPDATE catalogue.territory SET sources=%s", (Jsonb([source]),))
    for feature, kind in [("park", "landcover"), ("overlapping-forest", "forest")]:
        conn.execute(
            """INSERT INTO staging.catalogue_layer
          VALUES('parco_dei_colli','fictional-context',%s,%s,
          ST_Transform(ST_MakeEnvelope(510000,5050000,540000,5080000,32632),4326),%s,%s)""",
            (feature, kind, Jsonb({"class": "1411 - Fictional park"}), run),
        )
    probes = []
    for index, (y, highway, extra) in enumerate(
        [
            (5070000, "residential", {}),
            (5070006, "footway", {}),
            (5071000, "footway", {}),
            (5072000, "cycleway", {}),
            (5070000, "footway", {"layer": "1", "bridge": "yes"}),
            (5073000, "service", {"motor_vehicle": "no"}),
            (5074000, "service", {}),
        ]
    ):
        edge, _, _ = add_edge(
            conn,
            (532000, y),
            (532500, y),
            0,
            "hiking",
            100 + index,
            run,
            {"highway": highway, "surface": "asphalt", **extra},
        )
        probes.append(edge)
    body = prepare(conn, registry)
    assert prepare(conn, registry) == body
    assert current(conn, registry)["context_id"] == body["context_id"]
    values = conn.execute(
        """SELECT edge_id,green_m/length_m,street_m/length_m,unknown_m
          FROM catalogue.edge_context WHERE context_id=%s
          AND edge_id=ANY(%s::bigint[]) ORDER BY edge_id""",
        (body["context_id"], probes),
    ).fetchall()
    assert len(values) == 7
    for index, (_edge, green, street, unknown) in enumerate(values):
        assert unknown < 0.01
        if index in (0, 1, 6):
            assert street > 0.99 and green < 0.01, values
        else:
            assert green > 0.99 and street < 0.01, values
        assert green <= 1 and street <= 1


def exercise(conn, registry, run):
    conn.execute(
        (
            "INSERT INTO "
            "catalogue.territory(territory_id,name,geom,b"
            "uffer_m,network_hash,report,run_id) "
            "VALUES('parco_dei_colli','FICTIONAL "
            "TEST',ST_Multi(ST_Transform(ST_MakeEnvelope("
            "510000,5050000,540000,5080000,32632),4326)),"
            "2000,%s,%s,%s)"
        ),
        ("fictional-network-" + run, Jsonb({"totals": {}, "km_by_category": {}}), run),
    )
    paths = {}
    starts = {
        "review_status": "approved",
        "reviewer": REVIEWER,
        "reviewed_at": WHEN,
        "start_points": [],
    }
    recipes = [
        (
            "family_1h",
            [(520000, 5060000), (521000, 5060000)],
            5,
            "hiking",
            "out_and_back",
        ),
        (
            "bike_1h",
            [
                (520000, 5063000),
                (523500, 5063000),
                (523500, 5066500),
                (520000, 5066500),
                (520000, 5063000),
            ],
            0,
            "hiking",
            "loop",
        ),
        (
            "summit_2h",
            [(526000, 5060000), (528500, 5060000)],
            200,
            "mountain_hiking",
            "out_and_back",
        ),
        (
            "nature_to_restaurant",
            [(526000, 5063000), (528500, 5063000)],
            0,
            "hiking",
            "one_way",
        ),
    ]
    index = 0
    for character, points, rise, grade, shape in recipes:
        sequence = []
        for a, b in zip(points[:-1], points[1:], strict=True):
            edge, vertices, coords = add_edge(conn, a, b, rise, grade, index, run)
            index += 1
            sequence.append((edge, True))
            if len(sequence) == 1:
                start = {
                    "id": "fictional_" + character,
                    "name": "Fictional " + character,
                    "network_vertex": vertices[0],
                    "coordinates": coords[0],
                    "review_status": "approved",
                    "reviewed_network_hash": "fictional-network-" + run,
                    "access_modes": ["walk"],
                    "municipality_id": "fixture_town",
                    "municipality_name": "Fictional town",
                }
        if shape == "out_and_back":
            sequence += [(e, not f) for e, f in reversed(sequence)]
        paths[character] = (start, sequence, shape)
        starts["start_points"].append(start)
    exercise_countryside_context(conn, registry, run)
    add_poi(conn, 7000, "playground", (521000, 5060000), run)
    add_poi(conn, 7001, "peak", (528500, 5060000), run)
    add_poi(conn, 7002, "restaurant", (528500, 5063000), run)
    # An OSM relation and independent reviewed trail annotation both describe
    # the same summit ground; out-and-back traversal must not double its share.
    summit_edge = paths["summit_2h"][1][0][0]
    conn.execute(
        "INSERT INTO staging.osm_relation VALUES(7003,%s,'[]',ARRAY['fixture'],%s)",
        (Jsonb({"ref": "533", "name": "Fictional OSM trail"}), run),
    )
    conn.execute(
        "INSERT INTO source_map.edge_route VALUES(%s,7003,0,0,'',%s)",
        (summit_edge, run),
    )
    starts["reviewed_content_hash"] = reviewed_hash(starts)
    candidates = []
    for char, (start, sequence, shape) in paths.items():
        target = (
            waypoints(
                conn,
                (
                    "family_highlights"
                    if char == "family_1h"
                    else "peak" if char == "summit_2h" else "venue"
                ),
            )[0]
            if char != "bike_1h"
            else None
        )
        row = build_candidate(
            conn,
            start,
            char,
            registry["characters"][char],
            registry,
            sequence,
            shape,
            target,
        )
        assessment = assess_character(row["facts"], char, registry)
        assert assessment["result"] == "compatible", (
            char,
            [
                (r["field"], r["measured"], r["limit"], r["status"])
                for r in assessment["rules"]
                if r["status"] not in ("pass", "not_applicable")
            ],
        )
        candidates.append(row)
    from catalogue.family_search import candidates as family_candidates

    produced = list(
        family_candidates(
            conn,
            paths["family_1h"][0],
            "family_1h",
            registry["characters"]["family_1h"],
            registry,
        )
    )
    fallback = [r for r in produced if r["document"]["shape"] == "out_and_back"]
    assert fallback and fallback[0]["document"]["catalogue"]["loop_search"]["bounded"]
    assert fallback[0]["facts"]["nature_share_lower"] > 0.99
    assert persist(conn, candidates, run) == {"unchanged": 0, "needs_review": 4}
    decisions = []
    for row in latest(conn):
        a = next(
            a
            for a in current_assessments(conn, row["route_id"], row["version"])
            if a["character_id"] == row["character_id"]
        )
        decisions.append(decision(row, a))
    assert (
        review(
            conn,
            {"reviewer": REVIEWER, "reviewed_at": WHEN, "decisions": decisions},
            registry,
        )
        == 4
    )
    assert persist(conn, candidates, run) == {"unchanged": 4, "needs_review": 0}
    assert all(r["status"] == "approved" for r in latest(conn))
    feasibility = report(conn, registry, starts)
    approve(
        conn,
        feasibility,
        {
            "reviewer": REVIEWER,
            "reviewed_at": WHEN,
            "decision": "approved",
            "content_hash": feasibility["content_hash"],
        },
        "feasibility",
    )
    for _ in range(3):
        saved_feasibility = report(conn, registry, starts)
        assert saved_feasibility["content_hash"] == feasibility["content_hash"]
        assert saved_feasibility["review_status"] == "approved"
        assert saved_feasibility["approval"]["reviewer"] == REVIEWER
    outings = []
    for row in latest(conn):
        char = row["character_id"]
        for index in range(3):
            outings.append(
                {
                    "outing_id": char + str(index),
                    "character_id": char,
                    "route_id": row["route_id"],
                    "version": row["version"],
                    "route_content_hash": row["content_hash"],
                    "observed_moving_minutes": estimated_minutes(
                        row["facts"], registry["characters"][char], registry
                    ),
                    "measured_at": WHEN,
                    "reviewer": REVIEWER,
                    "measurement_source": REVIEWER,
                    "time_model_version": registry["time_model_version"],
                }
            )
    book = {
        "registry_hash": content_hash(registry),
        "elevation_method_version": registry["elevation_method_version"],
        "outings": outings,
    }
    calibration = validate(
        measured_book(conn, book, registry), registry, recomputed=True
    )
    approve(
        conn,
        calibration,
        {
            "reviewer": REVIEWER,
            "reviewed_at": WHEN,
            "decision": "approved",
            "content_hash": calibration["content_hash"],
        },
        "calibration",
    )
    release = make_release(conn, registry, starts, [])
    assert make_release(conn, registry, starts, []) == release
    records = [
        r[0]
        for r in conn.execute(
            (
                "SELECT body FROM catalogue.release_record "
                "WHERE release_id=%s ORDER BY route_id"
            ),
            (release,),
        ).fetchall()
    ]
    assert len(records) == 4
    assert conn.execute("SELECT count(*) FROM catalogue.route_leg").fetchone()[0] == 5
    restaurant = next(r for r in records if r["created_for"] == "nature_to_restaurant")
    assert [leg["role"] for leg in restaurant["legs"]] == ["outbound", "return"]
    assert restaurant["legs"][0]["ends_at"]["access_id"]
    peak = next(r for r in records if r["created_for"] == "summit_2h")
    assert {t["ref"] for t in peak["trails"]} == {"533", "534"}
    assert all(abs(t["shared_m"] - 2500) < 1 for t in peak["trails"]), peak["trails"]
    # New evidence changes the version but never the physical route identity.
    family = next(r for r in candidates if r["character_id"] == "family_1h")
    old = next(r for r in latest(conn) if r["route_id"] == family["route_id"])
    old_a = next(
        a
        for a in current_assessments(conn, old["route_id"], 1)
        if a["character_id"] == "family_1h"
    )
    fingerprint = family["segments"][0]["segment_hash"]
    conn.execute(
        (
            "UPDATE catalogue.segment_evidence SET "
            "assessment=assessment||%s WHERE "
            "segment_hash=%s"
        ),
        (Jsonb({"exposed": True}), fingerprint),
    )
    start, sequence, shape = paths["family_1h"]
    changed = build_candidate(
        conn,
        start,
        "family_1h",
        registry["characters"]["family_1h"],
        registry,
        sequence,
        shape,
        None,
    )
    assert changed["route_id"] == family["route_id"] and candidate_hash(
        changed
    ) != candidate_hash(family)
    persist(conn, [changed], run, complete_build=False)
    assert (
        conn.execute(
            (
                "SELECT status FROM catalogue.route_version "
                "WHERE route_id=%s AND version=1"
            ),
            (old["route_id"],),
        ).fetchone()[0]
        == "withdrawn"
    )
    assert not current_assessments(conn, old["route_id"], 1)
    try:
        review(
            conn,
            {
                "reviewer": REVIEWER,
                "reviewed_at": WHEN,
                "decisions": [decision(old, old_a)],
            },
            registry,
        )
    except ValueError as exc:
        assert "stale" in str(exc)
    else:
        raise AssertionError("stale approval accepted")
    new = next(r for r in latest(conn) if r["route_id"] == old["route_id"])
    new_a = next(
        a
        for a in current_assessments(conn, old["route_id"], 2)
        if a["character_id"] == "family_1h"
    )
    assert new_a["result"] == "incompatible"
    try:
        review(
            conn,
            {
                "reviewer": REVIEWER,
                "reviewed_at": WHEN,
                "decisions": [decision(new, new_a)],
            },
            registry,
        )
    except ValueError as exc:
        assert "hard failure" in str(exc)
    else:
        raise AssertionError("hard violation approved")
    assert (
        conn.execute(
            "SELECT count(*) FROM catalogue.route_version WHERE status='approved'"
        ).fetchone()[0]
        == 3
    )
    # A scoring/configuration version cannot silently resurrect a rejected itinerary.
    rejected = {
        **decision(new, new_a),
        "decision": "rejected",
        "note": "Fictional rejection retained across versions",
    }
    review(
        conn,
        {"reviewer": REVIEWER, "reviewed_at": WHEN, "decisions": [rejected]},
        registry,
    )
    prior_events = conn.execute(
        "SELECT count(*) FROM catalogue.character_review"
    ).fetchone()[0]
    revised = {**changed, "facts": {**changed["facts"], "fixture_revision": 2}}
    persist(conn, [revised], run, complete_build=False)
    latest_family = next(r for r in latest(conn) if r["route_id"] == old["route_id"])
    family_a = next(
        a
        for a in current_assessments(conn, old["route_id"], latest_family["version"])
        if a["character_id"] == "family_1h"
    )
    assert family_a["review_status"] == "rejected"
    assert (
        conn.execute("SELECT count(*) FROM catalogue.character_review").fetchone()[0]
        == prior_events
    )
    exercise_admin(conn, registry, starts)
    return {
        "preset_save_and_reassessment": True,
        "feasibility_approval_persists": True,
        "fictional_candidates": 4,
        "release_records": 4,
        "measured_legs": 5,
        "trail_unique_ground": True,
        "unchanged_approval_preserved": True,
        "stale_review_rejected": True,
        "hard_failure_blocked": True,
        "countryside_unions_and_paving": True,
        "family_loop_fallback_executed": True,
        "rejection_survives_new_version": True,
    }


def exercise_admin(conn, registry, starts):
    """Exercise the HTTP write path on the same owned fictional database."""
    from contextlib import contextmanager
    from tempfile import TemporaryDirectory
    from unittest.mock import patch

    import yaml
    from catalogue.admin import create_app
    from fastapi.testclient import TestClient

    @contextmanager
    def administrative_connection():
        with conn.transaction():
            yield conn

    with TemporaryDirectory(prefix="vaivia-admin-fixture-") as folder:
        data = Path(folder)
        (data / "characters.yaml").write_text(
            yaml.safe_dump(registry, sort_keys=False), encoding="utf-8"
        )
        (data / "start_points.yaml").write_text(
            yaml.safe_dump(starts, sort_keys=False), encoding="utf-8"
        )
        unchanged = {
            r[0]
            for r in conn.execute(
                "SELECT route_id FROM catalogue.route_version WHERE status='approved'"
            ).fetchall()
        }
        with (
            patch("catalogue.maintenance.DATA", data),
            TestClient(
                create_app(
                    administrative_connection,
                    token="fictional-admin-token",
                    data_dir=data,
                ),
                base_url="http://127.0.0.1",
            ) as client,
        ):
            headers = {"X-Catalogue-Admin-Token": "fictional-admin-token"}
            baseline = latest(conn)
            first = client.get("/api/candidates", params={"limit": 2}).json()
            second = client.get(
                "/api/candidates", params={"limit": 2, "offset": 2}
            ).json()
            assert len(first["candidates"]) == len(second["candidates"]) == 2
            assert first["has_more"] and first["next_offset"] == 2
            assert not second["has_more"] and second["next_offset"] is None
            assert [
                r["route_id"] for r in first["candidates"] + second["candidates"]
            ] == [r["route_id"] for r in baseline]
            selected = baseline[0]
            aa = current_assessments(conn, selected["route_id"], selected["version"])[0]
            filtered = client.get(
                "/api/candidates",
                params={
                    "start": selected["start_id"],
                    "character": aa["character_id"],
                    "queue": aa["result"],
                },
            ).json()
            assert [r["route_id"] for r in filtered["candidates"]] == [
                selected["route_id"]
            ]
            assert not filtered["has_more"]
            rejected_family = next(
                r for r in baseline if r["character_id"] == "family_1h"
            )
            rejected_page = client.get(
                "/api/candidates",
                params={
                    "start": rejected_family["start_id"],
                    "character": "family_1h",
                    "queue": "rejected",
                },
            ).json()
            assert len(rejected_page["candidates"]) == 1
            assert any(
                a.get("review_notes")
                for a in rejected_page["candidates"][0]["assessments"]
            )
            pending = client.get(
                "/api/candidates",
                params={
                    "start": rejected_family["start_id"],
                    "character": "family_1h",
                    "queue": "incompatible",
                },
            ).json()
            assert pending["candidates"] == []
            coverage = client.get("/api/coverage").json()
            for cell in coverage["cells"]:
                relevant = [
                    a
                    for r in baseline
                    if r["start_id"] == cell["start_id"]
                    for a in current_assessments(conn, r["route_id"], r["version"])
                    if a["character_id"] == cell["character_id"]
                ]
                assert cell["candidates"] == len(relevant)
                assert cell["approved"] == sum(
                    a["result"] == "compatible" and a["review_status"] == "approved"
                    for a in relevant
                )
            current = client.get("/api/presets").json()
            changes = [
                {
                    "path": ["characters", "family_1h", "duration_minutes", 1],
                    "value": registry["characters"]["family_1h"]["duration_minutes"][1]
                    + 5,
                }
            ]
            payload = {"content_hash": current["content_hash"], "changes": changes}
            inspected = client.post(
                "/api/presets/preview", headers=headers, json=payload
            )
            assert inspected.status_code == 200, inspected.text
            result = client.post(
                "/api/presets",
                headers=headers,
                json={
                    **payload,
                    "preview_hash": inspected.json()["content_hash"],
                    "reviewer": REVIEWER,
                    "reviewed_at": WHEN,
                    "note": "Fictional HTTP integration only",
                },
            )
            assert result.status_code == 200, result.text
            assert result.json()["saved"] and not result.json()["published"]
            fresh = client.get("/api/feasibility").json()
            assert fresh["review_status"] == "needs_review"
            approved_report = client.post(
                "/api/feasibility-decisions",
                headers=headers,
                json={
                    "content_hash": fresh["content_hash"],
                    "decision": "approved",
                    "reviewer": REVIEWER,
                    "reviewed_at": WHEN,
                },
            )
            assert approved_report.status_code == 200, approved_report.text
            assert approved_report.json()["reviewer"] == REVIEWER
            reloaded = client.get("/api/feasibility").json()
            assert reloaded["content_hash"] == fresh["content_hash"]
            assert reloaded["review_status"] == "approved"
            jobs = client.get("/api/reassessment-jobs").json()["jobs"]
            assert jobs and all(
                j.get("status") != "needs_change" for j in jobs.values()
            ), jobs
        approved = {
            r[0]
            for r in conn.execute(
                "SELECT route_id FROM catalogue.route_version WHERE status='approved'"
            ).fetchall()
        }
        assert approved == unchanged, "An unrelated character approval changed"


def main():
    load_local_environment()
    parsed = urlparse(os.environ["PARCO_DATABASE_URL"])
    run = uuid.uuid4().hex[:12]
    database = "vaivia_parco_publication_test_" + run
    admin_url = urlunparse(parsed._replace(path="/postgres"))
    test_url = urlunparse(parsed._replace(path="/" + database))
    created = False
    registry = load_registry(ROOT / "data/parco_dei_colli/characters.yaml")
    try:
        with psycopg.connect(admin_url, autocommit=True) as admin:
            admin.execute(
                sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database))
            )
            created = True
        with psycopg.connect(test_url) as conn:
            from migrate import chain_views, drop_views_statement

            texts = [
                p.read_text(encoding="utf-8")
                for p in sorted((ROOT / "pipeline/sql/v2").glob("*.sql"))
            ]
            drop = drop_views_statement(chain_views(texts))
            if drop:
                conn.execute(drop)
            for text in texts:
                conn.execute(text)
            result = exercise(conn, registry, run)
        print(
            json.dumps(
                {
                    "passed": True,
                    "scope": "owned disposable database; fictional evidence only",
                    **result,
                }
            )
        )
    finally:
        if created:
            if (
                not database.startswith("vaivia_parco_publication_test_")
                or database != "vaivia_parco_publication_test_" + run
            ):
                raise ValueError("refusing unowned database cleanup")
            with psycopg.connect(admin_url, autocommit=True) as admin:
                admin.execute(
                    sql.SQL("DROP DATABASE {} WITH (FORCE)").format(
                        sql.Identifier(database)
                    )
                )


if __name__ == "__main__":
    main()
