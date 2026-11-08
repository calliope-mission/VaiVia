"""Versioned catalogue search semantics shared by serving implementations.

No database, model or geometry construction. Three-valued conditions are kept
separate from character approval. Source fixtures/oracle never import this file.
"""

from __future__ import annotations

import math
import re
from dataclasses import asdict, dataclass, replace
from enum import StrEnum
from typing import Any

from .catalogue import content_hash

CONTRACT_VERSION = "reviewed-2026-11-07-v1"
CHARACTERS = frozenset({"family_1h", "bike_1h", "summit_2h", "nature_to_restaurant"})
UNITS = {
    "est_min": "min",
    "distance_m": "m",
    "ascent_m": "m",
    "possible_asphalt_share": "share",
    "paved_share": "share",
    "max_sac": "grade",
    "max_mtb": "grade",
}
ATTRIBUTES = frozenset(UNITS) | {
    "visits_type",
    "visits_poi",
    "target_type",
    "target_poi",
    "visits_order",
    "uses_trail",
    "start_parking",
    "shape",
}
SCOPES = frozenset(
    {"whole", "outbound", "return", "every_leg", "any_leg", "start", "itinerary"}
)
COMPARISONS = frozenset({"<=", "<", ">=", ">", "=", "between"})


class Verdict(StrEnum):
    PASS = "pass"
    FAIL = "fail"
    UNKNOWN = "unknown"
    NOT_APPLICABLE = "not_applicable"


def conjunction(values: list[Verdict]) -> Verdict:
    if Verdict.FAIL in values:
        return Verdict.FAIL
    return Verdict.UNKNOWN if Verdict.UNKNOWN in values else Verdict.PASS


def disjunction(values: list[Verdict]) -> Verdict:
    if Verdict.PASS in values:
        return Verdict.PASS
    return Verdict.UNKNOWN if Verdict.UNKNOWN in values else Verdict.FAIL


def negate(value: Verdict) -> Verdict:
    return {
        Verdict.PASS: Verdict.FAIL,
        Verdict.FAIL: Verdict.PASS,
        Verdict.UNKNOWN: Verdict.UNKNOWN,
    }[value]


