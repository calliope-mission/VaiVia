"""Versioned land context over the approved network; never edits that network."""

from __future__ import annotations

import math
from pathlib import Path

from psycopg.types.json import Jsonb
from vaivia_routes.catalogue import content_hash

TERRITORY = "parco_dei_colli"
STREET_HIGHWAYS = (
    "motorway",
    "motorway_link",
    "trunk",
    "trunk_link",
    "primary",
    "primary_link",
    "secondary",
    "secondary_link",
    "tertiary",
    "tertiary_link",
    "unclassified",
    "residential",
    "living_street",
    "service",
)
QUALITY_FIELDS = (
    "nature_share_lower",
    "street_share_upper",
    "street_length_upper_m",
    "street_access_only",
)


def merge_intervals(spans: list) -> list[list[float]]:
    pairs = []
    for a, b in spans:
        lo, hi = float(a), float(b)
        if not math.isfinite(lo) or not math.isfinite(hi):
            raise ValueError("Non-finite land-context interval")
        pairs.append((max(0, lo), min(1, hi)))
    result = []
    for lo, hi in sorted(pairs):
        if hi <= lo:
            continue
        if result and lo <= result[-1][1]:
            result[-1][1] = max(hi, result[-1][1])
        else:
            result.append([lo, hi])
    return result


def subtract_intervals(spans: list, removed: list) -> list[list[float]]:
    cuts = merge_intervals(removed)
    result = []
    for lo, hi in merge_intervals(spans):
        cursor = lo
        for a, b in cuts:
            if b <= cursor:
                continue
            if a >= hi:
                break
            if a > cursor:
                result.append([cursor, min(a, hi)])
            cursor = max(cursor, b)
            if cursor >= hi:
                break
        if cursor < hi:
            result.append([cursor, hi])
    return result


def partition(green, street, covered, *, direct_street=False, pedestrian=False):
    # Projection ambiguity on a closed/self-crossing source stays unknown.
    uncertain = green is None or street is None
    raw_green = merge_intervals(green or []) if street is not None else []
    streets = [[0.0, 1.0]] if direct_street else merge_intervals(street or [])
    if pedestrian and not uncertain:
        streets = merge_intervals(streets + subtract_intervals([[0, 1]], raw_green))
    greens = subtract_intervals(raw_green, streets)
    known = merge_intervals(
        (covered or [] if not uncertain else []) + raw_green + streets
    )
    unknown = subtract_intervals([[0, 1]], known)
    return greens, streets, unknown


def interval_sql(expression: str) -> str:
    # Expressions are fixed identifiers from this module, never user input.
    return f"""CASE WHEN {expression} IS NULL OR ST_IsEmpty({expression}) THEN '[]'::jsonb
        WHEN ST_Equals(e.geom,{expression}) THEN '[[0,1]]'::jsonb
        WHEN NOT ST_IsSimple(e.geom) OR ST_IsClosed(e.geom) THEN NULL
        ELSE coalesce((SELECT jsonb_agg(jsonb_build_array(
          least(ST_LineLocatePoint(e.geom,ST_StartPoint(p.geom)),ST_LineLocatePoint(e.geom,ST_EndPoint(p.geom))),
          greatest(ST_LineLocatePoint(e.geom,ST_StartPoint(p.geom)),ST_LineLocatePoint(e.geom,ST_EndPoint(p.geom)))))
          FROM ST_Dump(ST_CollectionExtract({expression},2)) p WHERE ST_Length(p.geom)>0),'[]'::jsonb) END"""


