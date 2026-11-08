"""Deterministic countryside anchors, loop search and explicit highlighted fallback."""

from __future__ import annotations

import math
from collections import Counter

from psycopg.types.json import Jsonb
from vaivia_routes.catalogue import assess_character, content_hash
from vaivia_routes.document import SAC_ORDER

from catalogue.countryside import QUALITY_FIELDS, current

PILOT_STARTS = ("via_maresana", "sorisole", "valtesse", "valverde")


def promising(row: dict, registry: dict) -> bool:
    body = assess_character(row["facts"], "family_1h", registry)
    required = set(QUALITY_FIELDS) | {
        "profile_complete",
        "territory_valid",
        "continuous",
        "estimated_minutes_min",
        "estimated_minutes_max",
    }
    return not any(r["status"] == "fail" for r in body["rules"]) and all(
        r["status"] == "pass" for r in body["rules"] if r["field"] in required
    )


def rank(row: dict) -> tuple:
    facts = row["facts"]
    band = (
        row.get("registry", {})
        .get("characters", {})
        .get(row.get("character_id", "family_1h"), {})
        .get("duration_minutes", [45, 75])
    )
    target = sum(band) / 2
    return (
        -float(facts.get("nature_share_lower") or 0),
        float(facts.get("street_length_upper_m") or 0),
        -row["score"],
        abs((row["document"]["catalogue"].get("estimated_minutes") or 0) - target),
        row["route_id"],
    )


def latest_rejections(conn, character: str) -> set[str]:
    rows = conn.execute(
        """SELECT route_id,decision FROM(
      SELECT DISTINCT ON(a.route_id) a.route_id,c.decision FROM catalogue.character_review c
      JOIN catalogue.route_assessment a USING(assessment_id) WHERE a.character_id=%s
      ORDER BY a.route_id,c.reviewed_at DESC,c.review_id DESC) x WHERE decision='rejected'""",
        (character,),
    ).fetchall()
    return {r[0] for r in rows}


def prepare_graph(conn, start: dict, spec: dict, registry: dict) -> dict:
    from catalogue.generate import prepare_routing_domain

    prepare_routing_domain(conn)
    info = current(conn, registry)
    if not info or info["status"] != "ready":
        raise ValueError("Prepare current countryside context before the family search")
    # A fresh table per start permits only short road access around that start.
    conn.execute("DROP TABLE IF EXISTS pg_temp.family_routing_edges")
    models = registry["time_models"]
    model = models[spec["time_model"]]
    multiplier = 1.0
    seen_models = set()
    while "base" in model:
        name = model["base"]
        if name in seen_models:
            raise ValueError("Cyclic walking time models")
        seen_models.add(name)
        multiplier *= model.get("multiplier", 1)
        model = models[name]
    pace = (
        model["flat_kmh"] * 1000,
        model["ascent_mh"],
        model["descent_mh"],
        multiplier,
    )
    if not all(
        isinstance(v, (int, float)) and math.isfinite(v) and v > 0 for v in pace
    ):
        raise ValueError("Walking pace parameters must be positive")
    conn.execute(
        """CREATE TEMP TABLE family_routing_edges ON COMMIT DROP AS
      WITH measured AS(
       SELECT v.id,v.source,v.target,v.cost raw_forward,v.reverse_cost raw_reverse,
         e.length_m,c.green_m,c.street_m,c.mapped_crossing,
         (greatest(e.length_m/pace.flat,(a.metrics->>'ascent_m')::float/pace.up+(a.metrics->>'descent_m')::float/pace.down)
          +least(e.length_m/pace.flat,(a.metrics->>'ascent_m')::float/pace.up+(a.metrics->>'descent_m')::float/pace.down)/2)*60*pace.multiplier minutes,
         (greatest(e.length_m/pace.flat,(a.metrics->>'descent_m')::float/pace.up+(a.metrics->>'ascent_m')::float/pace.down)
          +least(e.length_m/pace.flat,(a.metrics->>'descent_m')::float/pace.up+(a.metrics->>'ascent_m')::float/pace.down)/2)*60*pace.multiplier reverse_minutes,
         1+2*(1-c.green_m/e.length_m)+9*c.street_m/e.length_m factor
       FROM catalogue.v_catalogue_foot v JOIN source_map.edge e ON e.edge_id=v.id
       JOIN pg_temp.catalogue_routing_domain d USING(edge_id)
       JOIN catalogue.edge_annotation a USING(edge_id)
       JOIN catalogue.edge_context c ON c.edge_id=e.edge_id AND c.context_id=%s AND c.segment_hash=a.segment_hash
       JOIN source_map.vertex home ON home.vertex_id=%s
       CROSS JOIN(SELECT %s::float flat,%s::float up,%s::float down,%s::float multiplier) pace
       WHERE a.territory_id='parco_dei_colli' AND a.metrics->>'profile_complete'='true' AND e.length_m>0
        AND coalesce(e.tags->>'sac_scale','hiking')=ANY(%s::text[])
        AND (NOT c.direct_street OR c.mapped_crossing OR
             ST_DWithin(ST_Transform(e.geom,32632),ST_Transform(home.geom,32632),%s))
      ) SELECT id,source,target,
       CASE WHEN raw_forward<0 THEN -1 ELSE minutes END minutes,
       CASE WHEN raw_reverse<0 THEN -1 ELSE reverse_minutes END reverse_minutes,
       CASE WHEN raw_forward<0 THEN -1 ELSE minutes*factor END cost,
       CASE WHEN raw_reverse<0 THEN -1 ELSE reverse_minutes*factor END reverse_cost
      FROM measured WHERE minutes>0 AND reverse_minutes>0""",
        (
            info["context_id"],
            start["network_vertex"],
            *pace,
            list(
                SAC_ORDER[
                    : int(
                        next(
                            r["value"]
                            for r in spec["rules"]
                            if r["field"] == "sac_max_rank"
                        )
                    )
                ]
            ),
            next(
                r["value"]
                for r in spec["rules"]
                if r["field"] == "street_length_upper_m"
            ),
        ),
    )
    conn.execute("CREATE UNIQUE INDEX ON family_routing_edges(id)")
    conn.execute("ANALYZE family_routing_edges")
    return info


