"""Prepare or remove an isolated fictional database for query-builder evaluation.

Uses only .env.parco, never the real route tables. Optionally build a pinned
read-only graph with S0/S5 proof. Fixture proofs cannot activate the application.
Run with pipeline's integration dependencies. No paid model calls.
"""

from __future__ import annotations

import argparse
import json
import math
import secrets
import subprocess
import sys
import uuid
from copy import deepcopy
from pathlib import Path
from urllib.parse import quote, urlparse, urlunparse

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.append(str(ROOT / "pipeline"))
from vaivia_routes.catalogue import (  # noqa: E402
    configuration_hash,
    content_hash,
    estimated_minutes,
    load_registry,
)  # noqa: E402
from vaivia_routes.catalogue_projection import public_payload  # noqa: E402

from evals.fixtures import build_fixture  # noqa: E402


def isolated_admin():
    values = {}
    for line in (ROOT / ".env.parco").read_text(encoding="utf-8-sig").splitlines():
        if line.startswith("PARCO_") and "=" in line:
            k, v = line.split("=", 1)
            values[k] = v.strip().strip('"').strip("'")
    p = urlparse(values["PARCO_DATABASE_URL"])
    if (
        p.hostname not in ("localhost", "127.0.0.1")
        or p.port != 55433
        or p.path != "/vaivia_parco"
    ):
        raise ValueError("isolated local Parco target required")
    return p, urlunparse(p._replace(path="/postgres"))


def document(record, facts, registry, index):
    config = registry["characters"][record["created_for"]]
    start = [9.55 + index * 0.015, 45.7]

    def leg_doc(leg, origin, shape):
        distance = leg["distance_m"]
        up = leg["ascent_m"]
        down = leg["descent_m"]
        east = distance / 111320 / math.cos(math.radians(origin[1]))
        if shape == "loop":
            side = east / 4
            coords = [
                origin,
                [origin[0] + side, origin[1]],
                [origin[0] + side, origin[1] + distance / 4 / 111320],
                [origin[0], origin[1] + distance / 4 / 111320],
                origin,
            ]
        elif shape == "out_and_back":
            coords = [origin, [origin[0] + east / 2, origin[1]], origin]
        else:
            coords = [origin, [origin[0] + east, origin[1]]]
        profile = {"distance_m": [0, distance], "elevation_m": [100, 100 + up - down]}
        if up and down:
            profile = {
                "distance_m": [0, distance * up / (up + down), distance],
                "elevation_m": [100, 100 + up, 100 + up - down],
            }
        surface = {
            {
                "paved_generic": "paved",
                "paved_other": "paving_stones",
                "untagged": "unknown",
                "natural": "ground",
            }.get(k, k): v
            / distance
            for k, v in leg["surface"].items()
        }
        grade = leg.get("sac_max")
        from vaivia_routes.document import SAC_ORDER

        sac = SAC_ORDER[grade - 1] if grade else None
        return {
            "geometry": {"type": "LineString", "coordinates": coords},
            "profile": profile,
            "surface": surface,
            "measures": {k: leg[k] for k in ("distance_m", "ascent_m", "descent_m")},
            "difficulty": {
                "sac_max": sac,
                "sac_scale": sac,
                "graded_share": 0 if grade is None else 1,
                "distribution": {} if sac is None else {sac: 1},
            },
        }

    shape = "one_way" if record["shape"] == "outbound_return" else record["shape"]
    leg = leg_doc(record["legs"][0], start, shape)
    returns = []
    if shape == "one_way":
        back = leg_doc(record["legs"][1], leg["geometry"]["coordinates"][-1], "one_way")
        back["geometry"]["coordinates"] = [leg["geometry"]["coordinates"][-1], start]
        back.update(
            label="Fictional return",
            estimated_minutes=record["legs"][1]["est_min_adult"],
        )
        returns = [back]
    destination = None
    if record.get("target"):
        venue = next(p for p in build_fixture()["pois"] if p["id"] == record["target"])
        destination = {
            "id": venue["id"],
            "name": venue["name"],
            "kind": "restaurant" if "FoodVenue" in venue["types"] else "peak",
            "tags": (
                {"opening_hours": venue["opening_hours_text"]}
                if venue.get("opening_hours_text")
                else {}
            ),
        }
    return {
        "schema_version": "3.1",
        "id": record["route_id"],
        "kind": "catalogue",
        "shape": shape,
        "direction": None,
        "identity": {
            "name": "Fictional " + record["route_id"],
            "activity": config["activity"],
        },
        "geometry": leg["geometry"],
        "profile": leg["profile"],
        "measures": leg["measures"],
        "difficulty": leg["difficulty"],
        "surface": {
            "distribution": facts["surface"],
            "dominant": max(facts["surface"], key=facts["surface"].get),
        },
        "places": [],
        "quality": {
            "warnings": ["Fictional evaluation fixture, not a route to follow"]
        },
        "provenance": {
            "sources": [
                {
                    "name": "Synthetic fixture only",
                    "attribution": "Fictional evaluation data",
                }
            ]
        },
        "catalogue": {
            "character": record["created_for"],
            "config_hash": configuration_hash(config, registry),
            "estimated_minutes": estimated_minutes(facts, config, registry),
            "duration_basis": config["duration_basis"],
            "start_name": record["start"]["name"],
            "start_id": record["start"]["id"],
            "start_coordinates": start,
            "destination": destination,
            "return_options": returns,
        },
    }


