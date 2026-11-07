"""Isolated territorial network preparation and measured reporting."""

from __future__ import annotations

import json
import os
import sys
import uuid
from pathlib import Path
from unittest.mock import patch

import geopandas as gpd
from psycopg.types.json import Jsonb
from shapely import force_2d, from_wkb, is_valid_reason, make_valid
from shapely.geometry import mapping
from vaivia_routes.catalogue import content_hash

from catalogue.config import connect, database_url

TERRITORY = "parco_dei_colli"


def migrate() -> None:
    from migrate import MIGRATIONS, chain_views, drop_views_statement

    texts = [p.read_text(encoding="utf-8") for p in sorted(MIGRATIONS.glob("*.sql"))]
    with connect() as conn:
        statement = drop_views_statement(chain_views(texts))
        if statement:
            conn.execute(statement)
        for text in texts:
            conn.execute(text)


def load_layers(sources: list[dict], registry: dict, starts: dict) -> None:
    run = "parco-load-" + uuid.uuid4().hex[:12]
    with connect() as conn:
        previous = conn.execute(
            "SELECT sources FROM catalogue.territory WHERE territory_id=%s",
            (TERRITORY,),
        ).fetchone()
        if previous:
            old = {v["id"]: v["sha256"] for v in previous[0]}
            if any(
                old.get(v["id"]) != v["sha256"]
                for v in sources
                if v["kind"] in ("boundary", "dtm")
            ):
                conn.execute(
                    "UPDATE catalogue.route_version v SET status='withdrawn' FROM catalogue.validated_route r WHERE r.route_id=v.route_id AND r.territory_id=%s AND v.status='approved'",
                    (TERRITORY,),
                )
        conn.execute(
            "INSERT INTO provenance.build_run(run_id,stage) VALUES(%s,'catalogue_layers')",
            (run,),
        )
        conn.execute(
            """INSERT INTO catalogue.territory(territory_id,name,run_id,registry,starts,sources)
          VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT(territory_id) DO UPDATE
          SET registry=excluded.registry,starts=excluded.starts,sources=excluded.sources,
          network_review=NULL,run_id=excluded.run_id""",
            (
                TERRITORY,
                "Parco dei Colli di Bergamo",
                run,
                Jsonb(registry),
                Jsonb(starts),
                Jsonb(sources),
            ),
        )
        conn.execute(
            "DELETE FROM staging.catalogue_layer WHERE territory_id=%s", (TERRITORY,)
        )
        for source in sources:
            if source["kind"] in ("pbf", "dtm", "dem_comparison", "gtfs"):
                continue
            frame = gpd.read_file(source["resolved_path"])
            if frame.crs is None:
                raise ValueError(f"source CRS is missing: {source['id']}")
            frame = frame.to_crs(4326)
            # Source Z values are retained in pinned files; all network heights
            # come from the selected terrain model, not mixed 2D/3D layers.
            frame.geometry = frame.geometry.map(force_2d)
            if source["kind"] in ("boundary", "comparison_boundary") and (
                len(frame) != 1
                or frame.geometry.iloc[0].geom_type not in ("Polygon", "MultiPolygon")
            ):
                raise ValueError(
                    "boundary input must contain exactly the selected park polygon"
                )
            for idx, row in frame.iterrows():
                geom = row.geometry
                if geom is None or geom.is_empty:
                    raise ValueError(f"empty geometry: {source['id']}:{idx}")
                if not geom.is_valid:
                    before = json.dumps(mapping(geom))
                    reason = is_valid_reason(geom)
                    repaired = make_valid(geom)
                    if (
                        repaired.is_empty
                        or not repaired.is_valid
                        or repaired.geom_type not in ("Polygon", "MultiPolygon")
                    ):
                        raise ValueError(
                            f"unresolved geometry: {source['id']}:{idx}: {reason}"
                        )
                    after = json.dumps(mapping(repaired))
                    note = json.dumps(
                        {
                            "source_id": source["id"],
                            "feature": str(idx),
                            "reason": reason,
                        }
                    )
                    conn.execute(
                        "INSERT INTO qa.finding(run_id,rule,geom,note) VALUES(%s,'source_polygon_invalid',ST_SetSRID(ST_GeomFromGeoJSON(%s),4326),%s)",
                        (run, before, note),
                    )
                    conn.execute(
                        "INSERT INTO qa.fix(run_id,rule,target,geom_before,geom_after,note) VALUES(%s,'source_polygon_make_valid',%s,ST_SetSRID(ST_GeomFromGeoJSON(%s),4326),ST_SetSRID(ST_GeomFromGeoJSON(%s),4326),%s)",
                        (run, f"{source['id']}:{idx}", before, after, note),
                    )
                    geom = repaired
                properties = json.loads(row.drop(labels=frame.geometry.name).to_json())
                conn.execute(
                    """INSERT INTO staging.catalogue_layer VALUES
                (%s,%s,%s,%s,ST_SetSRID(ST_GeomFromGeoJSON(%s),4326),%s,%s)""",
                    (
                        TERRITORY,
                        source["id"],
                        str(idx),
                        source["kind"],
                        json.dumps(mapping(geom)),
                        Jsonb(properties),
                        run,
                    ),
                )
            if source["kind"] in ("boundary", "comparison_boundary"):
                column = "geom" if source["kind"] == "boundary" else "comparison_geom"
                conn.execute(
                    f"""UPDATE catalogue.territory SET {column}=(SELECT
                 ST_Multi(geom) FROM staging.catalogue_layer WHERE territory_id=%s AND source_id=%s),buffer_m=%s
                 WHERE territory_id=%s""",
                    (
                        TERRITORY,
                        source["id"],
                        registry["defaults"]["buffer_m"],
                        TERRITORY,
                    ),
                )

        conn.execute(
            "UPDATE provenance.build_run SET finished_at=now() WHERE run_id=%s", (run,)
        )


