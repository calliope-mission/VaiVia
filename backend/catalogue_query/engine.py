"""Shared bounded execution, recheck, ranking, diversity and rendering.

An arm changes query construction and controller scheduling only. All returned
facts are re-read from PostGIS; database/provider failures are never no-match.
"""

from __future__ import annotations

import asyncio
import json
import math
import re
from dataclasses import asdict, dataclass, field, replace
from typing import Protocol

from vaivia_routes.catalogue_contract import (
    Condition,
    SearchSpec,
    Verdict,
    classify,
    eligible,
    evaluate,
    metric,
    scoped_legs,
)
from vaivia_routes.catalogue_projection import measures

from .compiler import QueryPlan, compile_spec, lower
from .errors import CapabilityGap, Unavailable
from .guard import CypherGuard, GuardRejected
from .interpretation import Interpretation, clarification_text, normalize
from .model import (
    Action,
    AuthoredQuery,
    Budget,
    GroundedAnswer,
    Model,
    ModelUnavailable,
)


class Store(Protocol):
    async def context(self) -> dict: ...
    async def execute(self, plan: QueryPlan) -> list[dict]: ...
    async def hydrate(self, refs: list[dict], release_id: str) -> list[dict]: ...
    async def card(self, record: dict, spec: SearchSpec) -> dict: ...


@dataclass
class TurnResult:
    outcome: str
    text: str
    specs: tuple[SearchSpec, ...] = ()
    cards: list[dict] = field(default_factory=list)
    alternatives: list[dict] = field(default_factory=list)
    reading: list[dict] = field(default_factory=list)
    groups: list[dict] = field(default_factory=list)
    observations: list[dict] = field(default_factory=list)
    plans: list[dict] = field(default_factory=list)
    ranking_status: str = "structured"
    focus: dict | None = None
    facts: list[dict] = field(default_factory=list)

    def payload(self) -> dict:
        return {
            "kind": "loop_search",
            "catalogue": True,
            "loops": self.cards,
            "total_loops": len(self.cards),
            "alternatives": self.alternatives,
            "reading": self.reading,
            "catalogue_answer": self.text,
            "outcome": self.outcome,
            "catalogue_groups": self.groups,
            "ranking_status": self.ranking_status,
            "catalogue_facts": self.facts,
            "no_match_reasons": [
                o["message"] for o in self.observations if o.get("message")
            ],
            **({"map_focus": self.focus} if self.focus else {}),
        }


def condition_text(c: Condition) -> str:
    if c.logic:
        return (
            ("NOT " if c.logic == "not" else "")
            + "("
            + (" AND " if c.logic == "all" else " OR ").join(
                condition_text(x) for x in c.children
            )
            + ")"
        )
    label = {
        "est_min": "Estimated moving time",
        "possible_asphalt_share": "Possible asphalt",
        "paved_share": "All paving",
        "distance_m": "Distance",
        "ascent_m": "Ascent",
        "max_sac": "Maximum walking grade",
        "max_mtb": "Maximum MTB grade",
        "target_type": "Design destination",
        "target_poi": "Design destination",
        "visits_type": "Reached place type",
        "visits_poi": "Required visit",
    }.get(c.attribute, c.attribute.replace("_", " "))
    value = c.value
    if c.unit == "share":
        value = f"{100*value:g}%"
    elif isinstance(value, (tuple, list)):
        value = "–".join(
            f"{v:g}" if isinstance(v, (float, int)) else str(v) for v in value
        )
    suffix = (
        " estimated min" if c.attribute == "est_min" else " m" if c.unit == "m" else ""
    )
    surface_note = (
        ("; untagged surface and generic paving count " "toward this limit")
        if c.attribute == "possible_asphalt_share"
        else (
            "; includes all paving and untagged surface"
            if c.attribute == "paved_share"
            else ""
        )
    )
    scope = {
        "whole": "whole outing",
        "itinerary": "whole outing",
        "every_leg": "every leg separately",
        "outbound": "outbound leg",
        "return": "return leg",
    }.get(c.scope, c.scope.replace("_", " "))
    return (
        f"{label} {c.op} {value}{suffix}; {scope}"
        + (f"; {c.pace} pace" if c.attribute == "est_min" else "")
        + surface_note
    )


