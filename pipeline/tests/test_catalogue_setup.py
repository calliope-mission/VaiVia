"""Setup changes are explicit, version-bound and independent of owner review state."""

from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime
from decimal import Decimal

import pytest
import yaml

pytest.importorskip("fastapi")
pytest.importorskip("httpx")
from fastapi.testclient import TestClient
from vaivia_routes.catalogue import content_hash, load_registry

from catalogue.admin import create_app
from catalogue.config import DATA, read_yaml
from catalogue.feasibility import report
from catalogue.presets import preview


class Result:
    def __init__(self, row=None, rows=()):
        self.row, self.rows = row, rows

    def fetchone(self):
        return self.row

    def fetchall(self):
        return self.rows


class Store:
    def __init__(self):
        self.reviews = {}
        self.writes = []

    def execute(self, query, params=()):
        if "to_regclass('catalogue.context_run')" in query:
            return Result((None,))
        if "SELECT network_hash,report" in query:
            return Result(("fixture-network", {"totals": {}, "km_by_category": {}}))
        if "SELECT count(*)" in query:
            return Result(
                (
                    10,
                    *(
                        Decimal(v)
                        for v in ("1000.123456789", "800", "600", "1000", "300", "500")
                    ),
                )
            )
        if "SELECT reviewer,reviewed_at" in query:
            return Result(self.reviews.get(params[0]))
        if "INSERT INTO catalogue.design_review" in query:
            self.reviews.setdefault(
                params[1], (params[3], datetime.fromisoformat(params[4]))
            )
        if query.startswith(("INSERT", "UPDATE")):
            self.writes.append((query, params))
        return Result()


@pytest.fixture
def setup(tmp_path, monkeypatch):
    from catalogue import admin, generate

    store = Store()
    monkeypatch.setattr(
        "catalogue.countryside.current",
        lambda *_: {"status": "ready", "context_id": "synthetic-context-only"},
    )
    reg = load_registry(DATA / "characters.yaml")
    starts = read_yaml(DATA / "start_points.yaml")
    for start in starts["start_points"]:
        start["review_status"] = "approved"
    for filename, body in (("characters.yaml", reg), ("start_points.yaml", starts)):
        (tmp_path / filename).write_text(yaml.safe_dump(body), encoding="utf-8")
    monkeypatch.setattr(generate, "waypoints", lambda *_: [])
    monkeypatch.setattr(admin, "latest", lambda _: [])

    @contextmanager
    def connect():
        yield store

    with TestClient(
        create_app(connect, token="fixture-token", data_dir=tmp_path),
        base_url="http://127.0.0.1",
    ) as client:
        yield client, store, reg, starts, tmp_path


HEADERS = {"X-Catalogue-Admin-Token": "fixture-token"}
WHEN = "2026-11-08T15:00:00+00:00"


def test_feasibility_approval_is_visible_without_changing_report_hash(setup):
    client, store, reg, starts, _ = setup
    first = report(store, reg, starts)
    for _ in range(3):
        assert report(store, reg, starts)["content_hash"] == first["content_hash"]
    result = client.post(
        "/api/feasibility-decisions",
        headers=HEADERS,
        json={
            "decision": "approved",
            "content_hash": first["content_hash"],
            "reviewer": "Fixture reviewer",
            "reviewed_at": WHEN,
        },
    )
    assert result.status_code == 200
    current = client.get("/api/feasibility").json()
    assert current["review_status"] == "approved"
    assert current["approval"]["reviewer"] == "Fixture reviewer"
    assert current["content_hash"] == first["content_hash"]
    again = client.post(
        "/api/feasibility-decisions",
        headers=HEADERS,
        json={
            "decision": "approved",
            "content_hash": first["content_hash"],
            "reviewer": "A different tab",
            "reviewed_at": WHEN,
        },
    )
    assert again.json()["reviewer"] == "Fixture reviewer"
    changed = deepcopy(reg)
    changed["characters"]["family_1h"]["duration_minutes"][1] += 1
    new = report(store, changed, starts)
    assert new["content_hash"] != first["content_hash"]
    assert new["review_status"] == "needs_review"


def test_missing_reviewer_and_stale_report_have_actionable_errors(setup):
    client, store, *_ = setup
    body = client.get("/api/feasibility").json()
    result = client.post(
        "/api/feasibility-decisions",
        headers=HEADERS,
        json={
            "decision": "approved",
            "content_hash": body["content_hash"],
            "reviewer": "",
            "reviewed_at": WHEN,
        },
    )
    assert result.status_code == 422 and "reviewer name" in result.json()["detail"]
    result = client.post(
        "/api/feasibility-decisions",
        headers=HEADERS,
        json={
            "decision": "approved",
            "content_hash": "old",
            "reviewer": "Fixture",
            "reviewed_at": WHEN,
        },
    )
    assert result.status_code == 409 and "refresh" in result.json()["detail"]
    assert not store.reviews


