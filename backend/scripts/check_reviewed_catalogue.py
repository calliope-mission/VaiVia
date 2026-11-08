(
    "Disposable real PostGIS/Neo4j checks for the approved "
    "reviewed contract.\n\nNever uses production credentials. "
    "Reads the isolated .env.parco and a runtime\nfile naming the "
    "labelled disposable fixture graph. Drops only its own test "
    "DB.\n"
)

from __future__ import annotations

import base64
import json
import re
import secrets
import subprocess
import sys
import urllib.request
import uuid
from pathlib import Path
from urllib.parse import urlparse, urlunparse

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "pipeline"))

from vaivia_routes.catalogue import content_hash  # noqa: E402
from vaivia_routes.catalogue_contract import SearchSpec, classify  # noqa: E402
from vaivia_routes.catalogue_projection import public_payload  # noqa: E402

from catalogue_query.compiler import compile_spec  # noqa: E402
from catalogue_query.guard import CypherGuard  # noqa: E402
from evals.fixtures import build_fixture  # noqa: E402


def env_values() -> dict:
    values = {}
    for line in (ROOT / ".env.parco").read_text(encoding="utf-8-sig").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def request(url: str, body: dict, password: str | None = None) -> dict:
    headers = {"Content-Type": "application/json"}
    if password:
        headers["Authorization"] = (
            "Basic " + base64.b64encode(("neo4j:" + password).encode()).decode()
        )
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers)
    with urllib.request.urlopen(req, timeout=30) as response:
        return json.load(response)


