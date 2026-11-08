"""Bounded deterministic pgRouting recipes and factual catalogue documents."""

from __future__ import annotations

import json
import math
from collections import Counter, OrderedDict
from copy import deepcopy

from vaivia_routes.assemble import WalkedEdge, assemble, assert_connected
from vaivia_routes.catalogue import (
    aggregate_segment_facts,
    all_evidence,
    assess_character,
    catalogue_id,
    character_failures,
    configuration_hash,
    content_hash,
    direction_allowed,
    estimated_minutes,
    gradient_windows,
    nature_score,
    normalized_name,
    rolling_gradient,
    segment_legality,
    surface_facts,
    walk_sections,
)
from vaivia_routes.document import SAC_ORDER, dominant
from vaivia_routes.ids import direction_of
from vaivia_routes.ids import route_id as geometry_identity
from vaivia_routes.loops import ring_points

from catalogue.config import require_reviewed_starts

TERRITORY = "parco_dei_colli"


def prepare_routing_domain(conn) -> None:
    """Measure buffer membership once per build connection, not per leg/edge."""
    existing = conn.execute(
        "SELECT to_regclass('pg_temp.catalogue_routing_domain')"
    ).fetchone()[0]
    if existing is not None:
        return
    conn.execute(
        """CREATE TEMP TABLE catalogue_routing_territory ON COMMIT DROP AS
        WITH core AS MATERIALIZED (
          SELECT geom,ST_Transform(geom,32632) core_utm,buffer_m
          FROM catalogue.territory WHERE territory_id=%s
        ) SELECT geom,core_utm,ST_Buffer(core_utm,buffer_m) buffered_utm FROM core""",
        (TERRITORY,),
    )
    conn.execute("""CREATE TEMP TABLE catalogue_routing_domain ON COMMIT DROP AS
        SELECT e.edge_id FROM source_map.edge e CROSS JOIN catalogue_routing_territory t
        WHERE ST_CoveredBy(ST_Transform(e.geom,32632),t.buffered_utm)""")
    conn.execute(
        "CREATE TEMP TABLE catalogue_core_parts(edge_id bigint PRIMARY KEY,inside_parts boolean[] NOT NULL) ON COMMIT DROP"
    )
    conn.execute("CREATE UNIQUE INDEX ON catalogue_routing_domain(edge_id)")
    conn.execute("ANALYZE catalogue_routing_domain")


def core_crossings(conn, sequence: list[tuple[int, bool]]) -> list[bool]:
    """Cache exact core crossings per network edge, retaining walked order."""
    prepare_routing_domain(conn)
    ids = sorted({edge for edge, _ in sequence})
    conn.execute(
        """INSERT INTO pg_temp.catalogue_core_parts(edge_id,inside_parts)
        WITH missing AS MATERIALIZED(
          SELECT e.edge_id,ST_Transform(e.geom,32632) geom
          FROM source_map.edge e WHERE e.edge_id=ANY(%s::bigint[])
          AND NOT EXISTS(SELECT 1 FROM pg_temp.catalogue_core_parts c WHERE c.edge_id=e.edge_id)
        ) SELECT e.edge_id,CASE
          WHEN ST_Length(e.geom)<=0 THEN ARRAY[]::boolean[]
          WHEN ST_CoveredBy(e.geom,t.core_utm) THEN ARRAY[true]
          WHEN ST_Disjoint(e.geom,t.core_utm) THEN ARRAY[false]
          ELSE coalesce((SELECT array_agg(p.inside ORDER BY
            ST_LineLocatePoint(e.geom,ST_LineInterpolatePoint(p.geom,0.5)))
            FROM (
              SELECT true AS inside,(ST_Dump(ST_CollectionExtract(ST_Intersection(e.geom,t.core_utm),2))).geom
              UNION ALL
              SELECT false,(ST_Dump(ST_CollectionExtract(ST_Difference(e.geom,t.core_utm),2))).geom
            ) p WHERE ST_Length(p.geom)>0),ARRAY[]::boolean[])
          END FROM missing e CROSS JOIN pg_temp.catalogue_routing_territory t""",
        (ids,),
    )
    return [
        row[0]
        for row in conn.execute(
            """WITH steps AS(SELECT edge_id,forward,ord
          FROM unnest(%s::bigint[],%s::boolean[]) WITH ORDINALITY s(edge_id,forward,ord))
        SELECT p.inside FROM steps s JOIN pg_temp.catalogue_core_parts c USING(edge_id)
        CROSS JOIN LATERAL unnest(c.inside_parts) WITH ORDINALITY p(inside,part_ord)
        ORDER BY s.ord,CASE WHEN s.forward THEN p.part_ord ELSE -p.part_ord END""",
            ([edge for edge, _ in sequence], [forward for _, forward in sequence]),
        ).fetchall()
    ]


def routing_components(activity: str, weights: dict | None) -> tuple[str, str, str]:
    if activity not in ("walk", "bike"):
        raise ValueError("catalogue routing activity must be walk or bike")
    view = (
        "catalogue.v_edges_bike" if activity == "bike" else "catalogue.v_catalogue_foot"
    )
    weights = weights or {}
    road, asphalt = float(weights.get("road_multiplier", 1)), float(
        weights.get("asphalt_multiplier", 1)
    )
    if not all(math.isfinite(v) and 1 <= v <= 20 for v in (road, asphalt)):
        raise ValueError("routing cost multipliers must be finite values from 1 to 20")
    factor = (
        f"(CASE WHEN e.tags->>'highway' IN ('path','track','bridleway','footway','steps') THEN 1 ELSE {road} END)"
        f"*(CASE WHEN e.tags->>'surface' IN ('asphalt','paved') THEN {asphalt} ELSE 1 END)"
    )
    table = "catalogue_costs_" + activity + "_" + content_hash([road, asphalt])[:12]
    return view, factor, table


def routing_sql(
    activity: str,
    penalties: set[int],
    weights: dict | None = None,
    *,
    materialized: bool = False,
) -> str:
    view, factor, table = routing_components(activity, weights)
    ids = ",".join(str(int(i)) for i in sorted(penalties)) or "-1"
    if materialized:
        return f"""SELECT id,source,target,
          CASE WHEN id IN ({ids}) THEN penalized_cost ELSE cost END AS cost,
          CASE WHEN id IN ({ids}) THEN penalized_reverse_cost ELSE reverse_cost END AS reverse_cost
          FROM pg_temp.{table} ORDER BY id"""
    return f"""SELECT v.id,v.source,v.target,
     CASE WHEN v.cost<0 THEN -1 ELSE v.cost*(CASE WHEN v.id IN ({ids}) THEN 5 ELSE 1 END)*{factor} END AS cost,
     CASE WHEN v.reverse_cost<0 THEN -1 ELSE v.reverse_cost*(CASE WHEN v.id IN ({ids}) THEN 5 ELSE 1 END)*{factor} END AS reverse_cost
     FROM {view} v JOIN source_map.edge e ON e.edge_id=v.id
     JOIN pg_temp.catalogue_routing_domain d ON d.edge_id=e.edge_id ORDER BY v.id"""


