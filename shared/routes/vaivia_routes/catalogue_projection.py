"""Approved fact projection: no geometry, private review notes or history."""

from __future__ import annotations

import math
from typing import Any

from .catalogue import content_hash

POI_TYPES = frozenset(
    {
        "Peak",
        "FoodVenue",
        "Playground",
        "Viewpoint",
        "DrinkingWater",
        "Parking",
        "TransitStop",
        "Toilets",
        "Bench",
    }
)


def measures(legs: list[dict]) -> dict:
    if not legs:
        raise ValueError("an itinerary needs legs")
    surface: dict[str, float] = {}
    result = {}
    for field in (
        "distance_m",
        "ascent_m",
        "descent_m",
        "est_min_adult",
        "est_min_child",
        "est_min_bike",
        "est_min_bike_min",
        "est_min_bike_max",
    ):
        vals = [l.get(field) for l in legs]
        result[field] = (
            sum(vals)
            if all(
                isinstance(v, (int, float))
                and not isinstance(v, bool)
                and math.isfinite(v)
                for v in vals
            )
            else None
        )
    for leg in legs:
        d = leg["distance_m"]
        if (
            d <= 0
            or any(not math.isfinite(v) or v < 0 for v in leg["surface"].values())
            or not math.isclose(sum(leg["surface"].values()), d, abs_tol=1e-5)
        ):
            raise ValueError("surface metres must partition travelled length")
        for k, v in leg["surface"].items():
            surface[k] = surface.get(k, 0) + v
    d = result["distance_m"]
    result.update(
        asphalt_share=surface.get("asphalt", 0) / d,
        paved_share=sum(
            surface.get(k, 0) for k in ("asphalt", "paved_generic", "paved_other")
        )
        / d,
        asphalt_upper_share=sum(
            surface.get(k, 0) for k in ("asphalt", "paved_generic", "untagged")
        )
        / d,
        paved_upper_share=sum(
            surface.get(k, 0)
            for k in ("asphalt", "paved_generic", "paved_other", "untagged")
        )
        / d,
        unknown_surface_share=surface.get("untagged", 0) / d,
    )
    return result


def legacy_properties(record: dict, characters: list[dict]) -> dict:
    """Read-only compatibility fields for the unchanged pre-ontology template.

    Creation-character matching stays deliberately narrower than compatibility.
    This maps the schema; it does not add Boolean, POI-order or multi-leg logic
    to the baseline. All fields come from the same approved public snapshot.
    """
    char = next(c for c in characters if c["character_id"] == record["created_for"])
    legs = (
        record["legs"][:1] if char["time_scope"] == "outbound_only" else record["legs"]
    )
    m = measures(legs)
    a = record["assessments"].get(record["created_for"], {})
    approved = (
        record["publication_approved"]
        and not record["revoked"]
        and a.get("review_status") == "approved"
        and a.get("current")
        and a.get("result") == "compatible"
        and bool(a.get("rules"))
        and all(rule["status"] in ("pass", "not_applicable") for rule in a["rules"])
    )
    pace = {"adult_walk": "adult", "child_walk": "child", "bike": "bike"}[char["pace"]]
    result = {
        "route_id": record["route_id"],
        "version": record["version"],
        "release_id": record["release_id"],
        "territory_id": record["territory_id"],
        "character_id": record["created_for"],
        "start_id": record["start"]["id"],
        "status": "approved" if approved else "unapproved",
        "score": 0,
        "shape": "one_way" if record["shape"] == "outbound_return" else record["shape"],
        "duration_basis": char["time_scope"],
        "estimated_minutes": m["est_min_" + pace],
        **m,
    }
    for prefix in ("sac", "mtb"):
        result[prefix + "_max_rank"] = (
            None
            if any(
                leg.get(prefix + "_max") is None
                or leg.get(prefix + "_unknown_m", 0) > 0
                for leg in legs
            )
            else max(leg[prefix + "_max"] for leg in legs)
        )
    result["features"] = sorted(
        {
            typ.lower()
            for leg in legs
            for visit in leg.get("visits", [])
            for typ in visit["types"]
        }
    )
    return result


