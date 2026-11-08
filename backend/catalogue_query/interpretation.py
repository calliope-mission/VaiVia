"""One extraction call, then code-owned defaults, resolution and validation.

Drafts contain names/observations, never raw identifiers, queries, or templates.
Coordinates stay in the caller and are never included in a model request.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict
from vaivia_routes.catalogue import normalized_name
from vaivia_routes.catalogue_contract import UNITS, Condition, SearchSpec


class DraftCondition(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    logic: Literal["all", "any", "not"] | None = None
    attribute: (
        Literal[
            "est_min",
            "distance_m",
            "ascent_m",
            "possible_asphalt_share",
            "paved_share",
            "visits_type",
            "visits_poi",
            "target_type",
            "target_poi",
            "visits_order",
            "uses_trail",
            "start_parking",
            "max_sac",
            "max_mtb",
            "shape",
        ]
        | None
    ) = None
    op: Literal["<=", "<", ">=", ">", "=", "between"] = "="
    number: float | None = None
    text: str | None = None
    range: list[float] | None = None
    order: list[str] | None = None
    unit: Literal["m", "km", "min", "h", "share", "percent", "grade"] | None = None
    scope: (
        Literal[
            "whole", "outbound", "return", "every_leg", "any_leg", "start", "itinerary"
        ]
        | None
    ) = None
    pace: Literal["adult", "child", "bike"] | None = None
    duration_kind: Literal["target", "cap", "exact"] | None = None
    evidence: str = ""
    children: list[DraftCondition] = []


class DraftDemand(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_span: str | None = None
    activity: Literal["walk", "bike"] | None = None
    character: str | None = None
    party: Literal["children", "adults"] | None = None
    age: int | None = None
    destination: Literal["peak", "restaurant"] | None = None
    place_phrase: str | None = None
    place_kind: Literal["start", "municipality", "area"] | None = None
    near_me: bool = False
    conditions: list[DraftCondition] = []
    preference: Literal["closest_time", "easiest", "most_woodland", "least_road"] = (
        "closest_time"
    )
    semantic_preference: str | None = None
    relative_card: int | None = None
    relative_metric: Literal["est_min", "distance_m", "ascent_m"] | None = None


class Interpretation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation: Literal[
        "find_routes",
        "route_details",
        "compare_routes",
        "explain_match",
        "map_focus",
        "start_facts",
        "unsupported",
        "clarify",
    ] = "find_routes"
    refine: bool = False
    reset: bool = False
    demands: list[DraftDemand] = []
    selected_cards: list[int] = []
    requested_fields: list[
        Literal[
            "metrics",
            "surface",
            "difficulty",
            "destination",
            "opening_hours",
            "creation",
            "compatibility",
            "nearby_pois",
            "trails",
            "habitats",
            "parking",
            "transit",
        ]
    ] = []
    clarification: str | None = None
    observations: list[str] = []


@dataclass(frozen=True)
class DemandResult:
    specs: tuple[SearchSpec, ...] = ()
    outcome: str = "ready"
    message: str | None = None
    semantic_texts: tuple[str | None, ...] = ()
    operation: str = "find_routes"
    selected_cards: tuple[int, ...] = ()
    requested_fields: tuple[str, ...] = ()


def choose_character(draft: DraftDemand, registry: dict) -> str | None:
    def matches(config):
        if draft.activity and config["activity"] != draft.activity:
            return False
        if (draft.party == "children" or draft.age is not None) and config.get(
            "party"
        ) != "kids":
            return False
        if draft.party == "adults" and config.get("party") == "kids":
            return False
        fields = {r["field"]: r["value"] for r in config["rules"]}
        grouped = (
            draft.party == "children"
            or draft.age is not None
            or draft.activity == "bike"
        )
        if (
            not grouped
            and draft.destination == "peak"
            and not (
                fields.get("features") == "peak" or "peak" in fields.get("features", [])
            )
        ):
            return False
        if (
            not grouped
            and draft.destination == "restaurant"
            and fields.get("food_destination") is not True
        ):
            return False
        return True

    if draft.character in registry["characters"] and matches(
        registry["characters"][draft.character]
    ):
        return draft.character
    if draft.activity == "walk" and not (
        draft.party or draft.age is not None or draft.destination
    ):
        return None
    if draft.activity or draft.party or draft.age is not None or draft.destination:
        return next(
            (key for key, config in registry["characters"].items() if matches(config)),
            None,
        )
    return None


def normalize_condition(
    draft: DraftCondition,
    index: str,
    message: str,
    pois: list[dict],
    pace: str,
    origin: str,
    default_time_scope: str = "whole",
) -> Condition:
    if not draft.logic and (
        not draft.evidence
        or normalized_name(draft.evidence) not in normalized_name(message)
    ):
        raise ValueError("condition evidence not present in the user turn")
    if draft.logic:
        if draft.scope not in (None, "whole", "itinerary"):
            raise ValueError("Please state the leg for each condition in this group.")
        children = tuple(
            normalize_condition(
                c, index + "." + str(i), message, pois, pace, origin, default_time_scope
            )
            for i, c in enumerate(draft.children)
        )
        result = Condition(
            index,
            logic=draft.logic,
            children=children,
            origin=origin,
            relaxable=all(c.relaxable for c in children),
        )
    else:
        if draft.attribute is None:
            raise ValueError("missing condition attribute")
        if draft.attribute in UNITS:
            literal = normalized_name(draft.evidence)
            numbers = [float(n) for n in re.findall(r"\d+(?:\.\d+)?", literal)]
            words = {
                "zero": 0,
                "one": 1,
                "two": 2,
                "three": 3,
                "four": 4,
                "five": 5,
                "six": 6,
                "half": 0.5,
            }
            numbers.extend(
                v
                for word, v in words.items()
                if re.search(r"\b" + word + r"\b", literal)
            )
            observed = draft.range if draft.op == "between" else [draft.number]
            qualitative_surface = draft.attribute in (
                "possible_asphalt_share",
                "paved_share",
            ) and re.search(r"no |without |unpaved", literal)
            qualitative_grade = (
                draft.attribute == "max_sac"
                and literal in ("easy", "gentle", "simple")
                and draft.number == 1
            )
            if (
                not qualitative_surface
                and not qualitative_grade
                and any(
                    value is None
                    or not any(
                        abs(value - n) < 1e-9
                        or (
                            draft.unit == "share"
                            and "%" in literal
                            and abs(value - n / 100) < 1e-9
                        )
                        for n in numbers
                    )
                    for value in observed
                )
            ):
                raise ValueError(
                    "numeric condition is not supported by its literal evidence"
                )
        value = (
            draft.range
            if draft.op == "between"
            else (
                draft.order
                if draft.attribute == "visits_order"
                else draft.number if draft.attribute in UNITS else draft.text
            )
        )
        unit = draft.unit
        if unit in ("km", "h", "percent"):
            factor = {"km": 1000, "h": 60, "percent": 0.01}[unit]
            value = (
                [v * factor for v in value]
                if isinstance(value, list)
                else value * factor
            )
            unit = {"km": "m", "h": "min", "percent": "share"}[unit]
        if draft.attribute in ("visits_poi", "target_poi"):
            matches = [
                p["id"]
                for p in pois
                if normalized_name(draft.text or "")
                in [
                    normalized_name(n)
                    for n in (p.get("name", ""), *p.get("search_names", "").split("|"))
                ]
                and draft.text
            ]
            if len(matches) != 1:
                raise ValueError("named POI is unknown or ambiguous")
            value = matches[0]
        if draft.attribute == "visits_order":
            resolved = []
            types = {
                "Peak",
                "FoodVenue",
                "Playground",
                "Viewpoint",
                "DrinkingWater",
                "Toilets",
                "Bench",
            }
            for target in value or []:
                if target in types:
                    resolved.append(target)
                    continue
                matches = [
                    p["id"]
                    for p in pois
                    if normalized_name(target)
                    in [
                        normalized_name(n)
                        for n in (
                            p.get("name", ""),
                            *p.get("search_names", "").split("|"),
                        )
                    ]
                ]
                if len(matches) != 1:
                    raise ValueError("ordered POI is unknown or ambiguous")
                resolved.append(matches[0])
            value = resolved
        if draft.attribute == "est_min" and draft.duration_kind == "cap":
            draft = draft.model_copy(update={"op": "<="})
        if draft.attribute == "est_min" and draft.duration_kind == "target":
            if not isinstance(value, (int, float)) or draft.op == "between":
                raise ValueError("duration target needs one numeric " "value")
            value = [value * 0.75, value * 1.25]
            draft = draft.model_copy(update={"op": "between"})
        scope = draft.scope or (
            "every_leg"
            if draft.attribute
            in ("possible_asphalt_share", "paved_share", "max_sac", "max_mtb")
            else (
                "any_leg"
                if draft.attribute.startswith("visits")
                else (
                    "start"
                    if draft.attribute == "start_parking"
                    else default_time_scope if draft.attribute == "est_min" else "whole"
                )
            )
        )
        result = Condition(
            index,
            draft.attribute,
            draft.op,
            value,
            unit,
            scope,
            pace,
            origin,
            relaxable=draft.attribute
            not in ("visits_poi", "target_poi", "target_type", "max_sac", "max_mtb"),
        )
    result.validate()
    return result


def _leaf_conditions(conditions):
    return [
        leaf
        for c in conditions
        for leaf in (_leaf_conditions(c.children) if c.logic else [c])
    ]


def clarification_text(observation: str | None) -> str:
    """A model selects what is missing; code owns public clarification copy."""
    value = (observation or "").casefold()
    if any(word in value for word in ("where", "start", "location")):
        return "Which reviewed start would you like to use?"
    if any(word in value for word in ("time", "duration", "minute", "hour")):
        return "How long would you like to spend moving, including the return?"
    if any(word in value for word in ("age", "child", "kid", "group")):
        return "Who is going, and how old are the children?"
    return (
        "Would you like a family walk, bike ride, "
        "peak outing or nature walk to a food venue?"
    )


def normalize(
    draft: Interpretation,
    message: str,
    registry: dict,
    starts: list[dict],
    pois: list[dict],
    release_id: str,
    *,
    previous: tuple[SearchSpec, ...] = (),
    cards: list[dict] | None = None,
    near_start_ids: tuple[str, ...] | None = None,
    turn: int = 1,
) -> DemandResult:
    if draft.operation in ("unsupported", "clarify"):
        return DemandResult(
            outcome=draft.operation,
            message=(
                (
                    "This request is outside the reviewed "
                    "catalogue's supported questions. Choose a "
                    "family walk, bike ride, peak outing or "
                    "nature walk to a food venue."
                )
                if draft.operation == "unsupported"
                else clarification_text(draft.clarification)
            ),
        )
    if draft.operation == "start_facts":
        return DemandResult(
            operation="start_facts",
            requested_fields=tuple(draft.requested_fields or ["transit"]),
        )
    if draft.operation != "find_routes":
        if (
            not cards
            or not draft.selected_cards
            or any(i < 1 or i > len(cards) for i in draft.selected_cards)
        ):
            return DemandResult(
                outcome="clarify", message="Select a displayed route first."
            )
        return DemandResult(
            operation=draft.operation,
            selected_cards=tuple(draft.selected_cards),
            requested_fields=tuple(draft.requested_fields or ["metrics"]),
        )
    if draft.reset and re.search(
        r"\b(?:start over|new search|reset|forget (?:that|the previous)|start again)\b",
        normalized_name(message),
    ):
        previous = ()
    if re.search(
        r"(?:only using|entirely on|exclusively (?:on|via)) (?:official )?trail",
        normalized_name(message),
    ):
        return DemandResult(
            outcome="clarify",
            message=(
                "I can check whether a route uses a trail, but cannot confirm it "
                "stays entirely on that "
                "trail."
            ),
        )
    if len(draft.demands) > 4:
        return DemandResult(
            outcome="unsupported",
            message="At most four alternative outing groups are supported.",
        )
    if not draft.demands:
        return DemandResult(
            outcome="clarify",
            message=(
                "Choose a walk with kids, bike loop, peak outing or restaurant " "walk."
            ),
        )
    specs = []
    semantic = []
    for group, demand in enumerate(draft.demands):
        prior = previous[group] if group < len(previous) else None
        selected = None
        if demand.relative_card is not None:
            if not cards or not 1 <= demand.relative_card <= len(cards):
                return DemandResult(
                    outcome="clarify",
                    message=("Select a displayed route to " "refine."),
                )
            selected = cards[demand.relative_card - 1]
            index = selected.get("catalogue_group", 1) - 1
            if not 0 <= index < len(previous):
                return DemandResult(
                    outcome="clarify",
                    message=("The selected route's search context is " "unavailable."),
                )
            prior = previous[index]
        if demand.age is not None and not 1 <= demand.age <= 120:
            return DemandResult(
                outcome="clarify",
                message=(
                    "The current family preset is for ages 5–8. Please clarify "
                    "the group or choose another assessed "
                    "outing."
                ),
            )
        if demand.activity == "bike" and (
            demand.party == "children" or demand.age is not None
        ):
            return DemandResult(
                outcome="unsupported",
                message=(
                    "The current bicycle character is recreational mountain "
                    "biking; family cycling has not been "
                    "assessed."
                ),
            )
        character = choose_character(demand, registry) or (
            prior.character_id if prior else None
        )
        if character is None:
            return DemandResult(
                outcome="clarify",
                message=(
                    "Which catalogue outing would you like: family, bike, peak "
                    "or restaurant?"
                ),
            )
        config = registry["characters"][character]
        ages = config.get("party_age_years")
        if demand.age is not None and ages and not ages[0] <= demand.age <= ages[1]:
            return DemandResult(
                outcome="clarify",
                message=(
                    f"This family preset is assessed for ages {ages[0]} to "
                    f"{ages[1]}. Please clarify the group or choose another "
                    "assessed outing."
                ),
            )
        pace = (
            "bike"
            if config["activity"] == "bike"
            else "child" if config.get("party") == "kids" else "adult"
        )
        scope = "outbound" if config["duration_basis"] == "outbound_only" else "whole"
        ids = prior.start_ids if prior else ()
        label = prior.start_label if prior else None
        if demand.near_me:
            if near_start_ids is None:
                return DemandResult(
                    outcome="clarify",
                    message="Share a location to find nearby reviewed starts.",
                )
            if not near_start_ids:
                return DemandResult(
                    outcome="no_match",
                    message=(
                        "No reviewed start is within 10 km of the " "supplied location."
                    ),
                )
            ids = near_start_ids
            label = None
        elif demand.place_phrase:
            phrase = normalized_name(demand.place_phrase)
            matches = [
                s
                for s in starts
                if phrase
                in [
                    normalized_name(v)
                    for v in [s.get("name", s["id"]), *s.get("aliases", [])]
                ]
            ]
            if not matches and phrase == "alzano":
                matches = [s for s in starts if s["id"] == "alzano_lombardo"]
            area = [
                s
                for s in starts
                if normalized_name(s.get("municipality_name", "")) == phrase
            ]
            if demand.place_kind in ("municipality", "area"):
                matches = area
            elif not matches:
                matches = area
            if not matches:
                return DemandResult(
                    outcome="unknown_start",
                    message="That place is outside the reviewed catalogue starts.",
                )
            approved = [s for s in matches if s.get("review_status") == "approved"]
            if not approved:
                return DemandResult(
                    outcome="start_awaiting_review",
                    message="That start access is awaiting review.",
                )
            if len(approved) > 1 and not area:
                return DemandResult(
                    outcome="clarify",
                    message=(
                        "That start name is ambiguous. Please choose a named " "access."
                    ),
                )
            ids = tuple(s.get("start_id", s["id"]) for s in approved)
            label = None
        conditions = list(prior.conditions) if prior else []
        if prior is None or character != prior.character_id:
            lo, hi = config["duration_minutes"]
            conditions = [
                c for c in conditions if not c.origin.startswith("character:")
            ]
            conditions.append(
                Condition(
                    "character_time",
                    "est_min",
                    "between",
                    [lo, hi],
                    "min",
                    scope,
                    pace,
                    "character:" + character,
                    False,
                )
            )
        try:
            normalized = [
                normalize_condition(
                    c, f"turn{turn}.{i}", message, pois, pace, f"turn:{turn}", scope
                )
                for i, c in enumerate(demand.conditions)
            ]
            if demand.destination:
                normalized.append(
                    Condition(
                        f"turn{turn}.destination",
                        (
                            "visits_type"
                            if demand.destination == "peak"
                            else "target_type"
                        ),
                        "=",
                        "Peak" if demand.destination == "peak" else "FoodVenue",
                        scope="itinerary",
                        origin=f"turn:{turn}",
                        relaxable=False,
                    )
                )
            # Deterministic interpretation of the common explicit exclusion phrases.
            literal = normalized_name(message)
            if len(draft.demands) > 1 and re.search(
                r"no (?:asphalt|paving|paved)|\d+\s*%", literal
            ):
                if any(
                    not d.request_span or normalized_name(d.request_span) not in literal
                    for d in draft.demands
                ):
                    raise ValueError(
                        "Please clarify which alternative outing the "
                        "surface condition applies to."
                    )
                remainder = literal
                for d in draft.demands:
                    remainder = remainder.replace(
                        normalized_name(d.request_span), " ", 1
                    )
                literal = normalized_name(demand.request_span) + " " + remainder
            surface = None
            if re.search(r"no (?:asphalt|blacktop)|without asphalt", literal):
                surface = ("possible_asphalt_share", 0.2)
            if re.search(r"no (?:paving|paved)|without paved", literal):
                surface = ("paved_share", 0)
            zero = re.search(
                (
                    "(?:absolutely|strictly|exactly)?\\s*(\\d+(?:\\.\\d+)?)\\s*%"
                    "\\s*(?:asphalt)?"
                ),
                literal,
            )
            if zero and (
                "asphalt" in literal
                or (
                    prior
                    and any(
                        c.attribute == "possible_asphalt_share"
                        for c in _leaf_conditions(prior.conditions)
                    )
                )
            ):
                surface = ("possible_asphalt_share", float(zero.group(1)) / 100)
            if surface:
                normalized = [c for c in normalized if c.attribute != surface[0]]
                explicit_scope = "every_leg"
                for candidate in demand.conditions:
                    if candidate.attribute == surface[0] and candidate.scope in (
                        "outbound",
                        "return",
                        "whole",
                    ):
                        words = {
                            "outbound": ("outbound", "one way"),
                            "return": ("return", "way back"),
                            "whole": ("overall", "whole outing", "combined"),
                        }[candidate.scope]
                        if any(w in literal for w in words):
                            explicit_scope = candidate.scope
                normalized.append(
                    Condition(
                        f"turn{turn}.surface",
                        surface[0],
                        "<=",
                        surface[1],
                        "share",
                        explicit_scope,
                        pace,
                        f"turn:{turn}",
                    )
                )
            replaced = {(c.attribute, c.scope, c.op) for c in normalized if not c.logic}
            conditions = [
                old
                for old in conditions
                if old.origin.startswith("character:")
                or old.logic
                or (old.attribute, old.scope, old.op) not in replaced
            ]
            conditions.extend(normalized)
            if demand.relative_card is not None:
                if (
                    not cards
                    or demand.relative_card < 1
                    or demand.relative_card > len(cards)
                ):
                    raise ValueError("relative request needs a verified displayed card")
                metric = demand.relative_metric or "est_min"
                reference = cards[demand.relative_card - 1]
                value = reference.get(
                    "estimated_minutes" if metric == "est_min" else metric
                )
                if value is None:
                    raise ValueError("selected card has no comparable metric")
                conditions.append(
                    Condition(
                        f"turn{turn}.relative",
                        metric,
                        "<",
                        value,
                        UNITS[metric],
                        scope,
                        pace,
                        f"turn:{turn}",
                    )
                )
            spec = SearchSpec(
                character,
                release_id,
                conditions=tuple(conditions),
                start_ids=ids,
                start_label=label,
                preference=demand.preference,
                semantic_preference=demand.semantic_preference
                or (prior.semantic_preference if prior else None),
                exclude_route_ids=tuple(
                    dict.fromkeys(
                        [
                            *(prior.exclude_route_ids if prior else ()),
                            *([selected["id"]] if selected else []),
                        ]
                    )
                ),
            )
            spec.validate()
            specs.append(spec)
            semantic.append(spec.semantic_preference)
        except (ValueError, TypeError) as exc:
            return DemandResult(outcome="clarify", message=str(exc))
    return DemandResult(tuple(specs), semantic_texts=tuple(semantic))
