"""Resolve owner-requested access changes without altering the network."""

from __future__ import annotations

import yaml
from vaivia_routes.catalogue import content_hash

from catalogue.config import DATA, connect, review_timestamp, reviewed_hash

REQUESTS = {
    "monterosso": {
        "name": "End of Via Bassani",
        "source": "osm:w165808729",
        "point": [9.6636096, 45.7252057],
        "place": "Bergamo",
        "note": "Western end of the connected Via Bassani street chain; also inspect its shorter northeast branch.",
    },
    "sorisole": {
        "name": "Chiesa prepositurale di Sorisole forecourt",
        "source": "osm:w316080586",
        "point": [9.6622515, 45.74552],
        "place": "Sorisole",
        "note": "OSM names this building Chiesa; confirm the requested church and forecourt access.",
    },
    "torre_boldone": {
        "name": "Chiesa minore di San Lorenzo, Redona access",
        "source": "osm:w361378747",
        "point": [9.69215, 45.71069],
        "place": "Bergamo",
        "note": "Requested Redona access serves the Torre Boldone search label; it is not a geographic alias.",
    },
    "alzano_lombardo": {
        "name": "Chiesa di San Rocco, Ranica access",
        "source": "osm:w71774561",
        "point": [9.70235, 45.73195],
        "place": "Ranica",
        "note": "Requested Ranica access serves the Alzano Lombardo search label; municipality remains Ranica.",
    },
}


def proposals(conn) -> dict:
    network, review = conn.execute(
        "SELECT network_hash,network_review FROM catalogue.territory WHERE territory_id='parco_dei_colli'"
    ).fetchone()
    if (
        not review
        or review.get("decision") != "approved"
        or review.get("network_hash") != network
    ):
        raise ValueError("current network approval required")
    rows = []
    for label, request in REQUESTS.items():
        vertices = conn.execute(
            """SELECT v.vertex_id,ST_X(v.geom),ST_Y(v.geom),v.component_id,
            ST_Distance(v.geom::geography,p.geom::geography)
            FROM source_map.vertex v CROSS JOIN(SELECT ST_SetSRID(ST_Point(%s,%s),4326) geom)p
            WHERE EXISTS(SELECT 1 FROM source_map.edge e WHERE (e.source=v.vertex_id OR e.target=v.vertex_id) AND e.routable_foot)
            ORDER BY ST_Transform(v.geom,32632) <-> ST_Transform(p.geom,32632) LIMIT 3""",
            request["point"],
        ).fetchall()
        options = []
        if label == "monterosso":
            vertices += conn.execute(
                """SELECT v.vertex_id,ST_X(v.geom),ST_Y(v.geom),v.component_id,ST_Distance(v.geom::geography,p.geom::geography)
                FROM source_map.vertex v CROSS JOIN(SELECT ST_SetSRID(ST_Point(9.6677172,45.7242273),4326) geom)p
                WHERE EXISTS(SELECT 1 FROM source_map.edge e WHERE (e.source=v.vertex_id OR e.target=v.vertex_id) AND e.routable_foot)
                ORDER BY ST_Transform(v.geom,32632) <-> ST_Transform(p.geom,32632) LIMIT 3"""
            ).fetchall()
        for vertex, lon, lat, component, distance in vertices:
            point = [lon, lat]
            stops = conn.execute(
                """SELECT o.osm_type||o.osm_id::text,o.name,ST_X(o.geom),ST_Y(o.geom),ST_Distance(o.geom::geography,p.geom::geography)
                FROM staging.osm_poi o CROSS JOIN(SELECT ST_SetSRID(ST_Point(%s,%s),4326) geom)p
                WHERE o.poi_type IN ('bus_stop','station','platform') AND ST_GeometryType(o.geom)='ST_Point' ORDER BY o.geom::geography <-> p.geom::geography LIMIT 1""",
                point,
            ).fetchall()
            option = {
                "proposal_id": f"{label}:{vertex}",
                "start_id": label,
                "access_name": request["name"]
                + (
                    " · northeast branch"
                    if label == "monterosso" and lon > 9.667
                    else " · western end" if label == "monterosso" else ""
                ),
                "coordinates": point,
                "network_vertex": vertex,
                "component_id": component,
                "landmark_reference_coordinates": (
                    [9.6677172, 45.7242273]
                    if label == "monterosso" and lon > 9.667
                    else request["point"]
                ),
                "landmark_distance_m": distance,
                "source": request["source"],
                "municipality_name": request["place"],
                "note": request["note"],
                "access_modes": ["on_foot"],
                "review_status": "needs_review",
                "network_hash": network,
            }
            if stops:
                stop, name, x, y, metres = stops[0]
                option["nearest_stop"] = {
                    "source": "osm:" + stop,
                    "name": name,
                    "coordinates": [x, y],
                    "straight_line_m": metres,
                    "walking_distance_m": None,
                    "walking_access_verified": False,
                    "service_verified": False,
                }
            option["content_hash"] = content_hash(option)
            options.append(option)
        rows.append({"start_id": label, "request": request, "options": options})
    return {"network_hash": network, "review_status": "needs_review", "starts": rows}


def approve_start(starts: dict, proposed: dict, payload: dict) -> dict:
    from copy import deepcopy

    when = review_timestamp(payload["reviewed_at"])
    if not payload.get("reviewer", "").strip() or not payload.get("note", "").strip():
        raise ValueError("Reviewer and access review note required")
    options = [o for item in proposed["starts"] for o in item["options"]]
    selected = next(
        (o for o in options if o["proposal_id"] == payload["proposal_id"]), None
    )
    if (
        not selected
        or payload.get("content_hash") != selected["content_hash"]
        or payload.get("network_hash") != proposed["network_hash"]
    ):
        raise ValueError("stale start proposal")
    result = deepcopy(starts)
    start = next(s for s in result["start_points"] if s["id"] == selected["start_id"])
    if start.get("review_status") == "approved":
        raise ValueError("stale start proposal: access already reviewed")
    start["previous_proposal"] = {
        k: start[k]
        for k in ("coordinates", "access_name", "source", "review_status")
        if k in start
    }
    for key in (
        "coordinates",
        "access_name",
        "network_vertex",
        "nearest_stop",
        "access_modes",
        "municipality_name",
    ):
        if key in selected:
            start[key] = selected[key]
    start.update(
        source=selected["source"],
        source_coordinates=selected["coordinates"],
        review_status="approved",
        reviewed_network_hash=proposed["network_hash"],
        review_note=payload["note"],
        access_reviewer=payload["reviewer"],
        access_reviewed_at=when.isoformat(),
        reviewed_access_hash=selected["content_hash"],
        snap_offset_m=0,
    )
    start["served_labels"] = [start["id"]]
    start["service_note"] = selected["note"]
    start["coordinate_status"] = "owner_reviewed_network_access"
    result.update(
        review_status=(
            "approved"
            if all(s["review_status"] == "approved" for s in result["start_points"])
            else "needs_review"
        ),
        reviewer=payload["reviewer"],
        reviewed_at=when.isoformat(),
    )
    result["reviewed_content_hash"] = reviewed_hash(result)
    return result


def main() -> None:
    from catalogue.config import load_local_environment

    load_local_environment()
    with connect() as conn:
        result = proposals(conn)
    path = DATA / "start-relocations.proposed.yaml"
    path.write_text(
        yaml.safe_dump(result, sort_keys=False, allow_unicode=True), encoding="utf-8"
    )
    print("Prepared four relocation groups for owner review: " + str(path))


if __name__ == "__main__":
    main()
