"""Input and approval gates are pure; integration tests are separately invoked."""

from copy import deepcopy
from pathlib import Path

import pytest

from catalogue.config import (
    database_url,
    read_yaml,
    require_reviewed_starts,
    reviewed_hash,
    verified_sources,
)
from catalogue.store import candidate_hash

DATA = Path(__file__).resolve().parents[2] / "data/parco_dei_colli"


def test_draft_starts_cannot_generate():
    starts = read_yaml(DATA / "start_points.yaml")
    starts["review_status"] = "needs_review"
    with pytest.raises(ValueError, match="review required"):
        require_reviewed_starts(starts)


def test_start_review_binds_the_exact_access_content():
    starts = read_yaml(DATA / "start_points.yaml")
    for start in starts["start_points"]:
        start.update(review_status="approved", network_vertex=1)
    starts.update(
        review_status="approved",
        reviewer="Fixture reviewer",
        reviewed_at="2026-11-03T00:00:00Z",
    )
    starts["reviewed_content_hash"] = reviewed_hash(starts)
    require_reviewed_starts(starts)
    starts["start_points"][0]["coordinates"][0] += 0.001
    with pytest.raises(ValueError):
        require_reviewed_starts(starts)


@pytest.mark.parametrize(
    "url",
    [
        "",
        "postgresql://u:p@localhost:5433/vaivia_geo",
        "postgresql://u:p@remote.example:55433/vaivia_parco",
        "postgresql://u:p@localhost:5433/vaivia_parco",
    ],
)
def test_production_or_implicit_database_is_refused(monkeypatch, url):
    monkeypatch.setenv("PARCO_DATABASE_URL", url)
    with pytest.raises(ValueError):
        database_url()


def test_missing_or_unclear_sources_cannot_be_ingested(tmp_path):
    source = {
        "id": "cai",
        "kind": "official_trail",
        "path": str(tmp_path / "data.geojson"),
        "adoption": "terms_unverified",
        "licence": None,
    }
    with pytest.raises(ValueError, match="terms not verified"):
        verified_sources({"sources": [source]})


def test_content_fingerprint_is_stable_but_binds_metrics():
    row = {
        k: {} for k in ("facts", "document", "ground", "checks", "segments", "score")
    }
    assert candidate_hash(row) == candidate_hash(deepcopy(row))
    updated = deepcopy(row)
    updated["facts"]["ascent_m"] = 20
    assert candidate_hash(row) != candidate_hash(updated)


def test_network_start_review_is_content_bound_and_cannot_approve_a_large_snap():
    from vaivia_routes.catalogue import content_hash

    from catalogue.network_review import apply_starts

    starts = {
        "start_points": [
            {
                "id": "a",
                "name": "Access",
                "coordinates": [9.6, 45.7],
                "review_status": "needs_review",
            }
        ]
    }
    report = {
        "network_hash": "n1",
        "start_proposals": [
            {
                "id": "a",
                "source_coordinates": [9.6, 45.7],
                "snap_candidate": {
                    "within_30m": True,
                    "coordinates": [9.60001, 45.7],
                    "network_vertex": 42,
                    "offset_m": 1,
                },
            }
        ],
    }
    decision = {
        "network_hash": "n1",
        "report_hash": content_hash(report),
        "reviewer": "Fixture owner",
        "reviewed_at": "2026-11-03T00:00:00Z",
        "start_decisions": [
            {
                "id": "a",
                "decision": "approved",
                "note": "Known public access on the mapped path",
            }
        ],
    }
    reviewed = apply_starts(starts, decision, report)
    assert reviewed["review_status"] == "approved"
    assert reviewed["start_points"][0]["network_vertex"] == 42
    assert starts["start_points"][0]["review_status"] == "needs_review"
    report["start_proposals"][0]["snap_candidate"]["within_30m"] = False
    with pytest.raises(ValueError, match="current network/report"):
        apply_starts(starts, decision, report)
    decision["report_hash"] = content_hash(report)
    with pytest.raises(ValueError, match="snap within 30"):
        apply_starts(starts, decision, report)


def test_review_page_escapes_untrusted_osm_text_and_uses_complete_worker_modules(
    tmp_path, monkeypatch
):
    from catalogue import review

    dist = tmp_path / "frontend/node_modules/maplibre-gl/dist"
    dist.mkdir(parents=True)
    for name in (
        "maplibre-gl.mjs",
        "maplibre-gl.css",
        "maplibre-gl-worker.mjs",
        "maplibre-gl-shared.mjs",
    ):
        (dist / name).write_text("fixture asset")
    monkeypatch.setattr(review, "ROOT", tmp_path)
    review.export_page(
        [],
        tmp_path / "review",
        {"untrusted": "</script><script>window.evil=true</script>"},
    )
    page = (tmp_path / "review/index.html").read_text(encoding="utf-8")
    assert "</script><script>window.evil" not in page
    assert "\\u003c/script>" in page
    assert "maplibregl.setWorkerUrl" in page
    assert (tmp_path / "review/maplibre-gl-shared.mjs").exists()


def test_native_terrain_bilinear_sampling_and_nodata(tmp_path):
    import numpy as np
    import rasterio
    from rasterio.transform import from_origin

    from catalogue.terrain import TerrainSampler

    path = tmp_path / "dtm.tif"
    values = np.array([[0, 10, 20], [20, 30, 40], [40, 50, -9999]], dtype="float32")
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        height=3,
        width=3,
        count=1,
        dtype="float32",
        crs="EPSG:4326",
        transform=from_origin(9, 46, 0.01, 0.01),
        nodata=-9999,
    ) as raster:
        raster.write(values, 1)
    sampled = TerrainSampler(path).sample([9.01, 9.02, 8.9], [45.99, 45.98, 46])
    assert sampled[0] == pytest.approx(15)
    assert sampled[1:] == [None, None]


@pytest.mark.parametrize(
    "assessment",
    [
        {"sac_max_rank": 0},
        {"sac_max_rank": True},
        {"exposed": 0},
        {"mtb_max_rank": 7},
        {"distance_m": 1},
    ],
)
def test_malformed_review_evidence_cannot_satisfy_hard_rules(assessment):
    from catalogue.config import validated_assessment

    with pytest.raises(ValueError, match="invalid segment evidence"):
        validated_assessment(assessment, {})


def test_rebuild_adopts_changed_cache_but_preserves_previous_raw_input(tmp_path):
    from catalogue.fetch import adopt_cached

    source = tmp_path / "source.pbf"
    dest = tmp_path / "dest.pbf"
    source.write_bytes(b"old snapshot")
    adopt_cached(source, dest)
    replacement = tmp_path / "replacement.pbf"
    replacement.write_bytes(b"new snapshot")
    replacement.replace(source)
    adopt_cached(source, dest)
    assert dest.read_bytes() == b"new snapshot"
    assert [p.read_bytes() for p in (tmp_path / "previous").iterdir()] == [
        b"old snapshot"
    ]
