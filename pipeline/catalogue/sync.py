"""Idempotent, isolated Neo4j HTTP transaction from a ready PostGIS release."""

from __future__ import annotations

import base64
import json
import os
import re
import urllib.request
from urllib.parse import urlparse

from catalogue.config import ROOT
from catalogue.store import TERRITORY, latest


def sync(conn, release_id: str) -> None:
    version = conn.execute(
        "SELECT registry->>'schema_version' FROM catalogue.release WHERE release_id=%s",
        (release_id,),
    ).fetchone()
    if version and version[0] == "2":
        from catalogue.sync_reviewed import sync as reviewed_sync

        return reviewed_sync(conn, release_id)
    url = os.environ.get("PARCO_NEO4J_HTTP_URL", "http://127.0.0.1:53105")
    parsed = urlparse(url)
    if parsed.hostname not in ("127.0.0.1", "localhost", "vaivia-parco-neo4j") or (
        parsed.hostname != "vaivia-parco-neo4j" and parsed.port not in (57474, 53105)
    ):
        raise ValueError("sync targets the isolated Parco graph only")
    password = os.environ.get("PARCO_NEO4J_PASSWORD", "")
    if not password:
        raise ValueError("PARCO_NEO4J_PASSWORD is required")
    members = conn.execute(
        "SELECT route_id,version FROM catalogue.release_route WHERE release_id=%s",
        (release_id,),
    ).fetchall()
    rows = {r["route_id"]: r for r in latest(conn)}
    routes = []
    places = []
    destinations = []
    habitats = []
    trails = []
    for rid, version in members:
        row = rows[rid]
        if row["version"] != version or row["status"] != "approved":
            raise ValueError("release contains a changed/unapproved version")
        facts = row["facts"]
        doc = row["document"]
        meta = doc["catalogue"]
        # Neo4j properties are scalars or lists, never nested JSON/geometry.
        props = {
            k: v
            for k, v in facts.items()
            if isinstance(v, (str, bool, int, float))
            or (isinstance(v, list) and all(isinstance(x, str) for x in v))
        }
        props.update(
            {
                "route_id": rid,
                "release_id": release_id,
                "territory_id": TERRITORY,
                "version": version,
                "status": "approved",
                "character_id": row["character_id"],
                "start_id": row["start_id"],
                "estimated_minutes": meta["estimated_minutes"],
                "score": row["score"],
            }
        )
        routes.append(
            {
                "route_id": rid,
                "props": props,
                "start_id": row["start_id"],
                "start_name": meta["start_name"],
                "character_id": row["character_id"],
                "lon": meta["start_coordinates"][0],
                "lat": meta["start_coordinates"][1],
            }
        )
        for p in doc["places"]:
            places.append(
                {
                    "route_id": rid,
                    "poi_id": p["id"],
                    "name": p["name"],
                    "kind": p["kind"],
                }
            )
        if meta.get("destination"):
            destinations.append({"route_id": rid, "poi_id": meta["destination"]["id"]})
        for kind in ("forest", "meadow"):
            habitats.append(
                {"route_id": rid, "kind": kind, "share": facts[kind + "_share"]}
            )
        for t in meta["official_trails"]:
            trails.append(
                {
                    "route_id": rid,
                    "trail_id": (
                        t["id"] if ":" in t["id"] else "osm-relation:" + t["id"]
                    ),
                    "name": t["name"],
                    "ref": t["ref"],
                }
            )
    params = {
        "territory": TERRITORY,
        "release_id": release_id,
        "routes": routes,
        "places": places,
        "destinations": destinations,
        "habitats": habitats,
        "trails": trails,
        "route_ids": [r["route_id"] for r in routes],
        "route_count": len(routes),
    }
    source = (ROOT / "backend/graph/catalogue_sync.cypher").read_text(encoding="utf-8")
    statements = [part.strip() for part in re.split(r"// name: \w+", source)[1:]]
    body = json.dumps(
        {"statements": [{"statement": s, "parameters": params} for s in statements]}
    ).encode()
    auth = base64.b64encode(("neo4j:" + password).encode()).decode()

    def commit(payload: bytes) -> None:
        request = urllib.request.Request(
            url.rstrip("/") + "/db/neo4j/tx/commit",
            data=payload,
            headers={
                "Content-Type": "application/json",
                "Authorization": "Basic " + auth,
            },
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            result = json.load(response)
        if result.get("errors"):
            raise RuntimeError(
                "catalogue graph transaction failed: " + str(result["errors"])
            )

    schema = (ROOT / "backend/graph/catalogue_schema.cypher").read_text(
        encoding="utf-8"
    )
    commit(
        json.dumps(
            {
                "statements": [
                    {"statement": part.strip()}
                    for part in schema.split(";")
                    if part.strip()
                ]
            }
        ).encode()
    )
    commit(body)
    conn.execute(
        "UPDATE catalogue.release SET synced_at=now() WHERE release_id=%s",
        (release_id,),
    )
    conn.execute(
        "INSERT INTO catalogue.active_release VALUES(%s,%s) ON CONFLICT(territory_id)"
        " DO UPDATE SET release_id=excluded.release_id",
        (TERRITORY, release_id),
    )
