"""Build the noded network: staging.osm_way -> source_map.vertex + source_map.edge.

Split logic is topology/split.py (pure, tested); this module is the plumbing
around it — read ways, count vertex usage, split, assign vertex ids, COPY, and
write connected components with pgr_connectedComponents so "can a route exist
between here and there" becomes a property comparison.

A run REPLACES the network (TRUNCATE + rebuild): edges are derived data with
deterministic provenance (way_id, piece_index), and the lesson from
backend/scripts/build_trailheads.py stands — derived data merged over a changed
base accumulates rows the current derivation never produced.

Run from pipeline/ (staging loaded):
    uv run python -m topology.build_network
"""

from __future__ import annotations

import json
import time
import uuid

import numpy as np
import shapely
from pyproj import Geod
from shapely import wkb as shapely_wkb

from core import connect, finish_run, start_run
from topology.split import Coord, split_at_junctions, vertex_usage

GEOD = Geod(ellps="WGS84")

COMPONENTS = """
UPDATE source_map.vertex v
SET component_id = c.component
FROM pgr_connectedComponents(
    'SELECT edge_id AS id, source, target, length_m AS cost FROM source_map.edge'
) c
WHERE v.vertex_id = c.node
"""


def refresh_topology(conn) -> None:
    """Components first, then vertex_degree: the view copies component_id, so
    the other order leaves it one network behind. Run after anything that
    changes edges (a build, a repair)."""
    conn.execute(COMPONENTS)
    # Every QA detector reads vertex_degree; a stale one measures a network
    # that no longer exists.
    conn.execute("REFRESH MATERIALIZED VIEW source_map.vertex_degree")


def _ewkb4326(geoms: np.ndarray) -> list[str]:
    """EWKB hex with SRID 4326, encoded in one call; byte-identical to
    `load.osm.ewkb4326` on each geometry's WKB."""
    return shapely.to_wkb(
        shapely.set_srid(geoms, 4326), hex=True, include_srid=True
    ).tolist()


def ewkb4326_lines(pieces: list[list[Coord]]) -> list[str]:
    if not pieces:
        return []
    lengths = np.fromiter((len(p) for p in pieces), dtype=np.int64, count=len(pieces))
    coords = np.array([c for p in pieces for c in p], dtype=np.float64)
    return _ewkb4326(
        shapely.linestrings(coords, indices=np.repeat(np.arange(len(pieces)), lengths))
    )


def ewkb4326_points(coords: list[Coord]) -> list[str]:
    if not coords:
        return []
    return _ewkb4326(shapely.points(np.array(coords, dtype=np.float64)))


def line_length_m(coords: list[Coord]) -> float:
    lons = [c[0] for c in coords]
    lats = [c[1] for c in coords]
    return GEOD.line_length(lons, lats)


def main() -> None:
    run_id = f"topology-{uuid.uuid4().hex[:8]}"
    started = time.monotonic()

    with connect() as conn:
        start_run(conn, run_id, "topology", {"builder": "build_network"})
        rows = conn.execute("""SELECT way_id, ST_AsBinary(geom), tags, routable_foot,
                      routable_bike, regions
               FROM staging.osm_way
               WHERE routable_foot OR routable_bike""").fetchall()
        print(f"ways in: {len(rows):,}")

        ways: list[dict] = []
        for way_id, geom_wkb, tags, foot, bike, regions in rows:
            line = shapely_wkb.loads(bytes(geom_wkb))
            ways.append(
                {
                    "way_id": way_id,
                    "coords": [(x, y) for x, y in line.coords],  # (lon, lat)
                    "tags": tags,
                    "foot": foot,
                    "bike": bike,
                    "regions": regions,
                }
            )

        usage = vertex_usage(w["coords"] for w in ways)
        junctions = {c for c, n in usage.items() if n >= 2}
        print(
            f"vertices: {len(usage):,} distinct, {len(junctions):,} junctions "
            f"({time.monotonic() - started:.0f}s)"
        )

        vertex_ids: dict[Coord, int] = {}
        edges: list[dict] = []
        pieces: list[list[Coord]] = []
        for way in ways:
            for piece_index, piece in enumerate(
                split_at_junctions(way["coords"], junctions)
            ):
                for endpoint in (piece[0], piece[-1]):
                    vertex_ids.setdefault(endpoint, len(vertex_ids) + 1)
                edges.append(
                    {
                        "way_id": way["way_id"],
                        "piece_index": piece_index,
                        "source": vertex_ids[piece[0]],
                        "target": vertex_ids[piece[-1]],
                        "length_m": line_length_m(piece),
                        "tags": json.dumps(way["tags"]),
                        "foot": way["foot"],
                        "bike": way["bike"],
                        "regions": way["regions"],
                    }
                )
                pieces.append(piece)
        for e, geom in zip(edges, ewkb4326_lines(pieces)):
            e["geom"] = geom
        print(f"edges: {len(edges):,}, vertices used: {len(vertex_ids):,}")

        # Replace, not merge: see module docstring. source_map.edge_route is in the
        # list because it holds edge_ids from the network being replaced —
        # PostgreSQL would refuse the TRUNCATE otherwise, which is the right
        # answer: a route link that survives a rebuild points at edges that no
        # longer exist. Clearing it makes the gap visible; re-run curate.routes.
        # source_map.drive_min holds vertex ids too, with no FK to refuse for
        # it: RESTART IDENTITY would hand its ids to different vertices.
        (drives,) = conn.execute("SELECT count(*) FROM source_map.drive_min").fetchone()
        conn.execute(
            "TRUNCATE catalogue.route_edge, catalogue.route, source_map.edge_route,"
            " source_map.place, source_map.drive_min, source_map.edge,"
            " source_map.vertex RESTART IDENTITY"
        )
        if drives:
            print(
                f"cleared {drives:,} drive times — they named the old network's "
                "vertices. Re-run `python -m curate.drive`."
            )
        with conn.cursor() as cur:
            with cur.copy("COPY source_map.vertex (geom, run_id) FROM STDIN") as copy:
                # insertion order == id order
                for geom in ewkb4326_points(list(vertex_ids)):
                    copy.write_row((geom, run_id))
            with cur.copy(
                "COPY source_map.edge (way_id, piece_index, source, target, geom,"
                " length_m, tags, routable_foot, routable_bike, regions, run_id)"
                " FROM STDIN"
            ) as copy:
                for e in edges:
                    copy.write_row(
                        (
                            e["way_id"],
                            e["piece_index"],
                            e["source"],
                            e["target"],
                            e["geom"],
                            e["length_m"],
                            e["tags"],
                            e["foot"],
                            e["bike"],
                            e["regions"],
                            run_id,
                        )
                    )

        print("computing connected components...")
        refresh_topology(conn)
        comp = conn.execute("""SELECT count(DISTINCT component_id) AS components,
                      (SELECT count(*) FROM source_map.vertex v2
                       WHERE v2.component_id = (
                           SELECT component_id FROM source_map.vertex
                           GROUP BY component_id ORDER BY count(*) DESC LIMIT 1
                       ))::float / count(*) AS largest_share
               FROM source_map.vertex""").fetchone()
        counts = {
            "edges": len(edges),
            "vertices": len(vertex_ids),
            "components": comp[0],
            "largest_component_share": round(comp[1], 4),
        }
        finish_run(conn, run_id, counts)
        print(
            f"components: {comp[0]:,}; largest holds {comp[1]:.1%} of vertices "
            f"(old graph baseline: 171 components / 98.1%)"
        )
        print(f"done in {time.monotonic() - started:.0f}s (run {run_id})")


if __name__ == "__main__":
    main()