def test_bicycle_evidence_is_an_approval_requirement_not_an_automatic_search_blocker(
    setup,
):
    client, *_ = setup
    body = client.get("/api/feasibility").json()
    bikes = [c for c in body["cells"] if c["character_id"] == "bike_1h"]
    assert len(bikes) == 12
    assert all(c["status"] == "candidate_search_possible" for c in bikes)
    assert all("route-level evidence" in c["warnings"][0] for c in bikes)
    assert all(
        {r["field"] for r in c["rules"]}
        >= {"bicycle_legal_entire_route", "park_cycling_rules_verified"}
        for c in bikes
    )


def test_preset_edit_requires_preview_and_preserves_start_reviews(setup):
    client, store, reg, _, directory = setup
    start_bytes = (directory / "start_points.yaml").read_bytes()
    changes = [
        {"path": ["characters", "family_1h", "duration_minutes", 1], "value": 80}
    ]
    request = {"content_hash": content_hash(reg), "changes": changes}
    checked = client.post("/api/presets/preview", headers=HEADERS, json=request)
    assert checked.status_code == 200 and not store.writes
    assert load_registry(directory / "characters.yaml") == reg
    payload = {
        **request,
        "preview_hash": checked.json()["content_hash"],
        "reviewer": "Fixture reviewer",
        "reviewed_at": WHEN,
        "note": "Explicit fixture tuning",
    }
    stale = client.post(
        "/api/presets", headers=HEADERS, json={**payload, "preview_hash": "old"}
    )
    assert stale.status_code == 409 and not store.writes
    saved = client.post("/api/presets", headers=HEADERS, json=payload)
    assert saved.status_code == 200 and saved.json()["generated"] is False
    assert (
        load_registry(directory / "characters.yaml")["characters"]["family_1h"][
            "duration_minutes"
        ][1]
        == 80
    )
    assert (directory / "start_points.yaml").read_bytes() == start_bytes
    assert list((directory / "generated/preset-reviews").glob("*.json"))
    assert (
        client.get("/api/presets").json()["last_saved"]["reviewer"]
        == "Fixture reviewer"
    )
    assert client.post("/api/presets", headers=HEADERS, json=payload).status_code == 409


@pytest.mark.parametrize(
    "path,value",
    [
        (["characters", "family_1h", "duration_minutes", 0], 90),
        (["characters", "family_1h", "rules", 1, "value"], -1),
        (["characters", "bike_1h", "rules", 1, "value"], False),
        (["common_rules", 1, "value"], False),
        (["time_models", "adult_walk", "flat_kmh"], 0),
    ],
)
def test_invalid_or_protected_edits_cannot_be_saved(setup, path, value):
    _client, store, reg, *_ = setup
    with pytest.raises(ValueError):
        preview(reg, content_hash(reg), [{"path": path, "value": value}])
    assert not store.writes


def test_time_model_edit_versions_calibration_and_all_affected_characters(setup):
    _, _, reg, *_ = setup
    result = preview(
        reg,
        content_hash(reg),
        [{"path": ["time_models", "adult_walk", "flat_kmh"], "value": 3.5}],
    )
    assert result["time_calibration_review_required"] is True
    assert result["registry"]["time_model_version"] != reg["time_model_version"]
    assert set(result["affected_characters"]) == set(reg["characters"])


def test_search_targets_do_not_withdraw_unchanged_character_approvals(setup):
    _, _, reg, *_ = setup
    result = preview(
        reg,
        content_hash(reg),
        [
            {
                "path": ["defaults", "maximum_attempts"],
                "value": reg["defaults"]["maximum_attempts"] + 1,
            }
        ],
    )
    assert result["affected_characters"] == []
    assert result["feasibility_review_required"] is True


def test_missing_countryside_context_cannot_be_approved(setup, monkeypatch):
    client, store, _reg, _starts, _path = setup
    monkeypatch.setattr(
        "catalogue.countryside.current",
        lambda *_: {"status": "missing", "reason": "No context prepared"},
    )
    body = client.get("/api/feasibility").json()
    response = client.post(
        "/api/feasibility-decisions",
        headers=HEADERS,
        json={
            "decision": "approved",
            "content_hash": body["content_hash"],
            "reviewer": "Fixture reviewer",
            "reviewed_at": WHEN,
        },
    )
    assert response.status_code == 422
    assert "countryside context" in response.json()["detail"]
    assert store.reviews == {}