def definition(registry: dict) -> dict | None:
    policy = registry.get("characters", {}).get("family_1h", {}).get("countryside")
    if not policy:
        return None
    width = policy["street_buffer_m"]
    if (
        type(width) not in (int, float)
        or not math.isfinite(width)
        or not 1 <= width <= 30
    ):
        raise ValueError("Street context buffer must be between 1 and 30 metres")
    return {
        "algorithm": "countryside-intervals-v3",
        "street_buffer_m": width,
        "green_dusaf_prefixes": ["31", "231", "321"],
        "green_dusaf_codes": ["1411", "1412"],
        "forest_layer": True,
        "car_free_park_roads": {
            "highways": ["service", "unclassified"],
            "explicit_motor_vehicle_access": "no",
            "non_green_portions_count_as_street": True,
        },
        "street_highways": list(STREET_HIGHWAYS),
        "adjacency": "same mapped layer/bridge/tunnel; conservative corridor, not a traffic or safety guarantee",
    }


def input_signature(conn, registry: dict) -> tuple[str, str, dict]:
    policy = definition(registry)
    if policy is None:
        raise ValueError("No countryside family policy configured")
    network, sources = conn.execute(
        "SELECT network_hash,sources FROM catalogue.territory WHERE territory_id=%s",
        (TERRITORY,),
    ).fetchone()
    layers = conn.execute(
        """SELECT md5(string_agg(source_id||':'||feature_id||':'||kind||':'||
        md5(properties::text||encode(ST_AsEWKB(geom),'hex')), '|' ORDER BY source_id,feature_id,kind))
        FROM staging.catalogue_layer WHERE territory_id=%s AND kind IN ('forest','landcover')""",
        (TERRITORY,),
    ).fetchone()[0]
    return network, content_hash({"sources": sources, "layers": layers}), policy


def current(conn, registry: dict, *, verify_sources: bool = True) -> dict | None:
    if definition(registry) is None:
        return None
    if (
        conn.execute("SELECT to_regclass('catalogue.context_run')").fetchone()[0]
        is None
    ):
        return {
            "status": "missing",
            "reason": "Countryside context has not been prepared",
        }
    if verify_sources:
        network, source_hash, policy = input_signature(conn, registry)
        row = conn.execute(
            """SELECT context_id,report FROM catalogue.context_run
          WHERE territory_id=%s AND network_hash=%s AND source_hash=%s AND definition=%s
          ORDER BY created_at DESC,context_id LIMIT 1""",
            (TERRITORY, network, source_hash, Jsonb(policy)),
        ).fetchone()
    else:
        row = conn.execute(
            """SELECT c.context_id,c.report FROM catalogue.context_run c
          JOIN catalogue.territory t ON t.territory_id=c.territory_id AND t.network_hash=c.network_hash
          WHERE c.territory_id=%s AND c.definition=%s ORDER BY c.created_at DESC,c.context_id LIMIT 1""",
            (TERRITORY, Jsonb(definition(registry))),
        ).fetchone()
    return (
        {"status": "ready", "context_id": row[0], **row[1]}
        if row
        else {
            "status": "missing",
            "reason": "No countryside context matches the current network, sources and measurement definition",
        }
    )


