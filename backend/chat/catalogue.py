"""Approved catalogue matching: graph lookup, authoritative PostGIS hydration.

No route generation and no hard-constraint relaxation. The same predicates
produce match verification, differences and the executed-plan readback.
"""

from __future__ import annotations

import json
import math
import unicodedata
from dataclasses import dataclass, field
from typing import Any

from fastapi import HTTPException
from vaivia_routes.catalogue import (
    character_failures,
    configuration_hash,
    estimated_minutes,
    keep_distinct,
    violations,
)

from chat.composer import ComposedPlan
from chat.intents import OutingIntent, StartSpec, TrailSearchIntent


def normalized(text: str) -> str:
    return " ".join(
        "".join(
            c
            for c in unicodedata.normalize("NFKD", text.casefold())
            if not unicodedata.combining(c)
        ).split()
    )


def decoded(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


@dataclass
class CatalogueAsk:
    characters: list[str]
    starts: list[str]
    rules: list[dict] = field(default_factory=list)
    reading: list[dict] = field(default_factory=list)
    target_minutes: float | None = None
    preferences: list[str] = field(default_factory=list)
    clarification: str | None = None


def compile_ask(plan: ComposedPlan, registry: dict, starts: dict) -> CatalogueAsk:
    outing = plan.outing
    search = plan.search
    if outing is None:
        outing = OutingIntent(
            activity="bike" if search and search.activity == "mtb" else "walk",
            party="kids" if search and search.family_friendly else None,
            max_hours=(
                search.max_duration_min / 60
                if search and search.max_duration_min is not None
                else None
            ),
            duration_mode=(
                "at_most" if search and search.max_duration_min is not None else None
            ),
            max_distance_km=(
                search.max_distance_m / 1000
                if search and search.max_distance_m is not None
                else None
            ),
            max_ascent_m=search.max_elevation_gain_m if search else None,
            surface_exclusions=[
                x
                for x in (search.surface_exclusions if search else [])
                if x in ("asphalt", "paved", "gravel")
            ],
            required_features=list(search.poi_types) if search else [],
            start=StartSpec(),
        )
    activity = "bike" if outing.activity in ("bike", "mtb") else "walk"
    specs = registry["characters"]
    unrestricted_activity = plan.outing is None and (
        not search or search.activity is None
    )
    characters = [
        k
        for k, c in specs.items()
        if unrestricted_activity or c["activity"] == activity
    ]
    ask = CatalogueAsk(
        characters=characters, starts=[s["id"] for s in starts["start_points"]]
    )

    def add(field: str, op: str, value: Any, label: str) -> None:
        for i, old in enumerate(ask.rules):
            if old["field"] != field or old["op"] != op:
                continue
            if op in ("min", "max"):
                tighter = value < old["value"] if op == "max" else value > old["value"]
                if tighter:
                    old["value"] = value
                    next(r for r in ask.reading if r["key"] == f"rule_{i}")[
                        "value"
                    ] = label
                return
            if old["value"] == value:
                return
        labels = {
            "estimated_minutes": "Time estimate",
            "asphalt_upper_share": "Asphalt",
            "paved_upper_share": "Paving",
            "distance_m": "Distance",
            "ascent_m": "Ascent",
            "features": "Features",
            "duration_basis": "Time basis",
            "destination_key": "Destination",
            "food_destination": "Food venue",
            "access_modes": "Access",
            "shape": "Shape",
        }
        ask.reading.append(
            {
                "key": f"rule_{len(ask.rules)}",
                "label": labels.get(field, field.replace("_", " ")),
                "value": label,
            }
        )
        ask.rules.append({"field": field, "op": op, "value": value})

    # Every field at the public intent boundary must either be executed or
    # refused explicitly. Legacy search intents still reach catalogue mode.
    unsupported = []
    if search:
        if (
            search.min_difficulty_level is not None
            or search.max_difficulty_level is not None
        ):
            unsupported.append("legacy difficulty labels")
        if search.season is not None:
            unsupported.append("season suitability")
        if search.exclude_hazards:
            unsupported.append("hazard exclusions")
        if set(search.surface_exclusions) - {"asphalt", "paved", "gravel"}:
            unsupported.append("those surface exclusions")
        if plan.outing and search.activity is not None:
            search_activity = "bike" if search.activity == "mtb" else "walk"
            if search.activity == "mixed" or search_activity != activity:
                unsupported.append("conflicting activity constraints")
    if outing.fitness is not None:
        unsupported.append("general fitness/difficulty labels")
    if outing.sleep is not None:
        unsupported.append("overnight accommodation")
    if unsupported:
        ask.clarification = (
            "This catalogue does not verify "
            + ", ".join(unsupported)
            + ". Choose a catalogue character and explicit "
            "distance, time or surface limits."
        )
        return ask
    if unrestricted_activity:
        activity = "walk" if search and search.family_friendly else "any"
    if search and search.family_friendly:
        outing = outing.model_copy(update={"party": "kids"})
    if outing.days != 1:
        ask.clarification = "The approved catalogue contains single-day outings only."
        return ask
    if outing.area and normalized(outing.area) not in (
        "bergamo",
        "parco dei colli",
        "parco dei colli di bergamo",
        "colli di bergamo",
    ):
        ask.clarification = (
            "This catalogue covers Parco dei Colli di Bergamo. "
            "Choose a reviewed park start."
        )
        return ask
    if outing.catalogue_character:
        if outing.catalogue_character not in specs:
            ask.clarification = (
                "That character is not available in the approved catalogue."
            )
            return ask
        ask.characters = [k for k in characters if k == outing.catalogue_character]
    if (
        outing.party in ("kids", "small_kids") or outing.child_age is not None
    ) and activity in ("walk", "any"):
        # Character selection is registry-driven through its reviewed traits.
        ask.characters = [k for k in ask.characters if specs[k].get("party") == "kids"]
    elif outing.party in ("kids", "small_kids") or outing.child_age is not None:
        add(
            "features",
            "contains",
            "reviewed_for_kids",
            "Reviewed for children on bikes required",
        )
    if outing.party in ("solo", "adults"):
        ask.characters = [k for k in ask.characters if specs[k].get("party") != "kids"]
    start = outing.start
    if start.mode == "here":
        if plan.near is None:
            ask.clarification = (
                "Share your location using Use my location, or name a park start."
            )
            return ask
        lat, lon = plan.near
        nearest = sorted(
            starts["start_points"],
            key=lambda s: ((s["coordinates"][1] - lat) * 111320) ** 2
            + ((s["coordinates"][0] - lon) * 111320 * math.cos(math.radians(lat))) ** 2,
        )[:3]
        if (
            not nearest
            or min(
                math.hypot(
                    (s["coordinates"][1] - lat) * 111320,
                    (s["coordinates"][0] - lon) * 77750,
                )
                for s in nearest
            )
            > 10000
        ):
            ask.clarification = (
                "That location is outside this park catalogue's nearby-start coverage."
            )
            return ask
        ask.starts = [s["id"] for s in nearest]
    elif start.name:
        key = normalized(start.name)
        matches = [
            s
            for s in starts["start_points"]
            if key
            in [normalized(s["name"]), *[normalized(a) for a in s.get("aliases", [])]]
        ]
        if not matches:
            ask.clarification = (
                f"No reviewed start named {start.name!r} exists in this catalogue."
            )
            return ask
        ask.starts = [s["id"] for s in matches]
    if search and search.region:
        region = normalized(search.region)
        if region not in (
            "bergamo",
            "parco dei colli",
            "parco dei colli di bergamo",
            "colli di bergamo",
        ):
            scoped = [
                s["id"]
                for s in starts["start_points"]
                if region
                in [
                    normalized(s["name"]),
                    *[normalized(a) for a in s.get("aliases", [])],
                ]
            ]
            if not scoped:
                ask.clarification = (
                    f"No reviewed start or park area named {search.region!r} "
                    "exists in this catalogue."
                )
                return ask
            ask.starts = [s for s in ask.starts if s in scoped]
            if not ask.starts:
                ask.clarification = (
                    "The requested start constraints refer to different places. "
                    "Choose one reviewed start."
                )
                return ask
    if start.mode in ("station", "parking"):
        add(
            "access_modes",
            "contains",
            "rail" if start.mode == "station" else "car",
            f"Verified {start.mode} access required",
        )
    if start.car_free:
        add(
            "public_transport_verified",
            "equals",
            True,
            "Verified public transport required",
        )
    if start.max_drive_min is not None:
        ask.clarification = (
            "This catalogue does not verify driving-time limits; "
            "choose a reviewed start."
        )
        return ask
    names = {s["id"]: s["name"] for s in starts["start_points"]}
    ask.reading.append(
        {"key": "starts", "value": "Starts: " + ", ".join(names[k] for k in ask.starts)}
    )
    ask.reading.append(
        {
            "key": "activity",
            "value": (
                "By bike"
                if activity == "bike"
                else (
                    "On foot"
                    if activity == "walk"
                    else "Walking and cycling catalogue routes"
                )
            ),
        }
    )
    if outing.party in ("kids", "small_kids") or outing.child_age is not None:
        ask.reading.append(
            {
                "key": "party",
                "value": "Children; estimated walking time uses adult time × 1.5",
            }
        )
    if outing.party in ("solo", "adults"):
        ask.reading.append(
            {
                "key": "party",
                "value": (
                    "Adult walking pace required"
                    if activity != "bike"
                    else "Adults cycling"
                ),
            }
        )
    if activity in ("walk", "bike"):
        add(
            "activity",
            "equals",
            activity,
            "By bike" if activity == "bike" else "On foot",
        )
    if outing.shape:
        shape = (
            "one_way"
            if outing.shape == "destination"
            and any(w.role == "eat" for w in outing.waypoints)
            else outing.shape
        )
        add("shape", "equals", shape, "Shape: " + shape.replace("_", " "))
    features = list(outing.required_features)
    for waypoint in outing.waypoints:
        if waypoint.kind:
            if waypoint.kind in (
                "restaurant",
                "cafe",
                "agriturismo",
                "hut",
            ) and waypoint.role in ("eat", "end"):
                add("food_destination", "equals", True, "Ends at a reviewed food venue")
            else:
                features.append(waypoint.kind)
        if waypoint.role == "eat":
            add("food_destination", "equals", True, "Ends at a reviewed food venue")
        if waypoint.role in ("bathe", "sleep"):
            ask.clarification = (
                "This catalogue does not verify bathing or "
                "overnight accommodation requests."
            )
            return ask
        if waypoint.kind in ("cafe", "agriturismo", "hut") and waypoint.role in (
            "eat",
            "end",
        ):
            add(
                "destination_kind",
                "equals",
                waypoint.kind,
                "Destination type: " + waypoint.kind,
            )
        if waypoint.role == "end" and waypoint.kind not in (
            "restaurant",
            "cafe",
            "agriturismo",
            "hut",
        ):
            add(
                "shape",
                "equals",
                "one_way",
                "Ends at the requested destination; one-way route required",
            )
        if waypoint.name:
            passing = waypoint.role == "pass"
            add(
                "place_keys" if passing else "destination_key",
                "contains" if passing else "equals",
                normalized(waypoint.name),
                ("Passes " if passing else "Destination: ") + waypoint.name,
            )
    if features:
        add(
            "features",
            "contains_all",
            list(dict.fromkeys(features)),
            "Required features: " + ", ".join(features),
        )
    if outing.max_distance_km is not None:
        add(
            "distance_m",
            "max",
            outing.max_distance_km * 1000,
            f"Distance ≤ {outing.max_distance_km:g} km",
        )
    if outing.max_ascent_m is not None:
        add(
            "ascent_m",
            "max",
            outing.max_ascent_m,
            f"Ascent ≤ {outing.max_ascent_m} m",
        )
    values = [h * 60 for h in (outing.min_hours, outing.max_hours) if h is not None]
    if values:
        ask.target_minutes = sum(values) / len(values)
        if outing.duration_mode == "at_most":
            lo, hi = 0, max(values)
        elif outing.duration_mode == "exact":
            lo = hi = values[0]
        elif outing.duration_mode == "range" or len(set(values)) > 1:
            lo = outing.min_hours * 60 if outing.min_hours is not None else 0
            hi = (
                outing.max_hours * 60
                if outing.max_hours is not None
                else max(c["duration_minutes"][1] for c in specs.values())
            )
        elif outing.duration_mode is None and len(values) == 1:
            lo = outing.min_hours * 60 if outing.min_hours is not None else 0
            hi = (
                outing.max_hours * 60
                if outing.max_hours is not None
                else max(c["duration_minutes"][1] for c in specs.values())
            )
        else:
            nominal = [
                specs[k]["duration_minutes"]
                for k in ask.characters
                if math.isclose(
                    sum(specs[k]["duration_minutes"]) / 2, ask.target_minutes
                )
            ]
            lo, hi = (
                (min(b[0] for b in nominal), max(b[1] for b in nominal))
                if nominal
                else (ask.target_minutes * 0.85, ask.target_minutes * 1.15)
            )
        add("estimated_minutes", "min", lo, f"Estimated moving time ≥ {lo:g} min")
        add("estimated_minutes", "max", hi, f"Estimated moving time ≤ {hi:g} min")
    else:
        bands = [
            f"{k}: {specs[k]['duration_minutes'][0]}–"
            f"{specs[k]['duration_minutes'][1]} min"
            for k in ask.characters
        ]
        ask.reading.append(
            {"key": "time", "value": "Character estimates — " + "; ".join(bands)}
        )
    if outing.duration_basis:
        bases = (
            ["whole_outing", "round_trip"]
            if outing.duration_basis in ("whole_outing", "round_trip")
            else ["outbound_only"]
        )
        add(
            "duration_basis",
            "in",
            bases,
            "Time basis: " + outing.duration_basis.replace("_", " "),
        )
        if outing.duration_basis == "round_trip":
            add(
                "shape",
                "in",
                ["loop", "out_and_back"],
                "Includes the return to the start",
            )
    caps = {}
    for surface in outing.surface_exclusions:
        field = (
            "asphalt_upper_share"
            if surface == "asphalt"
            else "paved_upper_share" if surface == "paved" else "gravel_share"
        )
        caps[field] = (
            registry["defaults"]["explicit_no_asphalt_max_share"]
            if surface == "asphalt"
            else 0
        )
    for field, value in (
        ("asphalt_upper_share", outing.asphalt_share_max),
        ("paved_upper_share", outing.paved_share_max),
    ):
        if value is not None:
            caps[field] = min(caps.get(field, 1), value)
    if "gravel_share" in caps:
        add(
            "unknown_surface_share",
            "max",
            0,
            "No untagged surface for the no-gravel constraint",
        )
    for field, value in caps.items():
        label = (
            "Asphalt"
            if field.startswith("asphalt")
            else "Paved surface" if field.startswith("paved") else "Gravel"
        )
        add(
            field,
            "max",
            value,
            f"{label} ≤ {value:.0%}; unknown surface counts toward the limit",
        )
    if search:
        for field, lower, upper, unit, scale in (
            ("distance_m", search.min_distance_m, search.max_distance_m, "km", 1000),
            (
                "ascent_m",
                search.min_elevation_gain_m,
                search.max_elevation_gain_m,
                "m",
                1,
            ),
        ):
            for op, value, sign in (("min", lower, "≥"), ("max", upper, "≤")):
                if value is not None:
                    add(
                        field,
                        op,
                        value,
                        f"{field.removesuffix('_m').capitalize()} {sign} "
                        f"{value/scale:g} {unit}",
                    )
        if search.max_duration_min is not None:
            add(
                "estimated_minutes",
                "max",
                search.max_duration_min,
                f"Estimated moving time ≤ {search.max_duration_min:g} min",
            )
        for surface in search.surface_exclusions:
            field = {
                "asphalt": "asphalt_upper_share",
                "paved": "paved_upper_share",
                "gravel": "gravel_share",
            }[surface]
            cap = (
                registry["defaults"]["explicit_no_asphalt_max_share"]
                if surface == "asphalt"
                else 0
            )
            if surface == "gravel":
                add(
                    "unknown_surface_share",
                    "max",
                    0,
                    "No untagged surface for the no-gravel constraint",
                )
            add(
                field,
                "max",
                cap,
                f"{surface.capitalize()} ≤ {cap:.0%}; "
                "unknown surface counts toward the limit",
            )
        if search.poi_types:
            add(
                "features",
                "contains_all",
                list(search.poi_types),
                "Additional required features: " + ", ".join(search.poi_types),
            )
    ask.preferences = [x for x in (outing.theme, outing.setting, plan.theme) if x]
    ask.reading.append(
        {
            "key": "catalogue",
            "value": "Approved routes only; character hard rules remain in force",
        }
    )
    if ask.preferences:
        ask.reading.append(
            {
                "key": "preferences",
                "value": "Preferences: " + ", ".join(ask.preferences),
            }
        )
    return ask


REQUEST_LABELS = {
    "asphalt_upper_share": "Possible asphalt",
    "paved_upper_share": "Possible paving",
    "gravel_share": "Gravel",
    "unknown_surface_share": "Untagged surface",
    "distance_m": "Distance",
    "ascent_m": "Ascent",
    "descent_m": "Descent",
    "estimated_minutes": "Estimated moving time",
    "duration_basis": "Time basis",
    "destination_kind": "Destination type",
    "destination_key": "Destination",
    "activity": "Activity",
    "shape": "Shape",
    "access_modes": "Access modes",
    "food_destination": "Food-venue destination",
    "public_transport_verified": "Public transport walking access and service",
}


def request_differences(facts: dict, rules: list[dict]) -> list[str]:
    """User-facing explanations of the same predicates used for exact matches.

    Internal rule diagnostics stay in the shared validator and review pipeline.
    """

    def value(field: str, item: Any) -> str:
        if item is None:
            return "unknown"
        if isinstance(item, bool):
            return "yes" if item else "no"
        if isinstance(item, (int, float)):
            if "share" in field:
                return f"{item*100:g}%"
            if field == "distance_m":
                return f"{item/1000:g} km"
            if field == "estimated_minutes":
                return f"{item:g} min"
            if field.endswith("_m"):
                return f"{item:g} m"
            return str(item)
        if isinstance(item, list):
            return ", ".join(value(field, v) for v in item) or "none recorded"
        return {"walk": "walking", "bike": "cycling", "cafe": "café"}.get(
            str(item), str(item).replace("_", " ")
        )

    differences = []
    for rule in rules:
        if not violations(facts, [rule]):
            continue
        field, op, expected = rule["field"], rule["op"], rule["value"]
        actual = facts.get(field)
        label = REQUEST_LABELS.get(field, field.replace("_", " ").capitalize())
        if field in ("features", "place_keys") and op in ("contains", "contains_all"):
            required = expected if op == "contains_all" else [expected]
            missing = [v for v in required if actual is None or v not in actual]
            noun = "places" if field == "place_keys" else "features"
            differences.append(
                f"Required {noun} not recorded on this route: " + value(field, missing)
            )
            continue
        shown = value(field, actual)
        requested = value(field, expected)
        if op in ("max", "min"):
            if shown == requested and actual is not None and actual != expected:
                shown = ("just over " if op == "max" else "just under ") + shown
            requirement = ("at most " if op == "max" else "at least ") + requested
        elif op == "in":
            requirement = " or ".join(value(field, v) for v in expected)
        elif op == "contains":
            requirement = (
                requested + " access" if field == "access_modes" else requested
            )
        else:
            requirement = requested
        if field == "public_transport_verified":
            shown = (
                "verified"
                if actual is True
                else "unknown" if actual is None else "unverified"
            )
            requirement = "verified" if expected is True else requirement
        message = f"{label}: {shown}; requested {requirement}"
        if field in ("asphalt_upper_share", "paved_upper_share"):
            message += " (unknown surface counts toward the limit)"
        differences.append(message)
    return differences


def card(row: dict, release_id: str) -> dict:
    doc = row["document"]
    facts = row["facts"]
    meta = doc["catalogue"]
    difficulty = doc["difficulty"]
    return {
        "id": row["route_id"],
        "version": row["version"],
        "release_id": release_id,
        "activity": facts["activity"],
        "kind": "catalogue",
        "shape": facts["shape"],
        "name": doc["identity"]["name"],
        "ref": None,
        "destination_name": (meta.get("destination") or {}).get("name"),
        **doc["measures"],
        "lowest_m": min(doc["profile"]["elevation_m"]) if doc.get("profile") else None,
        "highest_m": max(doc["profile"]["elevation_m"]) if doc.get("profile") else None,
        "surface_dominant": doc["surface"]["dominant"],
        "pieces": 1,
        "continuous": True,
        "graded_share": difficulty["graded_share"],
        "sac_scale": difficulty["sac_scale"],
        "sac_max": difficulty["sac_max"],
        "mtb_rideable": facts.get("bicycle_legal_entire_route"),
        "mtb_scale": (
            str(facts["mtb_max_rank"])
            if facts.get("mtb_max_rank") is not None
            else None
        ),
        "bike_blocked_m": None,
        "off_road_share": 1 - facts.get("road_share", 0),
        "score": row["score"],
        "start_vertex_id": None,
        "start_names": [meta["start_name"]],
        "car_free": facts.get("public_transport_verified", False),
        "transport_status": (
            "Public transport walking access and service verified"
            if facts.get("public_transport_verified")
            else (
                "Nearby stop mapped; walking access and service unverified"
                if meta.get("transport")
                else "Public transport access and service unverified"
            )
        ),
        "start_lon": meta["start_coordinates"][0],
        "start_lat": meta["start_coordinates"][1],
        "pois": [{"name": p["name"], "type": p["kind"]} for p in doc["places"]],
        "estimated_minutes": meta["estimated_minutes"],
        "duration_basis": meta["duration_basis"],
        "character": meta["character"],
        "venue": meta.get("destination") if facts.get("food_destination") else None,
        "return_options": meta.get("return_options", []),
        "surface": facts["surface"],
    }


def character_card(
    row: dict, record: dict, character: str, registry: dict, release_id: str
) -> dict:
    from vaivia_routes.catalogue_projection import measures
    from vaivia_routes.catalogue_view import document_view

    validate_document(row, registry)
    config = registry["characters"][character]
    doc = document_view(row["document"], record, character, registry)
    facts = {
        **row["facts"],
        **(
            row["facts"].get("itinerary_facts", {})
            if config["duration_basis"] != "outbound_only"
            else {}
        ),
        "shape": doc["shape"],
        "surface": doc["surface"]["distribution"],
        "activity": config["activity"],
    }
    rendered = card({**row, "document": doc, "facts": facts}, release_id)
    rendered.update(
        geometry_character=character,
        character=character,
        availability=record.get("availability", "unknown"),
    )
    if config["activity"] == "bike":
        metrics = measures(
            record["legs"]
            if config["duration_basis"] != "outbound_only"
            else record["legs"][:1]
        )
        rendered["estimated_minutes_range"] = [
            metrics["est_min_bike_min"],
            metrics["est_min_bike_max"],
        ]
    return rendered


class CatalogueStore:
    def __init__(self, pool: Any):
        self.pool = pool

    async def release(self, rid: str) -> dict:
        row = await self.pool.fetchrow(
            "SELECT registry,starts FROM catalogue.release r "
            "JOIN catalogue.active_release a USING(release_id) WHERE r.release_id=$1",
            rid,
        )
        if row is None:
            raise HTTPException(503, "catalogue_release_mismatch")
        return {k: decoded(row[k]) for k in ("registry", "starts")}

    async def hydrate(self, refs: list[dict], release_id: str) -> list[dict]:
        rows = await self.pool.fetch(
            (
                "SELECT\n          "
                "v.route_id,v.version,v.status,v.document,v.f"
                "acts,v.ground,v.score,r.character_id,r.start"
                "_id\nFROM catalogue.release_route rr JOIN "
                "catalogue.route_version v "
                "USING(route_id,version)\n         JOIN "
                "catalogue.validated_route r USING(route_id)\n "
                "        WHERE rr.release_id=$1 AND "
                "v.route_id=ANY($2::text[]) AND "
                "v.status='approved'\nAND NOT EXISTS(SELECT 1 "
                "FROM catalogue.route_version newer WHERE\n    "
                "      newer.route_id=v.route_id AND "
                "newer.version>v.version)"
            ),
            release_id,
            [r["route_id"] for r in refs],
        )
        by_id = {
            r["route_id"]: {
                **dict(r),
                **{k: decoded(r[k]) for k in ("document", "facts", "ground")},
            }
            for r in rows
        }
        overlaps = await self.pool.fetch(
            "SELECT route_a,route_b,shared_fraction FROM catalogue.route_overlap "
            "WHERE release_id=$1 AND route_a=ANY($2::text[]) "
            "AND route_b=ANY($2::text[])",
            release_id,
            list(by_id),
        )
        # Every pair was measured offline. Non-intersecting pairs have zero share.
        for row in by_id.values():
            row["overlap_with"] = {rid: 0.0 for rid in by_id}
        for a, b, share in overlaps:
            by_id[a]["overlap_with"][b] = share
            by_id[b]["overlap_with"][a] = share
        result = []
        for ref in refs:
            row = by_id.get(ref["route_id"])
            if row is None or row["version"] != ref["version"]:
                raise HTTPException(503, "catalogue_version_unavailable")
            result.append(row)
        return result

    async def cards(
        self, ids: list[str], character: str | None = None
    ) -> tuple[list[dict], list[str]]:
        refs = await self.pool.fetch(
            """SELECT rr.route_id,rr.version,rr.release_id
FROM catalogue.active_release a JOIN catalogue.release_route rr USING(release_id)
          JOIN catalogue.route_version v USING(route_id,version)
          WHERE rr.route_id=ANY($1::text[]) AND v.status='approved'
AND NOT EXISTS(SELECT 1 FROM catalogue.route_version n WHERE n.route_id=v.route_id AND
          n.version>v.version)""",
            ids,
        )
        if not refs:
            return [], ids
        by_id = {}
        for release_id in {r["release_id"] for r in refs}:
            group = [dict(r) for r in refs if r["release_id"] == release_id]
            registry = (await self.release(release_id))["registry"]
            for row in await self.hydrate(group, release_id):
                validate_document(row, registry)
                if registry.get("schema_version", 1) >= 2:
                    raw = await self.pool.fetchrow(
                        (
                            (
                                "SELECT "
                                "rr.body,coalesce(os.availability,rr.body->>'"
                                "availability','unknown') AS availability "
                                "FROM catalogue.release_record rr LEFT JOIN "
                                "catalogue.route_operational_status os "
                                "USING(route_id) WHERE rr.release_id=$1 AND "
                                "rr.route_id=$2"
                            )
                        ),
                        release_id,
                        row["route_id"],
                    )
                    if raw is None:
                        continue
                    record = decoded(raw["body"])
                    record["availability"] = raw["availability"]
                    aa = await self.pool.fetch(
                        (
                            "SELECT "
                            "character_id,body,review_status,is_current "
                            "FROM catalogue.route_assessment WHERE "
                            "route_id=$1 AND version=$2 AND is_current "
                            "AND review_status='approved' AND "
                            "result='compatible'"
                        ),
                        row["route_id"],
                        row["version"],
                    )
                    record["assessments"] = {
                        a["character_id"]: {
                            **decoded(a["body"]),
                            "review_status": a["review_status"],
                            "current": a["is_current"],
                        }
                        for a in aa
                    }
                    if not aa:
                        continue
                    if character is not None and character not in record["assessments"]:
                        continue
                    chosen = character or (
                        row["character_id"]
                        if row["character_id"] in record["assessments"]
                        else sorted(record["assessments"])[0]
                    )
                    by_id[row["route_id"]] = character_card(
                        row, record, chosen, registry, release_id
                    )
                else:
                    by_id[row["route_id"]] = card(row, release_id)
        return [by_id[i] for i in ids if i in by_id], [i for i in ids if i not in by_id]

    async def document(
        self, route_id: str, version: int | None = None, character: str | None = None
    ) -> dict:
        row = await self.pool.fetchrow(
            """SELECT v.document,v.version,v.route_id,v.facts,
          r.character_id,r.start_id,rel.registry FROM catalogue.active_release a
          JOIN catalogue.release_route rr ON rr.release_id=a.release_id
          JOIN catalogue.route_version v USING(route_id,version)
          JOIN catalogue.validated_route r ON r.route_id=v.route_id
          JOIN catalogue.release rel ON rel.release_id=a.release_id
WHERE v.route_id=$1 AND v.status='approved' AND ($2::integer IS NULL OR v.version=$2)
AND NOT EXISTS(SELECT 1 FROM catalogue.route_version n WHERE n.route_id=v.route_id AND
          n.version>v.version)""",
            route_id,
            version,
        )
        if row is None:
            raise HTTPException(404, "approved catalogue version unavailable")
        prepared = {
            **dict(row),
            "document": decoded(row["document"]),
            "facts": decoded(row["facts"]),
        }
        registry = decoded(row["registry"])
        validate_document(prepared, registry)
        if character is not None:
            from vaivia_routes.catalogue_view import document_view

            public = await self.pool.fetchrow(
                (
                    "SELECT rr.body FROM catalogue.release_record "
                    "rr JOIN catalogue.active_release ar "
                    "USING(release_id) WHERE rr.route_id=$1 AND "
                    "rr.version=$2"
                ),
                route_id,
                row["version"],
            )
            if public is None:
                raise HTTPException(503, "catalogue record unavailable")
            record = decoded(public["body"])
            assessments = await self.pool.fetch(
                (
                    "SELECT "
                    "character_id,body,review_status,is_current "
                    "FROM catalogue.route_assessment WHERE "
                    "route_id=$1 AND version=$2 AND is_current"
                ),
                route_id,
                row["version"],
            )
            record["assessments"] = {
                a["character_id"]: {
                    **decoded(a["body"]),
                    "review_status": a["review_status"],
                    "current": a["is_current"],
                }
                for a in assessments
            }
            try:
                return document_view(prepared["document"], record, character, registry)
            except (KeyError, ValueError) as exc:
                raise HTTPException(404, "approved character view unavailable") from exc
        return prepared["document"]


def validate_document(row: dict, registry: dict) -> None:
    """Every reader checks the same stored identity, measures and hard evidence."""
    try:
        doc, facts = row["document"], row["facts"]
        meta = doc["catalogue"]
        spec = registry["characters"][row["character_id"]]
        if (
            doc["id"] != row["route_id"]
            or doc["schema_version"]
            != ("3.1" if registry.get("schema_version", 1) >= 2 else "3.0")
            or meta["character"] != row["character_id"]
            or meta["config_hash"] != configuration_hash(spec, registry)
            or (
                meta["estimated_minutes"] != estimated_minutes(facts, spec, registry)
                if registry.get("schema_version", 1) >= 2
                else not math.isclose(
                    meta["estimated_minutes"],
                    estimated_minutes(facts, spec, registry) or -1,
                    rel_tol=1e-12,
                    abs_tol=1e-6,
                )
            )
        ):
            raise ValueError("identity/config/time mismatch")
        for field in ("distance_m", "ascent_m", "descent_m"):
            if not math.isclose(
                doc["measures"][field], facts[field], rel_tol=1e-12, abs_tol=1e-6
            ):
                raise ValueError("document/facts measures mismatch")
        if meta["duration_basis"] != spec["duration_basis"] or (
            "duration_basis" in facts
            and facts["duration_basis"] != meta["duration_basis"]
        ):
            raise ValueError("duration basis mismatch")
        if registry.get("schema_version", 1) < 2 and character_failures(
            facts, spec, registry
        ):
            raise ValueError("hard-rule evidence changed")
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise HTTPException(503, "catalogue_document_mismatch") from exc


class CatalogueService:
    def __init__(
        self, db: Any, store: CatalogueStore, territory: str = "parco_dei_colli"
    ):
        self.db, self.store, self.territory = db, store, territory

    async def search(self, plan: ComposedPlan) -> tuple[dict, dict]:
        manifests = await self.db.run_named(
            "catalogue_manifest", territory=self.territory
        )
        if not manifests:
            raise HTTPException(503, "approved catalogue has not been published")
        manifest = manifests[0]
        release_id = manifest["release_id"]
        if (
            not isinstance(manifest.get("route_count"), int)
            or isinstance(manifest["route_count"], bool)
            or not 0 < manifest["route_count"] <= 1000
        ):
            raise HTTPException(503, "catalogue exceeds the verified candidate bound")
        release = await self.store.release(release_id)
        registry = release["registry"]
        if registry.get("schema_version", 1) >= 2:
            raise HTTPException(
                503,
                (
                    "Reviewed catalogue releases require the "
                    "verified A, B or C query path; the frozen "
                    "legacy service cannot relax character rules."
                ),
            )
        ask = compile_ask(plan, registry, release["starts"])
        if ask.clarification:
            return {
                "clarification": ask.clarification,
                "suggestions": [],
                "catalogue": True,
                "reading": [],
            }, {}
        params = {
            "territory": self.territory,
            "release_id": release_id,
            "characters": ask.characters,
            "starts": ask.starts,
            "rules": ask.rules,
            "limit": 1000,
        }
        refs = await self.db.run_named("catalogue_matches", **params)
        rows = await self.store.hydrate(refs, release_id)

        def differences(row: dict) -> list[str]:
            facts = {
                **row["facts"],
                "estimated_minutes": row["document"]["catalogue"]["estimated_minutes"],
                "duration_basis": row["document"]["catalogue"]["duration_basis"],
            }
            extra = []
            if row["character_id"] not in ask.characters:
                actual = registry["characters"][row["character_id"]]["description"]
                requested = (
                    "; ".join(
                        registry["characters"][key]["description"]
                        for key in ask.characters
                    )
                    or "no character meets the requested combination"
                )
                extra.append(f"Route character: {actual}; requested {requested}")
            if row["start_id"] not in ask.starts:
                extra.append(
                    "Starts at "
                    + row["document"]["catalogue"]["start_name"]
                    + "; requested "
                    + " or ".join(
                        s["name"]
                        for s in release["starts"]["start_points"]
                        if s["id"] in ask.starts
                    )
                )
            return extra + request_differences(facts, ask.rules)

        def authoritative(row: dict) -> None:
            validate_document(row, registry)

        for row in rows:
            authoritative(row)
            if differences(row) or character_failures(
                row["facts"], registry["characters"][row["character_id"]], registry
            ):
                raise HTTPException(503, "catalogue_graph_facts_mismatch")

        def fit(row: dict) -> float:
            estimate = row["document"]["catalogue"]["estimated_minutes"]
            gap = (
                abs(estimate - ask.target_minutes) / max(1, ask.target_minutes)
                if ask.target_minutes
                else 0
            )
            bonus = (
                0.2 * row["facts"].get("forest_share", 0)
                if any(
                    "forest" in x or "shad" in x or x == "nature"
                    for x in ask.preferences
                )
                else 0
            )
            proximity = 0.0
            if plan.near and plan.outing and plan.outing.start.mode == "here":
                lat, lon = plan.near
                start_lon, start_lat = row["document"]["catalogue"]["start_coordinates"]
                kilometres = math.hypot(
                    (start_lat - lat) * 111.32,
                    (start_lon - lon) * 111.32 * math.cos(math.radians(lat)),
                )
                proximity = 0.1 / (1 + kilometres)
            return row["score"] + bonus + proximity - gap

        ranked = [{**r, "score": fit(r)} for r in rows]
        overlap = registry["defaults"]["maximum_shared_length_fraction"]
        matched = keep_distinct(ranked, maximum=3, overlap=overlap)
        alternative_rows = []
        reasons = []
        if not matched:
            alternatives = await self.db.run_named(
                "catalogue_candidates",
                territory=self.territory,
                release_id=release_id,
                limit=1000,
            )
            if len(alternatives) != manifest["route_count"]:
                raise HTTPException(503, "catalogue_projection_incomplete")
            pool = await self.store.hydrate(alternatives, release_id)
            eligible = []
            for r in pool:
                authoritative(r)
                if character_failures(
                    r["facts"], registry["characters"][r["character_id"]], registry
                ):
                    raise HTTPException(503, "catalogue hard-rule evidence changed")
                diffs = differences(r)
                if not diffs:
                    raise HTTPException(503, "catalogue_match_projection_incomplete")
                eligible.append(
                    {**r, "score": fit(r) - len(diffs), "differences": diffs}
                )
            alternative_rows = keep_distinct(eligible, maximum=3, overlap=overlap)
            reasons = sorted(
                {d for r in alternative_rows for d in r["differences"]}
            ) or [
                "No approved route in this catalogue meets the requested combination."
            ]
        cards = [{**card(r, release_id), "match_status": "match"} for r in matched]
        alternatives = [
            {
                **card(r, release_id),
                "match_status": "alternative",
                "differences": r["differences"],
            }
            for r in alternative_rows
        ]
        answer = (
            f"I found {len(cards)} approved routes that meet your request."
            if cards
            else "No approved catalogue route meets all your constraints."
        )
        if alternatives:
            answer += (
                f" {len(alternatives)} alternatives are labelled "
                "with their differences."
            )
        for key in sorted({r["character_id"] for r in matched + alternative_rows}):
            spec = registry["characters"][key]
            ask.reading.append(
                {
                    "key": "selected_" + key,
                    "label": "Route character",
                    "value": (
                        f"{spec['description']}: {spec['duration_minutes'][0]}–"
                        f"{spec['duration_minutes'][1]} estimated min; "
                        f"{spec['time_model'].replace('_',' ')}; "
                        f"{spec['duration_basis'].replace('_',' ')}"
                    ),
                }
            )
        results = {
            "kind": "loop_search",
            "catalogue": True,
            "catalogue_release_id": release_id,
            "loops": cards,
            "total_loops": len(cards),
            "alternatives": alternatives,
            "no_match_reasons": reasons,
            "reading": ask.reading,
            "catalogue_answer": answer,
        }
        all_cards = cards + alternatives
        refs = {
            "loop_ids": [r["id"] for r in all_cards],
            "catalogue_results": {
                k: v for k, v in results.items() if k not in ("loops", "alternatives")
            },
            "catalogue_refinement_cards": [
                {
                    "route_id": r["route_id"],
                    "version": r["version"],
                    "character": r["character_id"],
                    "start_name": r["document"]["catalogue"]["start_name"],
                    "distance_m": r["facts"]["distance_m"],
                }
                for r in matched + alternative_rows
            ],
            "catalogue_cards": [
                {
                    k: r.get(k)
                    for k in (
                        "id",
                        "version",
                        "release_id",
                        "match_status",
                        "differences",
                    )
                }
                for r in all_cards
            ],
        }
        return results, refs


def refine_selected(plan: ComposedPlan, previous: list[dict]) -> ComposedPlan:
    """An ordinal narrows matching around a prior card; it never edits its line."""
    outing = plan.outing
    if outing is None or not (outing.refine_from or outing.relative_distance):
        return plan
    from chat.intents import ClarifyIntent

    explicit = outing.refine_from is not None
    index = (
        outing.refine_from - 1
        if explicit
        else min(
            range(len(previous)), key=lambda i: previous[i]["distance_m"], default=-1
        )
    )
    if index < 0 or index >= len(previous):
        return ComposedPlan(
            clarify=ClarifyIntent(
                question=(
                    "That card number is unavailable. "
                    "Choose one of the latest routes, or ask again."
                )
            )
        )
    selected = previous[index]
    update = {"refine_from": None, "relative_distance": None}
    search = plan.search
    if explicit:
        # Preserve car-free, station/parking and drive constraints when an
        # ordinal selects a concrete start. Selecting a card cannot relax them.
        update.update(
            catalogue_character=selected["character"],
            start=outing.start.model_copy(
                update={
                    "mode": (
                        outing.start.mode
                        if outing.start.mode in ("station", "parking")
                        else "named"
                    ),
                    "name": selected["start_name"],
                }
            ),
        )
    if outing.relative_distance:
        target = selected["distance_m"] * (
            0.8 if outing.relative_distance == "shorter" else 1.2
        )
        if outing.relative_distance == "shorter":
            cap = target / 1000
            update["max_distance_km"] = (
                min(cap, outing.max_distance_km)
                if outing.max_distance_km is not None
                else cap
            )
        else:
            # Raising only a maximum still admits the shorter old route.
            # A real minimum enforces "longer" while explicit ceilings remain.
            search = (search or TrailSearchIntent()).model_copy(
                update={
                    "min_distance_m": max(
                        target,
                        (
                            search.min_distance_m
                            if search and search.min_distance_m is not None
                            else 0
                        ),
                    ),
                }
            )
    return ComposedPlan(
        search=search,
        theme=plan.theme,
        near=plan.near,
        outing=outing.model_copy(update=update),
    )
