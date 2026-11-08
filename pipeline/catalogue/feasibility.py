"""Character feasibility before route generation; no routes or approvals invented."""

from __future__ import annotations

from psycopg.types.json import Jsonb
from vaivia_routes.catalogue import content_hash

from catalogue.config import review_timestamp


def report(conn, registry: dict, starts: dict) -> dict:
    territory = conn.execute(
        "SELECT network_hash,report FROM catalogue.territory WHERE territory_id='parco_dei_colli'"
    ).fetchone()
    if not territory:
        raise ValueError("prepare and review the network first")
    totals = conn.execute("""SELECT count(*),coalesce(sum(e.length_m),0),
      coalesce(sum(e.length_m) FILTER(WHERE e.routable_foot),0),
      coalesce(sum(e.length_m) FILTER(WHERE e.routable_bike),0),
      coalesce(sum(e.length_m) FILTER(WHERE a.metrics->>'profile_complete'='true'),0),
      coalesce(sum(e.length_m) FILTER(WHERE e.tags ? 'sac_scale'),0),
      coalesce(sum(e.length_m) FILTER(WHERE e.tags ? 'bicycle'),0)
      FROM source_map.edge e JOIN catalogue.edge_annotation a USING(edge_id)
      WHERE a.territory_id='parco_dei_colli'""").fetchone()
    from catalogue.generate import waypoints

    destinations = {
        "peaks": waypoints(conn, "peak"),
        "venues": waypoints(conn, "venue"),
    }
    cells = []
    for start in starts["start_points"]:
        for key, char in registry["characters"].items():
            blockers = []
            if start["review_status"] != "approved":
                blockers.append("Start access awaits review")
            if not totals[4]:
                blockers.append("No complete elevation profiles")
            if key == "summit_2h" and not destinations["peaks"]:
                blockers.append("No mapped peak with connected access")
            if key == "nature_to_restaurant" and not destinations["venues"]:
                blockers.append("No venue with a mapped connected entrance")
            if key == "bike_1h":
                blockers.append(
                    "Bicycle access and park rules require route-level evidence"
                )
            cells.append(
                {
                    "start_id": start["id"],
                    "character_id": key,
                    "status": "blocked" if blockers else "candidate_search_possible",
                    "blockers": blockers,
                    "duration_minutes": char["duration_minutes"],
                    "rules": char["rules"],
                    "note": "Feasibility is not evidence that a matching route exists.",
                }
            )
    result = {
        "version": "feasibility-v1",
        "network_hash": territory[0],
        "registry_hash": content_hash(registry),
        "starts_hash": content_hash(starts),
        "reviewed_network_totals": territory[1]["totals"],
        "reviewed_km_by_category": territory[1]["km_by_category"],
        "extract_network_km": {
            "total": totals[1] / 1000,
            "foot": totals[2] / 1000,
            "bike_routable_not_legality_proof": totals[3] / 1000,
            "complete_profile": totals[4] / 1000,
            "tagged_sac": totals[5] / 1000,
            "tagged_bicycle": totals[6] / 1000,
        },
        "targets": {
            k: [{n: p[n] for n in ("id", "name", "coordinates", "offset_m")} for p in v]
            for k, v in destinations.items()
        },
        "cells": cells,
        "calibration_required": registry.get("calibration", {}),
        "review_status": "needs_review",
    }
    result["content_hash"] = content_hash(result)
    return result


def approve(conn, body: dict, decision: dict, kind: str) -> None:
    if kind not in ("feasibility", "calibration"):
        raise ValueError("unknown design review")
    if (
        not decision.get("reviewer", "").strip()
        or decision.get("decision") != "approved"
        or decision.get("content_hash") != body["content_hash"]
    ):
        raise ValueError(
            "review must approve the exact current report hash with a reviewer"
        )
    if kind == "feasibility" and any(
        "Start access awaits review" in c["blockers"] for c in body["cells"]
    ):
        raise ValueError(
            "Complete the pending start-access reviews before freezing feasibility"
        )
    review_timestamp(decision["reviewed_at"])
    conn.execute(
        "INSERT INTO catalogue.design_review VALUES('parco_dei_colli',%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
        (
            kind,
            body["content_hash"],
            Jsonb(body),
            decision["reviewer"],
            decision["reviewed_at"],
        ),
    )


def require_review(conn, body: dict, kind: str) -> None:
    if not conn.execute(
        "SELECT 1 FROM catalogue.design_review WHERE territory_id='parco_dei_colli' AND kind=%s AND content_hash=%s",
        (kind, body["content_hash"]),
    ).fetchone():
        raise ValueError(
            f"Current {kind} report requires owner review before continuing"
        )
