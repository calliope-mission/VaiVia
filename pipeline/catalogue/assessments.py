"""Versioned character assessments and local administrative review writes."""

from __future__ import annotations

from datetime import datetime

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from vaivia_routes.catalogue import assess_character, content_hash


def persist_assessments(conn, row: dict, version: int, registry: dict) -> None:
    for character in registry["characters"]:
        body = assess_character(row["facts"], character, registry)
        assessment_id = "assessment-" + content_hash(
            [row["route_id"], version, body["assessment_hash"]]
        )
        conn.execute(
            "UPDATE catalogue.route_assessment SET is_current=false,review_status='withdrawn' WHERE route_id=%s AND version=%s AND character_id=%s AND assessment_id<>%s AND is_current",
            (row["route_id"], version, character, assessment_id),
        )
        last = conn.execute(
            """SELECT cr.decision FROM catalogue.character_review cr
            JOIN catalogue.route_assessment old USING(assessment_id)
            WHERE old.route_id=%s AND old.character_id=%s
            ORDER BY cr.reviewed_at DESC,cr.review_id DESC LIMIT 1""",
            (row["route_id"], character),
        ).fetchone()
        initial_status = (
            "rejected" if last and last[0] == "rejected" else "needs_review"
        )
        conn.execute(
            """INSERT INTO catalogue.route_assessment(assessment_id,route_id,version,character_id,
                     character_version,time_model_version,facts_hash,evidence_hash,result,body,review_status)
                     VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                     ON CONFLICT(assessment_id) DO UPDATE SET is_current=true,
                     review_status=CASE WHEN catalogue.route_assessment.is_current
                     THEN catalogue.route_assessment.review_status ELSE excluded.review_status END""",
            (
                assessment_id,
                row["route_id"],
                version,
                character,
                body["character_version"],
                body["time_model_version"],
                body["facts_hash"],
                body["evidence_hash"],
                body["result"],
                Jsonb(body),
                initial_status,
            ),
        )
    conn.execute(
        """UPDATE catalogue.route_version v SET status='needs_review'
        WHERE v.route_id=%s AND v.version=%s AND v.status='approved' AND NOT EXISTS(
        SELECT 1 FROM catalogue.route_assessment a WHERE a.route_id=v.route_id AND a.version=v.version
        AND a.is_current AND a.result='compatible' AND a.review_status='approved')""",
        (row["route_id"], version),
    )


def current_assessments(conn, route_id: str, version: int) -> list[dict]:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            "SELECT * FROM catalogue.route_assessment WHERE route_id=%s AND version=%s AND is_current ORDER BY character_id",
            (route_id, version),
        )
        return cur.fetchall()


def review(conn, payload: dict, registry: dict) -> int:
    reviewer = payload.get("reviewer", "").strip()
    when = datetime.fromisoformat(payload.get("reviewed_at", ""))
    if not reviewer or when.tzinfo is None:
        raise ValueError("reviewer and timezone-aware review date are required")
    count = 0
    for decision in payload["decisions"]:
        if decision["decision"] not in ("approved", "rejected", "needs_change"):
            raise ValueError("invalid character review decision")
        if decision["decision"] != "approved" and not decision.get("note", "").strip():
            raise ValueError("rejection or needs-change requires a note")
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """SELECT a.*,v.content_hash,v.facts FROM catalogue.route_assessment a
                         JOIN catalogue.route_version v USING(route_id,version)
                         WHERE a.assessment_id=%s AND a.is_current
                         AND NOT EXISTS(SELECT 1 FROM catalogue.route_version newer
                           WHERE newer.route_id=v.route_id AND newer.version>v.version)
                         FOR UPDATE OF a,v""",
                (decision["assessment_id"],),
            )
            row = cur.fetchone()
        if (
            not row
            or decision.get("content_hash") != row["content_hash"]
            or decision.get("assessment_hash") != row["body"]["assessment_hash"]
        ):
            raise ValueError("stale character decision")
        recomputed = assess_character(row["facts"], row["character_id"], registry)
        if recomputed["assessment_hash"] != row["body"]["assessment_hash"]:
            raise ValueError(
                "character rules or evidence changed; reassess before review"
            )
        if decision["decision"] == "approved" and recomputed["result"] != "compatible":
            raise ValueError("hard failure or unknown blocks character approval")
        conn.execute(
            "INSERT INTO catalogue.character_review(assessment_id,assessment_hash,decision,reviewer,note,reviewed_at) VALUES(%s,%s,%s,%s,%s,%s)",
            (
                row["assessment_id"],
                recomputed["assessment_hash"],
                decision["decision"],
                reviewer,
                decision.get("note", ""),
                when,
            ),
        )
        conn.execute(
            "UPDATE catalogue.route_assessment SET review_status=%s WHERE assessment_id=%s",
            (decision["decision"], row["assessment_id"]),
        )
        conn.execute(
            """UPDATE catalogue.route_version v SET status=CASE WHEN EXISTS(
              SELECT 1 FROM catalogue.route_assessment a WHERE a.route_id=v.route_id AND a.version=v.version
              AND a.is_current AND a.review_status='approved' AND a.result='compatible')
              THEN 'approved' ELSE 'needs_review' END WHERE v.route_id=%s AND v.version=%s""",
            (row["route_id"], row["version"]),
        )
        count += 1
    return count
