"""Versioned candidate persistence and checked human review imports."""

from __future__ import annotations

from datetime import datetime

from psycopg.types.json import Jsonb
from vaivia_routes.catalogue import (
    character_failures,
    configuration_hash,
    content_hash,
    estimated_minutes,
)

TERRITORY = "parco_dei_colli"


def registry_version(row: dict) -> int:
    return row.get("registry", {}).get("schema_version", 1)


def candidate_hash(row: dict) -> str:
    return content_hash(
        {
            k: row[k]
            for k in ("facts", "document", "ground", "checks", "segments", "score")
        }
    )


def persist(
    conn, candidates: list[dict], run_id: str, *, complete_build: bool = True
) -> dict:
    seen = []
    counts = {"unchanged": 0, "needs_review": 0}
    for row in candidates:
        rid = row["route_id"]
        seen.append(rid)
        digest = candidate_hash(row)
        conn.execute(
            """INSERT INTO catalogue.validated_route VALUES(%s,%s,%s,%s,%s)
          ON CONFLICT(route_id) DO NOTHING""",
            (rid, TERRITORY, row["start_id"], row["character_id"], row["geometry_id"]),
        )
        creation = conn.execute(
            "SELECT character_id FROM catalogue.validated_route WHERE route_id=%s",
            (rid,),
        ).fetchone()
        if creation and creation[0] != row["character_id"]:
            raise ValueError(
                "a physical itinerary retains its original creation character; rebuild from that specification"
            )
        old = conn.execute(
            "SELECT version,content_hash,status FROM catalogue.route_version WHERE"
            " route_id=%s ORDER BY version DESC LIMIT 1",
            (rid,),
        ).fetchone()
        if old and old[1] == digest:
            if registry_version(row) >= 2:
                from catalogue.assessments import persist_assessments

                persist_assessments(conn, row, old[0], row["registry"])
            counts["unchanged"] += 1
            continue
        version = 1 if not old else old[0] + 1
        if registry_version(row) >= 2:
            conn.execute(
                "UPDATE catalogue.route_assessment SET is_current=false,"
                "review_status='withdrawn' WHERE route_id=%s AND is_current",
                (rid,),
            )
        conn.execute(
            "UPDATE catalogue.route_version SET status='withdrawn' WHERE route_id=%s"
            " AND status='approved'",
            (rid,),
        )
        conn.execute(
            """INSERT INTO catalogue.route_version(route_id,version,content_hash,status,facts,document,ground,checks,score,geom,run_id)
         VALUES(%s,%s,%s,'needs_review',%s,%s,%s,%s,%s,ST_SetSRID(ST_GeomFromGeoJSON(%s),4326),%s)""",
            (
                rid,
                version,
                digest,
                Jsonb(row["facts"]),
                Jsonb(row["document"]),
                Jsonb(row["ground"]),
                Jsonb(row["checks"]),
                row["score"],
                Jsonb(row["document"]["geometry"]),
                run_id,
            ),
        )
        for segment in row["segments"]:
            conn.execute(
                "INSERT INTO catalogue.route_segment VALUES(%s,%s,%s,%s,%s,%s)",
                (
                    rid,
                    version,
                    segment["seq"],
                    segment["segment_hash"],
                    segment["forward"],
                    Jsonb(segment["snapshot"]),
                ),
            )
        if registry_version(row) >= 2:
            from catalogue.assessments import persist_assessments

            persist_assessments(conn, row, version, row["registry"])
        counts["needs_review"] += 1
    if complete_build:
        conn.execute(
            """UPDATE catalogue.route_version v SET status='withdrawn' FROM catalogue.validated_route r
          WHERE r.route_id=v.route_id AND r.territory_id=%s AND v.status='approved' AND NOT(r.route_id=ANY(%s::text[]))""",
            (TERRITORY, seen),
        )
    return counts


def latest(conn, *, route_ids: list[str] | None = None) -> list[dict]:
    from psycopg.rows import dict_row

    route_filter = " AND r.route_id=ANY(%s::text[])" if route_ids is not None else ""
    parameters = (TERRITORY, route_ids) if route_ids is not None else (TERRITORY,)
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """SELECT DISTINCT ON(r.route_id) r.*,v.version,v.content_hash,v.status,
         v.facts,v.document,v.ground,v.checks,v.score,
         (SELECT coalesce(jsonb_agg(jsonb_build_object('seq',s.seq,'segment_hash',s.segment_hash,'forward',s.forward,'snapshot',s.snapshot) ORDER BY s.seq),'[]'::jsonb)
          FROM catalogue.route_segment s WHERE s.route_id=v.route_id AND s.version=v.version) AS segments
         FROM catalogue.validated_route r
         JOIN catalogue.route_version v USING(route_id) WHERE r.territory_id=%s"""
            + route_filter
            + " ORDER BY r.route_id,v.version DESC",
            parameters,
        )
        return cur.fetchall()