def prepare(sources: list[dict], registry: dict, starts: dict) -> dict:
    """Reuse pipeline modules, redirecting only THIS process to the isolated store."""
    database_url()  # Never let a missing explicit URL fall back to root .env.
    migrate()
    load_layers(sources, registry, starts)
    from catalogue.store import withdraw_config_changes

    with connect() as conn:
        withdraw_config_changes(conn, registry)
    from core import REGIONS
    from load import osm

    with connect() as conn:
        boundary = conn.execute(
            "SELECT"
            " ST_AsBinary(ST_Transform(ST_Buffer(ST_Transform(geom,32632),buffer_m),4326))"
            " FROM catalogue.territory WHERE territory_id=%s",
            (TERRITORY,),
        ).fetchone()[0]
    bounds = from_wkb(bytes(boundary)).bounds
    region = {"Parco dei Colli": (bounds[1], bounds[0], bounds[3], bounds[2])}
    pbf = next(s for s in sources if s["kind"] == "pbf")
    with (
        patch.dict(os.environ, {"PIPELINE_DATABASE_URL": database_url()}),
        patch.dict(REGIONS, region, clear=True),
    ):
        # Additional types stay pipeline-only; every raw tag survives ingestion.
        from load import poi_types

        extras = [
            ("amenity", v, v)
            for v in ("restaurant", "cafe", "drinking_water", "toilets", "bench")
        ]
        extras += [
            ("leisure", "playground", "playground"),
            ("highway", "bus_stop", "bus_stop"),
            ("public_transport", "platform", "platform"),
            ("entrance", "yes", "entrance"),
            ("entrance", "main", "entrance"),
            ("entrance", "service", "entrance"),
        ]
        extras += [
            ("barrier", v, "barrier")
            for v in (
                "gate",
                "lift_gate",
                "bollard",
                "cycle_barrier",
                "stile",
                "kissing_gate",
                "fence",
                "block",
                "chain",
            )
        ]
        with patch.object(poi_types, "POI_TAG_MAP", [*poi_types.POI_TAG_MAP, *extras]):
            collector = osm.stream(pbf["resolved_path"])
            osm.prune_relations(collector)
            osm_run = "parco-osm-" + uuid.uuid4().hex[:12]
            osm.load(collector, osm_run)
            from catalogue.store import withdraw_network_changes

            with connect() as conn:
                withdraw_network_changes(conn)
            with connect() as conn:
                conn.execute(
                    "UPDATE provenance.build_run SET parameters=parameters || %s WHERE run_id=%s",
                    (
                        Jsonb({"parco_inputs": staging_fingerprint(sources, registry)}),
                        osm_run,
                    ),
                )
    return finish_network(sources, registry)


