"""A's deterministic product guard over the pinned Neo4j parse tree.

The model may reorder matches/conjuncts and implement positive POI requirements
as connected joins. Every remaining predicate must prove an exact demand field.
No untrusted string is executed: the parser's canonical rendering is returned.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from threading import RLock

import httpx
from vaivia_routes.catalogue_contract import SearchSpec

from .compiler import Fragments, QueryPlan, _fragment


class GuardRejected(ValueError):
    pass


def tokens(node: dict) -> tuple[str, ...]:
    if "token" in node:
        return (node["text"],)
    return tuple(t for child in node.get("children", ()) for t in tokens(child))


def descendants(node: dict, rule: str) -> list[dict]:
    result = [node] if node.get("rule") == rule else []
    for child in node.get("children", ()):
        result.extend(descendants(child, rule))
    return result


def transparent(node: dict) -> dict:
    while "token" not in node:
        children = node.get("children", ())
        if len(children) == 1:
            node = children[0]
        elif (
            len(children) == 3
            and tokens(children[0]) == ("(",)
            and tokens(children[-1]) == (")",)
        ):
            node = children[1]
        else:
            break
    return node


def conjuncts(node: dict) -> list[tuple[str, ...]]:
    node = transparent(node)
    children = node.get("children", ())
    if any(tokens(c) == ("AND",) for c in children):
        return [
            value for c in children if tokens(c) != ("AND",) for value in conjuncts(c)
        ]
    return [tokens(node)]


def top_clauses(tree: dict) -> list[dict]:
    if tree.get("rule") == "singleQuery":
        return [c for c in tree["children"] if c.get("rule") == "clause"]
    for child in tree.get("children", ()):
        result = top_clauses(child)
        if result:
            return result
    return []


@dataclass
class CypherGuard:
    parser_url: str
    grammar_version: str = "5.26.29"
    _cache: dict = field(default_factory=dict, repr=False)
    _cache_lock: object = field(default_factory=RLock, repr=False)

    def trusted_parse(self, query: str) -> dict:
        return self.parse(query)

    def parse(self, query: str) -> dict:
        if not isinstance(query, str) or len(query.encode()) > 60000:
            raise GuardRejected("query_size")
        with self._cache_lock:
            key = (self.parser_url, self.grammar_version, query)
            if key in self._cache:
                return self._cache[key]
            parsed = self._parse_uncached(query)
            if len(self._cache) >= 64:
                self._cache.clear()
            # Cache only byte-identical input. Reprinted text is parsed and
            # checked independently at the executor boundary.
            self._cache[key] = parsed
            return parsed

    def _parse_uncached(self, query: str) -> dict:
        try:
            response = httpx.post(
                self.parser_url.rstrip("/") + "/parse", json={"query": query}, timeout=3
            )
            response.raise_for_status()
            if len(response.content) > 8 * 1024 * 1024:
                raise GuardRejected("tree_size")
            parsed = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise GuardRejected("parse_unavailable_or_rejected") from exc
        if parsed.get("grammar_version") != self.grammar_version:
            raise GuardRejected("grammar_version")
        return parsed

    def prepare(
        self, spec: SearchSpec
    ) -> tuple[str, dict, list[tuple[str, tuple[str, ...]]]]:
        spec.validate()
        if spec.operation != "find_routes":
            raise GuardRejected("operation_not_in_A_grammar")
        f = Fragments("cypher")
        conditions = []
        for c in spec.conditions:
            expression = f.leaf_status(c)
            conditions.append((c.id, expression))
        base = [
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
            base.append("sp.start_id IN $starts")
        if spec.start_label:
            base.append(
                "EXISTS { MATCH (sp)-[:SERVES]->(sl:StartLabel) WHERE sl.label_id "
                "= $label }"
            )
        if spec.use_availability:
            base.append("r.availability = 'open'")
        matches = (
            "MATCH (rv:RouteVersion)-[:VERSION_OF]->(r:Route) MATCH "
            "(rv)-[:STARTS_AT]->(sp:StartPoint) MATCH "
            "(rv)-[:HAS_ASSESSMENT]->(a:Assessment)"
        )
        predicates = base + [f"({text}) = $pass" for _, text in conditions]
        query = (
            matches
            + " WHERE "
            + " AND ".join(predicates)
            + (
                " RETURN rv.route_id AS route_id, rv.version AS version ORDER BY "
                "route_id LIMIT $limit"
            )
        )
        params = {
            **f.params,
            "release": spec.release_id,
            "territory": spec.territory_id,
            "character": spec.character_id,
            "starts": list(spec.start_ids),
            "label": spec.start_label,
            "excluded": list(spec.exclude_route_ids),
            "pass": "pass",
            "limit": 100,
            "use_availability": spec.use_availability,
        }
        return query, params, conditions

    def admit(self, query: str, spec: SearchSpec) -> QueryPlan:
        expected, params, conditions = self.prepare(spec)
        parsed = self.parse(query)
        trusted = self.trusted_parse(expected)
        clauses = top_clauses(parsed["tree"])
        canonical_clauses = top_clauses(trusted["tree"])
        if not clauses or len(clauses) > 8:
            raise GuardRejected("clause_count")

        def shape(clause: dict) -> tuple[str, ...]:
            body = clause["children"][0]
            return tuple(
                t
                for c in body.get("children", ())
                if c.get("rule") != "whereClause"
                for t in tokens(c)
            )

        root_patterns = Counter(shape(c) for c in canonical_clauses[:-1])
        actual_conditions = []
        extras = []
        for clause in clauses[:-1]:
            if (
                len(clause.get("children", ())) != 1
                or clause["children"][0].get("rule") != "matchClause"
            ):
                raise GuardRejected("clause_not_product_read")
            match = shape(clause)
            if root_patterns[match] > 0:
                root_patterns[match] -= 1
            else:
                extras.append(match)
            for where in descendants(clause["children"][0], "whereClause")[:1]:
                actual_conditions += conjuncts(where["children"][-1])
        if any(root_patterns.values()):
            raise GuardRejected("scope_binding")
        expected_terms = []
        for clause in canonical_clauses[:-1]:
            for where in descendants(clause["children"][0], "whereClause")[:1]:
                expected_terms += conjuncts(where["children"][-1])
        required = Counter(expected_terms)
        # Alternative admissible structure: positive top-level visit requirements
        # may be implemented by a connected, role-labelled mandatory join.
        for index, c in enumerate(spec.conditions):
            if c.attribute != "visits_type" or c.scope not in (
                "whole",
                "any_leg",
                "itinerary",
            ):
                continue
            typ = c.value
            if typ not in (
                "Peak",
                "Viewpoint",
                "Playground",
                "DrinkingWater",
                "FoodVenue",
                "Toilets",
                "Bench",
            ):
                continue
            pattern = self.trusted_parse(
                _fragment("reviewed_011", index=index, typ=typ)
            )
            join = shape(top_clauses(pattern["tree"])[0])
            if join in extras:
                extras.remove(join)
                condition_query = self.trusted_parse(
                    "MATCH (rv:RouteVersion) WHERE ("
                    + conditions[index][1]
                    + ") = $pass RETURN rv.route_id"
                )
                term = conjuncts(
                    descendants(condition_query["tree"], "whereClause")[0]["children"][
                        -1
                    ]
                )[0]
                required[term] -= 1
        if extras or Counter(actual_conditions) != +required:
            raise GuardRejected("predicate_not_demand_or_missing")
        if tokens(clauses[-1]) != tokens(canonical_clauses[-1]):
            raise GuardRejected("projection_order_or_limit")
        # Extra statement/query parts cannot hide outside the admitted singleQuery.
        full = tuple(t for t in tokens(parsed["tree"]) if t not in ("<EOF>", ";"))
        admitted = tuple(t for c in clauses for t in tokens(c))
        if full != admitted:
            raise GuardRejected("query_outside_admitted_clauses")
        model_params = {
            t["text"]
            for i, t in enumerate(parsed["tokens"])
            if i and parsed["tokens"][i - 1]["kind"] == "DOLLAR"
        }
        if not model_params <= set(params):
            raise GuardRejected("parameter_not_bound")
        return QueryPlan(
            "a",
            parsed["canonical"],
            params,
            spec.digest,
            tuple(c.id for c in spec.conditions),
            tuple(c.as_dict() for c in spec.conditions),
            "A-product-grammar-v1",
            search_spec=spec.as_dict(),
        )
