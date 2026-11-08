"""Embedding input contains reviewed public facts only; never reviews or geometry."""

import json
import math

from .catalogue import content_hash

VERSION = "approved-facts-v1"
MODEL = "text-embedding-3-small"
DIMENSIONS = 1536


def source(record: dict) -> tuple[str, str]:
    if not record.get("publication_approved") or record.get("revoked"):
        raise ValueError("only approved route versions may be embedded")
    chars = sorted(
        k
        for k, a in record["assessments"].items()
        if a.get("current")
        and a.get("result") == "compatible"
        and a.get("review_status") == "approved"
        and all(r["status"] in ("pass", "not_applicable") for r in a["rules"])
    )
    if not chars:
        raise ValueError("no approved compatible assessment")
    body = {
        "version": VERSION,
        "route": record.get("name", record["route_id"]),
        "start": record["start"]["name"],
        "characters": chars,
        "shape": record["shape"],
        "forest_share": record.get("forest_share"),
        "legs": [
            {
                k: l.get(k)
                for k in (
                    "role",
                    "distance_m",
                    "ascent_m",
                    "est_min_adult",
                    "est_min_child",
                    "est_min_bike_min",
                    "est_min_bike_max",
                    "surface",
                    "sac_max",
                )
            }
            for l in record["legs"]
        ],
        "visited": [
            p["name"]
            for p in record.get("pois", [])
            if p["id"]
            in {v["poi_id"] for l in record["legs"] for v in l.get("visits", [])}
        ],
        "trails": [t.get("ref") for t in record.get("trails", [])],
    }
    text = json.dumps(
        body, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    return text, content_hash(body)


def validate_vector(vector: list, dimensions: int = DIMENSIONS) -> None:
    if (
        len(vector) != dimensions
        or any(type(v) not in (int, float) or not math.isfinite(v) for v in vector)
        or sum(v * v for v in vector) == 0
    ):
        raise ValueError(
            "embedding has wrong dimensions, nonfinite values or zero norm"
        )