def prepare(conn, registry: dict) -> dict:
    """Create an immutable derived release. Existing geometry and reviews survive."""
    conn.execute(
        (
            Path(__file__).resolve().parents[1]
            / "sql/v2/0019_catalogue_countryside.sql"
        ).read_text(encoding="utf-8")
    )
    network, source_hash, policy = input_signature(conn, registry)
    context_id = "context-" + content_hash([network, source_hash, policy])[:24]
    old = conn.execute(
        "SELECT report FROM catalogue.context_run WHERE context_id=%s", (context_id,)
    ).fetchone()
    if old:
        return {"context_id": context_id, **old[0]}
    sources = conn.execute(
        "SELECT sources FROM catalogue.territory WHERE territory_id=%s", (TERRITORY,)
    ).fetchone()[0]
    staged = {
        r[0]
        for r in conn.execute(
            "SELECT DISTINCT source_id FROM staging.catalogue_layer WHERE territory_id=%s AND kind IN ('forest','landcover')",
            (TERRITORY,),
        ).fetchall()
    }
    adopted = {
        s["id"]
        for s in sources
        if s.get("adoption") == "adopted" and s.get("licence") and s.get("sha256")
    }
    if not staged or not staged <= adopted:
        raise ValueError(
            "Countryside layers need adopted, licensed, pinned source provenance"
        )
    conn.execute("SET LOCAL plan_cache_mode='force_custom_plan'")
    conn.execute(
        """CREATE TEMP TABLE ctx_edges ON COMMIT DROP AS
      SELECT e.edge_id,a.segment_hash,e.length_m,e.tags,ST_Transform(e.geom,32632) geom,
       coalesce(e.tags->>'layer','0')||':'||
       (coalesce(e.tags->>'bridge','no') NOT IN ('no','false','0',''))::text||':'||
       (coalesce(e.tags->>'tunnel','no') NOT IN ('no','false','0',''))::text level_key,
       (e.tags->>'highway' IN ('service','unclassified') AND coalesce(e.tags->>'motor_vehicle',e.tags->>'vehicle','yes')='no') car_free_park_way
      FROM source_map.edge e JOIN catalogue.edge_annotation a USING(edge_id)
      WHERE a.territory_id=%s AND e.length_m>0""",
        (TERRITORY,),
    )
    conn.execute("CREATE INDEX ON ctx_edges USING gist(geom)")
    conn.execute(
        """CREATE TEMP TABLE ctx_land ON COMMIT DROP AS
      SELECT kind,substring(coalesce(properties->>'class',properties->>'CODICE',properties->>'COD_DUSAF',properties->>'DESCR','') FROM '^([0-9]+)') code,
       ST_Subdivide(ST_Transform(geom,32632),128) geom FROM staging.catalogue_layer
      WHERE territory_id=%s AND kind IN ('forest','landcover')""",
        (TERRITORY,),
    )
    conn.execute("CREATE INDEX ON ctx_land USING gist(geom)")
    conn.execute("ANALYZE ctx_land")
    conn.execute("""CREATE TEMP TABLE ctx_cover ON COMMIT DROP AS
      WITH clips AS(
       SELECT e.edge_id,l.kind,l.code,ST_Intersection(e.geom,l.geom) geom
       FROM ctx_edges e JOIN ctx_land l ON ST_Intersects(e.geom,l.geom)
      ) SELECT edge_id,
       ST_UnaryUnion(ST_Collect(geom)) covered,
       ST_UnaryUnion(ST_Collect(geom) FILTER(WHERE kind='forest' OR code LIKE '31%%' OR code LIKE '231%%' OR code LIKE '321%%' OR code IN ('1411','1412'))) green,
       ST_UnaryUnion(ST_Collect(geom) FILTER(WHERE code LIKE '11%%' OR code LIKE '12%%' OR code LIKE '13%%')) urban
       FROM clips GROUP BY edge_id""")
    conn.execute("CREATE UNIQUE INDEX ON ctx_cover(edge_id)")
    conn.execute(
        """CREATE TEMP TABLE ctx_roads ON COMMIT DROP AS
      SELECT edge_id,level_key,ST_Buffer(geom,%s) geom FROM ctx_edges WHERE tags->>'highway'=ANY(%s) AND NOT car_free_park_way""",
        (policy["street_buffer_m"], list(STREET_HIGHWAYS)),
    )
    conn.execute("CREATE INDEX ON ctx_roads USING gist(geom)")
    conn.execute("ANALYZE ctx_roads")
    conn.execute(
        """CREATE TEMP TABLE ctx_streets ON COMMIT DROP AS
      SELECT e.edge_id,
       (e.tags->>'highway'=ANY(%s) AND NOT e.car_free_park_way OR coalesce(e.tags->>'footway','')='sidewalk') direct_street,
       coalesce(e.tags->>'footway','')='crossing' OR coalesce(e.tags->>'crossing','no') NOT IN ('no','') mapped_crossing,
       CASE WHEN e.tags->>'highway'=ANY(%s) AND NOT e.car_free_park_way OR e.tags->>'footway'='sidewalk' THEN e.geom
       ELSE coalesce(r.street,ST_GeomFromText('LINESTRING EMPTY',32632)) END street
      FROM ctx_edges e LEFT JOIN ctx_cover c USING(edge_id)
      LEFT JOIN LATERAL(SELECT ST_UnaryUnion(ST_Collect(ST_Intersection(e.geom,r.geom))) street
       FROM ctx_roads r WHERE e.level_key=r.level_key AND ST_Intersects(e.geom,r.geom)) r ON true""",
        (list(STREET_HIGHWAYS), list(STREET_HIGHWAYS)),
    )
    conn.execute("CREATE UNIQUE INDEX ON ctx_streets(edge_id)")
    conn.execute(
        "INSERT INTO catalogue.context_run(context_id,territory_id,network_hash,source_hash,definition,report) VALUES(%s,%s,%s,%s,%s,'{}')",
        (context_id, TERRITORY, network, source_hash, Jsonb(policy)),
    )
    raw = conn.execute(
        "SELECT e.edge_id,e.length_m,s.direct_street,(e.tags->>'highway'='pedestrian' OR e.car_free_park_way),"
        + ",".join(
            interval_sql(expr)
            for expr in ("c.green", "s.street", "c.covered", "c.urban")
        )
        + " FROM ctx_edges e JOIN ctx_streets s USING(edge_id) LEFT JOIN ctx_cover c USING(edge_id) ORDER BY e.edge_id"
    ).fetchall()
    conn.execute(
        """CREATE TEMP TABLE ctx_measured(edge_id bigint PRIMARY KEY,green_m float8,street_m float8,
        unknown_m float8,urban_m float8,green_intervals jsonb,street_intervals jsonb) ON COMMIT DROP"""
    )
    with conn.cursor() as cursor, cursor.copy("COPY ctx_measured FROM STDIN") as copy:
        for edge, length, direct, pedestrian, g, st, covered, urban in raw:
            green, street, unknown = partition(
                g,
                st,
                covered,
                direct_street=direct,
                pedestrian=bool(pedestrian),
            )
            metres = (
                lambda spans, length=length: math.fsum(b - a for a, b in spans) * length
            )
            copy.write_row(
                (
                    edge,
                    metres(green),
                    metres(street),
                    metres(unknown),
                    metres(merge_intervals(urban or [])),
                    Jsonb(green),
                    Jsonb(street),
                )
            )
    conn.execute(
        """INSERT INTO catalogue.edge_context
      SELECT %s,e.edge_id,e.segment_hash,e.length_m,m.green_m,m.street_m,m.unknown_m,m.urban_m,
       m.street_intervals,coalesce(s.direct_street,false),s.mapped_crossing,
       (SELECT ST_AsGeoJSON(ST_Transform(ST_Collect(ST_LineSubstring(e.geom,(v->>0)::float,(v->>1)::float)),4326))::jsonb
        FROM jsonb_array_elements(m.green_intervals) v),
       (SELECT ST_AsGeoJSON(ST_Transform(ST_Collect(ST_LineSubstring(e.geom,(v->>0)::float,(v->>1)::float)),4326))::jsonb
        FROM jsonb_array_elements(m.street_intervals) v)
      FROM ctx_edges e JOIN ctx_streets s USING(edge_id) JOIN ctx_measured m USING(edge_id)""",
        (context_id,),
    )
    if conn.execute(
        "SELECT count(*) FROM catalogue.edge_context WHERE context_id=%s AND green_m+street_m+unknown_m>length_m+0.000001",
        (context_id,),
    ).fetchone()[0]:
        raise ValueError("Context classes overlap along the source line")
    sums = conn.execute(
        """SELECT count(*),sum(length_m::numeric),sum(green_m::numeric),sum(street_m::numeric),sum(unknown_m::numeric)
      FROM catalogue.edge_context WHERE context_id=%s""",
        (context_id,),
    ).fetchone()
    body = {
        "network_hash": network,
        "source_hash": source_hash,
        "definition": policy,
        "segments": sums[0],
        "network_km": float(sums[1] / 1000),
        "green_km_lower": float(sums[2] / 1000),
        "street_km": float(sums[3] / 1000),
        "unknown_context_km": float(sums[4] / 1000),
        "note": "Green and street unions are measured separately from paving. Corridors are conservative context, not a traffic or safety guarantee.",
    }
    conn.execute(
        "UPDATE catalogue.context_run SET report=%s WHERE context_id=%s",
        (Jsonb(body), context_id),
    )
    conn.execute(
        """UPDATE catalogue.route_assessment a SET review_status='withdrawn'
      FROM catalogue.route_version v WHERE a.route_id=v.route_id AND a.version=v.version
      AND a.character_id='family_1h' AND a.is_current AND a.review_status='approved'
      AND v.facts->>'context_id' IS DISTINCT FROM %s""",
        (context_id,),
    )
    conn.execute(
        """UPDATE catalogue.route_version v SET status='needs_review' WHERE status='approved'
      AND NOT EXISTS(SELECT 1 FROM catalogue.route_assessment a WHERE a.route_id=v.route_id AND a.version=v.version
       AND a.is_current AND a.review_status='approved' AND a.result='compatible')"""
    )
    return {"context_id": context_id, **body}