def prepare_routing_edges(conn, activity: str, weights: dict | None = None) -> None:
    view, factor, table = routing_components(activity, weights)
    if (
        conn.execute("SELECT to_regclass(%s)", ("pg_temp." + table,)).fetchone()[0]
        is not None
    ):
        return
    # Keep both cases in the original multiplication order: changing the
    # penalty after rounding a weighted cost could change a shortest-path tie.
    conn.execute(f"""CREATE TEMP TABLE {table} ON COMMIT DROP AS
        SELECT v.id,v.source,v.target,
          CASE WHEN v.cost<0 THEN -1 ELSE v.cost*1*{factor} END AS cost,
          CASE WHEN v.cost<0 THEN -1 ELSE v.cost*5*{factor} END AS penalized_cost,
          CASE WHEN v.reverse_cost<0 THEN -1 ELSE v.reverse_cost*1*{factor} END AS reverse_cost,
          CASE WHEN v.reverse_cost<0 THEN -1 ELSE v.reverse_cost*5*{factor} END AS penalized_reverse_cost
        FROM {view} v JOIN source_map.edge e ON e.edge_id=v.id
        JOIN pg_temp.catalogue_routing_domain d ON d.edge_id=e.edge_id ORDER BY v.id""")
    conn.execute(f"CREATE UNIQUE INDEX ON {table}(id)")
    conn.execute(f"ANALYZE {table}")


def leg(
    conn,
    activity: str,
    start: int,
    end: int,
    penalties: set[int],
    weights: dict | None = None,
) -> list[tuple[int, bool]]:
    prepare_routing_domain(conn)
    prepare_routing_edges(conn, activity, weights)
    rows = conn.execute(
        """SELECT p.node,e.edge_id,e.source FROM pgr_dijkstra(%s,%s::bigint,%s::bigint,directed:=true) p
      JOIN source_map.edge e ON e.edge_id=p.edge WHERE p.edge>=0 ORDER BY p.seq""",
        (routing_sql(activity, penalties, weights, materialized=True), start, end),
    ).fetchall()
    return [(edge, node == source) for node, edge, source in rows]


def nearest(conn, lon: float, lat: float) -> int:
    return conn.execute(
        """SELECT vertex_id FROM source_map.vertex
     ORDER BY ST_Transform(geom,32632)<->ST_Transform(ST_SetSRID(ST_Point(%s,%s),4326),32632) LIMIT 1""",
        (lon, lat),
    ).fetchone()[0]


def waypoints(conn, kind: str) -> list[dict]:
    types = (
        [
            "playground",
            "drinking_water",
            *(["viewpoint"] if kind == "family_highlights" else []),
        ]
        if kind in ("family", "family_highlights")
        else ["restaurant", "cafe", "agriturismo", "hut"]
    )
    if kind == "peak":
        points = conn.execute(
            """SELECT p.osm_type||p.osm_id::text,p.name,p.tags,e.edge_id,e.source,e.target,
          ST_Distance(p.geom::geography,e.geom::geography),ST_X(p.geom),ST_Y(p.geom)
          FROM staging.osm_poi p CROSS JOIN catalogue.territory t
          CROSS JOIN LATERAL(SELECT edge_id,source,target,geom FROM source_map.edge
            WHERE routable_foot AND geom && ST_Expand(p.geom,0.00003) AND ST_CoveredBy(ST_Transform(geom,32632),ST_Buffer(ST_Transform(t.geom,32632),t.buffer_m))
            ORDER BY geom<->p.geom LIMIT 1)e
          WHERE t.territory_id='parco_dei_colli' AND p.poi_type='peak' AND ST_GeometryType(p.geom)='ST_Point' AND ST_Covers(t.geom,p.geom)
            AND coalesce(p.tags->>'access','yes') NOT IN ('no','private') AND coalesce(p.tags->>'foot','yes') NOT IN ('no','private')
            AND ST_DWithin(p.geom::geography,e.geom::geography,1) ORDER BY p.osm_type,p.osm_id"""
        ).fetchall()
        return [
            {
                "id": pid,
                "name": name,
                "kind": "peak",
                "tags": tags,
                "vertex": source,
                "offset_m": offset,
                "coordinates": [x, y],
                "opening_hours": None,
                "anchor_edge_id": edge,
                "anchor_source": source,
                "anchor_target": target,
            }
            for pid, name, tags, edge, source, target, offset, x, y in points
        ]
    rows = conn.execute(
        """WITH access_points AS (
        SELECT p.osm_type||p.osm_id::text AS id,p.name,p.poi_type,p.tags,p.geom AS entrance
        FROM staging.osm_poi p WHERE p.poi_type=ANY(%s) AND ST_GeometryType(p.geom)='ST_Point'
        AND coalesce(p.tags->>'foot',p.tags->>'access','yes') NOT IN ('no','private','customers')
        UNION ALL
        SELECT p.osm_type||p.osm_id::text,p.name,p.poi_type,p.tags,door.geom
        FROM staging.osm_poi p JOIN staging.osm_poi door ON door.poi_type='entrance'
        AND ST_Covers(p.geom,door.geom)
        WHERE p.poi_type=ANY(%s) AND ST_Dimension(p.geom)=2
        AND coalesce(p.tags->>'foot',p.tags->>'access','yes') NOT IN ('no','private','customers')
        AND coalesce(door.tags->>'access','yes') NOT IN ('no','private','customers')
        AND coalesce(door.tags->>'foot','yes') NOT IN ('no','private')
        AND coalesce(door.tags->>'entrance','yes') != 'service'
        ) SELECT p.id,p.name,p.poi_type,p.tags,v.vertex_id,
        ST_Distance(p.entrance::geography,v.geom::geography),ST_X(p.entrance),ST_Y(p.entrance)
        FROM access_points p CROSS JOIN LATERAL(SELECT vertex_id,geom FROM source_map.vertex
        ORDER BY geom <-> p.entrance LIMIT 1)v ORDER BY p.id,v.vertex_id""",
        (types, types),
    ).fetchall()
    # The access is an actual mapped point/entrance on the network, never a
    # building centroid plus an imaginary straight connector. A metre allows
    # storage precision only; mapped off-network approaches require review.
    return [
        {
            "id": i,
            "name": name,
            "kind": kind,
            "tags": tags,
            "vertex": vertex,
            "offset_m": offset,
            "coordinates": [x, y],
            "opening_hours": tags.get("opening_hours"),
        }
        for i, name, kind, tags, vertex, offset, x, y in rows
        if offset <= 1
    ]


