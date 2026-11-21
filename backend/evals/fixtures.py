"""Explicit synthetic integration extension of the owner's unchanged v0.2 data.

All routes and attestations here are fictional. This is not territorial data or
human approval for real routes. Gold expectations are maintained separately.
"""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path

from vaivia_routes.catalogue import (
    assess_character,
    load_registry,
    time_bounds,
    walk_minutes,
)

ROOT = Path(__file__).resolve().parents[2]


def fixture_registry() -> dict:
    """Freeze synthetic gold separately from owner-editable territorial presets."""
    return load_registry(ROOT / "backend/fixtures/catalogue-registry.synthetic.yaml")


def build_fixture() -> dict:
    source = json.loads(
        (ROOT / "docs/parco-dei-colli/fixture.json").read_text(encoding="utf-8")
    )
    registry = fixture_registry()
    pois = [{**p, "types": p["labels"]} for p in source["pois"]]
    by_poi = {p["id"]: p for p in pois}
    accesses = [{**a, "poi_id": a["poi"]} for a in source["poi_accesses"]]
    access_by_id = {a["id"]: a for a in accesses}
    release = {
        "release_id": "fixture-reviewed-v1",
        "territory_id": "parco_dei_colli",
        "time_model_version": registry["time_model_version"],
        "ontology_version": "v0.2+approved-decisions",
    }
    routes = deepcopy(source["routes"])
    # Two explicitly authored additions provide strict zero-surface positive controls.
    extra = deepcopy(next(r for r in routes if r["id"] == "fx-r16"))
    extra["id"] = "fx-r17"
    extra["legs"][0]["surface"] = {"gravel": 2500}
    routes.append(extra)
    extra = deepcopy(next(r for r in routes if r["id"] == "fx-r12"))
    extra["id"] = "fx-r18"
    for leg in extra["legs"]:
        leg["surface"] = {"gravel": leg["distance_m"]}
    routes.append(extra)
    extra = deepcopy(next(r for r in routes if r["id"] == "fx-r14"))
    extra["id"] = "fx-r19"
    extra["legs"][0].update(
        distance_m=14000,
        ascent_m=0,
        descent_m=0,
        surface={"gravel": 12000, "untagged": 2000},
    )
    routes.append(extra)
    records = []
    private_facts = {}
    for raw in routes:
        start = deepcopy(next(s for s in source["starts"] if s["id"] == raw["start"]))
        start["name"] = (
            "Fictional access at "
            + (start.get("serves") or [start["id"]])[0]
            .replace("_", " ")
            .replace("sp-", "")
            .title()
        )
        start["aliases"] = [
            value.replace("_", " ") for value in start.get("serves", [])
        ]
        start["near"] = [{**n, "poi_id": n["poi"]} for n in start.get("near", [])]
        start["parking"] = [
            {**by_poi[n["poi_id"]], **n}
            for n in start["near"]
            if "Parking" in by_poi[n["poi_id"]]["types"]
        ]
        legs = []
        offset = 0
        all_sections = []
        all_bike = []
        for raw_leg in raw["legs"]:
            leg = deepcopy(raw_leg)
            up, down, d = leg["ascent_m"], leg["descent_m"], leg["distance_m"]
            # New fixture assumption: one monotonic ascent followed by descent,
            # with distance apportioned by height; original totals are preserved.
            sections = (
                [
                    {
                        "distance_m": d * up / (up + down),
                        "ascent_m": up,
                        "descent_m": 0,
                    },
                    {
                        "distance_m": d * down / (up + down),
                        "ascent_m": 0,
                        "descent_m": down,
                    },
                ]
                if up and down
                else [{"distance_m": d, "ascent_m": up, "descent_m": down}]
            )
            sections = [s for s in sections if s["distance_m"] > 0]
            adult = sum(
                walk_minutes(
                    s["distance_m"],
                    s["ascent_m"],
                    s["descent_m"],
                    registry["time_models"]["adult_walk"],
                )
                for s in sections
            )
            leg.update(est_min_adult=adult, est_min_child=adult * 1.5)
            samples = []
            names = {
                "natural": "ground",
                "paved_other": "paving_stones",
                "paved_generic": "paved",
                "untagged": None,
            }
            for s in sections:
                g = (s["ascent_m"] - s["descent_m"]) / s["distance_m"]
                for surface, length in leg["surface"].items():
                    samples.append(
                        {
                            "surface": names.get(surface, surface),
                            "length_m": s["distance_m"] * length / d,
                            "gradient": g,
                        }
                    )
            low, high = time_bounds(
                {"bike_samples": samples}, {"time_model": "bike"}, registry
            )
            leg.update(est_min_bike=high, est_min_bike_min=low, est_min_bike_max=high)
            leg["sac_max"] = int(leg["sac_max"][1:]) if leg.get("sac_max") else None
            leg["visits"] = [
                {
                    "poi_id": p,
                    "types": by_poi[p]["types"],
                    "pos_m": pos,
                    "itin_pos_m": offset + pos,
                }
                for p, pos in leg["visits"]
            ]
            leg["passes_near"] = [
                {
                    "poi_id": p,
                    "pos_m": pos,
                    "straight_m": dist,
                    "detour_network_m": None,
                }
                for p, pos, dist in leg.get("passes_near", [])
            ]
            end = leg.get("ends_at", {})
            leg["ends_at"] = (
                {"start_id": end["start"]}
                if "start" in end
                else (
                    {
                        "access_id": end["access"],
                        "network_to_target_m": end["network_to_target_m"],
                    }
                    if "access" in end
                    else {}
                )
            )
            leg["walk_sections"] = sections
            leg["bike_samples"] = samples
            all_sections += sections
            all_bike += samples
            offset += d
            legs.append(leg)
        target = raw.get("targets")
        visited = {v["poi_id"] for leg in legs for v in leg["visits"]}
        peak = any("Peak" in by_poi[p]["types"] for p in visited)

        def facts_for(ls, scope_shape, peak=peak):
            from vaivia_routes.catalogue import surface_facts

            distance = sum(leg["distance_m"] for leg in ls)
            surf = {}
            names = {
                "natural": "ground",
                "paved_other": "paving_stones",
                "paved_generic": "paved",
                "untagged": "unknown",
            }
            for leg in ls:
                for k, v in leg["surface"].items():
                    key = names.get(k, k)
                    surf[key] = surf.get(key, 0) + v / distance
            access_values = [leg.get("bike_access_unknown_m") for leg in ls]
            bike_legal = (
                False
                if any(leg.get("bike_not_legal_m", 0) > 0 for leg in ls)
                else None if any(v is None or v > 0 for v in access_values) else True
            )
            return {
                "shape": scope_shape,
                "distance_m": distance,
                "ascent_m": sum(leg["ascent_m"] for leg in ls),
                "descent_m": sum(leg["descent_m"] for leg in ls),
                "walk_sections": [s for leg in ls for s in leg["walk_sections"]],
                "bike_samples": [s for leg in ls for s in leg["bike_samples"]],
                "sac_max_rank": (
                    None
                    if any(
                        leg.get("sac_unknown_m", 0) > 0 or leg.get("sac_max") is None
                        for leg in ls
                    )
                    else max(leg["sac_max"] for leg in ls)
                ),
                "mtb_max_rank": (
                    None
                    if any(
                        leg.get("mtb_max") is None or leg.get("mtb_unknown_m", 0) > 0
                        for leg in ls
                    )
                    else max(leg["mtb_max"] for leg in ls)
                ),
                "exposed": (
                    True
                    if any(leg.get("exposure") == "present" for leg in ls)
                    else (
                        None
                        if any(leg.get("exposure") in (None, "unknown") for leg in ls)
                        else False
                    )
                ),
                "rolling_50m_gradient_max": max(leg["max_gradient_pct"] for leg in ls)
                / 100,
                "continuous": True,
                "legal_foot_or_bike": True,
                "foot_legal_entire_route": True,
                "profile_complete": True,
                "territory_valid": True,
                "loop_retrace_share": 0,
                "bicycle_legal_entire_route": bike_legal,
                "park_cycling_rules_verified": bike_legal,
                "features": ["peak"] if peak else [],
                "peak_access_verified": peak,
                **surface_facts(surf),
            }

        shape = "one_way" if raw["shape"] == "outbound_return" else raw["shape"]
        primary = [legs[0]] if shape == "one_way" else legs
        facts = facts_for(primary, shape)
        if shape == "one_way":
            facts["itinerary_facts"] = facts_for(legs, "out_and_back")
            acc = legs[0]["ends_at"].get("access_id")
            a = access_by_id.get(acc, {})
            facts.update(
                food_destination=target is not None
                and "FoodVenue" in by_poi[target]["types"],
                accessible_venue_connection=bool(a.get("verified")),
                venue_access_distance_m=legs[0]["ends_at"].get("network_to_target_m"),
                return_legal=True,
                return_sac_max_rank=legs[-1].get("sac_max"),
                return_exposed=legs[-1].get("exposure") != "none",
            )
        assessments = {}
        for char in registry["characters"]:
            a = assess_character(facts, char, registry)
            assessments[char] = {
                **a,
                "review_status": (
                    "approved" if a["result"] == "compatible" else "needs_review"
                ),
                "current": True,
            }
        record = {
            "route_id": raw["id"],
            "version": 1,
            "release_id": release["release_id"],
            "territory_id": "parco_dei_colli",
            "publication_approved": True,
            "revoked": raw["revoked"],
            "availability": raw["availability"],
            "shape": raw["shape"],
            "created_for": raw["created_for"],
            "target": target,
            "pois": deepcopy(pois),
            "start": start,
            "legs": legs,
            "assessments": assessments,
            "forest_share": raw.get("forest_share", 0),
            "trails": [
                {
                    **next(t for t in source["trails"] if t["id"] == u["trail"]),
                    "shared_m": u["shared_m"],
                }
                for u in raw.get("uses_trail", [])
            ],
            "overlaps": {},
            "fixture_only": True,
        }
        private_facts[raw["id"]] = {
            **facts,
            "activity": registry["characters"][raw["created_for"]]["activity"],
            "duration_basis": registry["characters"][raw["created_for"]][
                "duration_basis"
            ],
        }
        # These are explicitly fictional fixture facts, never territorial evidence.
        distance = sum(leg["distance_m"] for leg in primary)
        private_facts[raw["id"]]["surface"] = {}
        for leg in primary:
            for kind, length in leg["surface"].items():
                key = {
                    "paved_other": "paving_stones",
                    "paved_generic": "paved",
                    "untagged": "unknown",
                    "natural": "ground",
                }.get(kind, kind)
                private_facts[raw["id"]]["surface"][key] = (
                    private_facts[raw["id"]]["surface"].get(key, 0) + length / distance
                )
        records.append(record)
    for a, b, share in source["overlaps"]:
        for r in records:
            if r["route_id"] == a:
                r["overlaps"][b] = share
            if r["route_id"] == b:
                r["overlaps"][a] = share
    characters = [
        {"character_id": k, "pace": v["time_model"], "time_scope": v["duration_basis"]}
        for k, v in registry["characters"].items()
    ]
    return {
        "release": release,
        "registry": registry,
        "records": records,
        "private_facts": private_facts,
        "pois": pois,
        "accesses": accesses,
        "characters": characters,
    }