def difference_text(record: dict, condition: Condition, verdict: str) -> str:
    required = condition_text(condition)
    legs = scoped_legs(record, condition.scope)
    if condition.attribute in ("possible_asphalt_share", "paved_share"):
        keys = ("asphalt", "paved_generic", "untagged") + (
            ("paved_other",) if condition.attribute == "paved_share" else ()
        )
        selected = legs
        if condition.scope == "whole" and legs:
            selected = [
                {
                    "role": "whole outing",
                    "distance_m": sum(leg["distance_m"] for leg in legs),
                    "surface": {
                        k: sum(leg["surface"].get(k, 0) for leg in legs) for k in keys
                    },
                }
            ]

        def observed_surface(leg):
            percent = (
                100 * sum(leg["surface"].get(k, 0) for k in keys) / leg["distance_m"]
            )
            return leg["role"].replace("_", " ") + f" {percent:.6g}%"

        actual = (
            "; ".join(observed_surface(leg) for leg in selected)
            or "surface evidence unknown"
        )
        actual = (
            "possible-asphalt upper bound "
            if condition.attribute == "possible_asphalt_share"
            else "possible-paving upper bound "
        ) + actual
        if verdict == "fail" and all(
            round(
                100 * sum(leg["surface"].get(k, 0) for k in keys) / leg["distance_m"], 6
            )
            == round(100 * condition.value, 6)
            for leg in selected
        ):
            actual += " (just over the limit)"
    elif condition.attribute in ("distance_m", "ascent_m", "est_min"):
        value = metric(record, condition)
        actual = (
            "unknown"
            if value is None
            else f"{value:.8g}"
            + (" estimated min" if condition.attribute == "est_min" else " m")
        )
        if condition.attribute == "est_min" and condition.pace == "bike" and legs:
            lower = sum(leg["est_min_bike_min"] for leg in legs)
            upper = sum(leg["est_min_bike_max"] for leg in legs)
            actual = f"{lower:.8g}-{upper:.8g} estimated min"
    else:
        actual = "not satisfied" if verdict == "fail" else "evidence unknown"
    return (
        "Recorded "
        + actual
        + "; requested "
        + required
        + ("; cannot verify this limit" if verdict == "unknown" else "")
    )


def readback(
    specs: tuple[SearchSpec, ...], registry: dict, starts: list[dict]
) -> list[dict]:
    names = {s.get("start_id", s["id"]): s.get("name", s["id"]) for s in starts}
    result = []
    for i, s in enumerate(specs):
        prefix = f"group{i+1}."
        result.append(
            {
                "key": prefix + "character",
                "label": f"Outing {i+1}",
                "value": registry["characters"][s.character_id]["description"],
            }
        )
        result.append(
            {
                "key": prefix + "start",
                "label": "Start",
                "value": ", ".join(names.get(v, v) for v in s.start_ids)
                or s.start_label
                or "Reviewed catalogue starts",
            }
        )
        if s.semantic_preference:
            result.append(
                {
                    "key": prefix + "semantic",
                    "label": "Soft preference",
                    "value": s.semantic_preference
                    + " (ranking only; subject to available embeddings)",
                }
            )
        result += [
            {"key": prefix + c.id, "label": "Constraint", "value": condition_text(c)}
            for c in s.conditions
        ]
    return result


def cosine(a: list[float], b: list[float]) -> float:
    if not a or len(a) != len(b) or any(not math.isfinite(x) for x in a + b):
        raise ValueError("invalid embedding")
    d = math.sqrt(sum(x * x for x in a) * sum(x * x for x in b))
    if not d:
        raise ValueError("zero embedding")
    return sum(x * y for x, y in zip(a, b, strict=True)) / d