def candidates(conn, start: dict, key: str, spec: dict, registry: dict):
    if spec.get("countryside"):
        from catalogue.family_search import candidates as family_candidates

        yield from family_candidates(conn, start, key, spec, registry)
        return
    vertex = int(start["network_vertex"])
    lon, lat = start["coordinates"]
    activity = spec["activity"]
    low, high = spec["duration_minutes"]
    n = registry["defaults"]["duration_targets"]
    needs_peak = any(r.get("value") == "peak" for r in spec["rules"])
    needs_venue = any(
        r["field"] == "food_destination" and r["value"] is True for r in spec["rules"]
    )
    destinations = (
        waypoints(conn, "peak" if needs_peak else "venue")
        if needs_peak or needs_venue
        else []
    )
    destinations.sort(
        key=lambda p: ((p["coordinates"][0] - lon) * math.cos(math.radians(lat))) ** 2
        + (p["coordinates"][1] - lat) ** 2
    )
    shapes = next(
        (
            r["value"] if r["op"] == "in" else [r["value"]]
            for r in spec["rules"]
            if r["field"] == "shape"
        ),
        ["loop"],
    )
    family_anchors = (
        waypoints(conn, "family") if "playground" in spec.get("prefer", []) else []
    )
    attempts = 0
    previous_paths: dict[int, set[int]] = {}
    measured = OrderedDict()
    measured_epoch = None
    measured_network = None
    weights = spec.get("routing_costs", {})
    for target_idx in range(n):
        minutes = low + (high - low) * target_idx / max(1, n - 1)
        pace = (
            12
            if activity == "bike"
            else 4 / (1.5 if spec["time_model"] == "child_walk" else 1)
        )
        target = minutes / 60 * pace * 1000
        for seed in range(registry["defaults"]["bearings"]):
            for shape in shapes:
                if attempts >= registry["defaults"]["maximum_attempts"]:
                    return
                attempts += 1
                destination = None
                if shape == "loop":
                    via = [
                        nearest(conn, p.lon, p.lat)
                        for p in ring_points((lon, lat), target, seed)
                    ]
                    if needs_peak:
                        if not destinations:
                            continue
                        destination = destinations[
                            (seed + target_idx * registry["defaults"]["bearings"])
                            % len(destinations)
                        ]
                        via[0] = destination["vertex"]
                    if not needs_peak and family_anchors and seed % 2 == 0:
                        destination = family_anchors[
                            (seed + target_idx) % len(family_anchors)
                        ]
                        via[0] = destination["vertex"]
                    if destination and destination.get("anchor_edge_id"):
                        via = [
                            destination["anchor_source"],
                            destination["anchor_target"],
                            *via[1:],
                        ]
                    sequence = []
                    current = vertex
                    for leg_index, target_vertex in enumerate([*via, vertex]):
                        if (
                            destination
                            and destination.get("anchor_edge_id")
                            and leg_index == 1
                        ):
                            sequence.append((destination["anchor_edge_id"], True))
                            current = target_vertex
                            continue
                        if target_vertex == current:
                            continue
                        part = leg(
                            conn,
                            activity,
                            current,
                            target_vertex,
                            {e for e, _ in sequence},
                            weights,
                        )
                        if not part:
                            sequence = []
                            break
                        sequence += part
                        current = target_vertex
                else:
                    if not needs_peak and not needs_venue:
                        point = ring_points((lon, lat), target, seed)[0]
                        end = nearest(conn, point.lon, point.lat)
                    else:
                        if not destinations:
                            continue
                        destination = destinations[
                            (seed + target_idx * registry["defaults"]["bearings"])
                            % len(destinations)
                        ]
                        end = destination["vertex"]
                    # Try another existing path on alternating attempts; repeated
                    # shortest-road recipes cannot discover a qualifying nature walk.
                    penalized = previous_paths.get(end, set()) if seed % 2 else set()
                    sequence = leg(conn, activity, vertex, end, penalized, weights)
                    if not sequence and end != vertex:
                        continue
                    if destination and destination.get("anchor_edge_id"):
                        sequence.append((destination["anchor_edge_id"], True))
                    previous_paths.setdefault(end, set()).update(e for e, _ in sequence)
                    if shape == "out_and_back" and sequence:
                        # This shape means the same ground in reverse. Directional
                        # hard checks reject it if any reverse traversal is forbidden.
                        sequence += [(e, not f) for e, f in reversed(sequence)]
                if sequence:
                    network, evidence = conn.execute(
                        "SELECT t.network_hash,coalesce((SELECT jsonb_agg("
                        "jsonb_build_object('segment_hash',e.segment_hash,'assessment',e.assessment,"
                        "'reviewer',e.reviewer,'reviewed_at',e.reviewed_at) ORDER BY e.segment_hash) "
                        "FROM catalogue.segment_evidence e WHERE e.territory_id=t.territory_id),"
                        "'[]'::jsonb) FROM catalogue.territory t WHERE t.territory_id=%s",
                        (TERRITORY,),
                    ).fetchone()
                    if measured_network is not None and network != measured_network:
                        raise ValueError(
                            "network changed during candidate search; restart from its reviewed version"
                        )
                    measured_network = network
                    epoch = content_hash(evidence)
                    if epoch != measured_epoch:
                        measured.clear()
                        measured_epoch = epoch
                    recipe = (shape, tuple(sequence), content_hash(destination))
                    if recipe not in measured:
                        measured[recipe] = build_candidate(
                            conn,
                            start,
                            key,
                            spec,
                            registry,
                            sequence,
                            shape,
                            destination,
                        )
                    measured.move_to_end(recipe)
                    if len(measured) > 16:
                        measured.popitem(last=False)
                    # Repeated recipes still contribute to the same diagnostics,
                    # but do not repeat expensive measurements of unchanged inputs.
                    yield deepcopy(measured[recipe])