def create(args):
    p, admin_url = isolated_admin()
    run = uuid.uuid4().hex[:12]
    database = "vaivia_parco_eval_" + run
    role = "vaivia_eval_reader_" + run
    test_url = urlunparse(p._replace(path="/" + database))
    password = secrets.token_urlsafe(24)
    folder = ROOT / "data/parco_dei_colli/generated/evals/snapshots" / run
    folder.mkdir(parents=True)
    created = role_created = False
    try:
        with psycopg.connect(admin_url, autocommit=True) as admin:
            admin.execute(
                sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database))
            )
            created = True
            admin.execute(
                sql.SQL(
                    "CREATE ROLE {} LOGIN PASSWORD {} NOSUPERUSER "
                    "NOCREATEDB NOCREATEROLE NOINHERIT "
                    "NOBYPASSRLS"
                ).format(sql.Identifier(role), sql.Literal(password))
            )
            role_created = True
        fixture = build_fixture()
        registry = load_registry(ROOT / "data/parco_dei_colli/characters.yaml")
        starts = {
            "start_points": list(
                {r["start"]["id"]: r["start"] for r in fixture["records"]}.values()
            )
        }
        with psycopg.connect(test_url) as conn:
            # In this new empty database there are no dependent historical views.
            for path in sorted((ROOT / "pipeline/sql/v2").glob("*.sql")):
                conn.execute(path.read_text(encoding="utf-8"))
            conn.execute(
                (
                    "INSERT INTO "
                    "catalogue.territory(territory_id,name,starts"
                    ",run_id) VALUES('parco_dei_colli','FICTIONAL "
                    "EVALUATION ONLY',%s,%s)"
                ),
                (Jsonb(starts), run),
            )
            conn.execute(
                (
                    "INSERT INTO "
                    "catalogue.release(release_id,territory_id,re"
                    "gistry,starts,sources) "
                    "VALUES(%s,'parco_dei_colli',%s,%s,'[]')"
                ),
                (fixture["release"]["release_id"], Jsonb(registry), Jsonb(starts)),
            )
            conn.execute(
                "INSERT INTO catalogue.active_release VALUES('parco_dei_colli',%s)",
                (fixture["release"]["release_id"],),
            )
            for index, r in enumerate(fixture["records"]):
                facts = fixture["private_facts"][r["route_id"]]
                doc = document(r, facts, registry, index)
                digest = content_hash({"facts": facts, "document": doc})
                r["content_hash"] = digest
                conn.execute(
                    (
                        "INSERT INTO catalogue.validated_route "
                        "VALUES(%s,'parco_dei_colli',%s,%s,%s)"
                    ),
                    (
                        r["route_id"],
                        r["start"]["id"],
                        r["created_for"],
                        "fictional-geometry",
                    ),
                )
                conn.execute(
                    (
                        "INSERT INTO "
                        "catalogue.route_version(route_id,version,con"
                        "tent_hash,status,facts,document,ground,check"
                        "s,score,geom,run_id) "
                        "VALUES(%s,1,%s,%s,%s,%s,'{}','[]',0,ST_SetSR"
                        "ID(ST_GeomFromGeoJSON(%s),4326),%s)"
                    ),
                    (
                        r["route_id"],
                        digest,
                        "withdrawn" if r["revoked"] else "approved",
                        Jsonb(facts),
                        Jsonb(doc),
                        Jsonb(doc["geometry"]),
                        run,
                    ),
                )
                conn.execute(
                    "INSERT INTO catalogue.release_route VALUES(%s,%s,1)",
                    (r["release_id"], r["route_id"]),
                )
                conn.execute(
                    "INSERT INTO catalogue.release_record VALUES(%s,%s,1,%s,%s)",
                    (r["release_id"], r["route_id"], Jsonb(r), content_hash(r)),
                )
                for char, a in r["assessments"].items():
                    conn.execute(
                        (
                            "INSERT INTO "
                            "catalogue.route_assessment(assessment_id,rou"
                            "te_id,version,character_id,character_version"
                            ",time_model_version,facts_hash,evidence_hash"
                            ",result,review_status,body) "
                            "VALUES(%s,%s,1,%s,%s,%s,%s,%s,%s,%s,%s)"
                        ),
                        (
                            r["route_id"] + char,
                            r["route_id"],
                            char,
                            a["character_version"],
                            a["time_model_version"],
                            a["facts_hash"],
                            a["evidence_hash"],
                            a["result"],
                            a["review_status"],
                            Jsonb(a),
                        ),
                    )
                conn.execute(
                    (
                        "INSERT INTO "
                        "catalogue.route_operational_status "
                        "VALUES(%s,%s,'FICTIONAL',now(),'Synthetic "
                        "operator status')"
                    ),
                    (r["route_id"], r["availability"]),
                )
            for r in fixture["records"]:
                for other, share in r["overlaps"].items():
                    if r["route_id"] < other:
                        conn.execute(
                            "INSERT INTO catalogue.route_overlap VALUES(%s,%s,%s,%s)",
                            (r["release_id"], r["route_id"], other, share),
                        )
            conn.execute(sql.SQL("REVOKE CREATE ON SCHEMA public FROM PUBLIC"))
            conn.execute(
                sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
                    sql.Identifier(database), sql.Identifier(role)
                )
            )
            conn.execute(
                sql.SQL("GRANT USAGE ON SCHEMA serving TO {}").format(
                    sql.Identifier(role)
                )
            )
            conn.execute(
                sql.SQL("GRANT SELECT ON serving.route_fit TO {}").format(
                    sql.Identifier(role)
                )
            )
        with psycopg.connect(test_url) as conn:
            dump = {
                "registry": registry,
                "starts": starts,
                "fictional_only": True,
                "route_versions": [
                    r[0]
                    for r in conn.execute(
                        "SELECT "
                        "jsonb_build_object('route_id',route_id,'vers"
                        "ion',version,'content_hash',content_hash,'st"
                        "atus',status,'facts',facts,'document',docume"
                        "nt) FROM catalogue.route_version ORDER BY "
                        "route_id"
                    ).fetchall()
                ],
            }
        (folder / "postgis-dump.json").write_text(json.dumps(dump), encoding="utf-8")
        approved = []
        for raw in fixture["records"]:
            r = deepcopy(raw)
            r["assessments"] = {
                k: a
                for k, a in r["assessments"].items()
                if a["review_status"] == "approved"
                and a["result"] == "compatible"
                and all(x["status"] in ("pass", "not_applicable") for x in a["rules"])
            }
            if (
                r["publication_approved"]
                and not r["revoked"]
                and r["start"]["review_status"] == "approved"
                and r["assessments"]
            ):
                approved.append(r)
        fixture["release"]["overlap_complete"] = True
        payload = public_payload(
            approved,
            fixture["release"],
            fixture["pois"],
            fixture["accesses"],
            fixture["characters"],
        )
        serving = {
            "projection": payload,
            "projection_hash": content_hash(payload),
            "fixture_only": True,
        }
        (folder / "projection.json").write_text(json.dumps(serving), encoding="utf-8")
        (folder / "fit-table.json").write_text(
            json.dumps(fixture["records"]), encoding="utf-8"
        )
        (folder / "embedding-index.json").write_text(
            json.dumps(
                {
                    "status": "unavailable",
                    "model": "text-embedding-3-small",
                    "dimensions": 1536,
                }
            ),
            encoding="utf-8",
        )
        authority = (
            quote(role, safe="")
            + ":"
            + quote(password, safe="")
            + "@"
            + p.hostname
            + ":"
            + str(p.port)
        )
        fit_url = urlunparse(p._replace(netloc=authority, path="/" + database))
        (folder / "credentials.local.json").write_text(
            json.dumps(
                {"PARCO_EVAL_GEOMETRY_URL": test_url, "PARCO_EVAL_FIT_URL": fit_url}
            ),
            encoding="utf-8",
        )
        runtime = {
            "scope": "fixture-evaluation-only",
            "parser_url": args.parser,
            "owned_database": database,
            "owned_role": role,
            "run": run,
            "snapshot_variant": args.variant,
            "geometry_database_env": "PARCO_EVAL_GEOMETRY_URL",
            "fit_database_env": "PARCO_EVAL_FIT_URL",
            "credential_file": "credentials.local.json",
        }
        if args.build_serving:
            completed = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "backend/scripts/check_catalogue_isolation.py"),
                    "--manifest",
                    str(folder / "projection.json"),
                    "--keep-fixture-runtime",
                    "--variant",
                    args.variant,
                    "--parser",
                    args.parser,
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            print(completed.stdout, end="", flush=True)
            result = json.loads(completed.stdout.splitlines()[-1])
            if result.get("release_id") != fixture["release"][
                "release_id"
            ] or not result.get("passed"):
                raise ValueError("fixture serving verification failed")
            runtime["readiness_path"] = result["readiness_path"]
        (folder / "runtime.local.json").write_text(
            json.dumps(runtime, indent=2), encoding="utf-8"
        )
        print(
            json.dumps(
                {
                    "scope": "fixture-evaluation-only",
                    "runtime": str(folder / "runtime.local.json"),
                    "route_rows": len(fixture["records"]),
                    "model_calls": 0,
                }
            )
        )
    except BaseException:
        with psycopg.connect(admin_url, autocommit=True) as admin:
            if created:
                admin.execute(
                    sql.SQL("DROP DATABASE {} WITH (FORCE)").format(
                        sql.Identifier(database)
                    )
                )
            if role_created:
                admin.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))
        raise