def latest_family_search(conn, registry_hash: str) -> dict:
    row = conn.execute(
        """SELECT run_id,counts->'family_search' FROM provenance.build_run
        WHERE stage='catalogue' AND parameters->>'registry_hash'=%s AND counts ? 'family_search'
        ORDER BY started_at DESC,run_id DESC LIMIT 1""",
        (registry_hash,),
    ).fetchone()
    return (
        {"status": "complete", "run_id": row[0], "starts": row[1]}
        if row
        else {"status": "not_run", "starts": {}}
    )


def coverage_counts(conn) -> dict[tuple[str, str], dict[str, int]]:
    """Coverage needs counts, never geometry, segment snapshots or rule bodies."""
    rows = conn.execute(
        """SELECT r.start_id,a.character_id,count(*),
          count(*) FILTER(WHERE a.result='compatible' AND a.review_status='approved')
        FROM catalogue.validated_route r
        JOIN LATERAL(SELECT version FROM catalogue.route_version v
          WHERE v.route_id=r.route_id ORDER BY version DESC LIMIT 1) v ON true
        JOIN catalogue.route_assessment a ON a.route_id=r.route_id AND a.version=v.version
        WHERE r.territory_id=%s AND a.is_current GROUP BY r.start_id,a.character_id""",
        (TERRITORY,),
    ).fetchall()
    return {
        (start, character): {"candidates": count, "approved": approved}
        for start, character, count, approved in rows
    }


def candidate_ids(
    conn,
    *,
    start: str | None,
    character: str | None,
    queue: str | None,
    offset: int,
    limit: int,
) -> list[str]:
    """Filter and page the current assessments before hydrating route documents."""
    filters = ["r.territory_id=%s"]
    parameters = [TERRITORY]
    if start:
        filters.append("r.start_id=%s")
        parameters.append(start)
    if character or queue:
        assessment_filters = [
            "a.route_id=r.route_id",
            "a.version=v.version",
            "a.is_current",
        ]
        if character:
            assessment_filters.append("a.character_id=%s")
            parameters.append(character)
        if queue:
            column = (
                "a.result"
                if queue in ("compatible", "incompatible", "evidence_needed")
                else "a.review_status"
            )
            assessment_filters.append(column + "=%s")
            parameters.append(queue)
            if queue in ("compatible", "incompatible", "evidence_needed"):
                assessment_filters.append(
                    "a.review_status NOT IN ('rejected','withdrawn')"
                )
        filters.append(
            "EXISTS(SELECT 1 FROM catalogue.route_assessment a WHERE "
            + " AND ".join(assessment_filters)
            + ")"
        )
    parameters.extend([limit, offset])
    rows = conn.execute(
        """SELECT r.route_id FROM catalogue.validated_route r
        JOIN LATERAL(SELECT version FROM catalogue.route_version v
          WHERE v.route_id=r.route_id ORDER BY version DESC LIMIT 1) v ON true
        WHERE """ + " AND ".join(filters) + " ORDER BY r.route_id LIMIT %s OFFSET %s",
        parameters,
    ).fetchall()
    return [row[0] for row in rows]


def import_decisions(conn, payload: dict, registry: dict) -> int:
    if registry.get("schema_version", 1) >= 2:
        from catalogue.assessments import review

        return review(conn, payload, registry)
    if not payload.get("reviewer", "").strip():
        raise ValueError("reviewer is required")
    reviewed_at = datetime.fromisoformat(payload["reviewed_at"])
    if reviewed_at.tzinfo is None:
        raise ValueError("review timestamp needs timezone")
    count = 0
    for decision in payload["decisions"]:
        status = decision["decision"]
        if status not in ("approved", "rejected", "needs_change"):
            raise ValueError("invalid review decision")
        rows = [r for r in latest(conn) if r["route_id"] == decision["route_id"]]
        if (
            not rows
            or rows[0]["version"] != decision["version"]
            or rows[0]["content_hash"] != decision["content_hash"]
        ):
            raise ValueError("stale review decision; regenerate the review page")
        row = rows[0]
        if status == "approved":
            spec = registry["characters"][row["character_id"]]
            if row["document"]["catalogue"]["config_hash"] != configuration_hash(
                spec, registry
            ):
                raise ValueError(
                    "character configuration changed; rebuild before approval"
                )
            failures = character_failures(
                row["facts"], registry["characters"][row["character_id"]], registry
            )
            if failures or row["checks"]:
                raise ValueError(
                    "cannot approve unresolved/failed hard rules: "
                    + "; ".join(failures or row["checks"])
                )
        conn.execute(
            "INSERT INTO"
            " catalogue.route_review(route_id,version,content_hash,decision,reviewer,note,reviewed_at)"
            " VALUES(%s,%s,%s,%s,%s,%s,%s)",
            (
                row["route_id"],
                row["version"],
                row["content_hash"],
                status,
                payload["reviewer"],
                decision.get("note", ""),
                reviewed_at,
            ),
        )
        conn.execute(
            "UPDATE catalogue.route_version SET status=%s WHERE route_id=%s AND"
            " version=%s",
            (status, row["route_id"], row["version"]),
        )
        count += 1
    return count