def finish_network(sources: list[dict], registry: dict) -> dict:
    """Resume derived network work after a pinned OSM staging load."""
    dtm = next(s for s in sources if s["kind"] == "dtm")
    with patch.dict(os.environ, {"PIPELINE_DATABASE_URL": database_url()}):
        from load.gtfs import main as load_gtfs

        for source in sources:
            if source["kind"] == "gtfs":
                with patch.object(
                    sys,
                    "argv",
                    [
                        "load.gtfs",
                        "--zip",
                        source["resolved_path"],
                        "--feed",
                        source["id"],
                    ],
                ):
                    load_gtfs()
        with connect() as conn:
            conn.execute(
                """WITH boundary AS MATERIALIZED (
                SELECT ST_Transform(ST_Buffer(ST_Transform(geom,32632),buffer_m),4326) AS geom
                FROM catalogue.territory WHERE territory_id=%s)
                DELETE FROM staging.osm_way w USING boundary b WHERE NOT ST_Intersects(w.geom,b.geom)""",
                (TERRITORY,),
            )
        build_topology()
        from curate.routes import main as join_routes

        with patch.object(sys, "argv", ["curate.routes"]):
            join_routes()
        # Read native raster CRS. The legacy loader stamps 4326 and is unsuitable for regional DTM.
        with connect() as conn:
            conn.execute("SET postgis.gdal_enabled_drivers='GTiff'")
            conn.execute("DELETE FROM staging.dem")
            data = Path(dtm["resolved_path"]).read_bytes()
            conn.execute(
                "INSERT INTO staging.dem(source,rast,run_id) SELECT"
                " %s,ST_Tile(ST_FromGDALRaster(%s),256,256),%s",
                (dtm["id"], data, "parco-dtm"),
            )
            srids = conn.execute(
                "SELECT DISTINCT ST_SRID(rast) FROM staging.dem"
            ).fetchall()
            if not srids or any(srid <= 0 for (srid,) in srids):
                raise ValueError("DTM has no valid native CRS")
        annotate(registry)
    return report()


