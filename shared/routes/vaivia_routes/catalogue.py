"""Catalogue rules shared by offline generation and request-time verification.

No I/O other than configuration loading, no LLM, and no route drawing here.
Unknown required facts fail closed. All shares are length-weighted fractions.
"""

from __future__ import annotations

import hashlib
import json
import math
import unicodedata
from itertools import pairwise
from pathlib import Path
from typing import Any

import yaml

PAVED = frozenset(
    {
        "asphalt",
        "concrete",
        "concrete:plates",
        "concrete:lanes",
        "paved",
        "paving_stones",
        "sett",
        "cobblestone",
        "metal",
        "wood",
    }
)
GRAVEL = frozenset({"gravel", "fine_gravel", "compacted", "pebblestone"})
GROUND = frozenset(
    {
        "ground",
        "dirt",
        "earth",
        "grass",
        "mud",
        "sand",
        "unpaved",
        "rock",
        "stone",
        "woodchips",
        "clay",
    }
)
OPS = frozenset({"max", "min", "equals", "in", "contains", "contains_all"})


def canonical(value: Any) -> str:
    # PostgreSQL JSONB discards the sign of negative zero. Canonical hashes
    # must survive an authoritative-store round trip unchanged.
    def normalized(item: Any) -> Any:
        if isinstance(item, float) and item == 0:
            return 0.0
        if isinstance(item, dict):
            return {k: normalized(v) for k, v in item.items()}
        if isinstance(item, (list, tuple)):
            return [normalized(v) for v in item]
        return item

    return json.dumps(
        normalized(value),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def content_hash(value: Any) -> str:
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def load_registry(path: str | Path) -> dict:
    registry = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if registry.get("schema_version") not in (1, 2) or not registry.get("characters"):
        raise ValueError("unsupported or empty character registry")
    for key, character in registry["characters"].items():
        if not isinstance(key, str) or not character.get("description"):
            raise ValueError("characters need public keys and descriptions")
        lo, hi = character["duration_minutes"]
        if not 0 < lo <= hi:
            raise ValueError("invalid duration band")
        for rule in character["rules"]:
            if rule["op"] not in OPS or not isinstance(rule["field"], str):
                raise ValueError("invalid declarative predicate")
    return registry


def violations(facts: dict, rules: list[dict]) -> list[str]:
    failures = []
    for rule in rules:
        field, op, expected = rule["field"], rule["op"], rule["value"]
        actual = facts.get(field)
        valid = actual is not None
        if isinstance(actual, float) and not math.isfinite(actual):
            valid = False
        if valid:
            if op == "max":
                valid = not isinstance(actual, bool) and actual <= expected
            elif op == "min":
                valid = not isinstance(actual, bool) and actual >= expected
            elif op == "equals":
                valid = actual == expected
            elif op == "in":
                valid = actual in expected
            elif op == "contains":
                valid = expected in actual
            elif op == "contains_all":
                valid = all(item in actual for item in expected)
            else:
                raise ValueError(f"unsupported rule operator {op}")
        if not valid:
            reason = "unknown" if actual is None else canonical(actual)
            failures.append(f"{field}: {reason}; requires {op} {canonical(expected)}")
    return failures


def surface_facts(distribution: dict[str, float]) -> dict[str, float]:
    if not distribution or any(
        not math.isfinite(v) or v < 0 for v in distribution.values()
    ):
        raise ValueError("invalid surface distribution")
    if not math.isclose(sum(distribution.values()), 1, abs_tol=1e-6):
        raise ValueError("surface shares must include unknown length and sum to one")
    unknown = sum(
        v for k, v in distribution.items() if k not in PAVED | GRAVEL | GROUND
    )
    asphalt = distribution.get("asphalt", 0)
    paved = sum(v for k, v in distribution.items() if k in PAVED)
    return {
        "asphalt_share": asphalt,
        "paved_share": paved,
        "unknown_surface_share": unknown,
        "gravel_share": sum(v for k, v in distribution.items() if k in GRAVEL),
        "asphalt_upper_share": min(1, asphalt + distribution.get("paved", 0) + unknown),
        "paved_upper_share": min(1, paved + unknown),
    }


def walk_minutes(
    distance_m: float, ascent_m: float | None, descent_m: float | None, model: dict
) -> float | None:
    if ascent_m is None or descent_m is None:
        return None
    if any(not math.isfinite(x) or x < 0 for x in (distance_m, ascent_m, descent_m)):
        raise ValueError("invalid distance/elevation")
    horizontal = distance_m / 1000 / model["flat_kmh"]
    vertical = ascent_m / model["ascent_mh"] + descent_m / model["descent_mh"]
    return 60 * (max(horizontal, vertical) + min(horizontal, vertical) / 2)


def bike_minutes(samples: list[dict], model: dict) -> float | None:
    total = 0.0
    if not samples:
        return None
    for sample in samples:
        g, length = sample.get("gradient"), sample["length_m"]
        if g is None:
            return None
        if not math.isfinite(g) or not math.isfinite(length) or length < 0:
            raise ValueError("invalid bike sample")
        surface = sample.get("surface")
        group = (
            "paved"
            if surface in PAVED
            else (
                "gravel"
                if surface in GRAVEL
                else "ground" if surface in GROUND else "unknown"
            )
        )
        bands = model.get(
            "gradient_bands",
            [
                {
                    "max_absolute_gradient": 0.02,
                    "uphill_factor": 1,
                    "downhill_factor": 1,
                },
                {
                    "max_absolute_gradient": 0.05,
                    "uphill_factor": 0.75,
                    "downhill_factor": 1.1,
                },
                {
                    "max_absolute_gradient": 0.1,
                    "uphill_factor": 0.5,
                    "downhill_factor": 0.9,
                },
                {
                    "max_absolute_gradient": None,
                    "uphill_factor": 0.3,
                    "downhill_factor": 0.6,
                },
            ],
        )
        band = next(
            b
            for b in bands
            if b["max_absolute_gradient"] is None
            or abs(g) <= b["max_absolute_gradient"]
        )
        factor = band["uphill_factor" if g >= 0 else "downhill_factor"]
        speed = min(
            model["maximum_kmh"],
            max(model["minimum_kmh"], model["flat_kmh"][group] * factor),
        )
        total += length / 1000 / speed * 60
    return total


def estimated_minutes(facts: dict, character: dict, registry: dict) -> float | None:
    key = character["time_model"]
    models = registry["time_models"]
    if key == "bike":
        return bike_minutes(facts.get("bike_samples", []), models[key])
    model = models[key]
    multiplier = model.get("multiplier", 1)
    if "base" in model:
        model = models[model["base"]]
    if model.get("aggregation") == "per_section":
        sections = facts.get("walk_sections")
        if sections is None:
            return None
        values = [
            walk_minutes(s["distance_m"], s.get("ascent_m"), s.get("descent_m"), model)
            for s in sections
        ]
        value = sum(values) if values and all(v is not None for v in values) else None
    else:
        value = walk_minutes(
            facts["distance_m"], facts.get("ascent_m"), facts.get("descent_m"), model
        )
    return None if value is None else value * multiplier


def character_failures(facts: dict, character: dict, registry: dict) -> list[str]:
    if registry.get("schema_version", 1) >= 2:
        key = next(
            (k for k, value in registry["characters"].items() if value == character),
            None,
        )
        if key:
            assessment = assess_character(facts, key, registry)
            return [
                f"{r['field']}: {r['status']}; requires {r['op']} {canonical(r['limit'])}"
                for r in assessment["rules"]
                if r["status"] not in ("pass", "not_applicable")
            ]
    prepared = dict(facts)
    prepared["estimated_minutes"] = estimated_minutes(facts, character, registry)
    lo, hi = character["duration_minutes"]
    rules = [
        *registry["common_rules"],
        *character["rules"],
        {"field": "estimated_minutes", "op": "min", "value": lo},
        {"field": "estimated_minutes", "op": "max", "value": hi},
    ]
    return violations(prepared, rules)


def catalogue_id(territory: str, start: str, character: str, geometry_id: str) -> str:
    return "pc1-" + content_hash([territory, start, character, geometry_id])[:24]


def shared_fraction(a: dict[str, float], b: dict[str, float]) -> float:
    denominator = min(sum(a.values()), sum(b.values()))
    if denominator <= 0:
        return 1.0
    return sum(min(a[k], b[k]) for k in a.keys() & b.keys()) / denominator


def keep_distinct(
    rows: list[dict], maximum: int = 3, overlap: float = 0.4
) -> list[dict]:
    kept = []
    for row in sorted(rows, key=lambda r: (-r["score"], r["route_id"])):
        if all(
            row.get("overlap_with", {}).get(
                other["route_id"], shared_fraction(row["ground"], other["ground"])
            )
            < overlap
            for other in kept
        ):
            kept.append(row)
            if len(kept) >= maximum:
                break
    return kept


def nature_score(
    facts: dict, character: dict, registry: dict | None = None
) -> tuple[float, dict]:
    features = set(facts.get("features", []))
    preferred = character.get("prefer", [])
    defaults = {
        "landscape": 0.35,
        "unpaved": 0.30,
        "viewpoint": 0.15,
        "character": 0.20,
        "road_penalty": 0.20,
        "asphalt_penalty": 0.15,
        "character_asphalt_penalty": 0.25,
    }
    weights = {
        **defaults,
        **(registry or {}).get("scoring", {}),
        **character.get("scoring", {}),
    }
    parts = {
        "landscape": (
            weights["landscape"]
            * min(
                1,
                (
                    (facts.get("nature_share_lower") or 0)
                    if character.get("countryside")
                    else facts.get("forest_share", 0) + facts.get("meadow_share", 0)
                ),
            )
        ),
        "unpaved": weights["unpaved"] * max(0, 1 - facts["paved_upper_share"]),
        "viewpoint": weights["viewpoint"] * ("viewpoint" in features),
        "character": (
            weights["character"]
            * sum(p in features for p in preferred)
            / max(1, len(preferred))
        ),
        "road_penalty": -weights["road_penalty"]
        * (
            (facts.get("street_share_upper") or 0)
            if character.get("countryside")
            else facts.get("road_share", 0)
        ),
        "asphalt_penalty": -weights["asphalt_penalty"] * facts["asphalt_upper_share"],
    }
    target = character.get("preference_targets", {}).get("asphalt_share_max")
    if target is not None:
        parts["character_asphalt_penalty"] = -weights[
            "character_asphalt_penalty"
        ] * max(0, facts["asphalt_upper_share"] - target)
    if character.get("preference_targets", {}).get("preferred_shape") == facts.get(
        "shape"
    ):
        parts["preferred_shape"] = weights.get("preferred_shape", 0.1)
    return sum(parts.values()), parts


def configuration_hash(character: dict, registry: dict) -> str:
    """Only the models and rules this character actually consumes invalidate it."""
    models = {}
    key = character["time_model"]
    while key not in models:
        models[key] = registry["time_models"][key]
        if "base" not in models[key]:
            break
        key = models[key]["base"]
    return content_hash(
        {
            "character": character,
            "models": models,
            **(
                {
                    "time_model_version": registry.get("time_model_version"),
                    "elevation_method_version": registry.get(
                        "elevation_method_version"
                    ),
                }
                if registry.get("schema_version", 1) >= 2
                else {}
            ),
            "common_rules": registry["common_rules"],
            "scoring": registry.get("scoring", {}),
            "segment_aggregates": {
                r["field"]: registry["segment_aggregates"][r["field"]]
                for r in character["rules"]
                if r["field"] in registry.get("segment_aggregates", {})
            },
        }
    )


def direction_allowed(tags: dict, activity: str, forward: bool) -> bool | None:
    """An explicit mode-specific one-way always controls the walked sense."""
    if activity == "bike":
        value = tags.get(
            "oneway:bicycle",
            tags.get(
                "oneway",
                "yes" if tags.get("junction") in ("roundabout", "circular") else "no",
            ),
        )
    else:
        value = tags.get("oneway:foot", "no")
    if value in ("yes", "true", "1"):
        return forward
    if value == "-1":
        return not forward
    if value in ("no", "false", "0"):
        return True
    return None


def segment_legality(
    tags: dict,
    routable: bool,
    evidence: dict,
    activity: str,
    forward: bool,
    *,
    barrier_clear: bool | None = True,
) -> bool | None:
    """All independent access evidence survives cross-character assessment."""
    conditional = any(":conditional" in key for key in tags) or tags.get("access") in (
        "destination",
        "customers",
    )
    values = [
        routable,
        direction_allowed(tags, activity, forward),
        evidence.get("conditionals_resolved") if conditional else True,
        barrier_clear,
    ]
    if activity == "bike":
        values.extend(
            [
                (
                    True
                    if tags.get("bicycle") in ("yes", "designated", "permissive")
                    or evidence.get("bicycle_legal_entire_route") is True
                    else None
                ),
                evidence.get("park_cycling_rules_verified"),
            ]
        )
    return all_evidence(values)


def aggregate_segment_facts(segments: list[dict], definitions: dict) -> dict:
    """Config-defined tag/evidence reducers for future dog/stroller characters.

    Unknown is propagated; explicit forbiddance always wins an all reducer.
    Metadata facts cannot override geometry, legality or existing measured facts.
    """
    result = {}
    for field, definition in definitions.items():
        values = []
        for segment in segments:
            snapshot = segment["snapshot"]
            raw = snapshot["tags"].get(definition["source_tag"])
            if raw in definition.get("values", {}):
                value = definition["values"][raw]
            elif field in snapshot.get("evidence", {}):
                value = snapshot["evidence"][field]
            elif definition.get("numeric"):
                try:
                    value = float(raw)
                except (ValueError, TypeError):
                    value = None
                if value is not None and (not math.isfinite(value) or value < 0):
                    value = None
            else:
                value = definition.get("values", {}).get(raw)
            values.append(value)
        reducer = definition["reducer"]
        if reducer == "all":
            result[field] = (
                False
                if any(v is False for v in values)
                else (
                    None
                    if not values or any(v is None for v in values)
                    else all(v is True for v in values)
                )
            )
        elif reducer in ("min", "max"):
            result[field] = (
                None
                if not values or any(v is None for v in values)
                else (min(values) if reducer == "min" else max(values))
            )
        else:
            raise ValueError("unsupported segment aggregate reducer")
    return result


def all_evidence(values: list[bool | None]) -> bool | None:
    if any(v is False for v in values):
        return False
    if not values or any(v is None for v in values):
        return None
    return all(v is True for v in values)


def normalized_name(value: str) -> str:
    return " ".join(
        "".join(
            c
            for c in unicodedata.normalize("NFKD", value.casefold())
            if not unicodedata.combining(c)
        ).split()
    )


def rolling_gradient(profile: dict, window_m: float = 20) -> float | None:
    from bisect import bisect_left

    distances, zs = profile["distance_m"], profile["elevation_m"]
    if any(z is None for z in zs):
        return None
    gradients = []
    for i in range(len(distances)):
        j = bisect_left(distances, distances[i] + window_m, i + 1)
        if j < len(distances):
            gradients.append(abs(zs[j] - zs[i]) / (distances[j] - distances[i]))
    return max(gradients) if gradients else None


def gradient_windows(profile: dict, window_m: float) -> list[dict]:
    """Exact fixed-length windows on a frozen piecewise-linear profile.

    Extrema can occur when either window endpoint meets a profile breakpoint;
    inspecting only starts at sampled points misses legitimate maxima.
    """
    from bisect import bisect_right

    ds, zs = profile["distance_m"], profile["elevation_m"]
    if len(ds) != len(zs) or len(ds) < 2 or window_m <= 0:
        raise ValueError("invalid gradient profile/window")
    if any(z is None for z in zs):
        return []
    if any(not math.isfinite(v) for v in ds + zs) or any(
        b <= a for a, b in pairwise(ds)
    ):
        raise ValueError("invalid gradient profile samples")
    end = ds[-1] - window_m
    if end < ds[0]:
        return []
    starts = sorted({x for d in ds for x in (d, d - window_m) if ds[0] <= x <= end})

    def elevation(at):
        i = min(len(ds) - 2, max(0, bisect_right(ds, at) - 1))
        return zs[i] + (zs[i + 1] - zs[i]) * (at - ds[i]) / (ds[i + 1] - ds[i])

    return [
        {
            "start_m": at,
            "end_m": at + window_m,
            "absolute_gradient": abs(elevation(at + window_m) - elevation(at))
            / window_m,
        }
        for at in starts
    ]


def walk_sections(profile: dict) -> list[dict] | None:
    """Split a directed, versioned profile into flat/ascent/descent sections.

    Elevation preprocessing belongs to the frozen profile method, not to callers.
    A missing point invalidates the whole time estimate. No rounding here.
    """
    ds, zs = profile.get("distance_m", []), profile.get("elevation_m", [])
    if len(ds) != len(zs) or len(ds) < 2:
        return None
    if any(z is None or not math.isfinite(z) for z in zs):
        return None
    sections = []
    direction = None
    for i in range(1, len(ds)):
        length, delta = ds[i] - ds[i - 1], zs[i] - zs[i - 1]
        if not math.isfinite(length) or length < 0:
            raise ValueError("profile distances must increase")
        if length == 0:
            if delta != 0:
                return None
            continue
        sign = 1 if delta > 0 else -1 if delta < 0 else 0
        if direction != sign:
            sections.append({"distance_m": 0.0, "ascent_m": 0.0, "descent_m": 0.0})
            direction = sign
        sections[-1]["distance_m"] += length
        sections[-1]["ascent_m"] += max(0, delta)
        sections[-1]["descent_m"] += max(0, -delta)
    return sections or None


def time_bounds(
    facts: dict, character: dict, registry: dict
) -> tuple[float | None, float | None]:
    """Fast/slow moving-time bounds; both must qualify, not just a midpoint."""
    if character["time_model"] != "bike":
        value = estimated_minutes(facts, character, registry)
        return value, value
    model = registry["time_models"]["bike"]
    values = []
    for speed in model.get(
        "unknown_flat_kmh_bounds", [model["flat_kmh"]["unknown"]] * 2
    ):
        configured = {**model, "flat_kmh": {**model["flat_kmh"], "unknown": speed}}
        values.append(bike_minutes(facts.get("bike_samples", []), configured))
    if not values or any(v is None for v in values):
        return None, None
    return min(values), max(values)


def assess_character(facts: dict, character_id: str, registry: dict) -> dict:
    """Detailed deterministic assessment, independent of human approval."""
    spec = registry["characters"][character_id]
    if spec["duration_basis"] != "outbound_only" and facts.get("itinerary_facts"):
        facts = {**facts, **facts["itinerary_facts"]}
    facts = dict(facts)
    legality = (
        "bicycle_legal_entire_route"
        if spec["activity"] == "bike"
        else "foot_legal_entire_route"
    )
    if legality in facts:
        facts["legal_foot_or_bike"] = facts[legality]
    facts["evidence_complete"] = (
        True if all(facts.get(r["field"]) is not None for r in spec["rules"]) else None
    )
    lower, upper = time_bounds(facts, spec, registry)
    prepared = {**facts, "estimated_minutes_min": lower, "estimated_minutes_max": upper}
    lo, hi = spec["duration_minutes"]
    rules = [
        *registry["common_rules"],
        *spec["rules"],
        {"field": "estimated_minutes_min", "op": "min", "value": lo},
        {"field": "estimated_minutes_max", "op": "max", "value": hi},
    ]
    results = []
    for index, rule in enumerate(rules):
        field = rule["field"]
        actual = prepared.get(field)
        failures = violations(prepared, [rule])
        if field == "loop_retrace_share" and facts.get("shape") != "loop":
            status = "not_applicable"
        else:
            status = "unknown" if actual is None else "fail" if failures else "pass"
        evidence = facts.get("rule_evidence", {}).get(field, {})
        results.append(
            {
                "rule_id": rule.get("id", f"{character_id}.{field}.{index}"),
                "field": field,
                "op": rule["op"],
                "limit": rule["value"],
                "measured": actual,
                "status": status,
                "scope": (
                    "return" if field.startswith("return_") else spec["duration_basis"]
                ),
                "unit": (
                    "min"
                    if field.startswith("estimated_minutes")
                    else (
                        "fraction"
                        if "share" in field or "gradient" in field
                        else (
                            "grade"
                            if "rank" in field
                            else "m" if field.endswith("_m") else None
                        )
                    )
                ),
                "margin": (
                    (
                        rule["value"] - actual
                        if rule["op"] == "max"
                        else actual - rule["value"]
                    )
                    if rule["op"] in ("max", "min")
                    and type(actual) in (int, float)
                    and type(rule["value"]) in (int, float)
                    else None
                ),
                "evidence": evidence,
                "segment_ids": evidence.get("segment_ids", []),
                "intervals": evidence.get("intervals", []),
            }
        )
    statuses = {r["status"] for r in results}
    result = (
        "incompatible"
        if "fail" in statuses
        else "evidence_needed" if "unknown" in statuses else "compatible"
    )
    config = configuration_hash(spec, registry)
    payload = {
        "character_id": character_id,
        "character_version": config,
        "time_model_version": registry.get("time_model_version", "legacy-v1"),
        "scope": spec["duration_basis"],
        "activity": spec["activity"],
        "pace": spec["time_model"],
        "estimated_minutes_min": lower,
        "estimated_minutes_max": upper,
        "result": result,
        "rules": results,
        "facts_hash": content_hash(facts),
        "evidence_hash": content_hash(facts.get("rule_evidence", {})),
    }
    return {**payload, "assessment_hash": content_hash(payload)}