def aggregate(parts: list[dict], *, context_id: str) -> dict:
    """Walked-length bounds, counting retraced access twice and crossings separately."""
    total = math.fsum(p["length_m"] for p in parts)
    if total <= 0 or any(p.get("missing") for p in parts):
        return {
            **dict.fromkeys(QUALITY_FIELDS),
            "context_id": context_id,
            "land_context_unknown_m": total,
        }
    green = math.fsum(p["green_m"] for p in parts)
    street = math.fsum(p["street_m"] for p in parts)
    unknown = math.fsum(p["unknown_m"] for p in parts)
    spans = []
    offset = 0.0
    uncertain = unknown > 0.01
    for p in parts:
        length = p["length_m"]
        for lo, hi in p["street_intervals"]:
            if not p["forward"]:
                lo, hi = 1 - hi, 1 - lo
            if hi > lo:
                spans.append(
                    [
                        offset + lo * length,
                        offset + hi * length,
                        p["mapped_crossing"]
                        and p.get("crossing_verified") is not False,
                        p["direct_street"] or p.get("crossing_verified") is False,
                        p.get("crossing_verified") is True,
                    ]
                )
        offset += length
    spans.sort()
    merged = []
    for lo, hi, cross, direct, verified in spans:
        if (cross or verified) and not direct:
            continue
        if merged and lo <= merged[-1][1] + 0.01:
            merged[-1][1] = max(hi, merged[-1][1])
            merged[-1][2] |= direct
        else:
            merged.append([lo, hi, direct])
    access = True
    for lo, hi, direct in merged:
        if lo > 0.01 and hi < total - 0.01:
            if direct:
                access = False
                break
            uncertain = True
    if access and uncertain:
        access = None
    return {
        "nature_share_lower": green / total,
        "street_share_upper": min(1, (street + unknown) / total),
        "street_length_upper_m": street + unknown,
        "street_access_only": access,
        "context_id": context_id,
        "land_context_unknown_m": unknown,
    }


