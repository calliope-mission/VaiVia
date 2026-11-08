"""Validated local preset edits; evidence requirements are never toggled off."""

from __future__ import annotations

import math
from copy import deepcopy
from itertools import pairwise
from pathlib import Path

import yaml
from vaivia_routes.catalogue import configuration_hash, content_hash


def value_at(registry: dict, path: list):
    value = registry
    for key in path:
        value = value[key]
    return value


def fields(registry: dict) -> list[dict]:
    result = []

    def add(
        path,
        label,
        group,
        *,
        minimum=0,
        maximum=None,
        scale=1,
        unit="",
        integer=False,
        kind="number",
    ):
        result.append(
            {
                "path": path,
                "label": label,
                "group": group,
                "value": value_at(registry, path),
                "minimum": minimum,
                "maximum": maximum,
                "scale": scale,
                "unit": unit,
                "integer": integer,
                "kind": kind,
            }
        )

    for key, character in registry["characters"].items():
        base = ["characters", key]
        add(base + ["description"], "Description", key, kind="text")
        for index, label in enumerate(
            ("Minimum estimated time", "Maximum estimated time")
        ):
            add(base + ["duration_minutes", index], label, key, minimum=1, unit="min")
        for index, rule in enumerate(character["rules"]):
            value, name = rule["value"], rule["field"]
            if type(value) not in (int, float):
                continue
            scale, unit = (
                (0.01, "%") if "share" in name or "gradient" in name else (1, "")
            )
            if name == "distance_m":
                scale, unit = 1000, "km"
            elif name.endswith("_m"):
                unit = "m"
            grade = "rank" in name
            maximum = 6 if grade else 1 if scale == 0.01 else None
            label = {
                "nature_share_lower": "green space (measured lower bound)",
                "street_share_upper": "street walking (possible upper bound)",
                "street_length_upper_m": "total street walking (possible upper bound)",
                "distance_m": "distance",
                "ascent_m": "ascent",
                "sac_max_rank": "walking grade (T1 to T6)",
                "mtb_max_rank": "MTB grade",
                "rolling_50m_gradient_max": "gradient over 50 m",
                "asphalt_upper_share": "possible asphalt",
                "venue_access_distance_m": "venue access distance",
                "return_sac_max_rank": "return walking grade (T1 to T6)",
            }.get(name, name.replace("_", " "))
            add(
                base + ["rules", index, "value"],
                ("Maximum " if rule["op"] == "max" else "Minimum ") + label,
                key,
                scale=scale,
                unit=unit,
                maximum=maximum,
                integer=grade,
                minimum=1 if "sac" in name else 0,
            )
        for index in range(len(character.get("party_age_years", []))):
            add(
                base + ["party_age_years", index],
                ("Minimum" if index == 0 else "Maximum") + " child age",
                key,
                maximum=120,
                integer=True,
                unit="years",
            )
        for name, value in character.get("preference_targets", {}).items():
            if type(value) in (int, float):
                add(
                    base + ["preference_targets", name],
                    name.replace("_", " ") + " (preference)",
                    key,
                    scale=0.01 if "share" in name else 1,
                    unit="%" if "share" in name else "",
                    maximum=1 if "share" in name else None,
                )
        for name in character.get("routing_costs", {}):
            add(
                base + ["routing_costs", name],
                name.replace("_", " "),
                key,
                minimum=0.01,
            )

    for name in ("target", "maximum"):
        add(
            ["defaults", "keep_per_start_character", name],
            name.capitalize() + " routes per start/character",
            "Search settings",
            minimum=2,
            maximum=4,
            integer=True,
        )
    for name, maximum in (
        ("maximum_attempts", 10000),
        ("bearings", 128),
        ("duration_targets", 100),
    ):
        add(
            ["defaults", name],
            name.replace("_", " "),
            "Search settings",
            minimum=1,
            maximum=maximum,
            integer=True,
        )

    def time_fields(value, path):
        if isinstance(value, dict):
            for key, child in value.items():
                time_fields(child, path + [key])
        elif isinstance(value, list):
            for index, child in enumerate(value):
                time_fields(child, path + [index])
        elif type(value) in (int, float):
            gradient = path[-1] == "max_absolute_gradient"
            add(
                path,
                " / ".join(map(str, path[1:])),
                "Time models",
                minimum=0 if gradient else 0.001,
                maximum=1 if gradient else None,
                scale=0.01 if gradient else 1,
                unit="%" if gradient else "",
            )

    time_fields(registry["time_models"], ["time_models"])
    return result


