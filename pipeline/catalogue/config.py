"""Pinned inputs and an explicit, isolated PostGIS connection."""

from __future__ import annotations

import hashlib
import math
import os
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

import psycopg
import yaml
from vaivia_routes.catalogue import content_hash

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data" / "parco_dei_colli"


def database_url() -> str:
    url = os.environ.get("PARCO_DATABASE_URL", "")
    parsed = urlparse(url)
    if parsed.path != "/vaivia_parco" or parsed.hostname not in (
        "127.0.0.1",
        "localhost",
        "vaivia-parco-postgis",
    ):
        raise ValueError(
            "PARCO_DATABASE_URL must explicitly name the isolated vaivia_parco database"
        )
    if parsed.hostname != "vaivia-parco-postgis" and parsed.port != 55433:
        raise ValueError("the isolated host PostGIS port must be 55433")
    return url


def connect() -> psycopg.Connection:
    return psycopg.connect(database_url())


def read_yaml(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def reviewed_hash(starts: dict) -> str:
    return content_hash(starts["start_points"])


def require_reviewed_starts(starts: dict) -> None:
    if (
        starts.get("review_status") != "approved"
        or not starts.get("reviewer")
        or not starts.get("reviewed_at")
        or starts.get("reviewed_content_hash") != reviewed_hash(starts)
    ):
        raise ValueError(
            "start-point review required: reviewer, date and current content hash"
        )
    review_timestamp(starts["reviewed_at"])
    for start in starts["start_points"]:
        if start.get("review_status") != "approved" or not start.get("network_vertex"):
            raise ValueError(f"start {start['id']} needs access/network approval")


def verified_sources(manifest: dict) -> list[dict]:
    ready = []
    for source in manifest["sources"]:
        if not source.get("path"):
            if source.get("required"):
                raise ValueError(f"missing pinned source: {source['id']}")
            continue
        if source["adoption"] != "adopted" or not source.get("licence"):
            raise ValueError(f"source terms not verified: {source['id']}")
        path = (DATA / source["path"].replace("\\", "/")).resolve()
        if (
            not source.get("edition")
            or not source.get("retrieved_at")
            or not source.get("sha256")
        ):
            raise ValueError(f"source provenance incomplete: {source['id']}")
        with path.open("rb") as source_file:
            digest = hashlib.file_digest(source_file, "sha256").hexdigest()
        if digest != source["sha256"]:
            raise ValueError(f"source checksum mismatch: {source['id']}")
        ready.append({**source, "resolved_path": str(path)})
    return ready


def review_timestamp(value: str) -> datetime:
    try:
        timestamp = datetime.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("review timestamp must be ISO 8601 with timezone") from exc
    if timestamp.tzinfo is None:
        raise ValueError("review timestamp needs timezone")
    return timestamp


def validated_assessment(value: dict, registry: dict) -> dict:
    if not isinstance(value, dict) or not value:
        raise ValueError("segment assessment must be a nonempty object")
    booleans = {
        "exposed",
        "bicycle_legal_entire_route",
        "conditionals_resolved",
        "barriers_resolved",
        "park_cycling_rules_verified",
        "street_crossing_verified",
    }
    ranks = {"sac_max_rank": (1, 6), "mtb_max_rank": (0, 6)}
    derived = registry.get("segment_aggregates", {})
    for field, actual in value.items():
        if field in booleans or derived.get(field, {}).get("reducer") == "all":
            valid = isinstance(actual, bool)
        elif field in ranks:
            lo, hi = ranks[field]
            valid = type(actual) is int and lo <= actual <= hi
        elif field in derived:
            valid = (
                type(actual) in (int, float) and math.isfinite(actual) and actual >= 0
            )
        else:
            valid = False
        if not valid:
            raise ValueError(f"invalid segment evidence: {field}")
    return value


def load_local_environment() -> None:
    """Read only explicit isolated Parco settings, never a production .env."""
    path = ROOT / ".env.parco"
    if not path.is_file():
        raise ValueError("Local .env.parco is required")
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        if "=" not in line or line.lstrip().startswith("#"):
            continue
        key, value = line.split("=", 1)
        if key.startswith("PARCO_"):
            os.environ.setdefault(key, value.strip().strip('"').strip("'"))
    database_url()