def surface_distribution(walked: list[WalkedEdge]) -> dict[str, float]:
    """Keep measured length precision; rounded card shares cannot prove a cap."""
    lengths: dict[str, list[float]] = {}
    for edge in walked:
        if not math.isfinite(edge.length_m) or edge.length_m < 0:
            raise ValueError("invalid measured segment length")
        if edge.length_m:
            lengths.setdefault(edge.surface or "unknown", []).append(edge.length_m)
    metres = {key: math.fsum(values) for key, values in lengths.items()}
    total = math.fsum(metres.values())
    if total <= 0:
        raise ValueError("candidate has no measured surface length")
    return {key: value / total for key, value in sorted(metres.items())}


def build_candidate(
    conn,
    start: dict,
    key: str,
    spec: dict,
    registry: dict,
    sequence: list[tuple[int, bool]],
    shape: str,
    destination: dict | None,
    *,
    return_sequence: list[tuple[int, bool]] | None = None,
) -> dict:
    prepare_routing_domain(conn)
    ids = sorted({e for e, _ in sequence})
    rows = conn.execute(
        """SELECT e.edge_id,e.source,e.target,e.length_m,ST_AsGeoJSON(e.geom),e.tags,
     e.routable_foot,e.routable_bike,a.segment_hash,a.metrics,a.samples,ev.assessment || jsonb_build_object('reviewer',ev.reviewer,'reviewed_at',ev.reviewed_at::text),e.way_id
     FROM source_map.edge e JOIN catalogue.edge_annotation a ON a.edge_id=e.edge_id AND a.territory_id=%s
     LEFT JOIN catalogue.segment_evidence ev ON ev.territory_id=a.territory_id AND ev.segment_hash=a.segment_hash
     WHERE e.edge_id=ANY(%s)""",
        (TERRITORY, ids),
    ).fetchall()
    by_id = {r[0]: r for r in rows}
    walked = []
    segments = []
    ground = {}
    profiles = {"distance_m": [], "elevation_m": []}
    official_refs = {}
    samples = []
    features = set()
    sacs = []
    mtbs = []
    exposed = False
    legal = True
    bike_legal = True
    park_rules = True
    ascent = descent = 0.0
    forest = meadow = 0.0
    complete = True
    distance_offset = 0.0
    for seq, (eid, forward) in enumerate(sequence):
        (
            _,
            source,
            target,
            length,
            geo,
            tags,
            foot,
            bike,
            fingerprint,
            metrics,
            profile,
            evidence,
            way_id,
        ) = by_id[eid]
        evidence = evidence or {}
        for trail in metrics.get("official_trails", []):
            official_refs[trail["id"]] = trail
        coords = json.loads(geo)["coordinates"]
        up = metrics["ascent_m"] if forward else metrics["descent_m"]
        down = metrics["descent_m"] if forward else metrics["ascent_m"]
        complete &= metrics["profile_complete"]
        if up is not None:
            ascent += up
            descent += down
        conditional = any(":conditional" in tag for tag in tags) or tags.get(
            "access"
        ) in ("destination", "customers")
        legal = all_evidence(
            [
                legal,
                foot if spec["activity"] == "walk" else bike,
                direction_allowed(tags, spec["activity"], forward),
                evidence.get("conditionals_resolved") if conditional else True,
            ]
        )
        permission = (
            False
            if not bike
            else (
                True
                if (
                    tags.get("bicycle") in ("yes", "designated", "permissive")
                    or evidence.get("bicycle_legal_entire_route") is True
                )
                else None
            )
        )
        if permission is False or bike_legal is False:
            bike_legal = False
        elif permission is None:
            bike_legal = None
        park_rules = all_evidence(
            [park_rules, evidence.get("park_cycling_rules_verified")]
        )
        sac = tags.get("sac_scale")
        sacs.append(
            SAC_ORDER.index(sac) + 1
            if sac in SAC_ORDER
            else evidence.get("sac_max_rank")
        )
        scale = tags.get("mtb:scale")
        mtbs.append(
            int(scale)
            if scale in [str(i) for i in range(7)]
            else evidence.get("mtb_max_rank")
        )
        if evidence.get("exposed") is True:
            exposed = True
        elif evidence.get("exposed") is None and exposed is not True:
            exposed = None
        forest += metrics["forest_share"] * length
        meadow += metrics["meadow_share"] * length
        ds = profile["distance_m"]
        zs = profile["elevation_m"]
        if not forward:
            ds = [ds[-1] - d for d in reversed(ds)]
            zs = list(reversed(zs))
        profiles["distance_m"].extend(
            distance_offset + d for d in ds[1 if seq else 0 :]
        )
        profiles["elevation_m"].extend(zs[1 if seq else 0 :])
        distance_offset += ds[-1]
        part = profile["bike_samples"]
        samples.extend(
            part
            if forward
            else [
                {**s, "gradient": None if s["gradient"] is None else -s["gradient"]}
                for s in reversed(part)
            ]
        )
        walked.append(
            WalkedEdge(
                eid,
                forward,
                length,
                coords,
                None,
                metrics["ascent_m"],
                metrics["descent_m"],
                tags.get("surface"),
                sac,
                scale,
                tags.get("highway"),
                bike,
                None,
                source,
                target,
            )
        )
        segments.append(
            {
                "seq": seq,
                "segment_hash": fingerprint,
                "forward": forward,
                "snapshot": {
                    "way_id": way_id,
                    "geometry": json.loads(geo),
                    "tags": tags,
                    "metrics": metrics,
                    "evidence": evidence,
                },
            }
        )
        ground[geometry_identity([min(coords, coords[::-1])], "linear", "fwd")] = length
    assert_connected(walked)
    home = int(start["network_vertex"])
    if shape != "return" and walked[0].start_vertex != home:
        raise ValueError("candidate does not start at its reviewed access")
    if shape in ("loop", "out_and_back", "return") and walked[-1].end_vertex != home:
        raise ValueError("candidate does not return to its reviewed access")
    assembled = assemble(walked)
    surface = surface_distribution(walked)
    coords = assembled.coords
    geometry = {"type": "LineString", "coordinates": coords}
    relation_rows = conn.execute(
        """SELECT DISTINCT r.rel_id,r.tags FROM source_map.edge_route er JOIN staging.osm_relation r ON r.rel_id=er.rel_id WHERE er.edge_id=ANY(%s) ORDER BY r.rel_id""",
        (ids,),
    ).fetchall()
    places = conn.execute(
        """SELECT osm_type||osm_id::text,name,poi_type,tags FROM staging.osm_poi
      WHERE poi_type!='barrier' AND ST_DWithin(geom::geography,ST_SetSRID(ST_GeomFromGeoJSON(%s),4326)::geography,5)
      ORDER BY osm_type,osm_id""",
        (json.dumps(geometry),),
    ).fetchall()
    features.update(p[2] for p in places)
    barriers = conn.execute(
        """SELECT count(*) FROM staging.osm_poi WHERE poi_type='barrier'
      AND ST_DWithin(geom::geography,ST_SetSRID(ST_GeomFromGeoJSON(%s),4326)::geography,2)""",
        (json.dumps(geometry),),
    ).fetchone()[0]
    reached_peak = conn.execute(
        "SELECT EXISTS(SELECT 1 FROM staging.osm_poi WHERE poi_type='peak' AND ST_GeometryType(geom)='ST_Point' AND coalesce(tags->>'access','yes') NOT IN ('no','private') AND coalesce(tags->>'foot','yes') NOT IN ('no','private') AND ST_DWithin(geom::geography,ST_SetSRID(ST_GeomFromGeoJSON(%s),4326)::geography,1))",
        (json.dumps(geometry),),
    ).fetchone()[0]
    # Barriers require specific evidence; do not infer a legal crossing from proximity.
    if barriers:
        legal = all_evidence(
            [legal, *[(by_id[e][11] or {}).get("barriers_resolved") for e in ids]]
        )
    territory_ok = conn.execute(
        """SELECT ST_CoveredBy(ST_Transform(ST_SetSRID(ST_GeomFromGeoJSON(%s),4326),32632),buffered_utm)
          AND ST_Intersects(ST_SetSRID(ST_GeomFromGeoJSON(%s),4326),geom)
          FROM pg_temp.catalogue_routing_territory""",
        (json.dumps(geometry), json.dumps(geometry)),
    ).fetchone()[0]
    # Outside-core metres may only be a prefix/suffix (start/venue connectors).
    inside = core_crossings(conn, sequence)
    indices = [i for i, on in enumerate(inside) if on]
    territory_ok &= bool(indices) and all(inside[min(indices) : max(indices) + 1])
    facts = {
        "activity": spec["activity"],
        "shape": shape,
        "destination_key": (
            normalized_name(destination.get("name") or "") if destination else ""
        ),
        "destination_kind": destination["kind"] if destination else None,
        "place_keys": sorted(
            {normalized_name(n) for _, n, _, _ in places if n}
            | (
                {normalized_name(destination["name"])}
                if destination and destination.get("name")
                else set()
            )
        ),
        "duration_basis": spec["duration_basis"],
        "access_modes": start.get("access_modes", []),
        "public_transport_verified": (
            start.get("nearest_stop", {}).get("service_verified", False)
            and start.get("nearest_stop", {}).get("walking_access_verified", False)
        ),
        "distance_m": assembled.distance_m,
        "ascent_m": ascent if complete else None,
        "descent_m": descent if complete else None,
        "continuous": True,
        "profile_complete": complete,
        "territory_valid": bool(territory_ok),
        "legal_foot_or_bike": legal,
        "bicycle_legal_entire_route": bike_legal,
        "park_cycling_rules_verified": park_rules,
        "sac_max_rank": None if any(v is None for v in sacs) else max(sacs),
        "mtb_max_rank": None if any(v is None for v in mtbs) else max(mtbs),
        "exposed": exposed,
        "rolling_20m_gradient_max": rolling_gradient(profiles) if complete else None,
        "rolling_50m_gradient_max": (
            rolling_gradient(profiles, 50) if complete else None
        ),
        "walk_sections": walk_sections(profiles) if complete else None,
        "forest_share": forest / assembled.distance_m,
        "meadow_share": meadow / assembled.distance_m,
        "road_share": 1 - assembled.off_road_share,
        "features": sorted(features),
        "peak_access_verified": bool(reached_peak),
        "bike_samples": samples,
        "surface": surface,
        "retrace_share": assembled.retrace_share,
        "loop_retrace_share": assembled.retrace_share if shape == "loop" else 0,
        "venue_access_distance_m": (
            destination["offset_m"]
            if destination and walked[-1].end_vertex == destination["vertex"]
            else None
        ),
        "accessible_venue_connection": bool(
            destination and walked[-1].end_vertex == destination["vertex"]
        ),
        "food_destination": bool(
            destination
            and (
                destination["kind"] == "restaurant"
                or destination["tags"].get("food") in ("yes", "served")
                or destination["tags"].get("amenity") == "restaurant"
            )
        ),
    }
    from catalogue.countryside import measure_route

    context_facts, context_evidence = measure_route(conn, sequence, segments, registry)
    facts.update(context_facts)
    if registry.get("characters", {}).get("family_1h", {}).get("countryside"):
        facts["out_and_back_highlight_verified"] = shape == "loop" or bool(
            shape == "out_and_back"
            and destination
            and destination.get("name")
            and destination.get("kind") in ("playground", "drinking_water", "viewpoint")
            and destination.get("offset_m", float("inf")) <= 1
            and any(
                destination["vertex"] in (edge.start_vertex, edge.end_vertex)
                for edge in walked
            )
        )
    if registry.get("schema_version", 1) >= 2 and complete:
        for window in (20, 50):
            windows = gradient_windows(profiles, window)
            facts[f"rolling_{window}m_gradient_max"] = max(
                (w["absolute_gradient"] for w in windows), default=None
            )
    evidence_reference = {
        "segment_ids": [s["segment_hash"] for s in segments],
        "source": "versioned OSM/terrain and reviewed segment evidence",
        "segment_evidence_hash": content_hash(
            [s["snapshot"]["evidence"] for s in segments]
        ),
        "intervals": [[0, facts["distance_m"]]],
    }
    facts["rule_evidence"] = {
        field: evidence_reference
        for field in facts
        if field not in ("bike_samples", "walk_sections", "rule_evidence")
    }
    facts["rule_evidence"].update(context_evidence)
    if registry.get("schema_version", 1) >= 2 and complete:
        for rule in spec["rules"]:
            if rule["field"] != "rolling_50m_gradient_max":
                continue
            spans = [
                [w["start_m"], w["end_m"]]
                for w in gradient_windows(profiles, 50)
                if w["absolute_gradient"] > rule["value"]
            ]
            if spans:
                facts["rule_evidence"][rule["field"]] = {
                    **evidence_reference,
                    "intervals": spans,
                }
    derived = aggregate_segment_facts(segments, registry.get("segment_aggregates", {}))
    if set(derived) & set(facts):
        raise ValueError("segment aggregate cannot override a measured fact")
    facts.update(derived)
    facts.update(surface_facts(surface))
    for activity, field, raw_index in (
        ("walk", "foot_legal_entire_route", 6),
        ("bike", "bicycle_legal_entire_route", 7),
    ):
        facts[field] = all_evidence(
            [
                segment_legality(
                    by_id[e][5],
                    by_id[e][raw_index],
                    by_id[e][11] or {},
                    activity,
                    forward,
                    barrier_clear=(
                        (by_id[e][11] or {}).get("barriers_resolved")
                        if barriers
                        else True
                    ),
                )
                for e, forward in sequence
            ]
        )
    facts["legal_foot_or_bike"] = facts[
        (
            "foot_legal_entire_route"
            if spec["activity"] == "walk"
            else "bicycle_legal_entire_route"
        )
    ]
    for field in facts:
        if field not in ("bike_samples", "walk_sections", "rule_evidence"):
            facts["rule_evidence"].setdefault(field, evidence_reference)
    facts["rule_evidence"]["estimated_minutes_min"] = {
        **evidence_reference,
        "time_model_version": registry.get("time_model_version", "legacy-v1"),
    }
    facts["rule_evidence"]["estimated_minutes_max"] = facts["rule_evidence"][
        "estimated_minutes_min"
    ]
    facts["evidence_complete"] = all(
        facts.get(r["field"]) is not None for r in spec["rules"]
    )
    direction = direction_of(coords, shape)
    gid = geometry_identity([coords], shape, direction or "fwd")
    rid = catalogue_id(TERRITORY, start["id"], key, gid)
    if registry.get("schema_version", 1) >= 2:
        rid = catalogue_id(TERRITORY, start["id"], "physical-itinerary", gid)
    estimate = estimated_minutes(facts, spec, registry)
    score, parts = nature_score(facts, spec, registry)
    name = start["name"] + (
        " to " + destination["name"]
        if destination and destination.get("name")
        else " · " + spec["description"].removeprefix("A ")
    )
    document = {
        "schema_version": "3.1" if registry.get("schema_version", 1) >= 2 else "3.0",
        "id": rid,
        "kind": "catalogue",
        "shape": shape,
        "direction": direction,
        "identity": {
            "name": name,
            "activity": spec["activity"],
            "description": "From "
            + start["name"]
            + (
                " with nearby mapped "
                + ", ".join(
                    dict.fromkeys(
                        n
                        for _, n, k, _ in places
                        if n
                        and k
                        in (
                            "peak",
                            "viewpoint",
                            "playground",
                            "restaurant",
                            "cafe",
                            "hut",
                        )
                    )
                )
                if any(
                    n
                    and k
                    in ("peak", "viewpoint", "playground", "restaurant", "cafe", "hut")
                    for _, n, k, _ in places
                )
                else ""
            )
            + "; estimated moving time "
            + (f"{estimate:.0f} min" if estimate else "unknown")
            + " ("
            + spec["duration_basis"].replace("_", " ")
            + ").",
            "ref": None,
            "regions": ["Parco dei Colli di Bergamo"],
        },
        "geometry": geometry,
        "measures": {k: facts[k] for k in ("distance_m", "ascent_m", "descent_m")},
        "profile": profiles if complete else None,
        "continuity": {"pieces": 1, "continuous": True, "reason": None},
        "surface": {
            "distribution": surface,
            "dominant": dominant(surface),
        },
        "difficulty": {
            "sac_max": (
                SAC_ORDER[facts["sac_max_rank"] - 1] if facts["sac_max_rank"] else None
            ),
            "sac_scale": assembled.sac_scale,
            "graded_share": assembled.graded_share,
            "distribution": {
                grade: sum(e.length_m for e in walked if e.sac_scale == grade)
                / assembled.distance_m
                for grade in SAC_ORDER
                if any(e.sac_scale == grade for e in walked)
            },
            "rule": "character: hardest grade covering at least 5%; sac_max: hardest walked metre including reviewed evidence",
        },
        "quality": {
            "warnings": [],
            "matched_fraction": None,
            "edges_without_profile": 0 if complete else 1,
        },
        "places": [
            {"id": i, "name": n, "kind": k, "opening_hours": t.get("opening_hours")}
            for i, n, k, t in places
        ],
        "catalogue": {
            "territory": TERRITORY,
            "start_id": start["id"],
            "start_name": start["name"],
            "start_coordinates": start["coordinates"],
            "transport": start.get("nearest_stop"),
            "character": key,
            "geometry_id": gid,
            "config_hash": configuration_hash(spec, registry),
            "estimated_minutes": estimate,
            "duration_basis": spec["duration_basis"],
            "score_components": parts,
            "official_trails": (
                [
                    {"id": str(i), "ref": t.get("ref"), "name": t.get("name")}
                    for i, t in relation_rows
                ]
                + [official_refs[k] for k in sorted(official_refs)]
            ),
            "destination": destination,
            "return_options": [],
        },
        "provenance": {"sources": registry.get("sources", [])},
    }
    facts["return_legal"] = None
    facts["return_sac_max_rank"] = None
    facts["return_exposed"] = None
    # Return is an independent measured leg, never included in the outbound line.
    if shape == "one_way" and destination:
        back = (
            return_sequence
            if return_sequence is not None
            else leg(
                conn,
                "walk",
                destination["vertex"],
                int(start["network_vertex"]),
                set(),
                spec.get("routing_costs", {}),
            )
        )
        if back:
            return_spec = {**spec, "rules": [], "duration_minutes": [0.001, 1440]}
            returned = build_candidate(
                conn, start, key, return_spec, registry, back, "return", None
            )
            if (
                returned["facts"]["legal_foot_or_bike"]
                and returned["facts"]["profile_complete"]
                and returned["facts"]["territory_valid"]
                and returned["facts"]["continuous"]
            ):
                document["catalogue"]["return_options"] = [
                    {
                        "label": "Return to start",
                        "geometry": returned["document"]["geometry"],
                        "measures": returned["document"]["measures"],
                        "estimated_minutes": returned["document"]["catalogue"][
                            "estimated_minutes"
                        ],
                        "profile": returned["document"]["profile"],
                        "surface": returned["document"]["surface"]["distribution"],
                        "difficulty": returned["document"]["difficulty"],
                        "segments": returned["segments"],
                        **(
                            {"facts": returned["facts"]}
                            if registry.get("schema_version", 1) >= 2
                            else {}
                        ),
                        "hard_rule_results": {
                            k: returned["facts"][k]
                            for k in (
                                "legal_foot_or_bike",
                                "profile_complete",
                                "territory_valid",
                                "continuous",
                            )
                        },
                    }
                ]
                facts["features"].append("separate_return_option")
                return_facts = returned["facts"]
                facts["return_legal"] = return_facts["legal_foot_or_bike"]
                facts["return_sac_max_rank"] = return_facts["sac_max_rank"]
                facts["return_exposed"] = return_facts["exposed"]
                total_length = facts["distance_m"] + return_facts["distance_m"]
                combined_surface = {
                    k: (
                        facts["surface"].get(k, 0) * facts["distance_m"]
                        + return_facts["surface"].get(k, 0) * return_facts["distance_m"]
                    )
                    / total_length
                    for k in facts["surface"].keys() | return_facts["surface"].keys()
                }
                combined = {
                    "shape": (
                        "out_and_back"
                        if back
                        == [
                            (eid, not direction)
                            for eid, direction in reversed(sequence)
                        ]
                        else "loop"
                    ),
                    "features": sorted(
                        set(facts["features"]) | set(return_facts["features"])
                    ),
                    "peak_access_verified": facts["peak_access_verified"]
                    or return_facts["peak_access_verified"],
                    "distance_m": total_length,
                    "ascent_m": (
                        None
                        if facts["ascent_m"] is None or return_facts["ascent_m"] is None
                        else facts["ascent_m"] + return_facts["ascent_m"]
                    ),
                    "descent_m": (
                        None
                        if facts["descent_m"] is None
                        or return_facts["descent_m"] is None
                        else facts["descent_m"] + return_facts["descent_m"]
                    ),
                    "walk_sections": (facts["walk_sections"] or [])
                    + (return_facts["walk_sections"] or []),
                    "bike_samples": facts["bike_samples"]
                    + return_facts["bike_samples"],
                    "surface": combined_surface,
                }
                for field in (
                    "foot_legal_entire_route",
                    "bicycle_legal_entire_route",
                    "park_cycling_rules_verified",
                    "continuous",
                    "profile_complete",
                    "territory_valid",
                ):
                    combined[field] = all_evidence(
                        [facts.get(field), return_facts.get(field)]
                    )
                for field in (
                    "sac_max_rank",
                    "mtb_max_rank",
                    "rolling_50m_gradient_max",
                    "rolling_20m_gradient_max",
                ):
                    combined[field] = (
                        None
                        if facts.get(field) is None or return_facts.get(field) is None
                        else max(facts[field], return_facts[field])
                    )
                whole_profile = {
                    "distance_m": profiles["distance_m"]
                    + [
                        facts["distance_m"] + d
                        for d in returned["document"]["profile"]["distance_m"][1:]
                    ],
                    "elevation_m": profiles["elevation_m"]
                    + returned["document"]["profile"]["elevation_m"][1:],
                }
                for window in (20, 50):
                    combined[f"rolling_{window}m_gradient_max"] = max(
                        (
                            w["absolute_gradient"]
                            for w in gradient_windows(whole_profile, window)
                        ),
                        default=None,
                    )
                combined.update(
                    aggregate_segment_facts(
                        segments + returned["segments"],
                        registry.get("segment_aggregates", {}),
                    )
                )
                combined["exposed"] = (
                    True
                    if facts["exposed"] is True or return_facts["exposed"] is True
                    else (
                        None
                        if facts["exposed"] is None or return_facts["exposed"] is None
                        else False
                    )
                )
                for field in ("forest_share", "meadow_share", "road_share"):
                    combined[field] = (
                        facts[field] * facts["distance_m"]
                        + return_facts[field] * return_facts["distance_m"]
                    ) / total_length
                whole_geo = {
                    "type": "MultiLineString",
                    "coordinates": [
                        geometry["coordinates"],
                        returned["document"]["geometry"]["coordinates"],
                    ],
                }
                unique_length = conn.execute(
                    "SELECT ST_Length(ST_UnaryUnion(ST_Transform(ST_SetSRID(ST_GeomFromGeoJSON(%s),4326),32632)))",
                    (json.dumps(whole_geo),),
                ).fetchone()[0]
                combined["retrace_share"] = max(0, 1 - unique_length / total_length)
                combined["loop_retrace_share"] = (
                    combined["retrace_share"] if combined["shape"] == "loop" else 0
                )
                combined["rule_evidence"] = {
                    field: {
                        **evidence_reference,
                        "segment_ids": [
                            s["segment_hash"] for s in segments + returned["segments"]
                        ],
                        "intervals": [[0, total_length]],
                    }
                    for field in combined
                }
                combined.update(surface_facts(combined_surface))
                whole_context, whole_evidence = measure_route(
                    conn, sequence + back, segments + returned["segments"], registry
                )
                combined.update(whole_context)
                combined["rule_evidence"].update(whole_evidence)
                facts["itinerary_facts"] = combined
    if registry.get("schema_version", 1) >= 2:
        role = "outbound" if shape == "one_way" else "whole"
        for segment in segments:
            segment["snapshot"]["leg_role"] = role
        for returned_leg in document["catalogue"]["return_options"]:
            for item in returned_leg["segments"]:
                extra = {
                    **item,
                    "seq": len(segments),
                    "snapshot": {**item["snapshot"], "leg_role": "return"},
                }
                segments.append(extra)
                ground[
                    geometry_identity(
                        [
                            min(
                                extra["snapshot"]["geometry"]["coordinates"],
                                extra["snapshot"]["geometry"]["coordinates"][::-1],
                            )
                        ],
                        "linear",
                        "fwd",
                    )
                ] = conn.execute(
                    "SELECT ST_Length(ST_Transform(ST_SetSRID(ST_GeomFromGeoJSON(%s),4326),32632))",
                    (json.dumps(extra["snapshot"]["geometry"]),),
                ).fetchone()[
                    0
                ]
    facts["evidence_complete"] = all(
        facts.get(r["field"]) is not None for r in spec["rules"]
    )
    score, parts = nature_score(facts, spec, registry)
    document["catalogue"]["score_components"] = parts
    checks = character_failures(facts, spec, registry)
    if registry.get("schema_version", 1) >= 2:
        assessment = assess_character(facts, key, registry)
        checks = [
            f"{rule['field']}: {rule['status']} (measured {rule['measured']!r}; {rule['op']} {rule['limit']!r})"
            for rule in assessment["rules"]
            if rule["status"] in ("fail", "unknown")
        ]
    return {
        "route_id": rid,
        "sequence": sequence,
        "registry": registry,
        "geometry_id": gid,
        "start_id": start["id"],
        "character_id": key,
        "facts": facts,
        "document": document,
        "checks": checks,
        "ground": ground,
        "score": score,
        "segments": segments,
    }