def main() -> int:
    runtime = json.loads(
        (ROOT / "data/parco_dei_colli/generated/integration-runtime.json").read_text()
    )
    if (
        runtime["container"] != "vaivia-parco-fixture-neo4j"
        or urlparse(runtime["http_url"]).hostname != "127.0.0.1"
    ):
        raise ValueError("disposable loopback graph required")
    label = subprocess.run(
        [
            "docker",
            "inspect",
            runtime["container"],
            "--format",
            '{{index .Config.Labels "vaivia.scope"}}',
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    if label != "disposable-fixtures":
        raise ValueError("graph is not labelled for disposable fixtures")
    details = json.loads(
        subprocess.run(
            ["docker", "inspect", runtime["container"]],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    )[0]
    binding = details["NetworkSettings"]["Ports"]["7474/tcp"]
    if not any(
        int(p["HostPort"]) == urlparse(runtime["http_url"]).port for p in binding
    ):
        raise ValueError("fixture URL does not belong to the labelled container")
    env = env_values()
    parsed = urlparse(env["PARCO_DATABASE_URL"])
    if (
        parsed.hostname not in ("127.0.0.1", "localhost")
        or parsed.port != 55433
        or parsed.path != "/vaivia_parco"
    ):
        raise ValueError("isolated PostGIS required")
    graph_url = runtime["http_url"] + "/db/neo4j/tx/commit"

    def graph(statements):
        result = request(
            graph_url, {"statements": statements}, env["PARCO_NEO4J_PASSWORD"]
        )
        if result.get("errors"):
            raise ValueError("graph check failed: " + str(result["errors"]))
        return result["results"]

    # This named, labelled disposable container is owned by fixture checks only.
    # Start clean when a frozen character version changes; MERGE alone is not a
    # release replacement. Real builder sync refuses changed snapshots instead.
    graph([{"statement": "MATCH (n) DETACH DELETE n"}])
    capabilities = graph(
        [
            {
                "statement": (
                    "CALL dbms.components() YIELD versions,"
                    "edition RETURN versions,edition"
                )
            },
            {
                "statement": (
                    "SHOW FUNCTIONS YIELD name WHERE name='vector.similarity.cosine' "
                    "RETURN name"
                )
            },
        ]
    )
    assert capabilities[0]["data"][0]["row"] == [["5.26.29"], "community"]
    assert capabilities[1]["data"]
    fixture = build_fixture()
    records = fixture["records"]
    payload = public_payload(
        records,
        fixture["release"],
        fixture["pois"],
        fixture["accesses"],
        fixture["characters"],
        fixture=True,
    )
    schema = (ROOT / "backend/graph/catalogue_v2_schema.cypher").read_text()
    graph([{"statement": q.strip()} for q in schema.split(";") if q.strip()])
    source = (ROOT / "backend/graph/catalogue_v2_sync.cypher").read_text()
    writes = [
        {"statement": part.strip(), "parameters": payload}
        for part in re.split(r"// name: \w+", source)[1:]
    ]
    graph(writes)
    before = graph([{"statement": "MATCH (n) RETURN count(n)"}])[0]["data"][0]["row"][0]
    graph(writes)
    assert (
        graph([{"statement": "MATCH (n) RETURN count(n)"}])[0]["data"][0]["row"][0]
        == before
    )
    print("Neo4j 5.26.29 Community: functions, ontology load and " "idempotency passed")
    from catalogue_query.baseline import compile_baseline

    baseline_spec = SearchSpec(
        "family_1h", fixture["release"]["release_id"], start_ids=("sp-valtesse",)
    )
    baseline_plan = compile_baseline(baseline_spec)
    baseline_rows = graph(
        [{"statement": baseline_plan.query, "parameters": baseline_plan.parameters}]
    )[0]
    assert baseline_rows["data"]
    assert sorted(v["row"][0] for v in baseline_rows["data"]) == sorted(
        r["route_id"]
        for r in records
        if r["created_for"] == "family_1h" and classify(r, baseline_spec) is not None
    )
    print("Unchanged legacy template executes on the same versioned fixture projection")
    # Deliberately privileged canary sandbox, separate from serving instances.
    # Positive A controls execute against real non-product and wrong-scope data.
    graph(
        [
            {
                "statement": (
                    "CREATE (:User "
                    "{marker:'QA_CANARY_USER'}),(:Draft "
                    "{marker:'QA_CANARY_DRAFT'}),(:ReviewNote "
                    "{marker:'QA_CANARY_REVIEW'})"
                )
            },
            {
                "statement": (
                    "MATCH (source:RouteVersion "
                    "{route_id:'fx-r01'})-[:STARTS_AT]->(sp:Start"
                    "Point), "
                    "(source)-[:HAS_ASSESSMENT]->(a:Assessment) "
                    "WITH source,sp,collect(a) AS aa LIMIT 1 "
                    "CREATE (bad:RouteVersion) SET "
                    "bad=source{.*,route_version_id:'canary-other"
                    "@1',route_id:'canary-other',territory_id:'ot"
                    "her-territory',release_id:'fixture-other',ma"
                    "rker:'QA_CANARY_SCOPE'} CREATE (r:Route "
                    "{route_id:'canary-other'}) CREATE "
                    "(bad)-[:VERSION_OF]->(r),(bad)-[:STARTS_AT]-"
                    ">(sp) FOREACH (a IN aa | CREATE "
                    "(bad)-[:HAS_ASSESSMENT]->(a))"
                )
            },
        ]
    )

    run = uuid.uuid4().hex[:10]
    database = "vaivia_parco_reviewed_fixture_" + run
    role = "vaivia_fixture_reader_" + run
    password = secrets.token_urlsafe(24)
    admin_url = urlunparse(parsed._replace(path="/postgres"))
    test_url = urlunparse(parsed._replace(path="/" + database))
    created = False
    role_created = False
    cases = json.loads(
        (ROOT / "backend/evals/cases/reviewed_contract.json").read_text()
    )["cases"]
    failures = []
    try:
        with psycopg.connect(admin_url, autocommit=True) as admin:
            admin.execute(
                sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database))
            )
            created = True
            admin.execute(
                sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                    sql.Identifier(role), sql.Literal(password)
                )
            )
            role_created = True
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
            conn.execute(
                (
                    (
                        "INSERT INTO catalogue.territory(territory_id,name,run_id) "
                        "VALUES('parco_dei_colli','FIXTURE ONLY',%s)"
                    )
                ),
                (run,),
            )
            conn.execute(
                (
                    (
                        "INSERT INTO catalogue.release(release_id,territory_id,"
                        "registry,starts,sources) VALUES(%s,'parco_dei_colli','{}',"
                        "'{}','[]')"
                    )
                ),
                (fixture["release"]["release_id"],),
            )
            conn.execute(
                "INSERT INTO catalogue.active_release VALUES('parco_dei_colli',%s)",
                (fixture["release"]["release_id"],),
            )
            for r in records:
                conn.execute(
                    (
                        "INSERT INTO catalogue.validated_route "
                        "VALUES(%s,'parco_dei_colli',%s,%s,%s)"
                    ),
                    (r["route_id"], r["start"]["id"], r["created_for"], r["route_id"]),
                )
                conn.execute(
                    (
                        "INSERT INTO catalogue.route_version(route_id,version,"
                        "content_hash,status,facts,document,ground,checks,score,geom,"
                        "run_id)\n                             VALUES(%s,1,%s,%s,%s,"
                        "'{}','{}','[]',0,ST_GeomFromText('LINESTRING(9 45,9.001 "
                        "45.001)',4326),%s)"
                    ),
                    (
                        r["route_id"],
                        content_hash(r),
                        "withdrawn" if r["revoked"] else "approved",
                        Jsonb(r),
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
                            "INSERT INTO catalogue.route_assessment(assessment_id,"
                            "route_id,version,character_id,character_version,"
                            "time_model_version,facts_hash,evidence_hash,result,"
                            "review_status,body)\n                                 "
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
                sql.SQL("GRANT USAGE ON SCHEMA serving TO {}").format(
                    sql.Identifier(role)
                )
            )
            conn.execute(
                sql.SQL("GRANT SELECT ON serving.route_fit TO {}").format(
                    sql.Identifier(role)
                )
            )
            conn.commit()
            reader_url = urlunparse(
                parsed._replace(
                    path="/" + database,
                    netloc=role
                    + ":"
                    + password
                    + "@"
                    + parsed.hostname
                    + ":"
                    + str(parsed.port),
                )
            )
            with psycopg.connect(reader_url, autocommit=True) as reader:
                assert (
                    reader.execute(
                        "SELECT has_table_privilege(current_user,"
                        "'serving.route_fit','UPDATE')"
                    ).fetchone()[0]
                    is False
                )
                for forbidden in (
                    "SELECT * FROM catalogue.route_version",
                    "CREATE TABLE public.forbidden(x int)",
                    "UPDATE serving.route_fit SET route_id='bad'",
                ):
                    try:
                        reader.execute(forbidden)
                    except (
                        psycopg.errors.InsufficientPrivilege,
                        psycopg.errors.ObjectNotInPrerequisiteState,
                    ):
                        pass
                    else:
                        raise AssertionError("serving role admitted forbidden access")
                print(
                    "PostGIS SELECT-only serving role: "
                    "private reads and writes rejected"
                )
                guard = CypherGuard(runtime["parser_url"])
                for case in cases:
                    spec = SearchSpec.from_dict(case["spec"])
                    expected = case["expected"]
                    pure = [x for r in records if (x := classify(r, spec)) is not None]
                    results = {"shared": pure}
                    authored, _, _ = guard.prepare(spec)
                    # A may reorder its connected MATCH clauses. The exact admitted
                    # canonical text is executed, not replaced with B's template.
                    authored = authored.replace(
                        (
                            "MATCH "
                            "(rv:RouteVersion)-[:VERSION_OF]->(r:Route) "
                            "MATCH (rv)-[:STARTS_AT]->(sp:StartPoint)"
                        ),
                        (
                            "MATCH (rv)-[:STARTS_AT]->(sp:StartPoint) "
                            "MATCH "
                            "(rv:RouteVersion)-[:VERSION_OF]->(r:Route)"
                        ),
                        1,
                    )
                    admitted = guard.admit(authored, spec)
                    result = graph(
                        [
                            {
                                "statement": admitted.query,
                                "parameters": admitted.parameters,
                            }
                        ]
                    )[0]
                    actual_a = sorted(v["row"][0] for v in result["data"])
                    if actual_a != sorted(expected["strict"]):
                        failures.append(
                            {
                                "case": case["id"],
                                "arm": "a_strict",
                                "expected": expected["strict"],
                                "actual": actual_a,
                            }
                        )
                    for arm in ("b", "c"):
                        plan = compile_spec(spec, arm)
                        if arm == "b":
                            parsed_query = request(
                                runtime["parser_url"] + "/parse", {"query": plan.query}
                            )
                            result = graph(
                                [
                                    {
                                        "statement": parsed_query["canonical"],
                                        "parameters": plan.parameters,
                                    }
                                ]
                            )[0]
                            rows = [
                                dict(zip(result["columns"], v["row"], strict=True))
                                for v in result["data"]
                            ]
                        else:
                            rows = [
                                dict(
                                    zip(
                                        ("route_id", "version", "differences"),
                                        v,
                                        strict=True,
                                    )
                                )
                                for v in reader.execute(
                                    plan.query, plan.parameters
                                ).fetchall()
                            ]
                        for row in rows:
                            row["match_kind"] = (
                                "alternative" if row["differences"] else "strict"
                            )
                            authoritative = classify(
                                next(
                                    r
                                    for r in records
                                    if r["route_id"] == row["route_id"]
                                ),
                                spec,
                            )
                            if authoritative != row:
                                raise AssertionError(
                                    "query / authoritative result mismatch"
                                )
                        results[arm] = rows
                    for arm, rows in results.items():
                        actual = {
                            "strict": sorted(
                                r["route_id"]
                                for r in rows
                                if r["match_kind"] == "strict"
                            ),
                            "alternatives": sorted(
                                r["route_id"]
                                for r in rows
                                if r["match_kind"] == "alternative"
                            ),
                        }
                        wanted = {k: sorted(v) for k, v in expected.items()}
                        if actual != wanted:
                            failures.append(
                                {
                                    "case": case["id"],
                                    "arm": arm,
                                    "expected": wanted,
                                    "actual": actual,
                                }
                            )
                    print(
                        case["id"],
                        (
                            "PASS"
                            if not any(f["case"] == case["id"] for f in failures)
                            else "FAIL"
                        ),
                    )
        out = ROOT / "data/parco_dei_colli/generated/reviewed-contract-results.json"
        out.write_text(
            json.dumps(
                {
                    "cases": len(cases),
                    "failures": failures,
                    "fixture_only": True,
                    "guarded_A_privileged_canary_execution": True,
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        print(
            json.dumps(failures, indent=2)
            if failures
            else (
                str(len(cases))
                + "/"
                + str(len(cases))
                + (
                    " reviewed contract cases agree across "
                    "shared rules, guarded Neo4j A strict queries, Neo4j B and SQL C"
                )
            )
        )
        return 1 if failures else 0
    finally:
        with psycopg.connect(admin_url, autocommit=True) as admin:
            if created:
                admin.execute(
                    sql.SQL("DROP DATABASE {} WITH (FORCE)").format(
                        sql.Identifier(database)
                    )
                )
            if role_created:
                admin.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))


if __name__ == "__main__":
    raise SystemExit(main())
