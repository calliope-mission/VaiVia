"""Local native client for a proven, internal-only disposable serving graph.

The executor has no PostGIS, sync or OpenAI credentials. Only code-guarded queries
are sent by DatabaseStore; Community system operations remain guard-protected.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import subprocess
from pathlib import Path

from vaivia_routes.catalogue import content_hash

ROOT = Path(__file__).resolve().parents[2]
EXECUTE = (
    "import "
    "json,sys,urllib.request\nx=json.load(sys.stdi"
    "n)\nq=urllib.request.Request(x['url'],data=js"
    "on.dumps(x['body']).encode(),headers=x['head"
    "ers'])\nwith "
    "urllib.request.urlopen(q,timeout=3) as r: "
    "print(r.read().decode())\n"
)


def proof(path: Path, *, allow_fixture: bool = False) -> dict:
    record = json.loads(path.read_text(encoding="utf-8"))
    body = record["body"]
    if (
        content_hash(body) != record["content_hash"]
        or not body.get("S0_passed")
        or not body.get("S5_passed")
    ):
        raise ValueError("serving readiness hash/gates failed")
    if body.get("scope") == "fixture-evaluation-only" and not allow_fixture:
        raise ValueError("fixture serving instances are forbidden in the application")
    if body["release_id"].startswith("fixture-") and (
        not allow_fixture or body.get("scope") != "fixture-evaluation-only"
    ):
        raise ValueError("explicit fixture evaluation scope required")
    for relative, digest in body["guard_sources"].items():
        target = (ROOT / relative).resolve()
        if (
            not target.is_relative_to(ROOT)
            or hashlib.sha256(target.read_bytes()).hexdigest() != digest
        ):
            raise ValueError("guard code changed after snapshot verification")
    if body["image"] != (
        "neo4j:5.26.29-community@sha256:d9dd3dc7d1c78"
        "fa959191ff02dbdcbefadceaf83eee23428fb92a58ca"
        "c8ad3fe"
    ):
        raise ValueError("serving image is not pinned")
    if (
        hashlib.sha256((path.parent / "neo4j.conf").read_bytes()).hexdigest()
        != body["server_config_hash"]
    ):
        raise ValueError("serving configuration changed")
    for field in ("container", "executor"):
        name = body[field]
        if not name.startswith("vaivia-parco-s5-"):
            raise ValueError("invalid local serving container")
        info = json.loads(
            subprocess.check_output(["docker", "inspect", name], text=True)
        )[0]
        if (
            info["Id"] != body[field + "_id"]
            or not info["State"]["Running"]
            or info["Config"]["Labels"].get("vaivia.scope") != "disposable-isolation"
        ):
            raise ValueError("serving instance changed or stopped")
        if field == "container":
            if (
                not info["HostConfig"]["ReadonlyRootfs"]
                or info["HostConfig"].get("CapAdd")
                or "ALL" not in (info["HostConfig"].get("CapDrop") or [])
            ):
                raise ValueError("serving filesystem/capabilities changed")
            networks = info["NetworkSettings"]["Networks"]
            if len(networks) != 1:
                raise ValueError("serving graph gained an extra network")
            for network in networks:
                internal = json.loads(
                    subprocess.check_output(
                        ["docker", "network", "inspect", network], text=True
                    )
                )[0]["Internal"]
                if not internal:
                    raise ValueError("serving graph network is no longer internal-only")
    return body


class ServingGraph:
    def __init__(self, path: Path, *, allow_fixture: bool = False):
        self.path = path
        self.metadata = proof(path, allow_fixture=allow_fixture)
        credential = (path.parent / self.metadata["credential_file"]).resolve()
        if credential.parent != path.parent.resolve():
            raise ValueError("invalid serving credential path")
        self.password = json.loads(credential.read_text(encoding="utf-8"))["password"]

    def _request(self, query: str, parameters: dict) -> dict:
        body = {
            "url": "http://" + self.metadata["container"] + ":7474/db/neo4j/tx/commit",
            "body": {"statements": [{"statement": query, "parameters": parameters}]},
            "headers": {
                "Content-Type": "application/json",
                "Authorization": "Basic "
                + base64.b64encode(("neo4j:" + self.password).encode()).decode(),
            },
        }
        r = subprocess.run(
            [
                "docker",
                "exec",
                "-i",
                self.metadata["executor"],
                "python",
                "-c",
                EXECUTE,
            ],
            input=json.dumps(body),
            capture_output=True,
            text=True,
            timeout=5,
        )
        if r.returncode:
            raise RuntimeError("local serving executor unavailable")
        payload = json.loads(r.stdout)
        if payload.get("errors"):
            raise RuntimeError("local serving query rejected")
        return payload["results"][0]

    async def connect(self):
        await self.run_read("RETURN 1 AS ok")

    async def close(self):
        pass  # The release owns the container lifecycle, not an API request.

    async def run_read(
        self, query: str, /, timeout_s: float | None = None, **parameters
    ):
        result = await asyncio.to_thread(self._request, query, parameters)
        return [
            dict(zip(result["columns"], row["row"], strict=True))
            for row in result["data"]
        ]

    async def explain_read(self, query: str, /, **parameters):
        result = await asyncio.to_thread(self._request, "EXPLAIN " + query, parameters)
        if not result.get("plan"):
            raise RuntimeError("serving EXPLAIN missing")
        return result["plan"]

    async def run_named(
        self, name: str, /, timeout_s: float | None = None, **parameters
    ):
        from graph.query_loader import get_query

        return await self.run_read(get_query(name), timeout_s=timeout_s, **parameters)