def rank(
    record: dict, spec: SearchSpec, semantic: dict[str, float] | None = None
) -> tuple:
    legs = (
        record["legs"][:1]
        if spec.character_id == "nature_to_restaurant"
        else record["legs"]
    )
    m = measures(legs)
    if spec.preference == "easiest":
        score = -(m.get("ascent_m") or 0)
    elif spec.preference == "most_woodland":
        score = record.get("forest_share", 0)
    elif spec.preference == "least_road":
        score = -record.get("road_share", 1)
    else:
        target = next(
            (
                sum(c.value) / 2
                for c in spec.conditions
                if c.attribute == "est_min" and c.op == "between"
            ),
            60,
        )
        time_key = (
            "est_min_child"
            if spec.character_id == "family_1h"
            else "est_min_bike" if spec.character_id == "bike_1h" else "est_min_adult"
        )
        score = -abs((m.get(time_key) or 0) - target)
    return (-(semantic or {}).get(record["route_id"], 0), -score, record["route_id"])


def distinct(candidate: dict, selected: list[dict], *, complete: bool) -> bool:
    for old in selected:
        if old["route_id"] == candidate["route_id"]:
            return False
        share = candidate.get("overlaps", {}).get(old["route_id"])
        reverse = old.get("overlaps", {}).get(candidate["route_id"])
        if share is None:
            share = reverse
        if share is None:
            if not complete:
                return False
            share = 0
        if not isinstance(share, (int, float)) or not 0 <= share <= 1 or share >= 0.4:
            return False
    return True


def grounded_text(text: str, cards: list[dict]) -> bool:
    """Conservative prose gate; fixed code rendering remains the fallback."""
    if re.search(
        (
            "https?://|\\b(?:safe|safest|risk.free|guaranteed|open now|is "
            "open|will be open|always "
            "shaded)\\b"
        ),
        text,
        re.I,
    ):
        return False
    allowed = json.dumps(cards, ensure_ascii=False)
    return all(n in allowed for n in re.findall(r"\b\d+(?:[.,]\d+)?\b", text))


