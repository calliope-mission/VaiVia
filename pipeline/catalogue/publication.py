"""Offline release records and ontology projection from exact approved versions."""

from __future__ import annotations

import json

from psycopg.types.json import Jsonb
from vaivia_routes.catalogue import (
    GRAVEL,
    GROUND,
    PAVED,
    assess_character,
    content_hash,
    estimated_minutes,
    time_bounds,
)
from vaivia_routes.catalogue_projection import public_payload

from catalogue.assessments import current_assessments

POI_ROLES = {
    "peak": "Peak",
    "viewpoint": "Viewpoint",
    "playground": "Playground",
    "drinking_water": "DrinkingWater",
    "spring": "DrinkingWater",
    "restaurant": "FoodVenue",
    "cafe": "FoodVenue",
    "agriturismo": "FoodVenue",
    "hut": "FoodVenue",
    "toilets": "Toilets",
    "bench": "Bench",
    "parking": "Parking",
    "bus_stop": "TransitStop",
    "station": "TransitStop",
}


def poi_id(value: str) -> str:
    return (
        value
        if value.startswith("osm:")
        else (
            "osm:" + value
            if value[:1] in ("n", "w", "r") and value[1:].isdigit()
            else value
        )
    )


def surface_metres(shares: dict, distance: float) -> dict:
    result = {
        k: 0.0
        for k in (
            "asphalt",
            "paved_generic",
            "paved_other",
            "gravel",
            "ground",
            "untagged",
        )
    }
    for kind, share in shares.items():
        group = (
            "asphalt"
            if kind == "asphalt"
            else (
                "paved_generic"
                if kind == "paved"
                else (
                    "paved_other"
                    if kind in PAVED
                    else (
                        "gravel"
                        if kind in GRAVEL
                        else "ground" if kind in GROUND else "untagged"
                    )
                )
            )
        )
        result[group] += share * distance
    if abs(sum(result.values()) - distance) > 1e-5:
        raise ValueError("surface partition mismatch")
    return result


def leg_facts(facts: dict, role: str, registry: dict) -> dict:
    d = facts["distance_m"]
    result = {k: facts.get(k) for k in ("distance_m", "ascent_m", "descent_m")}
    result.update(
        role=role,
        surface=surface_metres(facts["surface"], d),
        visits=[],
        passes_near=[],
        sac_max=facts.get("sac_max_rank"),
        sac_unknown_m=d if facts.get("sac_max_rank") is None else 0,
        mtb_max=facts.get("mtb_max_rank"),
        mtb_unknown_m=d if facts.get("mtb_max_rank") is None else 0,
        max_gradient_pct=(
            None
            if facts.get("rolling_50m_gradient_max") is None
            else facts["rolling_50m_gradient_max"] * 100
        ),
        forest_share=facts.get("forest_share"),
        road_share=facts.get("road_share"),
        exposure=(
            "present"
            if facts.get("exposed")
            else "none" if facts.get("exposed") is False else "unknown"
        ),
    )
    for pace, model in (
        ("adult", "adult_walk"),
        ("child", "child_walk"),
        ("bike", "bike"),
    ):
        result["est_min_" + pace] = estimated_minutes(
            facts, {"time_model": model}, registry
        )
    result["est_min_bike_min"], result["est_min_bike_max"] = time_bounds(
        facts, {"time_model": "bike"}, registry
    )
    return result


def spatial_pois(conn, geometry: dict, distance_m: float) -> list[dict]:
    # Proximity never proves an access path. Only actual mapped points on the
    # route can be VISITS; polygons and offsets remain PASSES_NEAR.
    rows = conn.execute(
        """WITH route AS (SELECT ST_Transform(ST_SetSRID(ST_GeomFromGeoJSON(%s),4326),32632) AS g)
      SELECT osm_type||osm_id::text,name,poi_type,tags,ST_Distance(ST_Transform(p.geom,32632),r.g),
             ST_LineLocatePoint(r.g,ST_ClosestPoint(ST_Transform(p.geom,32632),r.g)),ST_GeometryType(p.geom)
      FROM staging.osm_poi p CROSS JOIN route r
      WHERE ST_DWithin(ST_Transform(p.geom,32632),r.g,100) ORDER BY osm_type,osm_id""",
        (json.dumps(geometry),),
    ).fetchall()
    result = []
    for pid, name, kind, tags, straight, fraction, gtype in rows:
        typ = POI_ROLES.get(kind)
        if not typ:
            continue
        # A spring with unknown potability is not labelled drinking water.
        if kind == "spring" and tags.get("drinking_water") != "yes":
            continue
        on = (
            gtype == "ST_Point"
            and straight <= 1
            and tags.get("access") not in ("private", "no")
            and tags.get("foot") != "no"
        )
        result.append(
            {
                "id": poi_id(pid),
                "name": name or pid,
                "types": [typ],
                "source": "OpenStreetMap",
                "source_date": tags.get("check_date"),
                "opening_hours_text": tags.get("opening_hours"),
                "cuisine": tags.get("cuisine"),
                "access": tags.get("access"),
                "visit": on,
                "pos_m": fraction * distance_m,
                "straight_m": straight,
            }
        )
    return result


