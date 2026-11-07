"""Offline, idempotent projection into an empty isolated graph builder.

This never activates an application release. A separately verified read-only
serving snapshot and readiness report must exist before activation.
"""

from __future__ import annotations

import base64
import json
import os
import re
import urllib.request
from copy import deepcopy
from urllib.parse import urlparse

from vaivia_routes.catalogue import content_hash

from catalogue.config import ROOT


def sync(conn, release_id: str) -> dict:
    row = conn.execute(
        "SELECT body,content_hash FROM catalogue.release_manifest WHERE release_id=%s",
        (release_id,),
    ).fetchone()
    if row is None or content_hash(row[0]) != row[1]:
        raise ValueError("reviewed release manifest absent or changed")
    manifest = row[0]
    payload = deepcopy(manifest["projection"])
    if content_hash(payload) != manifest["projection_hash"]:
        raise ValueError("projection hash mismatch")
    url = os.environ.get("PARCO_NEO4J_HTTP_URL", "")
    parsed = urlparse(url)
    if (
        parsed.hostname not in ("127.0.0.1", "localhost", "vaivia-parco-neo4j")
        or parsed.scheme != "http"
        or parsed.username
        or parsed.query
        or parsed.path not in ("", "/")
    ):
        raise ValueError("explicit isolated builder HTTP URL required")
    if parsed.hostname in ("127.0.0.1", "localhost") and parsed.port not in (
        57474,
        53105,
    ):
        raise ValueError("reviewed builder ports are 57474 or 53105")
    password = os.environ.get("PARCO_NEO4J_PASSWORD", "")
    if not password:
        raise ValueError("isolated builder credential required")

    def graph(statements):
        request = urllib.request.Request(
            url.rstrip("/") + "/db/neo4j/tx/commit",
            data=json.dumps({"statements": statements}).encode(),
            headers={
                "Content-Type": "application/json",
                "Authorization": "Basic "
                + base64.b64encode(("neo4j:" + password).encode()).decode(),
            },
        )
        with urllib.request.urlopen(request, timeout=30) as r:
            result = json.load(r)
        if result.get("errors"):
            raise RuntimeError("offline graph projection rejected")
        return result["results"]

    state = graph(
        [
            {"statement": "MATCH (n) RETURN count(n)"},
            {"statement": "MATCH (m:Release) RETURN m.release_id,m.projection_hash"},
        ]
    )
    if state[0]["data"][0]["row"][0] and (
        not state[1]["data"]
        or any(
            r["row"] != [release_id, manifest["projection_hash"]]
            for r in state[1]["data"]
        )
    ):
        raise ValueError(
            "use a fresh isolated builder for a changed release; never merge stale edges"
        )
    capabilities = graph(
        [
            {"statement": "CALL dbms.components() YIELD versions RETURN versions"},
            {
                "statement": "SHOW FUNCTIONS YIELD name WHERE name='vector.similarity.cosine' RETURN count(*)"
            },
        ]
    )
    if (
        capabilities[0]["data"][0]["row"][0] != ["5.26.29"]
        or capabilities[1]["data"][0]["row"][0] != 1
    ):
        raise ValueError("pinned Neo4j grammar/function readiness failed")
    schema = (ROOT / "backend/graph/catalogue_v2_schema.cypher").read_text(
        encoding="utf-8"
    )
    graph([{"statement": s} for s in schema.split(";") if s.strip()])
    payload["release"]["projection_hash"] = manifest["projection_hash"]
    source = (ROOT / "backend/graph/catalogue_v2_sync.cypher").read_text(
        encoding="utf-8"
    )
    graph(
        [
            {"statement": s, "parameters": payload}
            for s in re.split(r"// name: \w+", source)[1:]
        ]
    )
    if manifest["embedding_status"] == "ready":
        graph(
            [
                {
                    "statement": "CREATE VECTOR INDEX catalogue_route_embeddings IF NOT EXISTS FOR (r:RouteVersion) ON r.embedding_v1 OPTIONS {indexConfig: {`vector.dimensions`:1536, `vector.similarity_function`:'cosine'}}"
                }
            ]
        )
    checked = graph(
        [
            {"statement": "MATCH (r:RouteVersion) RETURN count(r)"},
            {
                "statement": "MATCH (r:RouteVersion) WHERE r.release_id<>$release OR r.territory_id<>'parco_dei_colli' OR r.revoked OR NOT r.publication_approved RETURN count(r)",
                "parameters": {"release": release_id},
            },
        ]
    )
    if (
        checked[0]["data"][0]["row"][0] != manifest["route_count"]
        or checked[1]["data"][0]["row"][0] != 0
    ):
        raise ValueError("graph projection count/scope mismatch")
    conn.execute(
        "UPDATE catalogue.release SET synced_at=now() WHERE release_id=%s",
        (release_id,),
    )
    return {
        "release_id": release_id,
        "projection_hash": manifest["projection_hash"],
        "activated": False,
        "next": "Build and verify a read-only serving snapshot, then activate its exact readiness report.",
    }