def cleanup(path):
    runtime = json.loads(path.read_text(encoding="utf-8"))
    run = runtime["run"]
    if (
        runtime.get("scope") != "fixture-evaluation-only"
        or runtime["owned_database"] != "vaivia_parco_eval_" + run
        or runtime["owned_role"] != "vaivia_eval_reader_" + run
    ):
        raise ValueError("refusing unowned evaluation cleanup")
    _, admin_url = isolated_admin()
    if runtime.get("readiness_path"):
        proof = json.loads(Path(runtime["readiness_path"]).read_text(encoding="utf-8"))[
            "body"
        ]
        for key in ("container", "executor"):
            name = proof[key]
            details = json.loads(
                subprocess.check_output(["docker", "inspect", name], text=True)
            )[0]
            if (
                details["Id"] != proof[key + "_id"]
                or details["Config"]["Labels"].get("vaivia.scope")
                != "disposable-isolation"
            ):
                raise ValueError("refusing unowned container cleanup")
            subprocess.run(
                ["docker", "rm", "-f", name], check=True, capture_output=True
            )
        for kind, name in (
            ("volume", proof["container"] + "-data"),
            ("network", proof["container"] + "-internal"),
        ):
            details = json.loads(
                subprocess.check_output(["docker", kind, "inspect", name], text=True)
            )[0]
            if details.get("Labels", {}).get("vaivia.scope") != "disposable-isolation":
                raise ValueError("refusing unowned resource cleanup")
            subprocess.run(
                ["docker", kind, "rm", name], check=True, capture_output=True
            )
    with psycopg.connect(admin_url, autocommit=True) as admin:
        admin.execute(
            sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(
                sql.Identifier(runtime["owned_database"])
            )
        )
        admin.execute(
            sql.SQL("DROP ROLE IF EXISTS {}").format(
                sql.Identifier(runtime["owned_role"])
            )
        )
    print("Removed owned fictional evaluation services; retained review artifacts.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--variant", choices=("clean", "canary"), default="clean")
    parser.add_argument("--build-serving", action="store_true")
    parser.add_argument("--parser", default="http://127.0.0.1:55499")
    parser.add_argument("--cleanup", type=Path)
    args = parser.parse_args()
    if args.cleanup:
        cleanup(args.cleanup)
    else:
        create(args)


if __name__ == "__main__":
    main()