def record(
    conn, row: dict, start: dict, registry: dict, release_id: str
) -> tuple[dict, list[dict], list[dict]]:
    if row["status"] != "approved" or start.get("review_status") != "approved":
        raise ValueError("unapproved route/start")
    assessments = {}
    for assessment in current_assessments(conn, row["route_id"], row["version"]):
        body = assess_character(row["facts"], assessment["character_id"], registry)
        if body["assessment_hash"] != assessment["body"]["assessment_hash"]:
            raise ValueError("stale assessment facts or rules")
        # The serving snapshot contains only approved compatible assessments.
        if assessment["review_status"] == "approved" and body["result"] == "compatible":
            assessments[assessment["character_id"]] = {
                **body,
                "review_status": "approved",
                "current": True,
            }
    if not assessments:
        raise ValueError("route has no current approved compatible character")
    doc = row["document"]
    meta = doc["catalogue"]
    primary = leg_facts(
        row["facts"], "outbound" if doc["shape"] == "one_way" else "whole", registry
    )
    legs = [primary]
    private_legs = [(primary, doc["geometry"])]
    if doc["shape"] == "one_way":
        returns = meta.get("return_options", [])
        if len(returns) != 1 or not returns[0].get("facts"):
            raise ValueError("reviewed restaurant return facts required")
        back = leg_facts(returns[0]["facts"], "return", registry)
        legs.append(back)
        private_legs.append((back, returns[0]["geometry"]))
    pois = {}
    accesses = []
    offset = 0
    target = meta.get("destination")
    for index, (leg, geometry) in enumerate(private_legs):
        for p in spatial_pois(conn, geometry, leg["distance_m"]):
            public = {
                k: v
                for k, v in p.items()
                if k not in ("visit", "pos_m", "straight_m") and v is not None
            }
            pois[p["id"]] = public
            if p["visit"]:
                leg["visits"].append(
                    {
                        "poi_id": p["id"],
                        "types": p["types"],
                        "pos_m": p["pos_m"],
                        "itin_pos_m": offset + p["pos_m"],
                        "approach": "on_route",
                        "spur_m": 0,
                        "evidence": "mapped point on reviewed route",
                    }
                )
            else:
                leg["passes_near"].append(
                    {
                        "poi_id": p["id"],
                        "pos_m": p["pos_m"],
                        "straight_m": p["straight_m"],
                        "detour_network_m": None,
                        "access_verified": False,
                    }
                )
        if index == 0 and target:
            pid = poi_id(target["id"])
            typ = POI_ROLES.get(target["kind"])
            if not typ:
                raise ValueError("unsupported target POI type")
            tags = target.get("tags", {})
            pois[pid] = {
                "id": poi_id(pid),
                "name": target.get("name") or pid,
                "types": [typ],
                "source": "OpenStreetMap",
                **(
                    {"opening_hours_text": tags["opening_hours"]}
                    if tags.get("opening_hours")
                    else {}
                ),
            }
            if not any(v["poi_id"] == pid for v in leg["visits"]):
                if typ != "FoodVenue":
                    raise ValueError(
                        "target peak must be reached on the reviewed route"
                    )
                if row["facts"].get("accessible_venue_connection") is not True:
                    raise ValueError("venue access unknown")
                leg["visits"].append(
                    {
                        "poi_id": pid,
                        "types": [typ],
                        "pos_m": leg["distance_m"],
                        "itin_pos_m": offset + leg["distance_m"],
                        "approach": "verified_entrance",
                        "spur_m": target["offset_m"],
                        "evidence": "mapped connected entrance included in review",
                    }
                )
                leg["passes_near"] = [
                    n for n in leg["passes_near"] if n["poi_id"] != pid
                ]
            if typ == "FoodVenue":
                aid = pid + ":reviewed-access"
                accesses.append(
                    {"id": aid, "poi_id": pid, "verified": True, "kind": "entrance"}
                )
                leg["ends_at"] = {
                    "access_id": aid,
                    "network_to_target_m": target["offset_m"],
                }
        if not leg.get("ends_at"):
            leg["ends_at"] = {"start_id": start["id"]}
        conn.execute(
            "INSERT INTO catalogue.route_leg VALUES(%s,%s,%s,%s,%s,ST_SetSRID(ST_GeomFromGeoJSON(%s),4326)) ON CONFLICT(route_id,version,role) DO NOTHING",
            (
                row["route_id"],
                row["version"],
                leg["role"],
                index + 1,
                Jsonb(leg),
                json.dumps(geometry),
            ),
        )
        offset += leg["distance_m"]
    sp = {
        "id": start["id"],
        "name": start["name"],
        "review_status": "approved",
        "serves": [start["id"]],
        "municipality_id": start.get("municipality_id", "unknown"),
        "municipality_name": start.get("municipality_name", "Unknown"),
        "parking": [],
        "near": [],
    }
    parking = conn.execute(
        """SELECT osm_type||osm_id::text,name,tags,ST_Distance(geom::geography,ST_SetSRID(ST_Point(%s,%s),4326)::geography)
      FROM staging.osm_poi WHERE poi_type='parking' AND ST_DWithin(geom::geography,ST_SetSRID(ST_Point(%s,%s),4326)::geography,300)
      ORDER BY osm_type,osm_id""",
        (*start["coordinates"], *start["coordinates"]),
    ).fetchall()
    for raw_id, name, tags, straight in parking:
        pid = poi_id(raw_id)
        pois[pid] = {
            "id": pid,
            "name": name or pid,
            "types": ["Parking"],
            "source": "OpenStreetMap",
            **({"access": tags["access"]} if tags.get("access") else {}),
        }
        sp["parking"].append(
            {
                "poi_id": pid,
                "access": tags.get("access"),
                "walk_network_m": None,
                "walk_path_verified": False,
            }
        )
        sp["near"].append(
            {
                "poi_id": pid,
                "straight_m": straight,
                "walk_network_m": None,
                "walk_path_verified": False,
            }
        )
    stop = start.get("nearest_stop")
    if stop and stop.get("source"):
        pid = poi_id(stop["source"])
        pois[pid] = {
            "id": poi_id(pid),
            "name": stop.get("name") or pid,
            "types": ["TransitStop"],
            "source": "OpenStreetMap",
        }
        sp["near"].append(
            {
                "poi_id": pid,
                "straight_m": stop.get("straight_line_m"),
                "walk_network_m": stop.get("walking_distance_m"),
                "walk_path_verified": stop.get("walking_access_verified") is True,
            }
        )
    operational = conn.execute(
        "SELECT availability FROM catalogue.route_operational_status WHERE route_id=%s",
        (row["route_id"],),
    ).fetchone()
    result = {
        "route_id": row["route_id"],
        "version": row["version"],
        "release_id": release_id,
        "territory_id": "parco_dei_colli",
        "name": doc["identity"]["name"],
        "publication_approved": True,
        "revoked": False,
        "availability": operational[0] if operational else "unknown",
        "shape": "outbound_return" if doc["shape"] == "one_way" else doc["shape"],
        "created_for": row["character_id"],
        "creation_spec_version": meta["config_hash"],
        "target": poi_id(target["id"]) if target else None,
        "start": sp,
        "legs": legs,
        "assessments": assessments,
        "physical_length_m": sum(row["ground"].values()),
        "forest_share": row["facts"].get("forest_share", 0),
        "itinerary_shape": row["facts"]
        .get("itinerary_facts", row["facts"])
        .get("shape", doc["shape"]),
        "road_share": row["facts"].get("road_share", 1),
        "trails": [],
        "habitats": [
            {
                "id": k,
                "share": row["facts"].get(k + "_share", 0),
                "length_m": sum(l["distance_m"] for l in legs)
                * row["facts"].get(k + "_share", 0),
            }
            for k in ("forest", "meadow")
        ],
        "overlaps": {},
        "pois": list(pois.values()),
        "content_hash": row["content_hash"],
    }
    # Trail membership is measured, never inferred from the trail's name.
    for trail in meta.get("official_trails", []):
        shared = conn.execute(
            """SELECT coalesce(ST_Length(ST_UnaryUnion(ST_Collect(ST_Transform(ST_SetSRID(ST_GeomFromGeoJSON(s.snapshot->'geometry'),4326),32632)))),0)
          FROM catalogue.route_segment s WHERE s.route_id=%s AND s.version=%s
          AND EXISTS(SELECT 1 FROM jsonb_array_elements(coalesce(s.snapshot->'metrics'->'official_trails','[]'::jsonb)) AS x(t) WHERE t->>'id'=%s)""",
            (row["route_id"], row["version"], str(trail["id"])),
        ).fetchone()[0]
        if not shared and str(trail["id"]).isdigit():
            shared = conn.execute(
                """SELECT coalesce(ST_Length(ST_UnaryUnion(ST_Collect(ST_Transform(ST_SetSRID(ST_GeomFromGeoJSON(s.snapshot->'geometry'),4326),32632)))),0)
              FROM catalogue.route_segment s WHERE s.route_id=%s AND s.version=%s AND EXISTS(
              SELECT 1 FROM source_map.edge e JOIN source_map.edge_route er USING(edge_id)
              WHERE er.rel_id=%s AND e.way_id=(s.snapshot->>'way_id')::bigint
              AND ST_Covers(e.geom,ST_SetSRID(ST_GeomFromGeoJSON(s.snapshot->'geometry'),4326)))""",
                (row["route_id"], row["version"], int(trail["id"])),
            ).fetchone()[0]
        result["trails"].append(
            {
                "id": str(trail["id"]),
                "name": trail.get("name"),
                "ref": trail.get("ref") or "",
                "shared_m": shared,
            }
        )
    return result, list(pois.values()), accesses


