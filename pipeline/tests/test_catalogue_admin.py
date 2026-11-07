"""Local review boundary; no database or real route approvals."""

from contextlib import contextmanager

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient

from catalogue import admin


@contextmanager
def no_connection():
    yield None


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(admin, "latest", lambda _: [])
    app = admin.create_app(no_connection, token="fixture-only-nonce")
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
    assert "Compatibility" in html and "Save attestation" in html
