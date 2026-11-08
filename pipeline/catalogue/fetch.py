"""Fetch licence-cleared territorial vector inputs and pin existing OSM/DEM caches.

The 3 GB regional IMG download is not fetched implicitly. --cache-dir supplies
existing reproducible PBF/GLO-30 files; elevation fallback is explicitly recorded.
A native regional GeoTIFF can replace the fallback by pinning it in sources.yaml.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import urllib.parse
import urllib.request
import uuid
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from pathlib import Path

import geopandas as gpd
import yaml
from shapely.geometry import LineString, mapping
from shapely.ops import polygonize, unary_union

from catalogue.config import DATA, read_yaml


def fetch_json(url: str, params: dict | None = None) -> dict:
    if params:
        url += "?" + urllib.parse.urlencode(params)
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": "VaiVia-catalogue/0.1 (offline catalogue source preparation)"
        },
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        payload = json.load(response)
    if isinstance(payload, dict) and payload.get("error"):
        raise ValueError(str(payload["error"]))
    return payload


def arcgis_features(
    url: str, where: str = "1=1", bounds: tuple | None = None
) -> list[dict]:
    params = {"where": where, "f": "json", "returnIdsOnly": "true"}
    if bounds:
        params.update(
            geometry=",".join(str(x) for x in bounds),
            geometryType="esriGeometryEnvelope",
            inSR=4326,
            spatialRel="esriSpatialRelIntersects",
        )
    identifiers = fetch_json(url + "/query", params).get("objectIds") or []
    result = []
    for offset in range(0, len(identifiers), 200):
        page = fetch_json(
            url + "/query",
            {
                "objectIds": ",".join(
                    str(x) for x in identifiers[offset : offset + 200]
                ),
                "outFields": "*",
                "returnGeometry": "true",
                "outSR": 4326,
                "f": "geojson",
            },
        )
        result += page.get("features", [])
    if len(result) != len(identifiers):
        raise ValueError("source pagination incomplete")
    return result


def osm_boundary(relation: int) -> dict:
    request = urllib.request.Request(
        f"https://api.openstreetmap.org/api/0.6/relation/{relation}/full",
        headers={"User-Agent": "VaiVia-catalogue/0.1"},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        tree = ET.fromstring(response.read())
    nodes = {
        n.attrib["id"]: (float(n.attrib["lon"]), float(n.attrib["lat"]))
        for n in tree.findall("node")
    }
    ways = {
        w.attrib["id"]: [nodes[n.attrib["ref"]] for n in w.findall("nd")]
        for w in tree.findall("way")
    }
    outer = []
    inner = []
    rel = next(r for r in tree.findall("relation") if r.attrib["id"] == str(relation))
    for member in rel.findall("member"):
        if member.attrib["type"] != "way":
            raise ValueError("nested boundary members need explicit resolution")
        (inner if member.attrib.get("role") == "inner" else outer).append(
            LineString(ways[member.attrib["ref"]])
        )
    geom = unary_union(list(polygonize(outer)))
    if inner:
        geom = geom.difference(unary_union(list(polygonize(inner))))
    if geom.is_empty or not geom.is_valid:
        raise ValueError("OSM boundary assembly failed")
    return {
        "type": "Feature",
        "properties": {"osm_relation_id": relation},
        "geometry": mapping(geom),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache-dir", type=Path, required=True)
    parser.add_argument(
        "--regional-dtm",
        action="store_true",
        help="Download the 3 GB native regional archive and crop to the park",
    )
    args = parser.parse_args()
    out = DATA / "generated" / "inputs"
    out.mkdir(parents=True, exist_ok=True)
    manifest = read_yaml(DATA / "sources.yaml")
    sources = {s["id"]: s for s in manifest["sources"]}
    now = datetime.now(UTC).isoformat()

    def pin(key: str, path: Path, url: str, edition: str) -> None:
        with path.open("rb") as fh:
            digest = hashlib.file_digest(fh, "sha256").hexdigest()
        unchanged = sources[key].get("sha256") == digest
        sources[key].update(
            path=path.relative_to(DATA).as_posix(),
            sha256=digest,
            retrieved_at=sources[key].get("retrieved_at", now) if unchanged else now,
            edition=sources[key].get("edition", edition) if unchanged else edition,
            download_url=url,
        )

    def save(key: str, features: list[dict], url: str, edition: str) -> None:
        path = out / (key + ".geojson")
        path.write_text(
            json.dumps(
                {"type": "FeatureCollection", "features": features}, ensure_ascii=False
            ),
            encoding="utf-8",
        )
        pin(key, path, url, edition)
        print(f"{key}: {len(features)} features", flush=True)

    boundary_url = "https://www.cartografia.servizirl.it/arcgis2/rest/services/ambiente/AreeProtette/MapServer/9"

    def cached(key):
        path = out / (key + ".geojson")
        return (
            json.loads(path.read_text(encoding="utf-8"))["features"]
            if path.exists()
            else None
        )

    features = cached("official_boundary") or arcgis_features(
        boundary_url, "NOME_PA = 'Parco dei Colli di Bergamo'"
    )
    if len(features) != 1:
        raise ValueError("official park selection is not unique")
    save("official_boundary", features, boundary_url, "publisher snapshot " + now[:10])
    from pyproj import Transformer
    from shapely.geometry import shape
    from shapely.ops import transform

    project = Transformer.from_crs(4326, 32632, always_xy=True).transform
    unproject = Transformer.from_crs(32632, 4326, always_xy=True).transform
    buffered = transform(
        unproject, transform(project, shape(features[0]["geometry"])).buffer(2000)
    )
    bounds = buffered.bounds
    save(
        "osm_boundary",
        cached("osm_boundary") or [osm_boundary(13854526)],
        "https://www.openstreetmap.org/relation/13854526",
        "OSM API snapshot " + now[:10],
    )
    dusaf = "https://www.cartografia.servizirl.it/arcgis1/rest/services/territorio/dusaf7/MapServer/1"
    save(
        "dusaf",
        cached("dusaf") or arcgis_features(dusaf, bounds=bounds),
        dusaf,
        "DUSAF 7, 2021",
    )
    forest = "https://www.cartografia.servizirl.it/arcgis2/rest/services/agricoltura/carta_forestale/MapServer"
    forest_features = []
    if cached("forest") is not None:
        forest_features = cached("forest")
    else:
        for layer in fetch_json(forest, {"f": "json"})["layers"]:
            if layer["type"] == "Feature Layer":
                found = arcgis_features(forest + "/" + str(layer["id"]), bounds=bounds)
                for f in found:
                    f["properties"]["forest_type"] = layer["name"]
                forest_features += found
    save("forest", forest_features, forest, "publisher snapshot " + now[:10])
    rel_url = "https://www.cartografia.servizirl.it/download/sentieri_rel.zip"
    archive = out / "sentieri_rel.zip"
    if not archive.exists():
        request = urllib.request.Request(
            rel_url, headers={"User-Agent": "VaiVia-catalogue/0.1"}
        )
        with (
            urllib.request.urlopen(request, timeout=60) as response,
            archive.open("wb") as fh,
        ):
            while chunk := response.read(1024 * 1024):
                fh.write(chunk)
    import zipfile

    with zipfile.ZipFile(archive) as z:
        layers = [name for name in z.namelist() if name.lower().endswith(".shp")]
    if cached("rel") is not None:
        trails = cached("rel")
    else:
        trails = []
        for layer in layers:
            frame = gpd.read_file(f"zip://{archive}!{layer}")
            if frame.crs is None:
                raise ValueError("REL layer has no CRS")
            frame = frame.to_crs(4326)
            selected = frame[frame.intersects(buffered)]
            if not selected.empty:
                selected = selected.copy()
                selected["source_layer"] = layer
                trails += json.loads(selected.to_json())["features"]
    save("rel", trails, rel_url, "REL September 2026 publisher archive")
    for name, key in [
        ("nord-ovest-latest.osm.pbf", "osm"),
        ("trenord_gtfs.zip", "trenord"),
    ]:
        src = args.cache_dir / name
        dest = out / name
        adopt_cached(src, dest)
        pin(
            key,
            dest,
            sources[key]["metadata_url"],
            "existing cache; file timestamp "
            + datetime.fromtimestamp(src.stat().st_mtime, UTC).isoformat(),
        )
    dem = args.cache_dir / "glo30_N45_E009.tif"
    dest = out / dem.name
    adopt_cached(dem, dest)
    sources["dtm"]["required"] = False
    sources["dtm"]["coverage"] = (
        "Regional IMG distribution requires explicit large download/conversion; not"
        " loaded"
    )
    fallback = {
        **sources.get("glo30", {}),
        "id": "glo30",
        "kind": "dtm",
        "licence": "Copernicus-DEM-open",
        "metadata_url": (
            "https://dataspace.copernicus.eu/explore-data/data-collections/copernicus-contributing-missions/collections-description/COP-DEM"
        ),
        "update_cadence": "edition",
        "attribution": (
            "© DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018"
            " provided under COPERNICUS by the European Union and ESA; produced using"
            " Copernicus DEM"
        ),
        "adoption": "adopted",
        "required": True,
        "coverage": "N45 E009, 30 m surface-model fallback",
        "resolution_m": 30,
    }
    sources["glo30"] = fallback
    pin("glo30", dest, fallback["metadata_url"], "GLO-30 N45 E009 cached tile")
    if args.regional_dtm:
        from catalogue.terrain import regional_crop

        native = regional_crop(out, bounds)
        sources["dtm"].update(
            required=True,
            resolution_m=5,
            coverage="Territorial crop of regional 5 m DTM 2015",
        )
        pin(
            "dtm",
            native,
            "https://www.cartografia.servizirl.it/download/DTM5_RL.zip",
            "Regional DTM 2015; publisher archive modified 2025-02-27",
        )
        sources["glo30"]["required"] = False
        sources["glo30"]["kind"] = "dem_comparison"
    manifest["sources"] = list(sources.values())
    (DATA / "sources.yaml").write_text(
        yaml.safe_dump(manifest, sort_keys=False, allow_unicode=True), encoding="utf-8"
    )
    print("Pinned sources. No starts or routes were approved.")


def adopt_cached(source: Path, destination: Path) -> None:
    """Adopt changed cache content atomically; keep the prior raw snapshot."""

    def digest(path: Path) -> str:
        with path.open("rb") as handle:
            return hashlib.file_digest(handle, "sha256").hexdigest()

    if destination.exists():
        if source.samefile(destination) or digest(source) == digest(destination):
            return
        archive = (
            destination.parent / "previous" / (digest(destination) + destination.suffix)
        )
        archive.parent.mkdir(exist_ok=True)
        if not archive.exists():
            try:
                os.link(destination, archive)
            except OSError:
                shutil.copyfile(destination, archive)
    pending = destination.with_name(destination.name + "." + uuid.uuid4().hex + ".part")
    try:
        os.link(source, pending)
    except OSError:
        shutil.copyfile(source, pending)
    pending.replace(destination)


if __name__ == "__main__":
    main()
