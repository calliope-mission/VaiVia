"""Measured evidence gate, independent of route approval and time estimates."""

from __future__ import annotations

import math
import statistics

from vaivia_routes.catalogue import content_hash


def validate(book: dict, registry: dict, *, recomputed: bool = False) -> dict:
    if book.get("registry_hash") != content_hash(registry):
        raise ValueError("calibration character/time settings changed")
    if book.get("elevation_method_version") != registry.get("elevation_method_version"):
        raise ValueError("elevation method calibration changed")
    limits = registry["calibration"]
    results = {}
    for char in registry["characters"]:
        samples = [s for s in book.get("outings", []) if s.get("character_id") == char]
        if (
            len({s.get("outing_id") for s in samples})
            < limits["minimum_outings_per_character"]
        ):
            raise ValueError(f"{char}: measured outing calibration is incomplete")
        errors = []
        for s in samples:
            if (
                not all(
                    s.get(k)
                    for k in (
                        "outing_id",
                        "route_content_hash",
                        "measured_at",
                        "reviewer",
                        "measurement_source",
                        "time_model_version",
                    )
                )
                or s["time_model_version"] != registry["time_model_version"]
            ):
                raise ValueError(
                    "measured outing needs provenance and the exact time model"
                )
            actual, estimate = s.get("observed_moving_minutes"), s.get(
                "estimated_unrounded_minutes"
            )
            if any(
                type(v) not in (int, float) or not math.isfinite(v) or v <= 0
                for v in (actual, estimate)
            ):
                raise ValueError("positive measured and estimated times required")
            errors.append(abs(estimate - actual) / actual)
        if (
            statistics.median(errors) > limits["maximum_median_absolute_error"]
            or max(errors) > limits["maximum_single_absolute_error"]
        ):
            raise ValueError(f"{char}: time calibration exceeds the error limits")
        results[char] = {
            "outings": len(samples),
            "median_absolute_error": statistics.median(errors),
            "maximum_error": max(errors),
        }
    for rule in book.get("adopted_proxy_rules", []):
        sample = book.get("proxy_validation", {}).get(rule, {})
        if (
            len(set(sample.get("segment_hashes", [])))
            < limits["proxy_samples_per_rule"]
            or not sample.get("reviewer")
            or not sample.get("source")
            or sample.get("decision") != "approved"
        ):
            raise ValueError(f"{rule}: proxy validation incomplete")
    result = {
        "version": "calibration-v1",
        "recomputed_from_versioned_facts": recomputed,
        "registry_hash": book["registry_hash"],
        "evidence_hash": content_hash(book),
        "results": results,
    }
    result["content_hash"] = content_hash(result)
    return result


def measured_book(conn, book: dict, registry: dict) -> dict:
    """Resolve measurement provenance and recompute estimates; never trust them."""
    from copy import deepcopy

    from vaivia_routes.catalogue import estimated_minutes

    from catalogue.config import review_timestamp

    result = deepcopy(book)
    used = set()
    for sample in result.get("outings", []):
        row = conn.execute(
            "SELECT content_hash,facts FROM catalogue.route_version WHERE route_id=%s AND version=%s",
            (sample.get("route_id"), sample.get("version")),
        ).fetchone()
        if row is None or row[0] != sample.get("route_content_hash"):
            raise ValueError(
                "calibration outing must reference exact stored route facts"
            )
        review_timestamp(sample["measured_at"])
        character = registry["characters"][sample["character_id"]]
        facts = row[1]
        if character["duration_basis"] != "outbound_only":
            facts = facts.get("itinerary_facts", facts)
        estimate = estimated_minutes(facts, character, registry)
        if estimate is None:
            raise ValueError("calibration route has no estimate under this model")
        if sample.get("estimated_unrounded_minutes") is not None and not math.isclose(
            sample["estimated_unrounded_minutes"], estimate, rel_tol=1e-12, abs_tol=1e-6
        ):
            raise ValueError(
                "calibration estimate disagrees with stored facts/current model"
            )
        sample["estimated_unrounded_minutes"] = estimate
        used.update(facts.get("adopted_proxy_rules", []))
    if set(result.get("adopted_proxy_rules", [])) != used:
        raise ValueError("proxy list must agree with the measured routes' evidence")
    return result