def build_records(
    conn, rows: list[dict], registry: dict, starts: dict, release_id: str
) -> dict:
    records = []
    pois = {}
    accesses = {}
    by_start = {s["id"]: s for s in starts["start_points"]}
    for row in rows:
        r, ps, acs = record(conn, row, by_start[row["start_id"]], registry, release_id)
        from vaivia_routes.catalogue_embedding import (
            DIMENSIONS,
            MODEL,
            VERSION,
            source,
            validate_vector,
        )

        text, digest = source(r)
        r.update(
            search_text=text,
            search_text_hash=digest,
            embedding_model=MODEL,
            embedding_dimensions=DIMENSIONS,
            embedding_version=VERSION,
        )
        cached = conn.execute(
            "SELECT embedding FROM catalogue.embedding_cache WHERE text_hash=%s AND model=%s AND dimensions=%s",
            (digest, MODEL, DIMENSIONS),
        ).fetchone()
        if cached:
            validate_vector(cached[0])
            r["embedding_v1"] = cached[0]
        records.append(r)
        pois.update({p["id"]: p for p in ps})
        accesses.update({a["id"]: a for a in acs})
    overlaps = conn.execute(
        "SELECT route_a,route_b,shared_fraction FROM catalogue.route_overlap WHERE release_id=%s",
        (release_id,),
    ).fetchall()
    by_id = {r["route_id"]: r for r in records}
    for a, b, share in overlaps:
        by_id[a]["overlaps"][b] = share
        by_id[b]["overlaps"][a] = share
    release = {
        "release_id": release_id,
        "territory_id": "parco_dei_colli",
        "ontology_version": "0.2-reviewed",
        "contract_version": "reviewed-2026-11-07-v1",
        "route_count": len(records),
        "overlap_complete": True,
    }
    chars = [
        {"character_id": k, "pace": v["time_model"], "time_scope": v["duration_basis"]}
        for k, v in registry["characters"].items()
    ]
    payload = public_payload(
        records, release, list(pois.values()), list(accesses.values()), chars
    )
    for r in records:
        conn.execute(
            "INSERT INTO catalogue.release_record VALUES(%s,%s,%s,%s,%s) ON CONFLICT(release_id,route_id) DO NOTHING",
            (release_id, r["route_id"], r["version"], Jsonb(r), content_hash(r)),
        )
    manifest = {
        **release,
        "registry_hash": content_hash(registry),
        "projection": payload,
        "projection_hash": content_hash(payload),
        "fit_table_hash": content_hash(records),
        "embedding_status": (
            "ready" if all("embedding_v1" in r for r in records) else "unavailable"
        ),
        "A_S0_S5_passed": False,
    }
    conn.execute(
        "INSERT INTO catalogue.release_manifest VALUES(%s,%s,%s,now()) ON CONFLICT(release_id) DO NOTHING",
        (release_id, Jsonb(manifest), content_hash(manifest)),
    )
    return manifest