def public_payload(
    records: list[dict],
    release: dict,
    pois: list[dict],
    accesses: list[dict],
    characters: list[dict],
    *,
    fixture: bool = False,
) -> dict:
    keys = (
        "routes",
        "starts",
        "targets",
        "assessments",
        "rules",
        "legs",
        "visits",
        "passing",
        "ends_start",
        "ends_access",
        "trails",
        "habitats",
        "overlaps",
        "near",
    )
    out: dict[str, Any] = {k: [] for k in keys}
    out.update(release=release, characters=characters, pois=[], accesses=[])
    starts = {}
    for p in pois:
        if not set(p["types"]) <= POI_TYPES:
            raise ValueError("unregistered POI role")
        props = {
            k: v
            for k, v in p.items()
            if k
            in (
                "name",
                "search_names",
                "access",
                "fee",
                "opening_hours_text",
                "opening_hours_source_date",
                "cuisine",
                "ele_m",
                "source",
                "source_date",
            )
        }
        out["pois"].append({"id": p["id"], "types": p["types"], "props": props})
    for a in accesses:
        out["accesses"].append(
            {
                "id": a["id"],
                "poi_id": a["poi_id"],
                "props": {k: a[k] for k in ("verified", "kind") if k in a},
            }
        )
    seen = set()
    for r in records:
        if r["route_id"] in seen or r["release_id"] != release["release_id"]:
            raise ValueError("duplicate route or mixed release")
        seen.add(r["route_id"])
        if not fixture and (not r["publication_approved"] or r["revoked"]):
            raise ValueError("only approved current versions enter a release")
        if fixture and not release["release_id"].startswith("fixture-"):
            raise ValueError("fixture bypass needs an explicit fixture release")
        rv = f"{r['route_id']}@{r['version']}"
        sp = r["start"]
        prior = starts.get(sp["id"])
        if prior and content_hash(prior) != content_hash(sp):
            raise ValueError("inconsistent start facts")
        starts[sp["id"]] = sp
        props = {
            "route_id": r["route_id"],
            "version": r["version"],
            "release_id": r["release_id"],
            "territory_id": r["territory_id"],
            "publication_approved": r["publication_approved"],
            "revoked": r["revoked"],
            "shape": r["shape"],
            **measures(r["legs"]),
        }
        for field in (
            "search_text",
            "search_text_hash",
            "embedding_model",
            "embedding_dimensions",
            "embedding_version",
            "embedding_v1",
            "content_hash",
        ):
            if field in r:
                props[field] = r[field]
        out["routes"].append(
            {
                "route_id": r["route_id"],
                "route_version_id": rv,
                "props": props,
                "baseline_props": legacy_properties(r, characters),
                "start_id": sp["id"],
                "created_for": r["created_for"],
                "creation_spec_version": r.get("creation_spec_version", "fixture-v1"),
                "availability": r.get("availability", "unknown"),
            }
        )
        if r.get("target"):
            out["targets"].append({"route_version_id": rv, "poi_id": r["target"]})
        for char, a in r["assessments"].items():
            aid = f"{rv}:{char}:{a.get('character_version','fixture-v1')}"
            passing = bool(a["rules"]) and all(
                x["status"] in ("pass", "not_applicable") for x in a["rules"]
            )
            ap = {
                "character_id": char,
                "result": a["result"],
                "review_status": a["review_status"],
                "current": a["current"],
                "hard_pass": passing,
                "character_version": a.get("character_version", "fixture-v1"),
            }
            out["assessments"].append(
                {"id": aid, "character_id": char, "route_version_id": rv, "props": ap}
            )
            for i, rule in enumerate(a["rules"]):
                rp = {
                    "rule_id": rule.get("rule_id", rule.get("id", str(i))),
                    "field": rule.get("field", rule.get("rule_id", "")),
                    "status": rule["status"],
                    "scope": rule.get("scope", a.get("scope", "whole")),
                }
                for source, target in (
                    ("measured", "measured"),
                    ("limit", "limit"),
                    ("unit", "unit"),
                    ("op", "operator"),
                ):
                    value = rule.get(source)
                    if isinstance(value, (str, bool, int, float)):
                        rp[target] = value
                    elif isinstance(value, list) and all(
                        isinstance(x, (str, int, float, bool)) for x in value
                    ):
                        rp[target + "_values"] = [str(x) for x in value]
                out["rules"].append(
                    {"id": f"{aid}:{i}", "assessment_id": aid, "props": rp}
                )
        offset = 0
        for seq, leg in enumerate(r["legs"], 1):
            lid = f"{rv}:{leg['role']}"
            lp = {
                k: v
                for k, v in leg.items()
                if k
                in (
                    "role",
                    "distance_m",
                    "ascent_m",
                    "descent_m",
                    "est_min_adult",
                    "est_min_child",
                    "est_min_bike",
                    "est_min_bike_min",
                    "est_min_bike_max",
                    "sac_max",
                    "sac_unknown_m",
                    "mtb_max",
                    "mtb_unknown_m",
                    "max_gradient_pct",
                )
                and v is not None
            }
            lp.update(seq=seq, **measures([leg]))
            out["legs"].append({"id": lid, "route_version_id": rv, "props": lp})
            pairs = set()
            for i, v in enumerate(leg.get("visits", [])):
                if not 0 <= v["pos_m"] <= leg["distance_m"] or not math.isclose(
                    v["itin_pos_m"], offset + v["pos_m"], abs_tol=1e-6
                ):
                    raise ValueError("visit position does not match itinerary")
                pairs.add(v["poi_id"])
                out["visits"].append(
                    {
                        "leg_id": lid,
                        "poi_id": v["poi_id"],
                        "pass_no": i,
                        "props": {"pos_m": v["pos_m"], "itin_pos_m": v["itin_pos_m"]},
                    }
                )
            for v in leg.get("passes_near", []):
                if v["poi_id"] in pairs:
                    raise ValueError("a leg cannot visit and pass-near the same POI")
                out["passing"].append(
                    {
                        "leg_id": lid,
                        "poi_id": v["poi_id"],
                        "props": {
                            k: v[k]
                            for k in (
                                "pos_m",
                                "straight_m",
                                "detour_network_m",
                                "access_verified",
                            )
                            if v.get(k) is not None
                        },
                    }
                )
            end = leg.get("ends_at", {})
            if end.get("start_id"):
                out["ends_start"].append({"leg_id": lid, "start_id": end["start_id"]})
            if end.get("access_id"):
                out["ends_access"].append(
                    {
                        "leg_id": lid,
                        "access_id": end["access_id"],
                        "distance_m": end.get("network_to_target_m"),
                    }
                )
            offset += leg["distance_m"]
        for trail in r.get("trails", []):
            out["trails"].append(
                {
                    "route_version_id": rv,
                    **trail,
                    "search_names": f"{trail['ref']}|sentiero {trail['ref']}|trail {trail['ref']}|path {trail['ref']}",
                }
            )
        for h in r.get("habitats", []):
            out["habitats"].append({"route_version_id": rv, **h})
        for other, share in r.get("overlaps", {}).items():
            if r["route_id"] < other and other in {x["route_id"] for x in records}:
                target = next(x for x in records if x["route_id"] == other)
                out["overlaps"].append(
                    {
                        "a": rv,
                        "b": f"{other}@{target['version']}",
                        "share": share,
                        "shared_m": share
                        * min(
                            r.get("physical_length_m", props["distance_m"]),
                            target.get(
                                "physical_length_m",
                                sum(l["distance_m"] for l in target["legs"]),
                            ),
                        ),
                    }
                )
    for sp in starts.values():
        out["starts"].append(
            {
                "id": sp["id"],
                "serves": sp.get("serves", []),
                "props": {
                    "name": sp.get("name", sp["id"]),
                    "review_status": sp["review_status"],
                },
                "municipality_id": sp.get("municipality_id", "unknown"),
                "municipality_name": sp.get("municipality_name", "Unknown"),
            }
        )
        for near in sp.get("near", []):
            out["near"].append(
                {
                    "start_id": sp["id"],
                    "poi_id": near["poi_id"],
                    "props": {
                        k: v
                        for k, v in near.items()
                        if k in ("straight_m", "walk_network_m", "walk_path_verified")
                        and v is not None
                    },
                }
            )
    return out
