"""Frozen legacy catalogue_matches adapter; unsupported shapes are gaps.

The template and creation-character projection preserve the original baseline.
New Boolean/ordered/multi-pace semantics are not retrofitted into this arm.
"""

from vaivia_routes.catalogue_contract import SearchSpec

from graph.query_loader import get_query

from .compiler import QueryPlan


def compile_baseline(spec: SearchSpec) -> QueryPlan:
    from .errors import CapabilityGap

    if spec.start_label or spec.exclude_route_ids or spec.use_availability:
        raise CapabilityGap("baseline_scope_not_supported")
    rules = []
    fields = {
        "distance_m": "distance_m",
        "ascent_m": "ascent_m",
        "est_min": "estimated_minutes",
        "possible_asphalt_share": "asphalt_upper_share",
        "paved_share": "paved_upper_share",
        "max_sac": "sac_max_rank",
        "max_mtb": "mtb_max_rank",
        "shape": "shape",
    }
    for c in spec.conditions:
        if c.logic or c.attribute not in fields or c.scope not in ("whole", "outbound"):
            raise CapabilityGap("baseline_condition_not_supported")
        if c.attribute == "est_min" and c.pace not in (
            {"family_1h": "child", "bike_1h": "bike"}.get(spec.character_id, "adult"),
        ):
            raise CapabilityGap("baseline_pace_not_supported")
        field = fields[c.attribute]
        if c.op == "between":
            rules.extend(
                [
                    {"field": field, "op": "min", "value": c.value[0]},
                    {"field": field, "op": "max", "value": c.value[1]},
                ]
            )
        elif c.op in ("<=", ">=", "="):
            rules.append(
                {
                    "field": field,
                    "op": {"<=": "max", ">=": "min", "=": "equals"}[c.op],
                    "value": c.value,
                }
            )
        else:
            raise CapabilityGap("baseline_operator_not_supported")
    if not spec.start_ids:
        raise CapabilityGap("baseline_requires_resolved_start")
    return QueryPlan(
        "baseline",
        get_query("catalogue_matches"),
        {
            "territory": spec.territory_id,
            "release_id": spec.release_id,
            "characters": [spec.character_id],
            "starts": list(spec.start_ids),
            "rules": rules,
            "limit": 100,
        },
        spec.digest,
        tuple(c.id for c in spec.conditions),
        tuple(c.as_dict() for c in spec.conditions),
        "frozen-legacy-v1",
        search_spec=spec.as_dict(),
    )