def path(conn, start: int, end: int, penalties: set[int]) -> list[tuple[int, bool]]:
    ids = ",".join(str(int(i)) for i in sorted(penalties)) or "-1"
    graph = f"""SELECT id,source,target,
      CASE WHEN cost<0 THEN -1 ELSE cost*(CASE WHEN id IN ({ids}) THEN 5 ELSE 1 END) END cost,
      CASE WHEN reverse_cost<0 THEN -1 ELSE reverse_cost*(CASE WHEN id IN ({ids}) THEN 5 ELSE 1 END) END reverse_cost
      FROM pg_temp.family_routing_edges ORDER BY id"""
    rows = conn.execute(
        """SELECT e.edge_id,p.node=e.source FROM pgr_dijkstra(%s,%s::bigint,%s::bigint,directed:=true) p
      JOIN source_map.edge e ON e.edge_id=p.edge WHERE p.edge>=0 ORDER BY p.seq""",
        (graph, start, end),
    ).fetchall()
    return [(edge, forward) for edge, forward in rows]


def ordered_anchors(rows: list[tuple], targets: list[float], maximum: int) -> list[int]:
    """Spread targets over 100 m cells; ties and target order are reproducible."""
    queues = [
        sorted(rows, key=lambda r: (abs(2 * r[1] - target), r[0])) for target in targets
    ]
    seen = set()
    cells = set()
    result = []
    positions = [0] * len(queues)
    while len(result) < maximum:
        added = False
        for index, queue in enumerate(queues):
            while positions[index] < len(queue):
                row = queue[positions[index]]
                positions[index] += 1
                vertex, _, x, y = row
                cell = (index, int(x // 100), int(y // 100))
                if vertex not in seen and cell not in cells:
                    seen.add(vertex)
                    cells.add(cell)
                    result.append(vertex)
                    added = True
                    break
        if not added:
            break
    return result[:maximum]


def candidates(conn, start: dict, key: str, spec: dict, registry: dict):
    diagnostics = {
        "loop_attempts": 0,
        "fallback_attempts": 0,
        "promising_routes": 0,
        "previously_rejected_skipped": 0,
    }
    conn.execute(
        "CREATE TEMP TABLE IF NOT EXISTS family_search_diagnostics(start_id text PRIMARY KEY,body jsonb) ON COMMIT DROP"
    )
    yield from search(conn, start, key, spec, registry, diagnostics)
    diagnostics["status"] = (
        "candidates_found" if diagnostics["promising_routes"] else "none_found"
    )
    diagnostics["explanation"] = (
        "Qualifying measured candidates require evidence and owner review."
        if diagnostics["promising_routes"]
        else "No qualifying family outing found in this bounded search. Inspect its failure counts; no street-heavy substitute was accepted."
    )
    conn.execute(
        "INSERT INTO pg_temp.family_search_diagnostics VALUES(%s,%s) ON CONFLICT(start_id) DO UPDATE SET body=excluded.body",
        (start["id"], Jsonb(diagnostics)),
    )


def search(conn, start: dict, key: str, spec: dict, registry: dict, diagnostics: dict):
    from catalogue.generate import build_candidate, select_distinct, waypoints

    info = prepare_graph(conn, start, spec, registry)
    diagnostics["context_id"] = info["context_id"]
    home = int(start["network_vertex"])
    low, high = spec["duration_minutes"]
    reachable = conn.execute(
        """SELECT dd.node,dd.agg_cost,ST_X(ST_Transform(v.geom,32632)),ST_Y(ST_Transform(v.geom,32632))
      FROM pgr_drivingDistance('SELECT id,source,target,minutes AS cost,reverse_minutes AS reverse_cost FROM pg_temp.family_routing_edges ORDER BY id',%s::bigint,%s::float,directed:=true) dd
      JOIN source_map.vertex v ON v.vertex_id=dd.node JOIN catalogue.territory t ON t.territory_id='parco_dei_colli'
      WHERE dd.node<>%s AND ST_Covers(t.geom,v.geom)
       AND EXISTS(SELECT 1 FROM catalogue.edge_context c JOIN catalogue.edge_annotation a USING(edge_id)
          JOIN source_map.edge e USING(edge_id) WHERE c.context_id=%s AND c.segment_hash=a.segment_hash
           AND c.green_m/c.length_m>=%s AND (e.source=dd.node OR e.target=dd.node))
      ORDER BY dd.node""",
        (
            home,
            high,
            home,
            info["context_id"],
            next(
                r["value"] for r in spec["rules"] if r["field"] == "nature_share_lower"
            ),
        ),
    ).fetchall()
    n = registry["defaults"]["duration_targets"]
    budget = registry["defaults"]["maximum_attempts"]
    loop_budget = max(1, int(budget * 0.8))
    fallback_budget = budget - loop_budget
    anchors = ordered_anchors(
        reachable,
        [low + (high - low) * i / max(1, n - 1) for i in range(n)],
        max(1, loop_budget // 2),
    )
    diagnostics["green_anchors"] = len(anchors)
    rejected = latest_rejections(conn, key)
    epoch = conn.execute(
        """SELECT network_hash,coalesce((SELECT jsonb_agg(jsonb_build_array(segment_hash,assessment,reviewer,reviewed_at) ORDER BY segment_hash)
      FROM catalogue.segment_evidence WHERE territory_id='parco_dei_colli'),'[]') FROM catalogue.territory WHERE territory_id='parco_dei_colli'"""
    ).fetchone()
    seen = set()
    failures = Counter()
    attempts = 0
    found = []

    def measure(sequence, shape, destination):
        token = content_hash([sequence, shape, destination])
        if not sequence or token in seen:
            return None
        seen.add(token)
        now = conn.execute(
            """SELECT network_hash,coalesce((SELECT jsonb_agg(jsonb_build_array(segment_hash,assessment,reviewer,reviewed_at) ORDER BY segment_hash)
          FROM catalogue.segment_evidence WHERE territory_id='parco_dei_colli'),'[]') FROM catalogue.territory WHERE territory_id='parco_dei_colli'"""
        ).fetchone()
        if now != epoch:
            raise ValueError(
                "Network or evidence changed during family search; rerun from reviewed inputs"
            )
        row = build_candidate(
            conn, start, key, spec, registry, sequence, shape, destination
        )
        if row["route_id"] in rejected:
            diagnostics["previously_rejected_skipped"] += 1
            return None
        good = promising(row, registry)
        row["document"]["catalogue"]["review_queue"] = (
            "promising" if good else "diagnostic"
        )
        row["document"]["catalogue"]["search"] = {
            "strategy": "green-anchors-loop-first-v1",
            "context_id": info["context_id"],
        }
        body = assess_character(row["facts"], key, registry)
        failures.update(
            r["field"] + ":" + r["status"]
            for r in body["rules"]
            if r["status"] in ("fail", "unknown")
        )
        diagnostics["failure_counts"] = dict(failures)
        diagnostics["promising_routes"] += int(good)
        return row

    for i, anchor in enumerate(anchors):
        for variation in (0, 1):
            if attempts >= loop_budget:
                break
            attempts += 1
            diagnostics["loop_attempts"] = attempts
            stops = [anchor]
            if variation and len(anchors) > 1:
                stops.append(anchors[(i + max(1, len(anchors) // 3)) % len(anchors)])
            sequence = []
            node = home
            for target in [*stops, home]:
                if target == node:
                    continue
                part = path(conn, node, target, {e for e, _ in sequence})
                if not part:
                    sequence = []
                    break
                sequence += part
                node = target
            row = measure(sequence, "loop", None)
            if row:
                yield row
                if promising(row, registry):
                    found.append(row)
            if (
                len(
                    select_distinct(
                        sorted(found, key=rank),
                        registry["defaults"]["keep_per_start_character"]["maximum"],
                        registry["defaults"]["maximum_shared_length_fraction"],
                        sort_key=rank,
                    )
                )
                >= registry["defaults"]["keep_per_start_character"]["maximum"]
            ):
                return
    if found:
        return
    highlights = waypoints(conn, "family_highlights")
    reachable_ids = {r[0] for r in reachable}
    targets = sorted(
        (p for p in highlights if p["vertex"] in reachable_ids and p.get("name")),
        key=lambda p: (p["vertex"], p["id"]),
    )
    diagnostics["highlight_targets"] = len(targets)
    for destination in targets[:fallback_budget]:
        diagnostics["fallback_attempts"] += 1
        out = path(conn, home, destination["vertex"], set())
        row = (
            measure(
                out + [(e, not f) for e, f in reversed(out)],
                "out_and_back",
                destination,
            )
            if out
            else None
        )
        if row:
            row["document"]["catalogue"]["loop_search"] = {
                "attempts": attempts,
                "qualifying_loops": 0,
                "bounded": True,
                "reason": "No qualifying loop found in this search; this out-and-back reaches the mapped highlight.",
                "failure_counts": dict(failures),
            }
            yield row
