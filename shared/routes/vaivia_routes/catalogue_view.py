"""Character view of an immutable, approved itinerary; no routing or new ground."""

from __future__ import annotations

from copy import deepcopy

from .catalogue_projection import measures
from .document import SAC_ORDER


def document_view(document: dict, record: dict, character: str, registry: dict) -> dict:
    a = record.get("assessments", {}).get(character, {})
    if not (
        a.get("current")
        and a.get("result") == "compatible"
        and a.get("review_status") == "approved"
        and a.get("rules")
        and all(r["status"] in ("pass", "not_applicable") for r in a["rules"])
    ):
        raise ValueError("character view requires current exact-version approval")
    config = registry["characters"][character]
    whole = config["duration_basis"] != "outbound_only"
    selected = record["legs"] if whole else record["legs"][:1]
    result = deepcopy(document)
    if document["shape"] == "one_way" and whole:
        returns = document["catalogue"].get("return_options", [])
        if len(returns) != 1:
            raise ValueError("whole itinerary return unavailable")
        back = returns[0]
        coords = document["geometry"]["coordinates"]
        if coords[-1] != back["geometry"]["coordinates"][0]:
            raise ValueError("stored leg endpoints do not connect")
        result["geometry"] = {
            "type": "LineString",
            "coordinates": coords + back["geometry"]["coordinates"][1:],
        }
        if document.get("profile") and back.get("profile"):
            first = document["profile"]
            second = back["profile"]
            result["profile"] = {
                "distance_m": first["distance_m"]
                + [first["distance_m"][-1] + d for d in second["distance_m"][1:]],
                "elevation_m": first["elevation_m"] + second["elevation_m"][1:],
            }
        else:
            result["profile"] = None
        result["shape"] = record.get("itinerary_shape", "out_and_back")
        result["catalogue"]["return_options"] = []
        d = sum(l["distance_m"] for l in selected)
        raw = {}
        for shares, length in (
            (document["surface"]["distribution"], document["measures"]["distance_m"]),
            (back["surface"], back["measures"]["distance_m"]),
        ):
            for k, v in shares.items():
                raw[k] = raw.get(k, 0) + v * length / d
        result["surface"] = {"distribution": raw, "dominant": max(raw, key=raw.get)}
        grades = [document["difficulty"], back["difficulty"]]
        known = [g.get("sac_max") for g in grades if g.get("sac_max")]
        result["difficulty"]["sac_max"] = (
            max(known, key=lambda g: SAC_ORDER.index(g))
            if len(known) == len(grades)
            else None
        )
        distribution = {}
        for grade, length in zip(
            grades,
            [document["measures"]["distance_m"], back["measures"]["distance_m"]],
            strict=True,
        ):
            for g, share in grade.get("distribution", {}).items():
                distribution[g] = distribution.get(g, 0) + share * length / d
        result["difficulty"].update(
            distribution=distribution,
            graded_share=sum(distribution.values()),
            sac_scale=next(
                (g for g in reversed(SAC_ORDER) if distribution.get(g, 0) >= 0.05), None
            ),
        )
    m = measures(selected)
    result["measures"] = {k: m[k] for k in ("distance_m", "ascent_m", "descent_m")}
    pace = {"adult_walk": "adult", "child_walk": "child", "bike": "bike"}[
        config["time_model"]
    ]
    result["identity"]["activity"] = config["activity"]
    result["catalogue"].update(
        character=character,
        duration_basis=config["duration_basis"],
        estimated_minutes=m["est_min_" + pace],
    )
    return result
