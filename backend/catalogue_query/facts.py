"""Closed factual inspection of approved public records; no route editing."""

from __future__ import annotations

import re

FIELDS = frozenset(
    {
        "metrics",
        "surface",
        "difficulty",
        "destination",
        "opening_hours",
        "creation",
        "compatibility",
        "nearby_pois",
        "trails",
        "habitats",
        "parking",
        "transit",
    }
)


def clean(value) -> str:
    return re.sub(r"https?://[^\s]+", "", str(value)).strip()


def number(value, unit="", precision=1) -> str:
    return "unknown" if value is None else f"{value:.{precision}f}" + unit


def inspect(record: dict, fields: list[str], context: dict) -> tuple[dict, str]:
    if set(fields) - FIELDS:
        raise ValueError("unsupported fact field")
    pois = {p["id"]: p for p in context.get("pois", [])}
    pois.update({p["id"]: p for p in record.get("pois", [])})

    def name(pid):
        return clean(pois.get(pid, {}).get("name") or "an unnamed mapped place")

    def character(cid):
        return (
            context.get("registry", {})
            .get("characters", {})
            .get(cid, {})
            .get("description", cid.replace("_", " "))
        )

    result = {"route_id": record["route_id"], "version": record["version"]}
    lines = []
    for field in fields:
        if field == "metrics":
            result[field] = [
                {
                    k: leg.get(k)
                    for k in (
                        "role",
                        "distance_m",
                        "ascent_m",
                        "est_min_adult",
                        "est_min_child",
                        "est_min_bike_min",
                        "est_min_bike_max",
                    )
                }
                for leg in record["legs"]
            ]
            for leg in result[field]:
                lines.append(
                    leg["role"].replace("_", " ").capitalize()
                    + ": "
                    + number(leg["distance_m"] / 1000, " km", 2)
                    + ", "
                    + number(leg["ascent_m"], " m ascent", 0)
                    + ". Estimated moving time: adult walk "
                    + number(leg["est_min_adult"], " min")
                    + ", child walk "
                    + number(leg["est_min_child"], " min")
                    + "."
                )
        elif field == "surface":
            result[field] = [
                {"role": leg["role"], "surface_metres": leg["surface"]}
                for leg in record["legs"]
            ]
            for leg in record["legs"]:
                surface = leg["surface"]
                distance = leg["distance_m"]
                values = ", ".join(
                    k.replace("_", " ") + " " + number(100 * v / distance, "%", 1)
                    for k, v in surface.items()
                    if v
                )
                upper = (
                    sum(
                        surface.get(k, 0)
                        for k in ("asphalt", "paved_generic", "untagged")
                    )
                    / distance
                )
                lines.append(
                    leg["role"].capitalize()
                    + ": "
                    + values
                    + ". Possible-asphalt upper bound: "
                    + number(100 * upper, "%", 1)
                    + "."
                )
        elif field == "difficulty":
            result[field] = [
                {
                    k: leg.get(k)
                    for k in (
                        "role",
                        "sac_max",
                        "sac_unknown_m",
                        "mtb_max",
                        "mtb_unknown_m",
                        "max_gradient_pct",
                        "exposure",
                    )
                }
                for leg in record["legs"]
            ]
            for leg in record["legs"]:
                lines.append(
                    leg["role"].capitalize()
                    + ": hardest recorded walking grade "
                    + (
                        "T" + str(leg["sac_max"])
                        if leg.get("sac_max") is not None
                        else "unknown"
                    )
                    + "; walking grade untagged/unassessed on "
                    + number(leg.get("sac_unknown_m"), " m", 0)
                    + ". Maximum 50 m profile gradient: "
                    + number(leg.get("max_gradient_pct"), "%")
                    + ". Exposure in the reviewed evidence: "
                    + str(leg.get("exposure", "unknown"))
                    + "."
                )
        elif field == "destination":
            result[field] = {
                "target": record.get("target"),
                "target_name": pois.get(record.get("target"), {}).get("name"),
                "leg_endpoints": [
                    {"role": leg["role"], **leg.get("ends_at", {})}
                    for leg in record["legs"]
                ],
                "passes_near": [
                    p for leg in record["legs"] for p in leg.get("passes_near", [])
                ],
            }
            lines.append(
                "Named outing goal: " + name(record["target"]) + "."
                if record.get("target")
                else "This outing has no named destination goal."
            )
            for leg in record["legs"]:
                end = leg.get("ends_at", {})
                if end.get("start_id"):
                    lines.append(
                        leg["role"].capitalize() + " ends at the start access."
                    )
                elif end.get("access_id"):
                    lines.append(
                        leg["role"].capitalize()
                        + (
                            " ends at a recorded venue access; the recorded "
                            "distance to the entrance/access is "
                        )
                        + number(end.get("network_to_target_m"), " m")
                        + "."
                    )
            for near in result[field]["passes_near"]:
                if "FoodVenue" in pois.get(near["poi_id"], {}).get("types", []):
                    lines.append(
                        name(near["poi_id"])
                        + " is mapped "
                        + number(near.get("straight_m"), " m")
                        + (
                            " from the route. That proximity does not prove a "
                            "walking connection."
                        )
                    )
        elif field == "opening_hours":
            venue = pois.get(record.get("target"), {})
            hours = venue.get("opening_hours_text")
            result[field] = {
                "venue": venue.get("name"),
                "listed_hours": hours,
                "source_date": venue.get("opening_hours_source_date")
                or venue.get("source_date"),
                "live_opening_verified": False,
            }
            lines.append(
                "Listed opening hours for "
                + clean(venue.get("name") or "the venue")
                + ": "
                + clean(hours)
                + (
                    ". This listing is not live opening verification; "
                    "check before you go."
                )
                if hours
                else "Opening hours unknown — check before you go."
            )
        elif field in ("creation", "compatibility"):
            result[field] = {
                "created_for": record["created_for"],
                "creation_spec_version": record.get("creation_spec_version"),
                "approved_compatible": [
                    key
                    for key, a in record["assessments"].items()
                    if a.get("current")
                    and a.get("review_status") == "approved"
                    and a.get("result") == "compatible"
                    and all(
                        rule["status"] in ("pass", "not_applicable")
                        for rule in a["rules"]
                    )
                ],
            }
            lines.append(
                "Designed for "
                + character(record["created_for"])
                + "; separately approved compatible characters: "
                + ", ".join(
                    character(cid) for cid in result[field]["approved_compatible"]
                )
                + "."
            )
        elif field == "nearby_pois":
            result[field] = [
                {
                    "role": leg["role"],
                    "visits": leg.get("visits", []),
                    "passes_near": leg.get("passes_near", []),
                }
                for leg in record["legs"]
            ]
            for leg in record["legs"]:
                visited = list(
                    dict.fromkeys(name(v["poi_id"]) for v in leg.get("visits", []))
                )
                lines.append(
                    leg["role"].capitalize()
                    + ": recorded visits to "
                    + (", ".join(visited) or "no named mapped places")
                    + "."
                )
                for near in leg.get("passes_near", []):
                    lines.append(
                        name(near["poi_id"])
                        + " is mapped "
                        + number(near.get("straight_m"), " m")
                        + " off the route; walking detour/access "
                        + ("verified" if near.get("access_verified") else "unverified")
                        + "."
                    )
        elif field == "trails":
            result[field] = record.get("trails", [])
            lines.append(
                "Mapped trail numbers: "
                + (
                    ", ".join(
                        clean(t.get("ref") or t.get("name") or "unnumbered trail")
                        + " ("
                        + number(t.get("shared_m"), " m matched", 0)
                        + ")"
                        for t in result[field]
                    )
                    or "none recorded"
                )
                + (
                    ". This does not establish that the entire outing "
                    "follows an official trail."
                )
            )
        elif field == "habitats":
            result[field] = record.get("habitats", [])
            lines.append(
                "Mapped woodland cover: "
                + number(100 * record.get("forest_share", 0), "%")
                + ". Woodland cover is not verified shade."
            )
        elif field == "parking":
            result[field] = record["start"].get("parking", [])
            lines.extend(
                name(p["poi_id"])
                + ": mapped access "
                + str(p.get("access") or "unknown")
                + ", walking distance "
                + number(p.get("walk_network_m"), " m", 0)
                + ", walking connection "
                + ("verified" if p.get("walk_path_verified") else "unverified")
                + "."
                for p in result[field]
            )
            if not result[field]:
                lines.append(
                    "No parking access with a verified walking connection "
                    "is recorded for this start."
                )
        elif field == "transit":
            result[field] = record["start"].get("near", [])
            lines.append(
                "Nearby mapped stops alone do not establish usable "
                "public transport. Walking access and current service "
                "must both be verified."
            )
    return result, " ".join(lines)