def preview(registry: dict, expected_hash: str, changes: list) -> dict:
    if expected_hash != content_hash(registry):
        raise ValueError("stale preset: reload the saved settings before editing")
    if not isinstance(changes, list) or not 0 < len(changes) <= 256:
        raise ValueError("Provide between 1 and 256 explicit field changes")
    allowed = {tuple(f["path"]): f for f in fields(registry)}
    updated, differences, seen = deepcopy(registry), [], set()
    for change in changes:
        path, value = change["path"], change["value"]
        field = allowed.get(tuple(path))
        if not field or tuple(path) in seen:
            raise ValueError("Unknown, protected or duplicated preset field")
        seen.add(tuple(path))
        if field["kind"] == "text":
            if not isinstance(value, str) or not value.strip() or len(value) > 200:
                raise ValueError("Description must contain 1 to 200 characters")
            value = value.strip()
        else:
            if type(value) not in (int, float) or not math.isfinite(value):
                raise ValueError(field["label"] + " must be a finite number")
            if (
                value < field["minimum"]
                or field["maximum"] is not None
                and value > field["maximum"]
            ):
                raise ValueError(field["label"] + " is outside the permitted range")
            if field["integer"] and int(value) != value:
                raise ValueError(field["label"] + " must be a whole number")
            if float(value).is_integer():
                value = int(value)
        old = value_at(registry, path)
        if old == value:
            continue
        parent = value_at(updated, path[:-1])
        parent[path[-1]] = value
        differences.append({"path": path, "before": old, "after": value})
    if not differences:
        raise ValueError("No preset values changed")
    for character in updated["characters"].values():
        low, high = character["duration_minutes"]
        if low > high:
            raise ValueError(
                "Minimum estimated time cannot exceed maximum estimated time"
            )
        ages = character.get("party_age_years", [])
        if ages and ages[0] > ages[1]:
            raise ValueError("Minimum child age cannot exceed maximum child age")
    keep = updated["defaults"]["keep_per_start_character"]
    if keep["target"] > keep["maximum"]:
        raise ValueError("Target route count cannot exceed the maximum")
    bike = updated["time_models"]["bike"]
    if (
        bike["minimum_kmh"] > bike["maximum_kmh"]
        or bike["unknown_flat_kmh_bounds"][0] > bike["unknown_flat_kmh_bounds"][1]
    ):
        raise ValueError("Bicycle speed bounds must be in increasing order")
    gradients = [
        band["max_absolute_gradient"]
        for band in bike["gradient_bands"]
        if band["max_absolute_gradient"] is not None
    ]
    if any(a >= b for a, b in pairwise(gradients)):
        raise ValueError("Gradient bands must be strictly increasing")
    updated["preset_version"] = "admin-" + content_hash(updated)[:12]
    if registry["time_models"] != updated["time_models"]:
        updated["time_model_version"] = (
            "admin-time-" + content_hash(updated["time_models"])[:12]
        )
    affected = [
        key
        for key in updated["characters"]
        if configuration_hash(registry["characters"][key], registry)
        != configuration_hash(updated["characters"][key], updated)
    ]
    return {
        "registry": updated,
        "content_hash": content_hash(updated),
        "changes": differences,
        "affected_characters": affected,
        "feasibility_review_required": True,
        "time_calibration_review_required": True,
        "time_model_changed": registry["time_models"] != updated["time_models"],
    }


def write_atomic(path: Path, registry: dict) -> None:
    import uuid

    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".pending")
    try:
        temporary.write_text(
            yaml.safe_dump(registry, sort_keys=False, allow_unicode=True),
            encoding="utf-8",
            newline="\n",
        )
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
