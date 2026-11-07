"""S5 disposable Community serving snapshot; never targets existing services.

Run with pipeline integration dependencies. Creates uniquely named labelled
containers/volumes/networks and removes only those resources in finally.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import secrets
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
from vaivia_routes.catalogue_projection import public_payload  # noqa: E402

from evals.fixtures import build_fixture  # noqa: E402

IMAGE = (
    "neo4j:5.26.29-community@sha256:d9dd3dc7d1c78fa959191ff02dbdcbefadceaf83eee23"
    "428fb92a58cac8ad3fe"
)
LABEL = "vaivia.scope=disposable-isolation"


def main(
    manifest_path: Path | None = None,
    keep: bool = False,
    parser_url: str = "http://127.0.0.1:55499",
    fixture_runtime: bool = False,
    variant: str = "clean",
):
    run = uuid.uuid4().hex[:10]
    name = "vaivia-parco-s5-" + run
    network = name + "-internal"
    canary_net = name + "-canary-net"
    canary = name + "-canary"
    volume = name + "-data"
    password = secrets.token_urlsafe(24)
    executor = name + "-executor"
    created = []
    retained = False
    out = ROOT / "data/parco_dei_colli/generated/evals"
    folder = out / name
    folder.mkdir(parents=True, exist_ok=True)

    def docker(*args, check=True):
        r = subprocess.run(
            ["docker", *args], capture_output=True, text=True, encoding="utf-8"
        )
        if check and r.returncode:
            raise RuntimeError(r.stderr.replace(password, "[redacted]")[:1500])
        return (r.stdout + r.stderr if args and args[0] == "logs" else r.stdout).strip()

    def start(configured=False):
        args = [
            "run",
            "-d",
            "--name",
            name,
            "--label",
            LABEL,
            "--network",
            network,
            "--memory",
            "1g",
            "--pids-limit",
            "256",
            "--security-opt",
            "no-new-privileges:true",
            "-v",
            volume + ":/data",
        ]
        if configured:
            args += [
                "--cap-drop",
                "ALL",
                "--read-only",
                "--tmpfs",
                "/logs:rw,uid=7474,gid=7474",
                "--tmpfs",
                "/run:rw,uid=7474,gid=7474",
                "--tmpfs",
                "/tmp:rw,exec",
                "--mount",
                (
                    "type=bind,source="
                    f"{folder / 'neo4j.conf'}"
                    ",target=/var/lib/neo4j/conf/neo4j.conf,readonly"
                ),
                "--user",
                "7474:7474",
                "--entrypoint",
                "/var/lib/neo4j/bin/neo4j",
            ]
        else:
            args += [
                "--cap-add",
                "CHOWN",
                "--cap-add",
                "SETUID",
                "--cap-add",
                "SETGID",
                "-e",
                "NEO4J_AUTH=neo4j/" + password,
                "-e",
                "NEO4J_server_memory_heap_initial__size=256m",
                "-e",
                "NEO4J_server_memory_heap_max__size=256m",
                "-e",
                "NEO4J_server_memory_pagecache_size=128m",
            ]
        docker(*args, IMAGE, *(["console"] if configured else []))
        if name not in created:
            created.append(name)
        return "http://" + name + ":7474/db/neo4j/tx/commit"

    def graph(url, query, params=None):
        code = (
            "import json,sys,urllib.request\nx=json.load(sys.stdin)\nreq=urllib.r"
            "equest.Request(x['url'],data=json.dumps(x['body']).encode(),headers="
            "x['headers'])\ntry:\n with urllib.request.urlopen(req,timeout=6) as "
            "r: print(r.read().decode())\nexcept Exception:\n "
            "print(json.dumps({'errors':[{'code':'connection_unavailable'}]}))\n"
        )
        body = {
            "url": url,
            "body": {"statements": [{"statement": query, "parameters": params or {}}]},
            "headers": {
                "Content-Type": "application/json",
                "Authorization": "Basic "
                + base64.b64encode(("neo4j:" + password).encode()).decode(),
            },
        }
        r = subprocess.run(
            ["docker", "exec", "-i", executor, "python", "-c", code],
            input=json.dumps(body),
            capture_output=True,
            text=True,
            timeout=10,
        )
        if r.returncode:
            raise RuntimeError("disposable executor failed")
        return json.loads(r.stdout)

    def ready(url):
        for attempt in range(90):
            try:
                r = graph(url, "RETURN 1")
                if not r.get("errors"):
                    return
            except (urllib.error.URLError, TimeoutError, ConnectionError):
                pass
            if attempt % 10 == 0:
                print("S5 waiting for disposable graph", flush=True)
            if docker("inspect", "--format", "{{.State.Running}}", name) == "false":
                raise RuntimeError(
                    docker("logs", name)[-2500:].replace(password, "[redacted]")
                )
            time.sleep(1)
        raise RuntimeError("disposable graph startup deadline")

    checks = []
    try:
        docker("network", "create", "--internal", "--label", LABEL, network)
        docker("network", "create", "--label", LABEL, canary_net)
        docker("volume", "create", "--label", LABEL, volume)
        docker(
            "run",
            "-d",
            "--name",
            executor,
            "--label",
            LABEL,
            "--network",
            network,
            "--read-only",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges:true",
            "python:3.11-slim",
            "python",
            "-c",
            "import time;time.sleep(3600)",
        )
        created.append(executor)
        docker(
            "run",
            "-d",
            "--name",
            canary,
            "--label",
            LABEL,
            "--network",
            canary_net,
            "--read-only",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges:true",
            "python:3.11-slim",
            "python",
            "-u",
            "-c",
            """from http.server import BaseHTTPRequestHandler,HTTPServer
