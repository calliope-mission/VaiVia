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
    from catalogue.countryside import current

    family_context = current(conn, registry)
    totals = conn.execute("""SELECT count(*),coalesce(sum(e.length_m::numeric),0),
      coalesce(sum(e.length_m::numeric) FILTER(WHERE e.routable_foot),0),
      coalesce(sum(e.length_m::numeric) FILTER(WHERE e.routable_bike),0),
      coalesce(sum(e.length_m::numeric) FILTER(WHERE a.metrics->>'profile_complete'='true'),0),
      coalesce(sum(e.length_m::numeric) FILTER(WHERE e.tags ? 'sac_scale'),0),
      coalesce(sum(e.length_m::numeric) FILTER(WHERE e.tags ? 'bicycle'),0)
      FROM source_map.edge e JOIN catalogue.edge_annotation a USING(edge_id)
      WHERE a.territory_id='parco_dei_colli'""").fetchone()
    from catalogue.generate import waypoints

    destinations = {
        "peaks": waypoints(conn, "peak"),
        "venues": waypoints(conn, "venue"),
    }
    cells = []
    for start in starts["start_points"]:
        for key, char in sorted(registry["characters"].items()):
            blockers = []
            warnings = []
            if start["review_status"] != "approved":
                blockers.append("Start access awaits review")
            if not totals[4]:
                blockers.append("No complete elevation profiles")
            if key == "summit_2h" and not destinations["peaks"]:
                blockers.append("No mapped peak with connected access")
            if key == "nature_to_restaurant" and not destinations["venues"]:
                blockers.append("No venue with a mapped connected entrance")
            if char.get("countryside") and (
                not family_context or family_context["status"] != "ready"
            ):
                blockers.append(
                    "Prepare current countryside context before the family search"
                )
            if char.get("countryside"):
                warnings.append(
                    "Paved green-space paths are allowed. Whole-trip green and street bounds are hard limits; loops are searched first."
                )
            if char["activity"] == "bike":
                if not totals[3]:
                    blockers.append("No bicycle-routable network segments")
                warnings.append(
                    "Bicycle access and park rules need route-level evidence before approval; candidate search can run."
                )
            elif not totals[2]:
                blockers.append("No walking-routable network segments")
            cells.append(
                {
                    "start_id": start["id"],
                    "character_id": key,
                    "status": "blocked" if blockers else "candidate_search_possible",
                    "blockers": blockers,
                    "warnings": warnings,
                    "duration_minutes": char["duration_minutes"],
                    "rules": char["rules"],
                    "note": "Feasibility is not evidence that a matching route exists.",
                }
            )
    result = {
        "version": "feasibility-v2",
        "network_hash": territory[0],
        "registry_hash": content_hash(registry),
        "starts_hash": content_hash(starts),
        "reviewed_network_totals": territory[1]["totals"],
        "reviewed_km_by_category": territory[1]["km_by_category"],
        "extract_network_km": {
            "total": float(totals[1] / 1000),
            "foot": float(totals[2] / 1000),
            "bike_routable_not_legality_proof": float(totals[3] / 1000),
            "complete_profile": float(totals[4] / 1000),
            "tagged_sac": float(totals[5] / 1000),
            "tagged_bicycle": float(totals[6] / 1000),
        },
        "targets": {
            k: [{n: p[n] for n in ("id", "name", "coordinates", "offset_m")} for p in v]
            for k, v in destinations.items()
        },
        "cells": cells,
        "calibration_required": registry.get("calibration", {}),
        "review_status": "needs_review",
    }
    if family_context is not None:
        result["version"] = "feasibility-v3"
        result["family_context"] = family_context
    # Exact numeric aggregation above is independent of PostgreSQL's parallel
    # float summation order. Review metadata never participates in this hash.
    result["content_hash"] = content_hash(result)
    saved = conn.execute(
        "SELECT reviewer,reviewed_at FROM catalogue.design_review "
        "WHERE territory_id='parco_dei_colli' AND kind='feasibility' AND content_hash=%s",
        (result["content_hash"],),
    ).fetchone()
    if saved:
        result["review_status"] = "approved"
        result["approval"] = {"reviewer": saved[0], "reviewed_at": saved[1].isoformat()}
    return result


def approve(conn, body: dict, decision: dict, kind: str) -> None:
    if kind not in ("feasibility", "calibration"):
        raise ValueError("unknown design review")
    if not decision.get("reviewer", "").strip():
        raise ValueError("Enter your reviewer name before approving feasibility")
    if decision.get("decision") != "approved":
        raise ValueError("An explicit approved decision is required")
    if decision.get("content_hash") != body["content_hash"]:
        raise ValueError(
            "stale feasibility report: refresh and inspect the current report"
        )
    if kind == "feasibility" and any(
        "Start access awaits review" in c["blockers"] for c in body["cells"]
    ):
        raise ValueError(
            "Complete the pending start-access reviews before freezing feasibility"
        )
    if (
        kind == "feasibility"
        and body.get("family_context", {}).get("status") == "missing"
    ):
        raise ValueError(
            "Prepare the current countryside context and refresh the feasibility report before approving"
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
