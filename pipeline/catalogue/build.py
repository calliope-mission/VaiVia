"""Resumable reviewed catalogue CLI. Never reads the production .env implicitly.

python -m catalogue.build --territory parco_dei_colli --prepare-network
python -m catalogue.build --territory parco_dei_colli
python -m catalogue.build --territory parco_dei_colli --decisions decisions.json --publish
"""

from __future__ import annotations

import argparse
import json
import uuid
from pathlib import Path

from psycopg.types.json import Jsonb
from vaivia_routes.catalogue import content_hash, load_registry

from catalogue.config import (
    DATA,
    connect,
    read_yaml,
    require_reviewed_starts,
    review_timestamp,
    reviewed_hash,
    validated_assessment,
    verified_sources,
)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--territory", choices=["parco_dei_colli"], required=True)
    parser.add_argument("--prepare-network", action="store_true")
    parser.add_argument("--resume-network", action="store_true")
    parser.add_argument("--review-network", type=Path)
    parser.add_argument("--evidence", type=Path)
    parser.add_argument("--decisions", type=Path)
    parser.add_argument("--publish", action="store_true")
    parser.add_argument("--review-only", action="store_true")
    parser.add_argument("--preflight", action="store_true")
    parser.add_argument("--prepare-family-context", action="store_true")
    parser.add_argument("--family-pilot", action="store_true")
    parser.add_argument("--feasibility", action="store_true")
    parser.add_argument("--review-feasibility", type=Path)
    parser.add_argument("--calibration", type=Path)
    parser.add_argument("--review-calibration", type=Path)
    args = parser.parse_args()
    if (args.family_pilot or args.prepare_family_context) and any(
        (
            args.prepare_network,
            args.resume_network,
            args.review_network,
            args.evidence,
            args.decisions,
            args.publish,
            args.review_only,
            args.preflight,
            args.feasibility,
            args.review_feasibility,
            args.calibration,
            args.review_calibration,
        )
    ):
        parser.error(
            "Family context/pilot operations cannot be combined with other actions"
        )
    if args.family_pilot and args.prepare_family_context:
        parser.error(
            "Prepare context before reviewing feasibility and running the pilot"
        )
    registry = load_registry(DATA / "characters.yaml")
    starts = read_yaml(DATA / "start_points.yaml")
    if args.preflight:
        print(
            json.dumps(
                {
                    "start_review_hash": reviewed_hash(starts),
                    "start_review_status": starts["review_status"],
                    "characters": list(registry["characters"]),
                    "sources": read_yaml(DATA / "sources.yaml"),
                },
                indent=2,
            )
        )
        return
    from catalogue.config import load_local_environment

    load_local_environment()
    if args.prepare_family_context:
        from catalogue.countryside import prepare

        with connect() as conn:
            body = prepare(conn, registry)
        print(json.dumps(body, indent=2))
        return
    if args.feasibility or args.review_feasibility:
        from catalogue.feasibility import approve, report

        with connect() as conn:
            body = report(conn, registry, starts)
            path = DATA / "generated" / "feasibility.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(body, indent=2), encoding="utf-8")
            if args.review_feasibility:
                approve(
                    conn,
                    body,
                    json.loads(args.review_feasibility.read_text(encoding="utf-8")),
                    "feasibility",
                )
        print("Feasibility report: " + str(path))
        return
    if args.calibration:
        from catalogue.calibration import measured_book, validate
        from catalogue.feasibility import approve

        with connect() as conn:
            book = measured_book(
                conn, json.loads(args.calibration.read_text(encoding="utf-8")), registry
            )
            body = validate(book, registry, recomputed=True)
            report_path = DATA / "generated/calibration-report.json"
            report_path.parent.mkdir(parents=True, exist_ok=True)
            report_path.write_text(json.dumps(body, indent=2), encoding="utf-8")
            if args.review_calibration:
                approve(
                    conn,
                    body,
                    json.loads(args.review_calibration.read_text(encoding="utf-8")),
                    "calibration",
                )
        print("Calibration report: " + str(report_path))
        return
    from catalogue import network, store
    from catalogue.review import export_page

    if not (args.prepare_network or args.resume_network):
        with connect() as conn:
            store.withdraw_config_changes(conn, registry)
    out = DATA / "generated" / "review"
    if args.prepare_network or args.resume_network:
        sources = verified_sources(read_yaml(DATA / "sources.yaml"))
        summary = (network.resume if args.resume_network else network.prepare)(
            sources, registry, starts
        )
        out.mkdir(parents=True, exist_ok=True)
        from catalogue.network_review import export_network

        export_network(summary, out)
        print(
            "Network prepared; review generated/review/network.json and"
            " start_points.yaml before generation."
        )
        return
    if args.review_network:
        from catalogue.network_review import apply_starts

        payload = json.loads(args.review_network.read_text(encoding="utf-8"))
        with connect() as conn:
            current_report = conn.execute(
                "SELECT report FROM catalogue.territory WHERE territory_id=%s",
                (args.territory,),
            ).fetchone()[0]
        if payload.get("start_decisions"):
            starts = apply_starts(starts, payload, current_report)
            import yaml

            (DATA / "start_points.yaml").write_text(
                yaml.safe_dump(starts, sort_keys=False, allow_unicode=True),
                encoding="utf-8",
            )
    require_reviewed_starts(starts)
    with connect() as conn:
        if args.review_network:
            review = json.loads(args.review_network.read_text(encoding="utf-8"))
            current = conn.execute(
                "SELECT network_hash,report FROM catalogue.territory WHERE"
                " territory_id=%s",
                (args.territory,),
            ).fetchone()
            if (
                not current
                or review.get("network_hash") != current[0]
                or review.get("report_hash") != content_hash(current[1])
                or not review.get("reviewer")
                or not review.get("reviewed_at")
                or review.get("decision") != "approved"
            ):
                raise ValueError(
                    "network review must name current network and report hashes,"
                    " reviewer and date"
                )
            review_timestamp(review["reviewed_at"])
            conn.execute(
                "UPDATE catalogue.territory SET network_review=%s,starts=%s WHERE"
                " territory_id=%s",
                (Jsonb(review), Jsonb(starts), args.territory),
            )
        if args.evidence:
            payload = json.loads(args.evidence.read_text(encoding="utf-8"))
            allowed = {
                "sac_max_rank",
                "mtb_max_rank",
                "exposed",
                "bicycle_legal_entire_route",
                "conditionals_resolved",
                "barriers_resolved",
                "park_cycling_rules_verified",
                "street_crossing_verified",
            }
            allowed.update(registry.get("segment_aggregates", {}))
            if not payload.get("reviewer") or not payload.get("reviewed_at"):
                raise ValueError("evidence needs reviewer and date")
            review_timestamp(payload["reviewed_at"])
            for item in payload["segments"]:
                if (
                    not item.get("note", "").strip()
                    or not set(item["assessment"]) <= allowed
                ):
                    raise ValueError(
                        "evidence needs a note and allowed assessment fields"
                    )
                validated_assessment(item["assessment"], registry)
                if not conn.execute(
                    "SELECT 1 FROM catalogue.edge_annotation WHERE territory_id=%s AND"
                    " segment_hash=%s",
                    (args.territory, item["segment_hash"]),
                ).fetchone():
                    raise ValueError("stale segment evidence")
                new_assessment = {**item["assessment"], "note": item["note"]}
                old = conn.execute(
                    "SELECT assessment FROM catalogue.segment_evidence WHERE territory_id=%s AND segment_hash=%s",
                    (args.territory, item["segment_hash"]),
                ).fetchone()
                if not old or old[0] != new_assessment:
                    conn.execute(
                        "UPDATE catalogue.route_version v SET status='withdrawn' WHERE status='approved' AND EXISTS(SELECT 1 FROM catalogue.route_segment s WHERE s.route_id=v.route_id AND s.version=v.version AND s.segment_hash=%s)",
                        (item["segment_hash"],),
                    )
                conn.execute(
                    "INSERT INTO catalogue.segment_evidence VALUES(%s,%s,%s,%s,%s) ON"
                    " CONFLICT(territory_id,segment_hash) DO UPDATE SET"
                    " assessment=excluded.assessment,reviewer=excluded.reviewer,reviewed_at=excluded.reviewed_at",
                    (
                        args.territory,
                        item["segment_hash"],
                        Jsonb({**item["assessment"], "note": item["note"]}),
                        payload["reviewer"],
                        payload["reviewed_at"],
                    ),
                )
        stored_sources = conn.execute(
            "SELECT sources FROM catalogue.territory WHERE territory_id=%s",
            (args.territory,),
        ).fetchone()[0]
        current_sources = verified_sources(read_yaml(DATA / "sources.yaml"))
        if {x["id"]: x["sha256"] for x in current_sources} != {
            x["id"]: x["sha256"] for x in stored_sources
        }:
            raise ValueError(
                "sources changed; prepare and review the updated network first"
            )
        summary = {}
        if args.decisions:
            store.import_decisions(
                conn, json.loads(args.decisions.read_text(encoding="utf-8")), registry
            )
        elif not args.review_only and not args.publish:
            from catalogue.generate import generate

            run = "parco-build-" + uuid.uuid4().hex[:12]
            conn.execute(
                "INSERT INTO provenance.build_run(run_id,stage,parameters) VALUES(%s,'catalogue',%s)",
                (
                    run,
                    Jsonb(
                        {
                            "registry_hash": content_hash(registry),
                            "starts_hash": reviewed_hash(starts),
                        }
                    ),
                ),
            )
            if args.family_pilot:
                from catalogue.family_search import PILOT_STARTS

                candidates, summary = generate(
                    conn,
                    starts,
                    registry,
                    start_ids=PILOT_STARTS,
                    character_ids=["family_1h"],
                    review_limit=2,
                )
                summary["pilot_starts"] = list(PILOT_STARTS)
            else:
                candidates, summary = generate(conn, starts, registry)
            summary.update(
                store.persist(
                    conn, candidates, run, complete_build=not args.family_pilot
                )
            )
            conn.execute(
                "UPDATE provenance.build_run SET finished_at=now(),counts=%s WHERE run_id=%s",
                (Jsonb(summary), run),
            )
        export_page(store.latest(conn), out, summary)
        if args.publish:
            from catalogue.sync import sync

            sources = conn.execute(
                "SELECT sources FROM catalogue.territory WHERE territory_id=%s",
                (args.territory,),
            ).fetchone()[0]
            release = store.make_release(conn, registry, starts, sources)
            conn.commit()  # Ready immutable geometry exists BEFORE the graph manifest can point to it.
            outcome = sync(conn, release)
            print(
                json.dumps(outcome)
                if outcome
                else "Synchronized approved catalogue release " + release
            )
        print("Review page: " + str(out / "index.html"))


if __name__ == "__main__":
    main()