def select_distinct(
    rows: list[dict], maximum: int, overlap: float, *, sort_key=None
) -> list[dict]:
    from pyproj import Transformer
    from shapely.geometry import shape as geometry_shape
    from shapely.ops import transform, unary_union

    project = Transformer.from_crs(4326, 32632, always_xy=True).transform
    kept = []
    grounds = {}
    for row in sorted(rows, key=sort_key or (lambda r: (-r["score"], r["route_id"]))):
        ground = unary_union(
            [
                transform(project, geometry_shape(g))
                for g in [
                    row["document"]["geometry"],
                    *[
                        r["geometry"]
                        for r in row["document"]
                        .get("catalogue", {})
                        .get("return_options", [])
                    ],
                ]
            ]
        )
        if all(
            ground.intersection(grounds[old["route_id"]]).length
            / min(ground.length, grounds[old["route_id"]].length)
            < overlap
            for old in kept
        ):
            kept.append(row)
            grounds[row["route_id"]] = ground
            if len(kept) == maximum:
                break
    return kept


def generate(
    conn,
    starts: dict,
    registry: dict,
    *,
    start_ids=None,
    character_ids=None,
    review_limit=None,
) -> tuple[list[dict], dict]:
    # A generic spatial plan reparses the bound GeoJSON for each POI. Custom
    # plans fold that constant once and retain exactly the same distance test.
    conn.execute("SET LOCAL plan_cache_mode='force_custom_plan'")
    require_reviewed_starts(starts)
    if registry.get("schema_version", 1) >= 2:
        from catalogue.feasibility import report, require_review

        require_review(conn, report(conn, registry, starts), "feasibility")
    for start in starts["start_points"]:
        aligned = conn.execute(
            "SELECT ST_Distance(geom::geography,ST_SetSRID(ST_Point(%s,%s),4326)::geography) < 1 FROM source_map.vertex WHERE vertex_id=%s",
            (*start["coordinates"], start["network_vertex"]),
        ).fetchone()
        if not aligned or not aligned[0]:
            raise ValueError(
                f"start {start['id']} must be re-snapped to the current network"
            )
    row = conn.execute(
        "SELECT network_hash,network_review FROM catalogue.territory WHERE"
        " territory_id=%s",
        (TERRITORY,),
    ).fetchone()
    if (
        not row
        or not row[1]
        or row[1].get("network_hash") != row[0]
        or not row[1].get("reviewer")
    ):
        raise ValueError(
            "current network report requires owner review before generation"
        )
    if any(s.get("reviewed_network_hash") != row[0] for s in starts["start_points"]):
        raise ValueError("start access review does not match the current network")
    source_manifest = conn.execute(
        "SELECT sources FROM catalogue.territory WHERE territory_id=%s", (TERRITORY,)
    ).fetchone()[0]
    registry = {
        **registry,
        "sources": [
            {k: v for k, v in s.items() if k != "resolved_path"}
            for s in source_manifest
        ],
    }
    result = []
    counts = Counter()
    from catalogue.maintenance import rebuild_candidate
    from catalogue.store import latest

    previous = {r["route_id"]: r for r in latest(conn)}
    if registry.get("schema_version", 1) >= 2:
        for old in previous.values():
            if (
                start_ids
                and old["start_id"] not in start_ids
                or character_ids
                and old["character_id"] not in character_ids
            ):
                continue
            if (
                old["status"] == "approved"
                and old["document"].get("schema_version") == "3.1"
            ):
                result.append(rebuild_candidate(conn, old, registry))
    if start_ids and not set(start_ids) <= {s["id"] for s in starts["start_points"]}:
        raise ValueError("Unknown pilot start")
    if character_ids and not set(character_ids) <= set(registry["characters"]):
        raise ValueError("Unknown pilot character")
    for start in starts["start_points"]:
        if start_ids and start["id"] not in start_ids:
            continue
        for key, spec in registry["characters"].items():
            if character_ids and key not in character_ids:
                continue
            pool = {}
            for candidate in candidates(conn, start, key, spec, registry):
                counts.update(candidate["checks"] or ["passed"])
                pool[candidate["route_id"]] = candidate
            eligible = [c for c in pool.values() if not c["checks"]]
            if registry.get("schema_version", 1) >= 2:
                # These are review queues, never an eligibility waiver. Retain
                # unknowns and a bounded set of measured failures for tuning.
                assessed = [
                    (c, assess_character(c["facts"], key, registry))
                    for c in pool.values()
                ]
                pending = [c for c, a in assessed if a["result"] == "evidence_needed"]
                failed = [c for c, a in assessed if a["result"] == "incompatible"]
                failed.sort(
                    key=lambda c: (len(c["checks"]), -c["score"], c["route_id"])
                )
                queues = [eligible, pending, failed[:20]]
            else:
                pending = [
                    c
                    for c in pool.values()
                    if c["checks"]
                    and all(
                        "unknown" in why or why.startswith("evidence_complete:")
                        for why in c["checks"]
                    )
                ]
                queues = [eligible or pending]
            kept = {}
            sort_key = None
            if spec.get("countryside"):
                from catalogue.family_search import promising, rank

                sort_key = rank
                queues = [
                    [c for c in pool.values() if promising(c, registry)],
                    [c for c in pool.values() if not promising(c, registry)][:20],
                ]
            for queue in queues:
                for candidate in select_distinct(
                    queue,
                    review_limit
                    or registry["defaults"]["keep_per_start_character"]["maximum"],
                    registry["defaults"]["maximum_shared_length_fraction"],
                    sort_key=sort_key,
                ):
                    kept.setdefault(candidate["route_id"], candidate)
            for candidate in kept.values():
                old = previous.get(candidate["route_id"])
                if old and old["character_id"] != candidate["character_id"]:
                    candidate = rebuild_candidate(
                        conn, old, registry, sequence=candidate["sequence"]
                    )
                result.append(candidate)
            counts[f"coverage:{start['id']}:{key}"] = len(eligible)
    # One physical itinerary retains its first creation character; compatibility
    # is independently assessed for all characters when the version is stored.
    unique = {}
    for candidate in result:
        unique.setdefault(candidate["route_id"], candidate)
    summary = dict(counts)
    if (
        conn.execute(
            "SELECT to_regclass('pg_temp.family_search_diagnostics')"
        ).fetchone()[0]
        is not None
    ):
        summary["family_search"] = dict(
            conn.execute(
                "SELECT start_id,body FROM pg_temp.family_search_diagnostics ORDER BY start_id"
            ).fetchall()
        )
    return list(unique.values()), summary