def measure_route(
    conn, sequence: list[tuple[int, bool]], segments: list[dict], registry: dict
) -> tuple[dict, dict]:
    if definition(registry) is None:
        return {}, {}
    if (
        conn.execute(
            "SELECT to_regclass('pg_temp.catalogue_context_current')"
        ).fetchone()[0]
        is None
    ):
        info = current(conn, registry)
        conn.execute(
            "CREATE TEMP TABLE catalogue_context_current(context_id text) ON COMMIT DROP"
        )
        conn.execute(
            "INSERT INTO catalogue_context_current VALUES(%s)",
            (info.get("context_id"),),
        )
    context_id = conn.execute(
        "SELECT context_id FROM pg_temp.catalogue_context_current"
    ).fetchone()[0]
    if not context_id:
        return {**dict.fromkeys(QUALITY_FIELDS), "context_id": None}, {}
    rows = conn.execute(
        """SELECT edge_id,segment_hash,length_m,green_m,street_m,unknown_m,
       street_intervals,direct_street,mapped_crossing,green_geometry,street_geometry
       FROM catalogue.edge_context WHERE context_id=%s AND edge_id=ANY(%s::bigint[])""",
        (context_id, list({e for e, _ in sequence})),
    ).fetchall()
    by_id = {
        r[0]: dict(
            zip(
                (
                    "edge_id",
                    "segment_hash",
                    "length_m",
                    "green_m",
                    "street_m",
                    "unknown_m",
                    "street_intervals",
                    "direct_street",
                    "mapped_crossing",
                    "green_geometry",
                    "street_geometry",
                ),
                r,
                strict=True,
            )
        )
        for r in rows
    }
    missing_ids = [
        edge
        for (edge, _), segment in zip(sequence, segments, strict=True)
        if edge not in by_id or by_id[edge]["segment_hash"] != segment["segment_hash"]
    ]
    raw_lengths = (
        dict(
            conn.execute(
                "SELECT edge_id,length_m FROM source_map.edge WHERE edge_id=ANY(%s::bigint[])",
                (missing_ids,),
            ).fetchall()
        )
        if missing_ids
        else {}
    )
    parts = []
    for (edge, forward), segment in zip(sequence, segments, strict=True):
        item = by_id.get(edge)
        if not item or item["segment_hash"] != segment["segment_hash"]:
            parts.append({"length_m": raw_lengths.get(edge, 0), "missing": True})
            continue
        part = {
            **item,
            "forward": forward,
            "crossing_verified": (segment["snapshot"].get("evidence") or {}).get(
                "street_crossing_verified"
            ),
        }
        parts.append(part)
        segment["snapshot"]["countryside"] = {
            k: part[k]
            for k in (
                "green_m",
                "street_m",
                "unknown_m",
                "length_m",
                "green_geometry",
                "street_geometry",
            )
        }
    facts = aggregate(parts, context_id=context_id)
    evidence = {
        "source": "versioned land-cover unions and street corridors",
        "context_id": context_id,
        "segment_ids": [s["segment_hash"] for s in segments],
        "intervals": [[0, sum(p["length_m"] for p in parts)]],
        "unknown_m": facts.get("land_context_unknown_m"),
    }
    detailed = {field: dict(evidence) for field in QUALITY_FIELDS}
    street_ids = []
    street_intervals = []
    nature_ids = []
    nature_intervals = []
    offset = 0.0
    for part, segment in zip(parts, segments, strict=True):
        length = part["length_m"]
        if part.get("green_m", 0) < length:
            nature_ids.append(segment["segment_hash"])
            nature_intervals.append([offset, offset + length])
        if (
            part.get("street_m", 0) > 0
            or part.get("unknown_m", 0) > 0
            or part.get("missing")
        ):
            street_ids.append(segment["segment_hash"])
            for lo, hi in part.get("street_intervals", []):
                if not part.get("forward", True):
                    lo, hi = 1 - hi, 1 - lo
                street_intervals.append([offset + lo * length, offset + hi * length])
            if part.get("unknown_m", 0) > 0:
                street_intervals.append([offset, offset + length])
        offset += length
    detailed["nature_share_lower"].update(
        segment_ids=nature_ids, intervals=nature_intervals
    )
    for field in ("street_share_upper", "street_length_upper_m", "street_access_only"):
        detailed[field].update(segment_ids=street_ids, intervals=street_intervals)
    return facts, detailed