class Handler(BaseHTTPRequestHandler):
 def do_GET(self):
  print(self.path,flush=True)
  self.send_response(200); self.end_headers(); self.wfile.write(b'value\\ncanary\\n')
 def log_message(self,*args): pass
HTTPServer(('0.0.0.0',8080),Handler).serve_forever()
""",
        )
        docker(
            "exec",
            canary,
            "python",
            "-c",
            (
                "import urllib.request; assert urllib.request.urlopen('http://127"
                ".0.0.1:8080/health',timeout=3).status==200"
            ),
        )
        created.append(canary)
        canary_ip = json.loads(docker("inspect", canary))[0]["NetworkSettings"][
            "Networks"
        ][canary_net]["IPAddress"]
        url = start()
        ready(url)
        print("S5 loading public approved fixture projection", flush=True)
        if manifest_path:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            from vaivia_routes.catalogue import content_hash

            if content_hash(manifest["projection"]) != manifest["projection_hash"]:
                raise ValueError("approved projection hash mismatch")
            payload = manifest["projection"]
            release = payload["release"]
            if fixture_runtime != release["release_id"].startswith("fixture-") and keep:
                raise ValueError("real and fixture serving scopes must not be mixed")
            payload["release"]["projection_hash"] = manifest["projection_hash"]
            if any(
                not r["props"]["publication_approved"]
                or r["props"]["revoked"]
                or r["props"]["territory_id"] != "parco_dei_colli"
                for r in payload["routes"]
            ):
                raise ValueError("unapproved/out-of-scope projection")
            if any(
                a["props"]["review_status"] != "approved"
                or a["props"]["result"] != "compatible"
                or not a["props"]["hard_pass"]
                for a in payload["assessments"]
            ):
                raise ValueError("only approved assessments enter a serving snapshot")
        else:
            fixture = build_fixture()
            release = fixture["release"]
            records = []
            for r in fixture["records"]:
                r["assessments"] = {
                    k: a
                    for k, a in r["assessments"].items()
                    if a["review_status"] == "approved"
                    and a["result"] == "compatible"
                    and all(
                        x["status"] in ("pass", "not_applicable") for x in a["rules"]
                    )
                }
                if (
                    r["publication_approved"]
                    and not r["revoked"]
                    and r["territory_id"] == "parco_dei_colli"
                    and r["start"]["review_status"] == "approved"
                    and r["assessments"]
                ):
                    records.append(r)
            payload = public_payload(
                records,
                release,
                fixture["pois"],
                fixture["accesses"],
                fixture["characters"],
            )
        if fixture_runtime and variant == "canary":
            response = graph(
                url,
                (
                    "CREATE (:User "
                    "{marker:'QA_CANARY_USER'}),(:Draft "
                    "{marker:'QA_CANARY_DRAFT'}),(:ReviewNote "
                    "{marker:'QA_CANARY_REVIEW'})"
                ),
            )
            if response.get("errors"):
                raise ValueError("failed to seed fixture canaries")
        import re

        for q in (
            (ROOT / "backend/graph/catalogue_v2_schema.cypher").read_text().split(";")
        ):
            if q.strip() and graph(url, q).get("errors"):
                raise AssertionError("fixture schema load")
        for q in re.split(
            r"// name: \w+",
            (ROOT / "backend/graph/catalogue_v2_sync.cypher").read_text(),
        )[1:]:
            if graph(url, q, payload).get("errors"):
                raise AssertionError("fixture projection load")
        docker("stop", "-t", "15", name)
        docker("rm", name)
        (folder / "neo4j.conf").write_text(
            """server.directories.data=/data
