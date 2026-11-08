"""Local review boundary; no database or real route approvals."""

from contextlib import contextmanager

import pytest
import yaml

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient

from catalogue import admin


@contextmanager
def no_connection():
    yield None


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(admin, "latest", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(admin, "coverage_counts", lambda _: {})
    monkeypatch.setattr(
        admin, "latest_family_search", lambda *_: {"status": "not_run", "starts": {}}
    )
    monkeypatch.setattr(admin, "candidate_ids", lambda *_args, **_kwargs: [])
    starts = admin.read_yaml(admin.DATA / "start_points.yaml")
    pending = {"monterosso", "sorisole", "torre_boldone", "alzano_lombardo"}
    for start in starts["start_points"]:
        start["review_status"] = (
            "needs_change" if start["id"] in pending else "approved"
        )
    (tmp_path / "start_points.yaml").write_text(
        yaml.safe_dump(starts), encoding="utf-8"
    )
    (tmp_path / "characters.yaml").write_bytes(
        (admin.DATA / "characters.yaml").read_bytes()
    )
    app = admin.create_app(no_connection, token="fixture-only-nonce", data_dir=tmp_path)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        yield client


def test_admin_coverage_reflects_owner_review_without_invented_candidates(client):
    result = client.get("/api/coverage")
    assert result.status_code == 200
    data = result.json()
    assert len(data["cells"]) == 48
    assert all(c["approved"] == 0 and c["candidates"] == 0 for c in data["cells"])
    assert sum(s["review_status"] == "approved" for s in data["starts"]) == 8
    assert sum(c["status"] == "start_awaiting_review" for c in data["cells"]) == 16


def test_admin_writes_need_local_nonce(client):
    assert client.post("/api/decisions", json={}).status_code == 403
    assert client.post("/api/evidence", json={}).status_code == 403
    assert client.post("/api/availability", json={}).status_code == 403


def test_foreign_origin_and_dns_rebinding_cannot_read_nonce(client):
    assert (
        client.get("/", headers={"Origin": "https://foreign.invalid"}).status_code
        == 403
    )
    assert client.get("/", headers={"Host": "foreign.invalid"}).status_code == 403


def test_bad_review_has_no_database_side_effect(client):
    result = client.post(
        "/api/decisions",
        headers={"X-Catalogue-Admin-Token": "fixture-only-nonce"},
        json={"reviewer": "", "reviewed_at": "2026-11-07T12:00:00Z", "decisions": []},
    )
    assert result.status_code == 422


def test_page_explains_no_direct_publication(client):
    html = client.get("/").text
    assert "Approval never publishes directly" in html
    assert "fixture-only-nonce" in html
    assert "__TOKEN__" not in html
    assert "Other character assessments" in html and "Save attestation" in html


@pytest.mark.parametrize("query", ["offset=-1", "limit=0", "limit=21"])
def test_candidate_page_bounds_are_validated_before_database_access(client, query):
    assert client.get("/api/candidates?" + query).status_code == 422