def finite(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


@dataclass(frozen=True)
class Condition:
    id: str
    attribute: str | None = None
    op: str = "="
    value: Any = None
    unit: str | None = None
    scope: str = "whole"
    pace: str = "adult"
    origin: str = "user"
    relaxable: bool = True
    logic: str | None = None
    children: tuple[Condition, ...] = ()

    def __post_init__(self) -> None:
        if self.attribute == "start_parking" and self.value is None:
            object.__setattr__(self, "value", True)
        if isinstance(self.value, list):
            object.__setattr__(self, "value", tuple(self.value))
        if isinstance(self.children, list):
            object.__setattr__(self, "children", tuple(self.children))

    @classmethod
    def from_dict(cls, data: dict, depth: int = 0) -> Condition:
        if depth > 4:
            raise ValueError("condition nesting exceeds four levels")
        allowed = set(cls.__dataclass_fields__)
        if set(data) - allowed:
            raise ValueError("unsupported condition fields")
        d = dict(data)
        d["children"] = tuple(
            cls.from_dict(c, depth + 1) for c in d.get("children", ())
        )
        c = cls(**d)
        c.validate()
        return c

    def validate(self) -> None:
        if not self.id or not self.origin or not isinstance(self.relaxable, bool):
            raise ValueError(
                "condition needs id, origin and explicit relaxation policy"
            )
        if self.logic:
            if self.scope not in ("whole", "itinerary"):
                raise ValueError("put leg scopes on individual conditions")
            if self.logic not in ("all", "any", "not") or not self.children:
                raise ValueError("unsupported Boolean condition")
            if self.logic == "not" and len(self.children) != 1:
                raise ValueError("NOT needs exactly one child")
            if self.attribute is not None:
                raise ValueError("group cannot also be a leaf")
            return
        if self.attribute not in ATTRIBUTES or self.children:
            raise ValueError("unsupported condition attribute")
        if self.scope not in SCOPES or self.pace not in ("adult", "child", "bike"):
            raise ValueError("unsupported condition scope or pace")
        if self.scope == "every_leg" and self.attribute not in (
            "possible_asphalt_share",
            "paved_share",
            "max_sac",
            "max_mtb",
        ):
            raise ValueError("this attribute needs separate outbound/return conditions")
        if self.scope == "any_leg" and self.attribute not in (
            "visits_type",
            "visits_poi",
        ):
            raise ValueError(
                "any-leg quantification is not registered for this attribute"
            )
        if self.scope == "start" and self.attribute != "start_parking":
            raise ValueError("start scope is only registered for start facilities")
        if (
            self.attribute
            in ("possible_asphalt_share", "paved_share", "max_sac", "max_mtb")
            and self.op != "<="
        ):
            raise ValueError("attribute only supports a maximum")
        if self.attribute in UNITS:
            if self.unit != UNITS[self.attribute] or self.op not in COMPARISONS:
                raise ValueError("numeric condition needs canonical unit/operator")
            vals = self.value if self.op == "between" else [self.value]
            if (
                not isinstance(vals, (list, tuple))
                or not vals
                or not all(finite(x) and x >= 0 for x in vals)
            ):
                raise ValueError("invalid numeric condition")
            if self.op == "between" and (len(vals) != 2 or vals[0] > vals[1]):
                raise ValueError("invalid range")
            if self.unit == "share" and any(x > 1 for x in vals):
                raise ValueError("share outside 0–1")
        elif self.op != "=" or self.unit is not None:
            raise ValueError(
                "POI, shape and access predicates need equality without a numeric unit"
            )
        elif self.attribute == "start_parking" and self.value is not True:
            raise ValueError("negative parking demands use Boolean NOT")
        elif self.attribute in ("visits_type", "target_type") and self.value not in {
            "Peak",
            "FoodVenue",
            "Playground",
            "Viewpoint",
            "DrinkingWater",
            "Parking",
            "TransitStop",
            "Toilets",
            "Bench",
        }:
            raise ValueError("unregistered POI type")
        elif self.attribute == "visits_order":
            if not isinstance(self.value, (tuple, list)) or len(self.value) != 2:
                raise ValueError("visit order needs two roles or verified handles")
        elif self.attribute != "start_parking" and not isinstance(self.value, str):
            raise ValueError("condition needs a resolved value")

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class SearchSpec:
    character_id: str
    release_id: str
    territory_id: str = "parco_dei_colli"
    conditions: tuple[Condition, ...] = ()
    start_ids: tuple[str, ...] = ()
    start_label: str | None = None
    preference: str = "closest_time"
    exclude_route_ids: tuple[str, ...] = ()
    operation: str = "find_routes"
    version: str = CONTRACT_VERSION
    use_availability: bool = False
    semantic_preference: str | None = None

    def __post_init__(self) -> None:
        # An explicit AND has the same independent requirements as the top-level
        # conjunction. Count its failed leaves separately for the one-difference
        # alternative policy; keep OR/NOT grouped.
        def flatten(condition):
            condition.validate()
            if condition.logic == "all":
                for child in condition.children:
                    yield from flatten(
                        replace(
                            child, relaxable=child.relaxable and condition.relaxable
                        )
                    )
            else:
                yield condition

        object.__setattr__(
            self,
            "conditions",
            tuple(leaf for c in self.conditions for leaf in flatten(c)),
        )

    @classmethod
    def from_dict(cls, data: dict) -> SearchSpec:
        if set(data) - set(cls.__dataclass_fields__):
            raise ValueError("unsupported search fields")
        d = dict(data)
        d["conditions"] = tuple(Condition.from_dict(c) for c in d.get("conditions", ()))
        for key in ("start_ids", "exclude_route_ids"):
            d[key] = tuple(d.get(key, ()))
        s = cls(**d)
        s.validate()
        return s

    def validate(self) -> None:
        if self.version != CONTRACT_VERSION or not re.fullmatch(
            r"[a-z][a-z0-9_]{0,63}", self.character_id
        ):
            raise ValueError("unsupported contract or character")
        if not self.release_id or not self.territory_id:
            raise ValueError("server release and territory are required")
        if self.operation not in (
            "find_routes",
            "route_details",
            "compare_routes",
            "explain_match",
            "diagnose_no_match",
        ):
            raise ValueError("unsupported product operation")
        if self.preference not in (
            "closest_time",
            "easiest",
            "most_woodland",
            "least_road",
        ):
            raise ValueError("unsupported preference")
        if self.semantic_preference is not None and (
            not isinstance(self.semantic_preference, str)
            or not self.semantic_preference.strip()
            or len(self.semantic_preference) > 300
        ):
            raise ValueError("semantic preference must be bounded descriptive text")
        ids: list[str] = []

        def visit(c: Condition, depth: int = 0) -> None:
            if depth > 4:
                raise ValueError("condition nesting exceeds four levels")
            c.validate()
            ids.append(c.id)
            for child in c.children:
                visit(child, depth + 1)

        for c in self.conditions:
            visit(c)
        if len(ids) > 32 or len(ids) != len(set(ids)):
            raise ValueError("at most 32 uniquely identified conditions")
        if len(self.start_ids) > 100 or len(self.exclude_route_ids) > 100:
            raise ValueError("too many verified handles")

    def as_dict(self) -> dict:
        return asdict(self)

    @property
    def digest(self) -> str:
        return content_hash(self.as_dict())


def compare(actual: Any, op: str, expected: Any) -> Verdict:
    if not finite(actual):
        return Verdict.UNKNOWN
    predicates = {
        "<=": lambda: actual <= expected,
        "<": lambda: actual < expected,
        ">=": lambda: actual >= expected,
        ">": lambda: actual > expected,
        "=": lambda: actual == expected,
        "between": lambda: expected[0] <= actual <= expected[1],
    }
    return Verdict.PASS if predicates[op]() else Verdict.FAIL


def compare_interval(lower: float | None, upper: float | None, c: Condition) -> Verdict:
    if not finite(lower) or not finite(upper) or lower > upper:
        return Verdict.UNKNOWN
    if (
        compare(lower, c.op, c.value) == Verdict.PASS
        and compare(upper, c.op, c.value) == Verdict.PASS
    ):
        return Verdict.PASS
    if c.op == "between":
        return (
            Verdict.FAIL
            if upper < c.value[0] or lower > c.value[1]
            else Verdict.UNKNOWN
        )
    if c.op == "=":
        return Verdict.FAIL if c.value < lower or c.value > upper else Verdict.UNKNOWN
    if (
        compare(lower, c.op, c.value) == Verdict.FAIL
        and compare(upper, c.op, c.value) == Verdict.FAIL
    ):
        return Verdict.FAIL
    return Verdict.UNKNOWN


def scoped_legs(route: dict, scope: str) -> list[dict]:
    legs = route.get("legs", [])
    if scope in ("whole", "every_leg", "any_leg", "itinerary"):
        return legs
    return [l for l in legs if l["role"] == scope]


def metric(route: dict, c: Condition) -> float | None:
    legs = scoped_legs(route, c.scope)
    if not legs:
        return None
    field = f"est_min_{c.pace}" if c.attribute == "est_min" else c.attribute
    values = [l.get(field) for l in legs]
    return sum(values) if all(finite(v) for v in values) else None


def surface_verdict(legs: list[dict], paved: bool, cap: float, whole: bool) -> Verdict:
    if not legs:
        return Verdict.UNKNOWN
    if whole:
        surface: dict[str, float] = {}
        for leg in legs:
            for k, value in leg.get("surface", {}).items():
                surface[k] = surface.get(k, 0) + value
        legs = [{"distance_m": sum(l["distance_m"] for l in legs), "surface": surface}]
    results = []
    for leg in legs:
        d, s = leg.get("distance_m"), leg.get("surface", {})
        if (
            not finite(d)
            or d <= 0
            or not s
            or not math.isclose(sum(s.values()), d, abs_tol=1e-5)
        ):
            results.append(Verdict.UNKNOWN)
            continue
        known = s.get("asphalt", 0) + (s.get("paved_other", 0) if paved else 0)
        upper = known + s.get("paved_generic", 0) + s.get("untagged", 0)
        results.append(
            Verdict.FAIL
            if known / d > cap
            else Verdict.PASS if upper / d <= cap else Verdict.UNKNOWN
        )
    return conjunction(results)


def evaluate(route: dict, c: Condition) -> Verdict:
    if c.logic:
        vals = [evaluate(route, child) for child in c.children]
        return {"all": conjunction, "any": disjunction, "not": lambda v: negate(v[0])}[
            c.logic
        ](vals)
    legs = scoped_legs(route, c.scope)
    if c.attribute == "est_min" and c.pace == "bike":
        if not legs:
            return Verdict.UNKNOWN
        lows = [leg.get("est_min_bike_min") for leg in legs]
        highs = [leg.get("est_min_bike_max") for leg in legs]
        low = sum(lows) if all(finite(v) for v in lows) else None
        high = sum(highs) if all(finite(v) for v in highs) else None
        return compare_interval(low, high, c)
    if c.attribute in ("distance_m", "ascent_m", "est_min"):
        return compare(metric(route, c), c.op, c.value)
    if c.attribute in ("possible_asphalt_share", "paved_share"):
        return surface_verdict(
            legs, c.attribute == "paved_share", c.value, c.scope == "whole"
        )
    if c.attribute in ("target_type", "target_poi"):
        target = route.get("target")
        if not target:
            return Verdict.FAIL
        if c.attribute == "target_poi":
            return Verdict.PASS if target == c.value else Verdict.FAIL
        poi = next((p for p in route.get("pois", []) if p["id"] == target), None)
        if poi is None or not poi.get("types"):
            return Verdict.UNKNOWN
        return Verdict.PASS if c.value in poi["types"] else Verdict.FAIL
    visits = [v for l in legs for v in l.get("visits", [])]

    def matches(v: dict, target: str) -> bool:
        return v.get("poi_id") == target or target in v.get("types", [])

    if c.attribute in ("visits_type", "visits_poi"):
        return (
            Verdict.PASS if any(matches(v, c.value) for v in visits) else Verdict.FAIL
        )
    if c.attribute == "visits_order":
        positions = [
            [v["itin_pos_m"] for v in visits if matches(v, target)]
            for target in c.value
        ]
        return (
            Verdict.PASS
            if all(positions) and min(positions[0]) < min(positions[1])
            else Verdict.FAIL
        )
    if c.attribute == "uses_trail":
        return (
            Verdict.PASS
            if any(
                t["ref"] == c.value and t["shared_m"] >= 100
                for t in route.get("trails", [])
            )
            else Verdict.FAIL
        )
    if c.attribute == "shape":
        return Verdict.PASS if route.get("shape") == c.value else Verdict.FAIL
    if c.attribute == "start_parking":
        results = []
        for p in route.get("start", {}).get("parking", []):
            if p.get("access") not in (None, "yes", "permissive"):
                results.append(Verdict.FAIL)
            elif (
                p.get("access") is None
                or p.get("walk_network_m") is None
                or not p.get("walk_path_verified")
            ):
                results.append(Verdict.UNKNOWN)
            else:
                results.append(compare(p["walk_network_m"], "<=", 300))
        return disjunction(results)
    if c.attribute in ("max_sac", "max_mtb"):
        key = "sac" if c.attribute == "max_sac" else "mtb"
        if not legs:
            return Verdict.UNKNOWN
        values = [l.get(f"{key}_max") for l in legs]
        if any(finite(v) and v > c.value for v in values):
            return Verdict.FAIL
        if any(v is None for v in values) or any(
            l.get(f"{key}_unknown_m", 0) for l in legs
        ):
            return Verdict.UNKNOWN
        return Verdict.PASS
    raise ValueError("unregistered condition")


def eligible(route: dict, spec: SearchSpec) -> bool:
    a = route.get("assessments", {}).get(spec.character_id, {})
    return bool(
        route.get("release_id") == spec.release_id
        and route.get("territory_id") == spec.territory_id
        and route.get("publication_approved") is True
        and route.get("revoked") is False
        and (not spec.use_availability or route.get("availability") == "open")
        and route.get("start", {}).get("review_status") == "approved"
        and (not spec.start_ids or route["start"]["id"] in spec.start_ids)
        and (
            not spec.start_label or spec.start_label in route["start"].get("serves", [])
        )
        and route["route_id"] not in spec.exclude_route_ids
        and a.get("result") == "compatible"
        and a.get("review_status") == "approved"
        and a.get("current") is True
        and a.get("rules")
        and all(r["status"] in ("pass", "not_applicable") for r in a["rules"])
    )


def classify(route: dict, spec: SearchSpec) -> dict | None:
    if not eligible(route, spec):
        return None
    differences = [
        {"id": c.id, "status": status.value, "relaxable": c.relaxable}
        for c in spec.conditions
        if (status := evaluate(route, c)) != Verdict.PASS
    ]
    if len(differences) > 1 or any(not d["relaxable"] for d in differences):
        return None
    return {
        "route_id": route["route_id"],
        "version": route["version"],
        "match_kind": "alternative" if differences else "strict",
        "differences": differences,
    }