def annotate(registry: dict) -> None:
    """Densify for sampling only; preserve the original geometry used for IDs."""
    with connect() as conn:
        conn.execute("SET postgis.gdal_enabled_drivers='GTiff'")
        conn.execute(
            "DELETE FROM catalogue.edge_annotation WHERE territory_id=%s", (TERRITORY,)
        )
        print(
            "Reading dense network coordinates and the native terrain crop", flush=True
        )
        rows = conn.execute(
            """SELECT e.edge_id,e.way_id,ST_AsGeoJSON(e.geom),e.tags,e.length_m,
          array_agg(ST_X(p.geom) ORDER BY p.path),array_agg(ST_Y(p.geom) ORDER BY p.path)
          FROM source_map.edge e CROSS JOIN LATERAL ST_DumpPoints(
          ST_Transform(ST_Segmentize(ST_Transform(e.geom,32632),5),4326))p
          GROUP BY e.edge_id,e.way_id,e.geom,e.tags,e.length_m ORDER BY e.edge_id"""
        ).fetchall()
        source_list = conn.execute(
            "SELECT sources FROM catalogue.territory WHERE territory_id=%s",
            (TERRITORY,),
        ).fetchone()[0]
        from catalogue.config import DATA
        from catalogue.terrain import TerrainSampler

        source = next(v for v in source_list if v["kind"] == "dtm")
        sampler = TerrainSampler(DATA / source["path"].replace("\\", "/"))
        conn.execute(
            """CREATE TEMP TABLE catalogue_metric_layer ON COMMIT DROP AS
          SELECT source_id,feature_id,kind,properties,ST_Transform(geom,32632) AS geom,
          split_part(coalesce(properties->>'class',properties->>'CODICE',properties->>'COD_DUSAF',properties->>'DESCR',''),' - ',1) AS code
          FROM staging.catalogue_layer WHERE territory_id=%s AND kind IN ('forest','landcover','official_trail')""",
            (TERRITORY,),
        )
        conn.execute("CREATE INDEX ON catalogue_metric_layer USING gist(geom)")
        conn.execute(
            "ALTER TABLE catalogue_metric_layer ADD COLUMN trail_buffer geometry"
        )
        conn.execute(
            "UPDATE catalogue_metric_layer SET trail_buffer=ST_Buffer(geom,10) WHERE kind='official_trail' AND ST_Dimension(geom)=1"
        )
        conn.execute("ANALYZE catalogue_metric_layer")
        from pyproj import Geod

        from curate.profile import ascent_descent

        conn.execute(
            "CREATE TEMP TABLE catalogue_metric_edge ON COMMIT DROP AS SELECT edge_id,ST_Transform(geom,32632) AS geom FROM source_map.edge"
        )
        conn.execute("CREATE INDEX ON catalogue_metric_edge USING gist(geom)")
        conn.execute("ANALYZE catalogue_metric_edge")
        print("Measuring land cover in one spatial join", flush=True)
        land_rows = conn.execute("""WITH clipped AS (
          SELECT e.edge_id,l.kind,l.code,ST_Intersection(e.geom,l.geom) geom
          FROM catalogue_metric_edge e JOIN catalogue_metric_layer l ON ST_Intersects(e.geom,l.geom)
          WHERE l.kind IN ('landcover','forest')
        ), shares AS (
          SELECT edge_id,ST_Length(ST_UnaryUnion(ST_Collect(geom) FILTER(WHERE kind='forest' OR code LIKE '31%'))) forest,
          ST_Length(ST_UnaryUnion(ST_Collect(geom) FILTER(WHERE code LIKE '231%' OR code LIKE '321%'))) meadow,
          ST_Length(ST_UnaryUnion(ST_Collect(geom))) covered FROM clipped GROUP BY edge_id
        ) SELECT e.edge_id,coalesce(forest,0)/ST_Length(e.geom),coalesce(meadow,0)/ST_Length(e.geom),coalesce(covered,0)/ST_Length(e.geom)
        FROM catalogue_metric_edge e LEFT JOIN shares USING(edge_id)""").fetchall()
        landscapes = {
            eid: (forest, meadow, known) for eid, forest, meadow, known in land_rows
        }
        print("Matching official trail numbers in one spatial join", flush=True)
        official_rows = conn.execute(
            """SELECT e.edge_id,l.source_id,l.feature_id,l.properties,
          ST_Length(ST_Intersection(e.geom,l.trail_buffer))/ST_Length(e.geom)
          FROM catalogue_metric_edge e JOIN catalogue_metric_layer l ON ST_DWithin(e.geom,l.geom,10)
          WHERE l.kind='official_trail' AND ST_Dimension(l.geom)=1 AND l.properties ? 'ID_PERC'"""
        ).fetchall()
        officials = {}
        for eid, src, fid, props, agreement in official_rows:
            if agreement >= 0.8:
                officials.setdefault(eid, []).append(
                    {
                        "id": f"{src}:{fid}",
                        "ref": props.get("NUM_ATT") or props.get("ID_PERC"),
                        "name": props.get("DENOMI"),
                        "match_fraction": agreement,
                    }
                )
        geod = Geod(ellps="WGS84")
        with (
            conn.cursor() as cur,
            cur.copy(
                "COPY catalogue.edge_annotation (territory_id,edge_id,segment_hash,metrics,samples) FROM STDIN"
            ) as copy,
        ):
            for index, (eid, way, geo, tags, length, xs, ys) in enumerate(rows):
                zs = sampler.sample(xs, ys)
                if index % 500 == 0:
                    print(f"Enriching {index}/{len(rows)} edges", flush=True)
                climb = ascent_descent(zs)
                distances = [0.0]
                samples = []
                for i in range(1, len(xs)):
                    metres = geod.inv(xs[i - 1], ys[i - 1], xs[i], ys[i])[2]
                    distances.append(distances[-1] + metres)
                    gradient = (
                        None
                        if zs[i] is None or zs[i - 1] is None or metres == 0
                        else (zs[i] - zs[i - 1]) / metres
                    )
                    samples.append(
                        {
                            "length_m": metres,
                            "gradient": gradient,
                            "surface": tags.get("surface"),
                        }
                    )
                rolling = []
                if climb:
                    for i in range(len(zs)):
                        j = i + 1
                        while j < len(zs) and distances[j] - distances[i] < 20:
                            j += 1
                        if j < len(zs):
                            rolling.append(
                                abs(zs[j] - zs[i]) / (distances[j] - distances[i])
                            )
                fingerprint = content_hash(
                    {"way": way, "geometry": json.loads(geo), "tags": tags}
                )
                metrics = {
                    "ascent_m": climb[0] if climb else None,
                    "descent_m": climb[1] if climb else None,
                    "profile_complete": climb is not None,
                    "rolling_20m_gradient_max": max(rolling) if rolling else None,
                    "forest_share": 0.0,
                    "meadow_share": 0.0,
                    "landcover_known": False,
                }
                landscape = landscapes[eid]
                metrics.update(
                    forest_share=landscape[0],
                    meadow_share=landscape[1],
                    landcover_known=landscape[2] > 0.99,
                )
                metrics["official_trails"] = officials.get(eid, [])
                copy.write_row(
                    (
                        TERRITORY,
                        eid,
                        fingerprint,
                        Jsonb(metrics),
                        Jsonb(
                            {
                                "distance_m": distances,
                                "elevation_m": zs,
                                "bike_samples": samples,
                                "coordinates": list(zip(xs, ys)),
                            }
                        ),
                    ),
                )
        fingerprint = content_hash(
            sorted(
                r[0]
                for r in conn.execute(
                    "SELECT segment_hash || metrics::text || samples::text FROM catalogue.edge_annotation WHERE territory_id=%s",
                    (TERRITORY,),
                ).fetchall()
            )
        )
        conn.execute(
            "UPDATE catalogue.territory SET network_hash=%s,network_review=NULL WHERE"
            " territory_id=%s",
            (fingerprint, TERRITORY),
        )


