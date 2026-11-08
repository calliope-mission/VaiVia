"""B: reviewed graph fragments. C: typed IR over a release-built fit view.

Values are parameters only. The condition registry is the entire query surface;
unknown fields cannot turn into identifiers, fragments, or model-authored SQL.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from vaivia_routes.catalogue import content_hash
from vaivia_routes.catalogue_contract import Condition, SearchSpec


@lru_cache(maxsize=1)
def _fragment_registry() -> dict[str, str]:
    directory = Path(__file__).resolve().parents[1] / "graph"
    result = {}
    for suffix in (".cypher", ".sql"):
        source = (directory / ("catalogue_query_fragments" + suffix)).read_text(
            encoding="utf-8"
        )
        parts = re.split(
            r"^(?://|--) fragment: ([a-z0-9_]+)\s*$", source, flags=re.MULTILINE
        )
        for i in range(1, len(parts), 2):
            if parts[i] in result:
                raise ValueError("duplicate reviewed fragment")
            result[parts[i]] = parts[i + 1].strip()
    return result


def _fragment(name: str, **values: Any) -> str:
    # Names/identifiers are code-owned; user values only enter bound parameters.
    return _fragment_registry()[name].format(**values)


@dataclass(frozen=True)
class QueryPlan:
    arm: str
    query: str
    parameters: dict[str, Any]
    demand_hash: str
    condition_ids: tuple[str, ...]
    readback: tuple[dict, ...]
    registry_version: str = "reviewed-fragments-v1"
    search_spec: dict | None = None

    @property
    def digest(self) -> str:
        return content_hash(
            {
                "arm": self.arm,
                "query": self.query,
                "parameters": self.parameters,
                "demand": self.demand_hash,
            }
        )


@dataclass(frozen=True)
class QueryIR:
    demand_hash: str
    conditions: tuple[Condition, ...]
    version: str = "query-ir-v1"


def lower(spec: SearchSpec) -> QueryIR:
    spec.validate()
    return QueryIR(spec.digest, spec.conditions)


class Fragments:
    def __init__(self, store: str):
        if store not in ("cypher", "sql"):
            raise ValueError("unsupported target store")
        self.store = store
        self.params: dict[str, Any] = {}

    def bind(self, value: Any) -> str:
        name = f"c{len(self.params)}"
        self.params[name] = value
        return f"${name}" if self.store == "cypher" else f"%({name})s"

    def group(self, expressions: list[str], logic: str) -> str:
        if logic == "not":
            return _fragment("group_01", value_0=expressions[0])
        first, second, default = (
            ("fail", "unknown", "pass")
            if logic == "all"
            else ("pass", "unknown", "fail")
        )
        connector = " OR "
        one = connector.join(f"({x}) = '{first}'" for x in expressions) or "false"
        two = connector.join(f"({x}) = '{second}'" for x in expressions) or "false"
        return _fragment(
            "reviewed_001",
            one=one,
            first=first,
            two=two,
            second=second,
            default=default,
        )

    def comparison(self, expression: str, c: Condition) -> str:
        if c.op == "between":
            predicate = _fragment(
                "comparison_02",
                expression=expression,
                value_1=self.bind(c.value[0]),
                value_2=self.bind(c.value[1]),
            )
        else:
            predicate = f"{expression} {c.op} {self.bind(c.value)}"
        return _fragment("comparison_01", expression=expression, predicate=predicate)

    def interval(self, lower: str, upper: str, c: Condition) -> str:
        if c.op == "between":
            lo, hi = self.bind(c.value[0]), self.bind(c.value[1])
            passed = f"({lower}) >= {lo} AND ({upper}) <= {hi}"
            failed = f"({upper}) < {lo} OR ({lower}) > {hi}"
        else:
            bound = self.bind(c.value)
            passed = f"({lower}) {c.op} {bound} AND ({upper}) {c.op} {bound}"
            if c.op == "=":
                failed = f"({upper}) < {bound} OR ({lower}) > {bound}"
            else:
                inverse = {"<=": ">", "<": ">=", ">=": "<", ">": "<="}[c.op]
                failed = f"({lower}) {inverse} {bound} AND ({upper}) {inverse} {bound}"
        return _fragment(
            "interval_status", lower=lower, upper=upper, passed=passed, failed=failed
        )

    def leaf_status(self, c: Condition) -> str:
        c.validate()
        if c.logic:
            return self.group([self.leaf_status(x) for x in c.children], c.logic)
        return self.graph(c) if self.store == "cypher" else self.sql(c)

    def graph_legs(self, c: Condition) -> str:
        suffix = (
            f" WHERE l.role = {self.bind(c.scope)}"
            if c.scope in ("outbound", "return")
            else ""
        )
        return f"[(rv)-[:HAS_LEG]->(l:Leg){suffix} | l]"

    def graph(self, c: Condition) -> str:
        attr = c.attribute
        if attr in ("distance_m", "ascent_m", "est_min"):
            field = f"est_min_{c.pace}" if attr == "est_min" else attr
            legs = self.graph_legs(c)
            if attr == "est_min" and c.pace == "bike":
                low = _fragment("graph_01", legs=legs, field="est_min_bike_min")
                high = _fragment("graph_01", legs=legs, field="est_min_bike_max")
                return self.interval(low, high, c)
            value = _fragment("graph_01", legs=legs, field=field)
            return self.comparison(f"({value})", c)
        if attr in ("possible_asphalt_share", "paved_share"):
            field = (
                "asphalt_upper_share"
                if attr == "possible_asphalt_share"
                else "paved_upper_share"
            )
            known = (
                "asphalt_share" if attr == "possible_asphalt_share" else "paved_share"
            )
            cap = self.bind(c.value)
            if c.scope == "whole":
                return _fragment("graph_07", known=known, cap=cap, field=field)
            legs = self.graph_legs(c)
            statuses = _fragment(
                "graph_02", legs=legs, known=known, cap=cap, field=field
            )
            return _fragment("graph_03", legs=legs, statuses=statuses)
        if attr in ("target_type", "target_poi"):
            value = self.bind(c.value)
            predicate = (
                "p.poi_id = " + value
                if attr == "target_poi"
                else value + " IN labels(p)"
            )
            return _fragment("target_graph", predicate=predicate)
        if attr in ("visits_type", "visits_poi", "visits_order"):

            def positions(target: str) -> str:
                value = self.bind(target)
                scope = (
                    f"AND l.role = {self.bind(c.scope)}"
                    if c.scope in ("outbound", "return")
                    else ""
                )
                return _fragment("reviewed_005", value=value, scope=scope)

            if attr == "visits_order":
                left, right = positions(c.value[0]), positions(c.value[1])

                def minimum(xs):
                    return _fragment("reviewed_010", xs=xs)

                predicate = _fragment(
                    "reviewed_006",
                    left=left,
                    right=right,
                    value_2=minimum(left),
                    value_3=minimum(right),
                )
            else:
                predicate = f"size({positions(c.value)}) > 0"
            return f"CASE WHEN {predicate} THEN 'pass' ELSE 'fail' END"
        if attr == "uses_trail":
            value = self.bind(c.value)
            return _fragment("graph_04", value=value)
        if attr == "shape":
            return _fragment("reviewed_003", value_0=self.bind(c.value))
        if attr == "start_parking":
            statuses = (
                "[(sp)-[n:NEAR]->(p:Parking) | CASE WHEN p.access IS NOT NULL AND "
                "NOT p.access IN ['yes','permissive'] THEN 'fail' WHEN p.access "
                "IS NULL OR n.walk_network_m IS NULL OR "
                "coalesce(n.walk_path_verified, false) = false THEN 'unknown' "
                "WHEN n.walk_network_m <= 300 THEN 'pass' ELSE 'fail' END]"
            )
            return _fragment("graph_05", statuses=statuses)
        if attr in ("max_sac", "max_mtb"):
            key, cap = ("sac" if attr == "max_sac" else "mtb"), self.bind(c.value)
            legs = self.graph_legs(c)
            return _fragment("graph_06", legs=legs, key=key, cap=cap)
        raise ValueError("unregistered graph fragment")

    def sql_legs(self, c: Condition) -> str:
        scope = (
            f" WHERE l->>'role' = {self.bind(c.scope)}"
            if c.scope in ("outbound", "return")
            else ""
        )
        return _fragment("reviewed_002", scope=scope)

    def sql(self, c: Condition) -> str:
        attr = c.attribute
        legs = f"({self.sql_legs(c)}) AS legs"
        if attr in ("distance_m", "ascent_m", "est_min"):
            field = f"est_min_{c.pace}" if attr == "est_min" else attr
            if attr == "est_min" and c.pace == "bike":
                low = _fragment("sql_01", legs=legs, field="est_min_bike_min")
                high = _fragment("sql_01", legs=legs, field="est_min_bike_max")
                return self.interval(low, high, c)
            value = _fragment("sql_01", field=field, legs=legs)
            return self.comparison(value, c)
        if attr in ("possible_asphalt_share", "paved_share"):
            cap = self.bind(c.value)
            known = "coalesce((l->'surface'->>'asphalt')::double precision,0)"
            if attr == "paved_share":
                known += (
                    " + coalesce((l->'surface'->>'paved_other')::double precision,0)"
                )
            upper = known + (
                " + coalesce((l->'surface'->>'paved_generic')::double "
                "precision,0) + coalesce((l->'surface'->>'untagged')::double "
                "precision,0)"
            )
            d = "(l->>'distance_m')::double precision"
            if c.scope == "whole":
                return _fragment(
                    "sql_07", known=known, d=d, cap=cap, upper=upper, legs=legs
                )
            status = _fragment("sql_02", known=known, d=d, cap=cap, upper=upper)
            return _fragment("sql_03", status=status, legs=legs)
        if attr in ("target_type", "target_poi"):
            value = self.bind(c.value)
            if attr == "target_poi":
                return _fragment("target_sql_poi", value=value)
            return _fragment("target_sql_type", value=value)
        if attr in ("visits_type", "visits_poi", "visits_order"):

            def positions(target: str) -> str:
                value = self.bind(target)
                return _fragment("reviewed_007", legs=legs, value=value)

            if attr == "visits_order":
                left, right = positions(c.value[0]), positions(c.value[1])
                predicate = _fragment("reviewed_008", left=left, right=right)
            else:
                predicate = f"EXISTS ({positions(c.value)})"
            return f"CASE WHEN {predicate} THEN 'pass' ELSE 'fail' END"
        if attr == "uses_trail":
            value = self.bind(c.value)
            predicate = _fragment("sql_04", value=value)
            return f"CASE WHEN {predicate} THEN 'pass' ELSE 'fail' END"
        if attr == "shape":
            return _fragment("reviewed_004", value_0=self.bind(c.value))
        if attr == "start_parking":
            status = (
                "CASE WHEN p->>'access' IS NOT NULL AND p->>'access' NOT IN "
                "('yes','permissive') THEN 'fail' WHEN p->>'access' IS NULL OR "
                "p->>'walk_network_m' IS NULL OR "
                "(p->>'walk_path_verified')::boolean IS DISTINCT FROM true THEN "
                "'unknown' WHEN (p->>'walk_network_m')::double precision <= 300 "
                "THEN 'pass' ELSE 'fail' END"
            )
            return _fragment("sql_05", status=status)
        if attr in ("max_sac", "max_mtb"):
            key, cap = ("sac" if attr == "max_sac" else "mtb"), self.bind(c.value)
            return _fragment("sql_06", key=key, cap=cap, legs=legs)
        raise ValueError("unregistered SQL fragment")


def compile_spec(spec: SearchSpec, arm: str, *, alternatives: bool = True) -> QueryPlan:
    spec.validate()
    if arm not in ("b", "c"):
        raise ValueError("this compiler serves B and C only")
    if spec.operation not in ("find_routes", "diagnose_no_match"):
        raise ValueError("operation needs its dedicated product tool")
    ir = lower(spec)
    fragments = Fragments("cypher" if arm == "b" else "sql")
    statuses = [
        (fragments.bind(c.id), fragments.leaf_status(c), fragments.bind(c.relaxable))
        for c in ir.conditions
    ]
    params = {
        **fragments.params,
        "release": spec.release_id,
        "territory": spec.territory_id,
        "character": spec.character_id,
        "starts": list(spec.start_ids),
        "label": spec.start_label,
        "excluded": list(spec.exclude_route_ids),
        "use_availability": spec.use_availability,
        "alternatives": alternatives,
        "limit": 100,
    }
    if arm == "b":
        filters = [
            "rv.release_id = $release",
            "rv.territory_id = $territory",
            "rv.publication_approved = true",
            "rv.revoked = false",
            "sp.review_status = 'approved'",
            "a.character_id = $character",
            "a.result = 'compatible'",
            "a.review_status = 'approved'",
            "a.current = true",
            "a.hard_pass = true",
            "NOT rv.route_id IN $excluded",
        ]
        if spec.start_ids:
            filters.append("sp.start_id IN $starts")
        if spec.start_label:
            filters.append(
                "EXISTS { MATCH (sp)-[:SERVES]->(sl:StartLabel) WHERE sl.label_id "
                "= $label }"
            )
        if spec.use_availability:
            filters.append("r.availability = 'open'")
        nodes = ", ".join(
            f"{{id: {i}, status: ({s}), relaxable: {r}}}" for i, s, r in statuses
        )
        query = (
            "MATCH (rv:RouteVersion)-[:VERSION_OF]->(r:Route) MATCH "
            "(rv)-[:STARTS_AT]->(sp:StartPoint) MATCH "
            "(rv)-[:HAS_ASSESSMENT]->(a:Assessment) WHERE "
        ) + " AND ".join(filters)
        query += " " + _fragment("compile_spec_01", nodes=nodes)
    else:
        rows = ", ".join(
            _fragment("reviewed_009", i=i, s=s, r=r) for i, s, r in statuses
        )
        filters = [
            "f.release_id = %(release)s",
            "f.territory_id = %(territory)s",
            "f.character_id = %(character)s",
            "f.review_status = 'approved'",
            "f.compatible AND f.hard_pass AND f.current",
            "f.publication_approved AND NOT f.revoked",
            "NOT (f.route_id = ANY(%(excluded)s::text[]))",
        ]
        if spec.start_ids:
            filters.append("f.start_id = ANY(%(starts)s::text[])")
        if spec.start_label:
            filters.append("f.serves @> ARRAY[%(label)s]::text[]")
        if spec.use_availability:
            filters.append("f.availability = 'open'")
        query = (
            "SELECT route_id, version, differences FROM (SELECT f.route_id, "
            "f.version, "
        )
        query += _fragment("compile_spec_02", rows=rows) + " " + " AND ".join(filters)
        query += (
            ") AS candidates WHERE jsonb_array_length(differences) "
            "= 0 OR (%(alternatives)s AND "
            "jsonb_array_length(differences) = 1 AND "
            "(differences->0->>'relaxable')::boolean) ORDER BY "
            "jsonb_array_length(differences), route_id LIMIT "
            "%(limit)s"
        )
    if len(query.encode()) > 65536:
        raise ValueError("compiled query exceeds policy size")
    return QueryPlan(
        arm,
        query,
        params,
        spec.digest,
        tuple(c.id for c in spec.conditions),
        tuple(c.as_dict() for c in spec.conditions),
        search_spec=spec.as_dict(),
    )


def spec_from_plan(plan: QueryPlan) -> SearchSpec:
    """Reconstruct only the closed contract, never identifiers from query text."""
    if plan.search_spec is None:
        raise ValueError("query plan lacks its complete validated demand")
    spec = SearchSpec.from_dict(plan.search_spec)
    if plan.readback != tuple(
        c.as_dict() for c in spec.conditions
    ) or plan.condition_ids != tuple(c.id for c in spec.conditions):
        raise ValueError("query plan readback mismatch")
    spec.validate()
    if spec.digest != plan.demand_hash:
        raise ValueError("query plan demand hash mismatch")
    return spec


def verify_compiled(plan: QueryPlan) -> SearchSpec:
    if plan.arm not in ("b", "c"):
        raise ValueError("not a compiled arm")
    spec = spec_from_plan(plan)
    expected = compile_spec(
        spec, plan.arm, alternatives=plan.parameters.get("alternatives", True)
    )
    if plan != expected:
        raise ValueError("compiled query/parameter policy mismatch")
    return spec
