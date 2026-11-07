"""Build a verified local serving snapshot, then activate its exact release.

No production services are contacted. Real route/character/start/calibration
approvals are checked before creating any serving container or reader role.
"""

from __future__ import annotations

import argparse
import json
import secrets
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote, urlparse, urlunparse

from psycopg import sql
from vaivia_routes.catalogue import assess_character, content_hash

from catalogue.assessments import current_assessments
from catalogue.config import DATA, ROOT, connect, load_local_environment, read_yaml


def current(conn, release_id: str) -> dict:
    row = conn.execute(
        "SELECT m.body,m.content_hash,r.registry,r.starts FROM catalogue.release_manifest m JOIN catalogue.release r USING(release_id) WHERE m.release_id=%s",
        (release_id,),
    ).fetchone()
    if (
        row is None
        or content_hash(row[0]) != row[1]
        or release_id.startswith("fixture-")
    ):
        raise ValueError("reviewed real release required")
    manifest = row[0]
    registry = row[2]
    if content_hash(read_yaml(DATA / "start_points.yaml")) != content_hash(row[3]):
        raise ValueError("start access review changed")
    from catalogue.config import require_reviewed_starts
    from catalogue.feasibility import report, require_review

    require_reviewed_starts(row[3])
    require_review(conn, report(conn, registry, row[3]), "feasibility")
    if not conn.execute(
        "SELECT 1 FROM catalogue.design_review WHERE kind='calibration' AND body->>'registry_hash'=%s AND body->>'recomputed_from_versioned_facts'='true'",
        (content_hash(registry),),
    ).fetchone():
        raise ValueError("measured calibration review missing")
    if content_hash(read_yaml(DATA / "characters.yaml")) != manifest["registry_hash"]:
        raise ValueError("character settings changed")
    records = conn.execute(
        "SELECT rr.route_id,rr.version,rr.body,v.status,v.content_hash,v.facts FROM catalogue.release_record rr JOIN catalogue.route_version v USING(route_id,version) WHERE rr.release_id=%s",
        (release_id,),
    ).fetchall()
    if len(records) != manifest["route_count"]:
        raise ValueError("release is incomplete")
    for rid, version, body, status, digest, facts in records:
        if status != "approved" or digest != body["content_hash"]:
            raise ValueError("route version changed or was withdrawn")
        status_row = conn.execute(
            "SELECT availability FROM catalogue.route_operational_status WHERE route_id=%s",
            (rid,),
        ).fetchone()
        if body.get("availability", "unknown") != (
            status_row[0] if status_row else "unknown"
        ):
            raise ValueError("operator status changed; build a new release snapshot")
        for char, approved in body["assessments"].items():
            assessment = next(
                (
                    a
                    for a in current_assessments(conn, rid, version)
                    if a["character_id"] == char
                ),
                None,
            )
            recomputed = assess_character(facts, char, registry)
            if (
                not assessment
                or assessment["review_status"] != "approved"
                or recomputed["result"] != "compatible"
                or assessment["body"]["assessment_hash"] != approved["assessment_hash"]
                or recomputed["assessment_hash"] != approved["assessment_hash"]
            ):
                raise ValueError("character approval changed")
    return manifest


def build(release_id: str) -> None:
    with connect() as conn:
        manifest = current(conn, release_id)
    output = DATA / "generated" / "serving-input" / f"{release_id}.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(manifest, allow_nan=False), encoding="utf-8")
    command = [
        sys.executable,
        str(ROOT / "backend/scripts/check_catalogue_isolation.py"),
        "--manifest",
        str(output),
        "--keep",
    ]
    subprocess.run(command, check=True)
    print(
        "Snapshot verified. Activate only its printed readiness.json with --activate."
    )


def activate(release_id: str, path: Path) -> None:
    sys.path.insert(0, str(ROOT / "backend"))
    from catalogue_query.serving import proof

    body = proof(path)
    if body["release_id"] != release_id:
        raise ValueError("readiness belongs to another release")
    with connect() as conn:
        manifest = current(conn, release_id)
        if body["projection_hash"] != manifest["projection_hash"]:
            raise ValueError("serving snapshot differs from reviewed release")
        # Serialization prevents concurrent local release switches.
        conn.execute(
            "SELECT pg_advisory_xact_lock(hashtext('parco-catalogue-activation'))"
        )
        conn.execute(
            "INSERT INTO catalogue.active_release VALUES('parco_dei_colli',%s) ON CONFLICT(territory_id) DO UPDATE SET release_id=excluded.release_id",
            (release_id,),
        )
    print("Activated isolated local release " + release_id)


def fit_reader() -> None:
    role = "vaivia_parco_fit_reader"
    private = DATA / "generated" / "fit-reader.local.json"
    if private.exists():
        print("Fit-reader credentials already exist in the ignored local file.")
        return
    password = secrets.token_urlsafe(32)
    with connect() as conn:
        if conn.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (role,)).fetchone():
            raise ValueError(
                "reader role already exists without its local credential file; resolve explicitly"
            )
        conn.execute(
            sql.SQL(
                "CREATE ROLE {} LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS"
            ).format(sql.Identifier(role), sql.Literal(password))
        )
        conn.execute(
            sql.SQL("GRANT CONNECT ON DATABASE vaivia_parco TO {}").format(
                sql.Identifier(role)
            )
        )
        conn.execute(
            sql.SQL("GRANT USAGE ON SCHEMA serving TO {}").format(sql.Identifier(role))
        )
        conn.execute(
            sql.SQL("GRANT SELECT ON serving.route_fit TO {}").format(
                sql.Identifier(role)
            )
        )
    from catalogue.config import database_url

    p = urlparse(database_url())
    authority = (
        quote(role, safe="")
        + ":"
        + quote(password, safe="")
        + "@"
        + p.hostname
        + (":" + str(p.port) if p.port else "")
    )
    private.parent.mkdir(parents=True, exist_ok=True)
    private.write_text(
        json.dumps({"database_url": urlunparse(p._replace(netloc=authority))}),
        encoding="utf-8",
    )
    print("Created isolated fit-view reader; credentials saved only in " + str(private))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release")
    parser.add_argument("--build", action="store_true")
    parser.add_argument("--activate", type=Path)
    parser.add_argument("--fit-reader", action="store_true")
    args = parser.parse_args()
    load_local_environment()
    if args.fit_reader:
        fit_reader()
    elif not args.release:
        parser.error("--release required")
    elif args.activate:
        activate(args.release, args.activate)
    elif args.build:
        build(args.release)
    else:
        parser.error("choose --build, --activate or --fit-reader")


if __name__ == "__main__":
    main()