class Engine:
    def __init__(
        self,
        store: Store,
        model: Model | None,
        arm: str = "b",
        guard: CypherGuard | None = None,
        embedder=None,
    ):
        if arm not in ("baseline", "a", "b", "c"):
            raise ValueError("unknown arm")
        self.store, self.model, self.arm, self.guard = store, model, arm, guard
        self.embedder = embedder

    async def _model(self, stage, payload, schema, budget):
        if self.model is None:
            raise ModelUnavailable("model_not_configured")
        return await self.model.complete(stage, payload, schema, budget)

    async def _query(
        self,
        spec: SearchSpec,
        budget: Budget,
        plans: list[dict],
        purpose: str = "find_routes",
    ) -> list[dict]:
        if self.arm == "a":
            if self.guard is None:
                raise Unavailable("guard_not_ready")
            contract, _, _ = await asyncio.to_thread(self.guard.prepare, spec)
            payload = {"demand": spec.as_dict(), "predicate_contract": contract}
            for attempt in range(2):
                authored = await self._model("author", payload, AuthoredQuery, budget)
                try:
                    plan = await asyncio.to_thread(
                        self.guard.admit, authored.query, spec
                    )
                    break
                except GuardRejected as exc:
                    budget.events.append(
                        {"kind": "guard", "verdict": "rejected", "category": str(exc)}
                    )
                    if attempt:
                        raise CapabilityGap("guard_rejected") from exc
                    budget.repair()
                    payload["repair_category"] = str(exc)
        elif self.arm == "baseline":
            # Frozen legacy adapter is deliberately narrower than the new registry.
            from .baseline import compile_baseline

            plan = compile_baseline(spec)
        else:
            plan = compile_spec(spec, self.arm)
        budget.tool_call(purpose)
        plans.append(
            {
                "arm": self.arm,
                "query": plan.query,
                "parameters": plan.parameters,
                "hash": plan.digest,
                "demand_hash": plan.demand_hash,
                "purpose": purpose,
                "search_spec": plan.search_spec,
                "readback": plan.readback,
                **({"ir": asdict(lower(spec))} if self.arm == "c" else {}),
            }
        )
        # Neo4j enforces the 500 ms database budget. Local Docker transport
        # includes separate EXPLAIN/read round trips and has its own bound.
        async with asyncio.timeout(budget.remaining):
            refs = await self.store.execute(plan)
        if len(refs) > 100 or len(json.dumps(refs, default=str).encode()) > 131072:
            raise Unavailable("executor_payload_budget")
        # Hydration may reject even a correctly guarded stale graph result.
        async with asyncio.timeout(budget.remaining):
            rows = await self.store.hydrate(refs, spec.release_id)
        if {(r["route_id"], r["version"]) for r in rows} != {
            (r["route_id"], r["version"]) for r in refs
        }:
            raise Unavailable("authoritative_version_mismatch")
        return rows

    async def run(self, message: str, **kwargs) -> TurnResult:
        budget = kwargs.pop("budget", None) or Budget()
        emitted = []
        callback = kwargs.pop("on_cards", None)

        async def ready(result):
            emitted.append(result)
            if callback:
                await callback(result)

        try:
            async with asyncio.timeout(budget.remaining):
                return await self._run(message, budget=budget, on_cards=ready, **kwargs)
        except TimeoutError:
            if emitted:
                emitted[-1].observations.append({"code": "prose_deadline"})
                return emitted[-1]
            return TurnResult(
                "unavailable", ("Catalogue search timed out. Please try " "again.")
            )

    async def _run(
        self,
        message: str,
        *,
        budget: Budget | None = None,
        frozen: tuple[SearchSpec, ...] | None = None,
        previous: tuple[SearchSpec, ...] = (),
        previous_cards: list[dict] | None = None,
        near_start_ids: tuple[str, ...] | None = None,
        turn: int = 1,
        query_only: bool = False,
        on_cards=None,
    ) -> TurnResult:
        budget = budget or Budget()
        plans = []
        try:
            async with asyncio.timeout(budget.remaining):
                context = await self.store.context()
            registry = context["registry"]
            starts = context["starts"]
            if frozen is None:
                draft = await self._model(
                    "interpretation",
                    {
                        "message": message,
                        "characters": registry["characters"],
                        "starts": [
                            {
                                k: s[k]
                                for k in (
                                    "id",
                                    "name",
                                    "aliases",
                                    "review_status",
                                    "municipality_name",
                                )
                                if k in s
                            }
                            for s in starts
                        ],
                        "previous": [s.as_dict() for s in previous],
                        "cards": [
                            {
                                k: c[k]
                                for k in (
                                    "id",
                                    "name",
                                    "distance_m",
                                    "estimated_minutes",
                                    "character",
                                )
                                if k in c
                            }
                            for c in (previous_cards or [])
                        ],
                    },
                    Interpretation,
                    budget,
                )
                if (
                    any(d.relative_card is not None for d in draft.demands)
                    and previous_cards
                ):
                    budget.tool_call("verify_displayed_cards")
                    refs = [
                        {"route_id": c["id"], "version": c["version"]}
                        for c in previous_cards
                    ]
                    rows = await self.store.hydrate(refs, context["release_id"])
                    current = {(r["route_id"], r["version"]): r for r in rows}
                    refreshed = []
                    for card in previous_cards:
                        row = current.get((card["id"], card["version"]))
                        group = card.get("catalogue_group", 1) - 1
                        if (
                            row is None
                            or not 0 <= group < len(previous)
                            or not eligible(row, previous[group])
                        ):
                            raise Unavailable("displayed_card_revoked")
                        refreshed.append(
                            {**card, **await self.store.card(row, previous[group])}
                        )
                    previous_cards = refreshed
                demand = normalize(
                    draft,
                    message,
                    registry,
                    starts,
                    context.get("pois", []),
                    context["release_id"],
                    previous=previous,
                    cards=previous_cards,
                    near_start_ids=near_start_ids,
                    turn=turn,
                )
                if demand.outcome != "ready":
                    return TurnResult(
                        demand.outcome, demand.message or "Please clarify your request."
                    )
                if demand.operation != "find_routes":
                    return await self._inspect(
                        demand, previous, previous_cards or [], budget, context
                    )
                specs = demand.specs
                soft = demand.semantic_texts
            else:
                specs = frozen
                soft = tuple(s.semantic_preference for s in specs)
            for s in specs:
                s.validate()
                if s.character_id not in registry["characters"]:
                    raise CapabilityGap("character_not_registered_in_release")
                if s.release_id != context["release_id"]:
                    raise Unavailable("release_mismatch")
            if self.arm == "a" and not query_only:
                action = await self._model(
                    "controller",
                    {
                        "operation": "find_routes",
                        "state": "validated",
                        "allowed": ["finish"],
                    },
                    Action,
                    budget,
                )
                if action.action != "finish":
                    raise CapabilityGap("controller_invalid_action")
            pools = []
            observations = []
            groups = []
            for i, spec in enumerate(specs):
                rows = await self._query(spec, budget, plans)
                verified = []
                for row in rows:
                    classification = classify(row, spec)
                    if classification is None:
                        # Graph returning a stale/ineligible row is an outage, not a
                        # dropped card.
                        raise Unavailable("authoritative_predicate_mismatch")
                    verified.append((row, classification))
                if not any(c["match_kind"] == "strict" for _, c in verified):
                    relaxable = [
                        c
                        for c in spec.conditions
                        if not c.origin.startswith("character:")
                    ]
                    if relaxable:
                        scope_spec = replace(
                            spec,
                            conditions=tuple(
                                c
                                for c in spec.conditions
                                if c.origin.startswith("character:")
                            ),
                        )
                        extra = await self._query(
                            scope_spec, budget, plans, purpose="diagnose_no_match"
                        )
                        for r in extra:
                            proof = classify(r, scope_spec)
                            if proof is None or proof["match_kind"] != "strict":
                                raise Unavailable("diagnostic_scope_mismatch")
                        statuses = [
                            {c.id: evaluate(r, c) for c in spec.conditions}
                            for r in extra
                        ]
                        for c in relaxable:
                            count = sum(
                                all(
                                    v == Verdict.PASS
                                    for key, v in state.items()
                                    if key != c.id
                                )
                                for state in statuses
                            )
                            if count:
                                observations.append(
                                    {
                                        "group": i,
                                        "code": "blocking_condition",
                                        "condition": c.id,
                                        "count": count,
                                        "message": condition_text(c)
                                        + (
                                            f": removing this user condition "
                                            f"yields {count} evidenced candidates "
                                            "in the bounded catalogue pool."
                                        ),
                                    }
                                )
                        seen = {(r["route_id"], r["version"]) for r, _ in verified}
                        verified += [
                            (r, c)
                            for r in extra
                            if (r["route_id"], r["version"]) not in seen
                            and (c := classify(r, spec)) is not None
                        ]
                semantic_scores = None
                if soft[i]:
                    # Exact re-ranking over eligible rows only; embeddings never
                    # define eligibility.
                    query_vector = context.get("query_vectors", {}).get(soft[i])
                    vectors = context.get("embeddings", {}) or {
                        r["route_id"]: r["embedding_v1"]
                        for r, _ in verified
                        if r.get("embedding_v1")
                        and r.get("embedding_model") == "text-embedding-3-small"
                        and r.get("embedding_dimensions") == 1536
                    }
                    if (
                        query_vector is None
                        and self.embedder
                        and not query_only
                        and all(r["route_id"] in vectors for r, _ in verified)
                    ):
                        try:
                            query_vector = await self.embedder(soft[i], budget)
                        except (ModelUnavailable, ValueError):
                            query_vector = None
                    if query_vector is not None and all(
                        r["route_id"] in vectors for r, _ in verified
                    ):
                        semantic_scores = {
                            r["route_id"]: cosine(query_vector, vectors[r["route_id"]])
                            for r, _ in verified
                        }
                    else:
                        observations.append(
                            {
                                "group": i,
                                "code": "ranking_unavailable",
                                "message": (
                                    "Semantic ranking unavailable; ranked by "
                                    "catalogue attributes."
                                ),
                            }
                        )
                verified.sort(key=lambda rc: rank(rc[0], spec, semantic_scores))
                strict = [x for x in verified if x[1]["match_kind"] == "strict"]
                pool = strict or verified
                pools.append(pool)
                groups.append(
                    {
                        "group": i + 1,
                        "character": spec.character_id,
                        "outcome": "match" if strict else "no_match",
                        "eligible_count": len(strict),
                    }
                )
                if not strict:
                    differences = {
                        d["id"]: d["status"]
                        for _, c in verified
                        for d in c["differences"]
                    }
                    messages = [
                        condition_text(c) + ": " + differences[c.id]
                        for c in spec.conditions
                        if c.id in differences
                    ]
                    observations.append(
                        {
                            "group": i,
                            "code": "no_match",
                            "message": "No approved route meets all constraints."
                            + (
                                " Differences: " + "; ".join(messages)
                                if messages
                                else (
                                    " The catalogue has no evidenced match for "
                                    "this character and "
                                    "start."
                                )
                            ),
                        }
                    )
            selected = []
            matches = []
            alternatives = []
            # Round-robin the groups, strict matches first, with one global diversity
            # gate.
            for kind in ("strict", "alternative"):
                offsets = [0] * len(pools)
                while len(selected) < 3:
                    progress = False
                    for i, pool in enumerate(pools):
                        options = [x for x in pool if x[1]["match_kind"] == kind]
                        while offsets[i] < len(options):
                            row, c = options[offsets[i]]
                            offsets[i] += 1
                            if not distinct(
                                row,
                                selected,
                                complete=context.get("overlap_complete", False),
                            ):
                                continue
                            card = await self.store.card(row, specs[i])
                            card.update(
                                match_status=(
                                    "match" if kind == "strict" else "alternative"
                                ),
                                catalogue_group=i + 1,
                                start_id=row["start"]["id"],
                                differences=[
                                    difference_text(
                                        row,
                                        next(
                                            x
                                            for x in specs[i].conditions
                                            if x.id == d["id"]
                                        ),
                                        d["status"],
                                    )
                                    for d in c["differences"]
                                ],
                            )
                            selected.append(row)
                            (matches if kind == "strict" else alternatives).append(card)
                            progress = True
                            break
                        if len(selected) >= 3:
                            break
                    if not progress:
                        break
            outcome = "match" if matches else "no_match"
            if matches and any(g["outcome"] != "match" for g in groups):
                outcome = "partial_match"
            text = (
                f"Found {len(matches)} approved catalogue routes that meet the request."
                if matches
                else "No approved catalogue route meets all the constraints."
            )
            if alternatives:
                text += (
                    " "
                    f"{len(alternatives)}"
                    " alternatives are labelled with their "
                    "differences."
                )
            if len(groups) > 1:
                text += " Results are grouped by outing."
            # A/B always observe results; C invokes its controller on exceptions only.
            if not query_only and (
                self.arm in ("a", "b")
                or (self.arm == "c" and (outcome != "match" or any(soft)))
            ):
                for _step in range(3):
                    action = await self._model(
                        "controller",
                        {
                            "operation": "find_routes",
                            "outcome": outcome,
                            "cards": [
                                {
                                    "id": c["id"],
                                    "name": c.get("name"),
                                    "match_status": c["match_status"],
                                }
                                for c in matches + alternatives
                            ],
                            "observations": observations,
                            "allowed": [
                                "finish",
                                "inspect",
                                "clarify",
                                "diagnose_no_match",
                            ],
                        },
                        Action,
                        budget,
                    )
                    if action.action == "finish":
                        break
                    if action.action == "clarify" and action.question:
                        return TurnResult(
                            "clarify",
                            clarification_text(action.question),
                            specs=previous,
                            plans=plans,
                        )
                    if action.action == "diagnose_no_match":
                        if matches:
                            raise CapabilityGap("diagnose_requires_no_match")
                        budget.tool_call("diagnose_no_match")
                        observations.append(
                            {
                                "code": "diagnosis",
                                "message": (
                                    "Only character-approved routes with one "
                                    "explicitly labelled user-condition "
                                    "difference can be "
                                    "alternatives."
                                ),
                            }
                        )
                    elif action.action == "inspect":
                        displayed = matches + alternatives
                        if action.card is None or not 1 <= action.card <= len(
                            displayed
                        ):
                            raise CapabilityGap("inspect_requires_verified_card")
                        c = displayed[action.card - 1]
                        budget.tool_call("route_details")
                        verified_rows = await self.store.hydrate(
                            [{"route_id": c["id"], "version": c["version"]}],
                            specs[c["catalogue_group"] - 1].release_id,
                        )
                        if len(verified_rows) != 1 or not eligible(
                            verified_rows[0], specs[c["catalogue_group"] - 1]
                        ):
                            raise Unavailable("inspected_card_changed")
                        observations.append(
                            {
                                "code": "detail",
                                "card": action.card,
                                "distance_m": c["distance_m"],
                                "estimated_minutes": c["estimated_minutes"],
                            }
                        )
                    else:
                        raise CapabilityGap("controller_invalid_action")
                else:
                    raise CapabilityGap("controller_did_not_finish")
            if on_cards:
                await on_cards(
                    TurnResult(
                        outcome,
                        text,
                        specs,
                        matches,
                        alternatives,
                        readback(specs, registry, starts),
                        groups,
                        observations,
                        plans,
                    )
                )
            # The same final model call is used by every arm. It can compose
            # verified sentences; any added wording falls back to code copy.
            sentences = [text]
            for c in matches + alternatives:
                sentences.append(
                    f"{c.get('name', c['id'])}"
                    ": estimated moving time "
                    f"{round(c['estimated_minutes'])}"
                    " min "
                    "("
                    f"{c['duration_basis'].replace('_', ' ')}"
                    ")."
                )
                if c.get("venue"):
                    hours = c["venue"].get("tags", {}).get("opening_hours")
                    sentences.append(
                        "Listed opening hours: " + hours + "."
                        if hours
                        else "Opening hours unknown — check before you go."
                    )
            if (
                not query_only
                and self.model is not None
                and budget.models < budget.max_models
            ):
                try:
                    answer = await self._model(
                        "answer", {"sentences": sentences}, GroundedAnswer, budget
                    )
                    tail = answer.text.strip()
                    count = 0
                    while tail and count < 6:
                        sentence = next(
                            (
                                v
                                for v in sorted(sentences, key=len, reverse=True)
                                if tail.startswith(v)
                            ),
                            None,
                        )
                        if sentence is None:
                            break
                        tail = tail[len(sentence) :].strip()
                        count += 1
                    if not tail and count and answer.text.startswith(sentences[0]):
                        text = answer.text
                    else:
                        observations.append({"code": "prose_rejected"})
                except ModelUnavailable:
                    observations.append({"code": "prose_unavailable"})
            return TurnResult(
                outcome,
                text,
                specs,
                matches,
                alternatives,
                readback(specs, registry, starts),
                groups,
                observations,
                plans,
                (
                    "ranking_unavailable"
                    if any(o.get("code") == "ranking_unavailable" for o in observations)
                    else "structured"
                ),
            )
        except CapabilityGap as exc:
            return TurnResult("unsupported", str(exc), plans=plans)
        except (
            ModelUnavailable,
            Unavailable,
            TimeoutError,
            ValueError,
            KeyError,
        ) as exc:
            # Do not include raw query/provider/database bodies in public output.
            budget.events.append(
                {
                    "kind": "error",
                    "category": type(exc).__name__,
                    **(
                        {"code": str(exc)}
                        if isinstance(exc, (Unavailable, ModelUnavailable))
                        else {}
                    ),
                }
            )
            return TurnResult(
                "unavailable",
                "Catalogue search is unavailable. Please try again.",
                plans=plans,
            )

    async def _inspect(self, demand, previous, cards, budget, context):
        if demand.operation == "start_facts":
            budget.tool_call("start_facts")
            starts = [
                {
                    "id": s["id"],
                    "name": s["name"],
                    "nearby_stop": {
                        k: v
                        for k, v in (s.get("nearest_stop") or {}).items()
                        if k
                        in (
                            "name",
                            "straight_line_m",
                            "walking_distance_m",
                            "walking_access_verified",
                            "service_verified",
                        )
                    },
                    "verified_walk_and_service": bool(
                        s.get("nearest_stop", {}).get("walking_access_verified")
                        and s.get("nearest_stop", {}).get("service_verified")
                    ),
                }
                for s in context["starts"]
                if s.get("review_status") == "approved"
            ]
            from .facts import clean

            descriptions = []
            for start in starts:
                stop = start["nearby_stop"]
                descriptions.append(
                    clean(start["name"])
                    + (
                        ": mapped nearby stop "
                        + clean(stop.get("name") or "unnamed stop")
                        + (
                            (
                                "; walking access and service are verified in the "
                                "source snapshot."
                            )
                            if start["verified_walk_and_service"]
                            else "; walking access or service is unverified."
                        )
                        if stop
                        else ": no nearby transport data."
                    )
                )
            wording = (
                " ".join(descriptions) or "No reviewed start accesses are available."
            )
            wording += " Check current transport timetables before travel."
            return TurnResult(
                "facts",
                wording,
                specs=previous,
                facts=starts,
                reading=[
                    {
                        "key": "operation",
                        "label": "Operation",
                        "value": "Read reviewed start/transport facts; no route search",
                    }
                ],
            )
        selected = [cards[i - 1] for i in demand.selected_cards]
        refs = [{"route_id": c["id"], "version": c["version"]} for c in selected]
        if not previous:
            return TurnResult("clarify", "Search for a catalogue outing first.")
        budget.tool_call(demand.operation)
        rows = await self.store.hydrate(refs, previous[0].release_id)
        if {(r["route_id"], r["version"]) for r in rows} != {
            (r["route_id"], r["version"]) for r in refs
        }:
            raise Unavailable("stale_selected_card")
        by_id = {(r["route_id"], r["version"]): r for r in rows}
        for card in selected:
            row = by_id[(card["id"], card["version"])]
            group = card.get("catalogue_group", 1) - 1
            if group >= len(previous) or not eligible(row, previous[group]):
                raise Unavailable("selected_card_revoked")
        if demand.operation == "map_focus":
            return TurnResult(
                "match",
                "Showing the selected catalogue route.",
                specs=previous,
                cards=selected,
                focus={"route_ids": [c["id"] for c in selected]},
            )
        from .facts import inspect

        descriptions = []
        facts = []
        for c in selected:
            record = by_id[(c["id"], c["version"])]
            data, text = inspect(record, list(demand.requested_fields), context)
            facts.append(data)
            descriptions.append(c.get("name", c["id"]) + ": " + text)
        return TurnResult(
            "facts",
            " ".join(descriptions),
            specs=previous,
            cards=[c for c in selected if c.get("match_status") != "alternative"],
            alternatives=[
                c for c in selected if c.get("match_status") == "alternative"
            ],
            facts=facts,
            reading=[
                {
                    "key": "operation",
                    "label": "Operation",
                    "value": "Inspect approved route facts: "
                    + ", ".join(demand.requested_fields),
                }
            ],
        )