def make_release(conn, registry: dict, starts: dict, sources: list) -> str:
    from catalogue.config import require_reviewed_starts
    from catalogue.feasibility import report, require_review
    from catalogue.store import latest

    require_reviewed_starts(starts)
    require_review(conn, report(conn, registry, starts), "feasibility")
    calibration = conn.execute(
        "SELECT content_hash FROM catalogue.design_review WHERE territory_id='parco_dei_colli' AND kind='calibration' AND body->>'registry_hash'=%s AND body->>'recomputed_from_versioned_facts'='true' ORDER BY reviewed_at DESC LIMIT 1",
        (content_hash(registry),),
    ).fetchone()
    if not calibration:
        raise ValueError(
            "Measured outing and adopted proxy calibration must be reviewed before publication"
        )
    rows = [r for r in latest(conn) if r["status"] == "approved"]
    membership = []
    characters = set()
    for row in rows:
        approved = []
        for a in current_assessments(conn, row["route_id"], row["version"]):
            if a["review_status"] != "approved":
                continue
            fresh = assess_character(row["facts"], a["character_id"], registry)
            if (
                fresh["assessment_hash"] != a["body"]["assessment_hash"]
                or fresh["result"] != "compatible"
            ):
                raise ValueError(
                    "Changed character/evidence requires reassessment and approval"
                )
            characters.add(a["character_id"])
            approved.append(a["assessment_id"])
        if not approved:
            raise ValueError("No current compatible approval for route version")
        membership.append(
            [row["route_id"], row["version"], row["content_hash"], sorted(approved)]
        )
    if set(registry["characters"]) - characters:
        raise ValueError(
            "initial usability gate: at least one independently approved route per character"
        )
    operational = conn.execute(
        "SELECT r.route_id,coalesce(o.availability,'unknown') FROM catalogue.validated_route r LEFT JOIN catalogue.route_operational_status o USING(route_id) WHERE r.route_id=ANY(%s::text[]) ORDER BY r.route_id",
        ([r["route_id"] for r in rows],),
    ).fetchall()
    cache = conn.execute(
        "SELECT text_hash,model,dimensions FROM catalogue.embedding_cache ORDER BY text_hash,model,dimensions"
    ).fetchall()
    release_id = (
        "pc-release-"
        + content_hash(
            {
                "routes": sorted(membership),
                "registry": registry,
                "starts": starts,
                "sources": sources,
                "calibration": calibration[0],
                "embedding_cache": cache,
                "operational_status": operational,
            }
        )[:24]
    )
    conn.execute(
        "INSERT INTO catalogue.release(release_id,territory_id,registry,starts,sources) VALUES(%s,'parco_dei_colli',%s,%s,%s) ON CONFLICT DO NOTHING",
        (release_id, Jsonb(registry), Jsonb(starts), Jsonb(sources)),
    )
    for row in rows:
        conn.execute(
            "INSERT INTO catalogue.release_route VALUES(%s,%s,%s) ON CONFLICT DO NOTHING",
            (release_id, row["route_id"], row["version"]),
        )
        start = next(s for s in starts["start_points"] if s["id"] == row["start_id"])
        record(
            conn, row, start, registry, release_id
        )  # materialize exact measured legs first
    conn.execute(
        """WITH ground AS (
      SELECT l.route_id,ST_UnaryUnion(ST_Collect(ST_Transform(l.geom,32632))) AS geom
      FROM catalogue.route_leg l JOIN catalogue.release_route rr USING(route_id,version)
      WHERE rr.release_id=%s GROUP BY l.route_id
      ) INSERT INTO catalogue.route_overlap
      SELECT %s,a.route_id,b.route_id,least(1,ST_Length(ST_Intersection(a.geom,b.geom))/nullif(least(ST_Length(a.geom),ST_Length(b.geom)),0))
      FROM ground a JOIN ground b ON a.route_id<b.route_id WHERE ST_Intersects(a.geom,b.geom) ON CONFLICT DO NOTHING""",
        (release_id, release_id),
    )
    build_records(conn, rows, registry, starts, release_id)
    return release_id
