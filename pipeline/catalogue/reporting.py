"""Measured network facts and start access proposals; no candidate generation."""

from __future__ import annotations

from collections import Counter

from psycopg.types.json import Jsonb

from catalogue.config import connect

TERRITORY = "parco_dei_colli"


def gradient_band(value: float | None) -> str:
    if value is None:
        return "unknown"
    for limit, label in ((0.05, "0–5%"), (0.10, "5–10%"), (0.20, "10–20%")):
        if value <= limit:
            return label
    return ">20%"


def measure() -> dict:
    with connect() as conn:
        territory = conn.execute(
            "SELECT network_hash,starts,sources,run_id,registry FROM catalogue.territory WHERE territory_id=%s",
            (TERRITORY,),
        ).fetchone()
        boundary = conn.execute(
            """SELECT ST_Area(ST_Transform(geom,32632)),ST_Area(ST_Transform(comparison_geom,32632)),
        ST_Area(ST_Intersection(ST_Transform(geom,32632),ST_Transform(comparison_geom,32632)))/NULLIF(ST_Area(ST_Union(ST_Transform(geom,32632),ST_Transform(comparison_geom,32632))),0),
        ST_Area(ST_SymDifference(ST_Transform(geom,32632),ST_Transform(comparison_geom,32632))) FROM catalogue.territory WHERE territory_id=%s""",
            (TERRITORY,),
        ).fetchone()
        rows = conn.execute(
            """SELECT e.edge_id,e.tags,e.routable_foot,e.routable_bike,v.component_id,a.metrics,
        EXISTS(SELECT 1 FROM source_map.edge_route er WHERE er.edge_id=e.edge_id)
        FROM source_map.edge e JOIN source_map.vertex v ON v.vertex_id=e.source
        LEFT JOIN catalogue.edge_annotation a ON a.edge_id=e.edge_id AND a.territory_id=%s ORDER BY e.edge_id""",
            (TERRITORY,),
        ).fetchall()
        conn.execute(
            """CREATE TEMP TABLE report_ground ON COMMIT DROP AS
        WITH territory AS MATERIALIZED (SELECT ST_Transform(geom,32632) geom,ST_Difference(ST_Buffer(ST_Transform(geom,32632),buffer_m),ST_Transform(geom,32632)) ring FROM catalogue.territory WHERE territory_id=%s)
        SELECT e.edge_id,ST_Intersection(ST_Transform(e.geom,32632),t.geom) AS park,
        ST_Intersection(ST_Transform(e.geom,32632),t.ring) AS buffer,
        '{}'::jsonb AS categories FROM source_map.edge e CROSS JOIN territory t""",
            (TERRITORY,),
        )
        conn.execute("CREATE UNIQUE INDEX ON report_ground(edge_id)")
        missing = Counter()
        for eid, tags, foot, bike, component, metrics, osm_trail in rows:
            metrics = metrics or {}
            attrs = {
                "highway": tags.get("highway", "unknown"),
                "surface": tags.get("surface", "unknown"),
                "sac_scale": tags.get("sac_scale", "unknown"),
                "mtb_scale": tags.get("mtb:scale", "unknown"),
                "access_tag": tags.get("access", "unknown"),
                "bicycle_tag": tags.get("bicycle", "unknown"),
                "foot_access": (
                    "tag_default_permits" if foot else "prohibited_by_loader"
                ),
                "bike_access": (
                    "explicit_permission"
                    if bike
                    and tags.get("bicycle") in ("yes", "designated", "permissive")
                    else "default_needs_park_rule" if bike else "prohibited_by_loader"
                ),
                "component": str(component),
                "official_trail": (
                    "OSM + REL"
                    if osm_trail and metrics.get("official_trails")
                    else (
                        "OSM"
                        if osm_trail
                        else "REL" if metrics.get("official_trails") else "unmatched"
                    )
                ),
                "profile": "complete" if metrics.get("profile_complete") else "unknown",
                "rolling_20m_gradient": gradient_band(
                    metrics.get("rolling_20m_gradient_max")
                ),
                "habitat": (
                    "forest majority"
                    if metrics.get("forest_share", 0) >= 0.5
                    else (
                        "meadow majority"
                        if metrics.get("meadow_share", 0) >= 0.5
                        else (
                            "other/mixed"
                            if metrics.get("landcover_known")
                            else "unknown cover"
                        )
                    )
                ),
            }
            for field in ("surface", "sac_scale", "mtb:scale", "bicycle", "access"):
                if not tags.get(field):
                    missing[field] += 1
            conn.execute(
                "UPDATE report_ground SET categories=%s WHERE edge_id=%s",
                (Jsonb(attrs), eid),
            )
        grouped = conn.execute(
            """SELECT d.key,d.value,ST_Length(ST_UnaryUnion(ST_Collect(g.park)))/1000,
        ST_Length(ST_UnaryUnion(ST_Collect(g.buffer)))/1000 FROM report_ground g CROSS JOIN LATERAL jsonb_each_text(g.categories) d
        GROUP BY d.key,d.value ORDER BY d.key,d.value"""
        ).fetchall()
        categories = {}
        for dimension, value, park, buffer in grouped:
            categories.setdefault(dimension, {})[value] = {
                "park_km": park or 0,
                "buffer_km": buffer or 0,
            }
        total = conn.execute(
            """SELECT ST_Length(ST_UnaryUnion(ST_Collect(park)))/1000,ST_Length(ST_UnaryUnion(ST_Collect(buffer)))/1000,
        sum(ST_Length(park))/1000,sum(ST_Length(buffer))/1000 FROM report_ground"""
        ).fetchone()
        fixes = conn.execute(
            """SELECT target,note,ST_Area(ST_Transform(geom_before,32632)),ST_Area(ST_Transform(geom_after,32632))
        FROM qa.fix WHERE run_id=%s ORDER BY target""",
            (territory[3],),
        ).fetchall()
        proposals = []
        for start in territory[1]["start_points"]:
            lon, lat = start.get("source_coordinates", start["coordinates"])
            vertex = conn.execute(
                """SELECT v.vertex_id,ST_X(v.geom),ST_Y(v.geom),v.component_id,ST_Distance(v.geom::geography,p.geom::geography)
            FROM source_map.vertex v CROSS JOIN(SELECT ST_SetSRID(ST_Point(%s,%s),4326) geom)p
            WHERE EXISTS(SELECT 1 FROM source_map.edge e WHERE (e.source=v.vertex_id OR e.target=v.vertex_id) AND e.routable_foot)
            ORDER BY ST_Transform(v.geom,32632) <-> ST_Transform(p.geom,32632) LIMIT 1""",
                (lon, lat),
            ).fetchone()
            stops = conn.execute(
                """SELECT o.osm_type||o.osm_id::text,o.name,ST_X(o.geom),ST_Y(o.geom),ST_Distance(o.geom::geography,p.geom::geography)
            FROM staging.osm_poi o CROSS JOIN(SELECT ST_SetSRID(ST_Point(%s,%s),4326) geom)p WHERE o.poi_type IN ('bus_stop','platform','station') AND ST_GeometryType(o.geom)='ST_Point'
            ORDER BY o.geom::geography <-> p.geom::geography LIMIT 3""",
                (lon, lat),
            ).fetchall()
            proposal = {
                "id": start["id"],
                "name": start["name"],
                **{
                    k: start.get(k)
                    for k in (
                        "access_name",
                        "access_modes",
                        "source",
                        "source_ways",
                        "previous_proposal",
                    )
                },
                "source_coordinates": [lon, lat],
                "snap_candidate": None,
                "stop_candidates": [
                    {
                        "osm_id": i,
                        "name": name,
                        "coordinates": [x, y],
                        "straight_line_m": m,
                        "walking_access_verified": False,
                        "service_verified": False,
                    }
                    for i, name, x, y, m in stops
                ],
                "review_status": "needs_review",
            }
            if vertex:
                v, x, y, component, offset = vertex
                proposal["snap_candidate"] = {
                    "network_vertex": v,
                    "coordinates": [x, y],
                    "offset_m": offset,
                    "component_id": component,
                    "within_30m": offset <= 30,
                    "access_verified": False,
                }
            proposals.append(proposal)
        result = {
            "territory": TERRITORY,
            "network_hash": territory[0],
            "review_status": "needs_review",
            "boundary": dict(
                zip(
                    (
                        "official_area_m2",
                        "osm_area_m2",
                        "iou",
                        "symmetric_difference_m2",
                    ),
                    boundary,
                )
            ),
            "totals": dict(
                zip(("park_km", "buffer_km", "edge_park_km", "edge_buffer_km"), total)
            ),
            "edge_count": len(rows),
            "missing_tag_edge_counts": dict(missing),
            "km_by_category": categories,
            "source_checksums": {s["id"]: s["sha256"] for s in territory[2]},
            "sources": [
                {k: v for k, v in s.items() if k != "resolved_path"}
                for s in territory[2]
            ],
            "source_geometry_repairs": [
                {
                    "target": t,
                    "note": note,
                    "before_area_m2": before,
                    "after_area_m2": after,
                }
                for t, note, before, after in fixes
            ],
            "start_proposals": proposals,
            "start_character_feasibility": [
                {
                    "start_id": s["id"],
                    "character": key,
                    "status": "unassessed_pending_access_and_hard_evidence",
                    "snap_within_30m": bool(
                        s["snap_candidate"] and s["snap_candidate"]["within_30m"]
                    ),
                }
                for s in proposals
                for key in territory[4]["characters"]
            ],
            "notes": [
                "Kilometres use unary-unioned physical geometry, not routing directions. Attribute groups may overlap where duplicate source ways disagree.",
                "Stop distances are straight-line proposals, not verified walking connections or timetable claims.",
                "Source polygon repairs retain before/after geometry in qa.fix. No network connections were invented.",
                "Feasibility is not a route count. No route candidates have been generated before owner review.",
            ],
        }
        conn.execute(
            "UPDATE catalogue.territory SET report=%s WHERE territory_id=%s",
            (Jsonb(result), TERRITORY),
        )
        return result