def report() -> dict:
    from catalogue.reporting import measure

    return measure()


def build_topology() -> None:
    from topology import build_network
    from topology.split import vertex_usage

    with connect() as conn:
        anchors = conn.execute(
            "SELECT ST_X(geom),ST_Y(geom) FROM staging.osm_poi WHERE ST_GeometryType(geom)='ST_Point'"
        ).fetchall()

    def usage(ways):
        counts = vertex_usage(ways)
        # Only exact existing OSM coordinates split a way. A nearby point
        # cannot make a junction or an unmeasured off-network approach.
        counts.update({(x, y): 2 for x, y in anchors})
        return counts

    with (
        patch.object(build_network, "vertex_usage", usage),
        patch.object(sys, "argv", ["build_network"]),
    ):
        build_network.main()


def staging_fingerprint(sources: list[dict], registry: dict) -> str:
    return content_hash(
        {
            "sources": {
                s["id"]: s["sha256"]
                for s in sources
                if s["kind"] in ("pbf", "boundary")
            },
            "buffer_m": registry["defaults"]["buffer_m"],
        }
    )


def resume(sources: list[dict], registry: dict, starts: dict) -> dict:
    migrate()
    with connect() as conn:
        runs = conn.execute("SELECT DISTINCT run_id FROM staging.osm_way").fetchall()
        if len(runs) != 1:
            raise ValueError("no complete single-source OSM staging load to resume")
        row = conn.execute(
            "SELECT parameters,finished_at FROM provenance.build_run WHERE run_id=%s",
            (runs[0][0],),
        ).fetchone()
        if (
            not row
            or not row[1]
            or row[0].get("parco_inputs") != staging_fingerprint(sources, registry)
        ):
            raise ValueError("staged OSM inputs changed; run --prepare-network")
        current = conn.execute(
            "SELECT sources FROM catalogue.territory WHERE territory_id=%s",
            (TERRITORY,),
        ).fetchone()[0]
        if {s["id"]: s["sha256"] for s in current} != {
            s["id"]: s["sha256"] for s in sources
        }:
            raise ValueError("source layers changed; run --prepare-network")
        conn.execute(
            "UPDATE catalogue.territory SET registry=%s,starts=%s WHERE territory_id=%s",
            (Jsonb(registry), Jsonb(starts), TERRITORY),
        )
    return finish_network(sources, registry)
