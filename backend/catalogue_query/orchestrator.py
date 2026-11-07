"""Opt-in local chat adapter; keeps the existing SSE/card/map contract."""

from __future__ import annotations

import asyncio
from dataclasses import replace

from vaivia_routes.catalogue_contract import Condition, SearchSpec

from chat.orchestrator import ChatEvent, check_quota
from core.config import get_settings
from core.geo import haversine_m

from .engine import Engine
from .model import Budget, OpenAIModel


def chip_specs(previous: tuple[SearchSpec, ...], chip: dict) -> tuple[SearchSpec, ...]:
    if not previous:
        raise ValueError("Choose an outing before refining it.")
    if set(chip) - {
        "max_hours",
        "max_distance_km",
        "max_ascent_m",
        "surface_exclusions",
        "setting",
    }:
        raise ValueError("Unsupported refinement")
    results = []
    for spec in previous:
        conditions = list(spec.conditions)
        pace = (
            "bike"
            if spec.character_id == "bike_1h"
            else "child" if spec.character_id == "family_1h" else "adult"
        )
        scope = "outbound" if spec.character_id == "nature_to_restaurant" else "whole"
        for key, attr, unit, factor in (
            ("max_hours", "est_min", "min", 60),
            ("max_distance_km", "distance_m", "m", 1000),
            ("max_ascent_m", "ascent_m", "m", 1),
        ):
            if key in chip:
                conditions = [c for c in conditions if c.id != "chip." + attr]
                conditions.append(
                    Condition(
                        "chip." + attr,
                        attr,
                        "<=",
                        chip[key] * factor,
                        unit,
                        scope,
                        pace,
                        "chip",
                    )
                )
        for exclusion in chip.get("surface_exclusions", []):
            if exclusion not in ("asphalt", "paved"):
                raise ValueError("This surface exclusion has no reviewed query field.")
            attr = "possible_asphalt_share" if exclusion == "asphalt" else "paved_share"
            cap = 0.2 if exclusion == "asphalt" else 0
            conditions = [c for c in conditions if c.id != "chip." + attr]
            conditions.append(
                Condition(
                    "chip." + attr, attr, "<=", cap, "share", "every_leg", pace, "chip"
                )
            )
        updated = replace(
            spec,
            conditions=tuple(conditions),
            preference=(
                "most_woodland" if chip.get("setting") == "nature" else spec.preference
            ),
        )
        updated.validate()
        results.append(updated)
    return tuple(results)


class CatalogueOrchestrator:
    def __init__(self, query_store, conversation_store, guard=None, model_factory=None):
        self.store = query_store
        self.conversations = conversation_store
        self.guard = guard
        self.model_factory = model_factory

    async def run(self, user_id, message, conversation_id=None, near=None, chip=None):
        settings = get_settings()
        cid = await self.conversations.ensure_conversation(conversation_id, user_id)
        yield ChatEvent("conversation", {"conversation_id": cid})
        prior = await self.conversations.last_standing(cid) or {}
        previous = tuple(
            SearchSpec.from_dict(s) for s in prior.get("catalogue_search_specs", [])
        )
        cards = prior.get("catalogue_displayed_cards", [])
        await self.conversations.add_message(cid, "user", message)

        async def before():
            await check_quota(self.conversations, user_id)

        async def after(usage, model):
            await self.conversations.record_usage(
                user_id, None, model, usage.input_tokens, usage.output_tokens
            )

        nearest = None
        if near:
            # Location stays here. Only reviewed start IDs enter normalization.
            context = await self.store.context()
            lat, lon = near
            approved = [
                s
                for s in context["starts"]
                if s.get("review_status") == "approved" and s.get("coordinates")
            ]
            distances = [
                (haversine_m((lat, lon), (s["coordinates"][1], s["coordinates"][0])), s)
                for s in approved
            ]
            distances.sort(key=lambda item: (item[0], item[1]["id"]))
            nearest = tuple(
                s["id"] for distance, s in distances[:3] if distance <= 10000
            )

        model = (
            self.model_factory(before, after)
            if self.model_factory
            else (
                OpenAIModel(
                    settings.openai_api_key,
                    settings.intent_model,
                    before_call=before,
                    after_call=after,
                )
                if settings.catalogue_live_enabled
                else None
            )
        )
        budget = Budget(
            max_cost_usd=settings.catalogue_turn_max_cost_usd,
            input_usd_per_million=settings.catalogue_input_usd_per_million,
            output_usd_per_million=settings.catalogue_output_usd_per_million,
        )

        async def embed(text, turn_budget):
            return await model.embed(
                text, turn_budget, settings.catalogue_embedding_usd_per_million
            )

        engine = Engine(
            self.store,
            model,
            settings.catalogue_query_builder,
            self.guard,
            embedder=(
                embed
                if settings.catalogue_embedding_usd_per_million
                and model
                and hasattr(model, "embed")
                else None
            ),
        )
        emitted = False
        closed = False
        try:
            frozen = chip_specs(previous, chip) if chip else None
        except ValueError as exc:
            from .engine import TurnResult

            result = TurnResult("clarify", str(exc))
        else:
            queue = asyncio.Queue()

            async def cards_ready(value):
                await queue.put(("cards", value.payload()))

            async def work():
                try:
                    value = await engine.run(
                        message,
                        budget=budget,
                        frozen=frozen,
                        previous=previous,
                        previous_cards=cards,
                        near_start_ids=nearest,
                        turn=prior.get("catalogue_turn", 0) + 1,
                        on_cards=cards_ready,
                    )
                    await queue.put(("result", value))
                except BaseException as exc:
                    await queue.put(("error", exc))

            task = asyncio.create_task(work())
            emitted = False
            try:
                while True:
                    kind, value = await queue.get()
                    if kind == "cards":
                        emitted = True
                        yield ChatEvent("results", value)
                    elif kind == "error":
                        raise value
                    else:
                        result = value
                        break
            finally:
                if not task.done():
                    task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                if model and hasattr(model, "aclose"):
                    await model.aclose()
                    closed = True
        if not closed and model and hasattr(model, "aclose"):
            await model.aclose()
        payload = result.payload()
        if result.outcome in ("clarify", "unknown_start", "start_awaiting_review"):
            payload.update(kind="clarify", clarification=result.text, suggestions=[])
        if not emitted:
            yield ChatEvent("results", payload)
        yield ChatEvent("token", {"delta": result.text})
        keep = result.outcome not in (
            "unavailable",
            "clarify",
            "unsupported",
            "unknown_start",
            "start_awaiting_review",
        )
        selected = (
            (result.cards + result.alternatives or cards)
            if keep and result.outcome == "facts"
            else result.cards + result.alternatives if keep else cards
        )
        intent = {
            "catalogue_search_specs": [
                s.as_dict() for s in (result.specs if keep else previous)
            ],
            "catalogue_displayed_cards": selected,
            "catalogue_turn": prior.get("catalogue_turn", 0) + 1,
        }
        refs = {
            "loop_ids": [c["id"] for c in result.cards + result.alternatives],
            "catalogue_results": {
                k: v for k, v in payload.items() if k not in ("loops", "alternatives")
            },
            "catalogue_cards": [
                {
                    k: c.get(k)
                    for k in (
                        "id",
                        "version",
                        "release_id",
                        "character",
                        "geometry_character",
                        "catalogue_group",
                        "match_status",
                        "differences",
                    )
                }
                for c in result.cards + result.alternatives
            ],
        }
        mid = await self.conversations.add_message(
            cid, "assistant", result.text, intent=intent, result_refs=refs
        )
        yield ChatEvent("done", {"message_id": mid, "conversation_id": cid})