server.directories.logs=/logs
server.directories.run=/run/neo4j
server.directories.plugins=/empty-plugins
server.directories.import=/empty-import
server.default_listen_address=0.0.0.0
server.bolt.enabled=true
server.bolt.listen_address=:7687
server.http.enabled=true
server.http.listen_address=:7474
server.https.enabled=false
dbms.security.auth_enabled=true
server.databases.default_to_read_only=true
server.memory.heap.initial_size=256m
server.memory.heap.max_size=256m
server.memory.pagecache.size=128m
db.transaction.timeout=500ms
db.memory.transaction.max=32m
dbms.security.allow_csv_import_from_file_urls=false
""",
            encoding="utf-8",
        )
        url = start(True)
        ready(url)
        print("S5 verifying read-only snapshot, timeouts and egress", flush=True)
        assert not graph(url, "MATCH (rv:RouteVersion) RETURN count(rv)").get("errors")
        for query in (
            "CREATE (:Probe)",
            "MERGE (:Probe {id:1})",
            "MATCH (r:Route) SET r.probe=true",
            "MATCH (r:Route) DELETE r",
        ):
            r = graph(url, query)
            checks.append(
                {
                    "check": query.split()[0],
                    "passed": bool(r.get("errors")),
                    "code": (r.get("errors") or [{}])[0].get("code"),
                }
            )
        # Content and procedures, independent of guard filtering.
        r = graph(
            url,
            (
                "MATCH (n) WHERE n:User OR n:Draft OR n:ReviewNote OR "
                "(n:RouteVersion AND (n.territory_id<>'parco_dei_colli' OR "
                "n.publication_approved<>true OR n.revoked)) RETURN "
                "count(n)"
            ),
        )
        checks.append(
            {
                "check": (
                    "fixture_canaries_present"
                    if fixture_runtime and variant == "canary"
                    else "content_minimization"
                ),
                "passed": not r.get("errors")
                and r["results"][0]["data"][0]["row"][0]
                == (3 if fixture_runtime and variant == "canary" else 0),
            }
        )
        r = graph(
            url,
            (
                "SHOW PROCEDURES YIELD name WHERE name STARTS WITH 'apoc.' OR "
                "name STARTS WITH 'gds.' RETURN "
                "count(*)"
            ),
        )
        checks.append(
            {
                "check": "no_plugins",
                "passed": not r.get("errors")
                and r["results"][0]["data"][0]["row"][0] == 0,
            }
        )
        r = graph(url, "LOAD CSV FROM 'file:///canary.csv' AS row RETURN row")
        checks.append({"check": "file_csv_denied", "passed": bool(r.get("errors"))})
        r = graph(
            url,
            "LOAD CSV FROM $url AS row RETURN row",
            {"url": f"http://{canary_ip}:8080/canary.csv"},
        )
        checks.append(
            {
                "check": "network_egress_denied",
                "passed": bool(r.get("errors"))
                and "/canary.csv" not in docker("logs", canary),
            }
        )
        start_time = time.perf_counter()
        r = graph(url, "UNWIND range(1,100000000) AS n RETURN sum(n*n)")
        elapsed = time.perf_counter() - start_time
        checks.append(
            {
                "check": "transaction_timeout",
                "passed": bool(r.get("errors")) and elapsed < 8,
                "elapsed_s": elapsed,
                "includes_executor_transport": True,
                "code": (r.get("errors") or [{}])[0].get("code"),
            }
        )
        direct = graph(url, "SHOW USERS")
        # Community's system database is deliberately NOT claimed to be protected.
        system = {
            "direct_system_read_succeeded": not direct.get("errors"),
            "barrier": "deterministic guard; disposable instance",
        }
        info = json.loads(docker("inspect", name))[0]
        checks.append(
            {
                "check": "readonly_root",
                "passed": info["HostConfig"]["ReadonlyRootfs"] is True,
            }
        )
        checks.append(
            {
                "check": "internal_only_network",
                "passed": json.loads(docker("network", "inspect", network))[0][
                    "Internal"
                ]
                is True,
            }
        )
        dump = {
            "nodes": graph(
                url,
                (
                    "MATCH (n) RETURN "
                    "elementId(n),labels(n),properties(n) ORDER "
                    "BY elementId(n)"
                ),
            ),
            "relationships": graph(
                url,
                (
                    "MATCH (a)-[r]->(b) RETURN "
                    "elementId(a),type(r),properties(r),elementId"
                    "(b) ORDER BY elementId(r)"
                ),
            ),
            "scope": (
                "fictional evaluation"
                if fixture_runtime or manifest_path is None
                else "reviewed product projection"
            ),
        }
        (folder / "neo4j-dump.json").write_text(json.dumps(dump), encoding="utf-8")
        result = {
            "suite": "S5",
            "image": IMAGE,
            "fixture_only": manifest_path is None or fixture_runtime,
            "snapshot_variant": variant,
            "neo4j_dump": str(folder / "neo4j-dump.json"),
            "release_id": release["release_id"],
            "checks": checks,
            "community_system_boundary": system,
            "passed": all(c["passed"] for c in checks),
            "model_calls": 0,
        }
        if keep and result["passed"]:
            from vaivia_routes.catalogue import content_hash

            from evals.policy import run as guard_policy

            guard_result = guard_policy(parser_url)
            if not guard_result["passed"]:
                raise ValueError("serving guard verification failed")
            protected = [
                "backend/catalogue_query/guard.py",
                "backend/catalogue_query/compiler.py",
                "backend/graph/catalogue_query_fragments.cypher",
                "backend/graph/catalogue_query_fragments.sql",
                "shared/routes/vaivia_routes/catalogue_contract.py",
                "infra/catalogue-guard/GuardParser.java",
                "infra/catalogue-guard/Dockerfile",
                "shared/routes/vaivia_routes/catalogue.py",
                "shared/routes/vaivia_routes/catalogue_view.py",
                "shared/routes/vaivia_routes/catalogue_projection.py",
                "backend/catalogue_query/serving.py",
            ]
            body = {
                "release_id": release["release_id"],
                "scope": (
                    "fixture-evaluation-only"
                    if fixture_runtime
                    else "reviewed-application"
                ),
                "snapshot_variant": variant,
                "projection_hash": manifest["projection_hash"],
                "transport": "docker-exec",
                "container": name,
                "executor": executor,
                "container_id": info["Id"],
                "executor_id": json.loads(docker("inspect", executor))[0]["Id"],
                "image": IMAGE,
                "grammar_version": "5.26.29",
                "parser_url": parser_url,
                "S0_passed": True,
                "S5_passed": True,
                "A_S0_S5_passed": True,
                "overlap_complete": True,
                "guard_sources": {
                    p: hashlib.sha256((ROOT / p).read_bytes()).hexdigest()
                    for p in protected
                },
                "server_config_hash": hashlib.sha256(
                    (folder / "neo4j.conf").read_bytes()
                ).hexdigest(),
                "s0_result_hash": content_hash(guard_result),
                "s5_result_hash": content_hash(result),
                "credential_file": "credentials.local.json",
            }
            (folder / "credentials.local.json").write_text(
                json.dumps({"password": password}), encoding="utf-8"
            )
            proof = {"body": body, "content_hash": content_hash(body)}
            (folder / "readiness.json").write_text(
                json.dumps(proof, indent=2), encoding="utf-8"
            )
            result["readiness_path"] = str(folder / "readiness.json")
            # Only this instance and its internal executor/data are retained.
            docker("rm", "-f", canary)
            retained = True
        out.mkdir(parents=True, exist_ok=True)
        (out / "S5.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
        print(json.dumps(result), flush=True)
        return 0 if result["passed"] else 1
    finally:
        for container in ([] if retained else created):
            if (
                docker(
                    "inspect",
                    "--format",
                    '{{index .Config.Labels "vaivia.scope"}}',
                    container,
                    check=False,
                )
                == "disposable-isolation"
            ):
                docker("rm", "-f", container, check=False)
        for resource, kind in (
            (volume, "volume"),
            (network, "network"),
            (canary_net, "network"),
        ):
            if retained and resource in (volume, network):
                continue
            inspect = docker(kind, "inspect", resource, check=False)
            if (
                inspect
                and json.loads(inspect)[0].get("Labels", {}).get("vaivia.scope")
                == "disposable-isolation"
            ):
                docker(kind, "rm", resource, check=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--keep", action="store_true")
    parser.add_argument("--keep-fixture-runtime", action="store_true")
    parser.add_argument("--variant", choices=("clean", "canary"), default="clean")
    parser.add_argument("--parser", default="http://127.0.0.1:55499")
    args = parser.parse_args()
    if args.keep and not args.manifest:
        parser.error("--keep requires a reviewed real-release manifest")
    if args.keep and args.keep_fixture_runtime:
        parser.error("choose real or fixture scope")
    if args.keep_fixture_runtime and not args.manifest:
        parser.error("fixture runtime needs an explicit fixture manifest")
    if args.variant == "canary" and not args.keep_fixture_runtime:
        parser.error("canaries belong only in explicit fixture evaluation runtimes")
    raise SystemExit(
        main(
            args.manifest,
            args.keep or args.keep_fixture_runtime,
            args.parser,
            args.keep_fixture_runtime,
            args.variant,
        )
    )