def make_release(conn, registry: dict, starts: dict, sources: list) -> str:
    if registry.get("schema_version", 1) >= 2:
        from catalogue.publication import make_release as make_reviewed_release

        return make_reviewed_release(conn, registry, starts, sources)
    rows = [r for r in latest(conn) if r["status"] == "approved"]
    for row in rows:
        spec = registry["characters"][row["character_id"]]
        meta = row["document"]["catalogue"]
        if meta["config_hash"] != configuration_hash(spec, registry) or meta[
            "estimated_minutes"
        ] != estimated_minutes(row["facts"], spec, registry):
            raise ValueError(
                "route configuration/time changed; rebuild and review before"
                " publication"
            )
        if character_failures(
            row["facts"], registry["characters"][row["character_id"]], registry
        ):
            raise ValueError("approved route no longer satisfies current character")
    if set(registry["characters"]) - {r["character_id"] for r in rows}:
        raise ValueError(
            "initial usability gate: at least one approved route per character is"
            " required"
        )
    membership = sorted((r["route_id"], r["version"], r["content_hash"]) for r in rows)
    release = (
        "pc-release-"
        + content_hash(
            {
                "routes": membership,
                "registry": registry,
                "starts": starts,
                "sources": sources,
            }
        )[:24]
    )
    conn.execute(
        "INSERT INTO catalogue.release(release_id,territory_id,registry,starts,sources)"
        " VALUES(%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
        (release, TERRITORY, Jsonb(registry), Jsonb(starts), Jsonb(sources)),
    )
    for row in rows:
        conn.execute(
            "INSERT INTO catalogue.release_route VALUES(%s,%s,%s) ON CONFLICT DO"
            " NOTHING",
            (release, row["route_id"], row["version"]),
        )
    conn.execute(
        """WITH ground AS (
      SELECT rr.route_id,ST_UnaryUnion(ST_Transform(v.geom,32632)) AS geom
      FROM catalogue.release_route rr JOIN catalogue.route_version v USING(route_id,version)
      WHERE rr.release_id=%s
    ) INSERT INTO catalogue.route_overlap
      SELECT %s,a.route_id,b.route_id,
      least(1,ST_Length(ST_Intersection(a.geom,b.geom))/nullif(least(ST_Length(a.geom),ST_Length(b.geom)),0))
      FROM ground a JOIN ground b ON a.route_id<b.route_id
      WHERE ST_Intersects(a.geom,b.geom)
      ON CONFLICT DO NOTHING""",
        (release, release),
    )
    return release


def withdraw_network_changes(conn) -> int:
    """Known source restrictions revoke affected old geometry before re-review."""
    changed = conn.execute(
        """UPDATE catalogue.route_version v SET status='withdrawn'
    FROM catalogue.validated_route r WHERE r.route_id=v.route_id AND r.territory_id=%s AND v.status='approved'
    AND EXISTS(SELECT 1 FROM catalogue.route_segment s LEFT JOIN staging.osm_way w ON w.way_id=(s.snapshot->>'way_id')::bigint
      WHERE s.route_id=v.route_id AND s.version=v.version AND (w.way_id IS NULL OR w.tags<>s.snapshot->'tags'
      OR NOT ST_CoveredBy(ST_SetSRID(ST_GeomFromGeoJSON(s.snapshot->'geometry'),4326),w.geom)))
    RETURNING v.route_id""",
        (TERRITORY,),
    ).fetchall()
    return len(changed)


def withdraw_config_changes(conn, registry: dict) -> int:
    count = 0
    for row in latest(conn):
        spec = registry["characters"].get(row["character_id"])
        if row["status"] == "approved" and (
            not spec
            or row["document"]["catalogue"]["config_hash"]
            != configuration_hash(spec, registry)
        ):
            conn.execute(
                "UPDATE catalogue.route_version SET status='withdrawn' WHERE route_id=%s AND version=%s",
                (row["route_id"], row["version"]),
            )
            count += 1
    return count
