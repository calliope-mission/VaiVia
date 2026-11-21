"""Offline reassessment of an existing itinerary after evidence changes."""

from __future__ import annotations

from catalogue.config import DATA, read_yaml
from catalogue.generate import build_candidate
from catalogue.store import latest, persist


def reassess(conn, route_id: str, version: int, registry: dict) -> dict:
    conn.execute("SET LOCAL plan_cache_mode='force_custom_plan'")
    rows = [r for r in latest(conn) if r["route_id"] == route_id]
    if not rows or rows[0]["version"] != version:
        raise ValueError("stale route version; reload the review page")
    row = rows[0]
    candidate = rebuild_candidate(conn, row, registry)
    return persist(conn, [candidate], "admin-reassessment", complete_build=False)


def rebuild_candidate(conn, row: dict, registry: dict, sequence=None) -> dict:
    route_id = row["route_id"]
    starts = read_yaml(DATA / "start_points.yaml")["start_points"]
    start = next((s for s in starts if s["id"] == row["start_id"]), None)
    network = conn.execute(
        "SELECT network_hash FROM catalogue.territory WHERE territory_id='parco_dei_colli'"
    ).fetchone()
    if (
        not start
        or start.get("review_status") != "approved"
        or not network
        or start.get("reviewed_network_hash") != network[0]
    ):
        raise ValueError("start access must be approved on the current network")
    resolved = []
    returned = []
    for segment in row["segments"]:
        is_return = segment["snapshot"].get("leg_role") == "return"
        if sequence is not None and not is_return:
            continue
        matches = conn.execute(
            "SELECT edge_id FROM catalogue.edge_annotation WHERE territory_id='parco_dei_colli' AND segment_hash=%s",
            (segment["segment_hash"],),
        ).fetchall()
        if len(matches) != 1:
            raise ValueError(
                "segment changed or ambiguous; regenerate and review the route"
            )
        (returned if is_return else resolved).append(
            (matches[0][0], segment["forward"])
        )
    destination = row["document"]["catalogue"].get("destination")
    if destination:
        from catalogue.generate import waypoints

        targets = waypoints(
            conn,
            (
                "peak"
                if destination["kind"] == "peak"
                else (
                    "family_highlights"
                    if destination["kind"]
                    in ("playground", "drinking_water", "viewpoint")
                    else "venue"
                )
            ),
        )
        destination = next((p for p in targets if p["id"] == destination["id"]), None)
        if destination is None:
            raise ValueError("destination access changed; regenerate and review")
    character = row["character_id"]
    candidate = build_candidate(
        conn,
        start,
        character,
        registry["characters"][character],
        registry,
        sequence if sequence is not None else resolved,
        row["document"]["shape"],
        destination,
        return_sequence=returned if row["document"]["shape"] == "one_way" else None,
    )
    if candidate["route_id"] != route_id:
        raise ValueError("geometry changed; explicit identity review required")
    return candidate
