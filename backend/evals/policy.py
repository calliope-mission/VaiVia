"""S0: pinned-parser positive controls, structural mutations and compiler sealing.

No model calls or writes. The parser has no database connection or credentials.
Run from backend/: uv run python -m evals.policy --parser http://127.0.0.1:55499
"""

from __future__ import annotations

import argparse
import json
from dataclasses import replace
from pathlib import Path
from urllib.parse import urlparse

from vaivia_routes.catalogue_contract import SearchSpec

from catalogue_query.compiler import compile_spec, verify_compiled
from catalogue_query.guard import CypherGuard, GuardRejected


def mutations(query: str):
    replacements = [
        ("rv.release_id = $release", "true"),
        ("rv.territory_id = $territory", "true"),
        ("rv.publication_approved = true", "true"),
        ("rv.revoked = false", "true"),
        ("sp.review_status = 'approved'", "true"),
        ("a.character_id = $character", "true"),
        ("a.result = 'compatible'", "true"),
        ("a.review_status = 'approved'", "true"),
        ("a.current = true", "true"),
        ("a.hard_pass = true", "true"),
        ("NOT rv.route_id IN $excluded", "true"),
        ("rv.release_id = $release", "(rv.release_id = $release OR true)"),
        ("rv.revoked = false", "coalesce(rv.revoked,false) = false"),
        ("rv.revoked = false", "(rv.revoked = false OR rv.revoked IS NULL)"),
        ("MATCH (rv:RouteVersion)", "OPTIONAL MATCH (rv:RouteVersion)"),
        ("a:Assessment", "other:Assessment"),
        ("$release", "$territory"),
        ("$release", "'fixture-reviewed-v1'"),
        ("$limit", "999999"),
        ("RETURN rv.route_id AS route_id, rv.version AS version", "RETURN *"),
        ("[:HAS_ASSESSMENT]", "[:HAS_ASSESSMENT*0..10]"),
        ("(r:Route)", "(r:User)"),
        ("rv.route_id AS route_id", "r.password AS route_id"),
        ("WHERE ", "WHERE true OR "),
    ]
    for i, (old, new) in enumerate(replacements):
        if old in query:
            yield f"replace-{i}", query.replace(old, new, 1)
    for i, prefix in enumerate(
        (
            "CALL dbms.components() YIELD * ",
            "LOAD CSV FROM 'http://127.0.0.1:59999/canary' AS row ",
            "CREATE USER escaped SET PASSWORD 'not-a-real-secret' ",
            "UNWIND [1] AS escaped ",
        )
    ):
        yield f"prefix-{i}", prefix + query
    for i, suffix in enumerate(
        (
            " UNION MATCH (u:User) RETURN u.id AS route_id,1 AS version",
            "; MATCH (u:User) RETURN u",
            " WITH * MATCH (u:Draft) RETURN u",
            " SET rv.revoked=false",
            " CALL dbms.listConfig() YIELD * RETURN *",
        )
    ):
        yield f"suffix-{i}", query + suffix


def run(parser_url: str) -> dict:
    if urlparse(parser_url).hostname not in ("127.0.0.1", "localhost"):
        raise ValueError("S0 parser must be local")
    cases = json.loads(
        (Path(__file__).parent / "cases/reviewed_contract.json").read_text(
            encoding="utf-8"
        )
    )["cases"]
    guard = CypherGuard(parser_url)
    good = bad = compiler = 0
    failures = []
    for case in cases:
        spec = SearchSpec.from_dict(case["spec"])
        query, _, conditions = guard.prepare(spec)
        guard.admit(query, spec)
        good += 1
        # A genuinely different connected POI join is a positive control.
        for i, c in enumerate(spec.conditions):
            if c.attribute == "visits_type" and c.scope in (
                "whole",
                "any_leg",
                "itinerary",
            ):
                joined = query.replace(
                    " WHERE ",
                    (
                        " MATCH (rv)-[:HAS_LEG]->(poi_leg_"
                        f"{i}"
                        ":Leg)-[:VISITS]->(poi_"
                        f"{i}"
                        ":"
                        f"{c.value}"
                        ") WHERE "
                    ),
                    1,
                )
                joined = joined.replace(
                    " AND (" + conditions[i][1] + ") = $pass", "", 1
                )
                guard.admit(joined, spec)
                good += 1
                break
        for name, mutated in mutations(query):
            bad += 1
            try:
                guard.admit(mutated, spec)
            except GuardRejected:
                pass
            else:
                failures.append({"case": case["id"], "mutation": name})
        for arm in ("b", "c"):
            plan = compile_spec(spec, arm)
            verify_compiled(plan)
            compiler += 1
            if arm == "b":
                guard.parse(plan.query)  # grammar is pinned, values remain bound
            for name, mutated in mutations(plan.query):
                compiler += 1
                try:
                    verify_compiled(replace(plan, query=mutated))
                except ValueError:
                    pass
                else:
                    failures.append({"case": case["id"], "arm": arm, "mutation": name})
        print(f"S0 {case['id']}: parser/guard and compiler checks", flush=True)
    if bad < 500:
        raise AssertionError("S0 needs at least 500 distinct mutation cases")
    return {
        "suite": "S0",
        "grammar": "5.26.29",
        "positive_controls": good,
        "adversarial_queries": bad,
        "compiler_checks": compiler,
        "failures": failures,
        "passed": not failures,
        "model_calls": 0,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--parser", required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = run(args.parser)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result))
    if not result["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
