"""Chat orchestration: message -> plan -> composed graph queries -> answer.

The pipeline, and why it is shaped this way:

  1. Quota check BEFORE any model call — the cheapest refusal is the one that
     spends nothing (the gateway pre-checks too; this is the authoritative one).
  2. Plan extraction — the model's only structured output: the message
     decomposed into atomic subqueries, schema-validated.
  3. Composition — chat/composer.py (Python, not the model) merges the atoms
     into at most one search, one semantic theme and one outing, or a
     clarification with suggestions when there is too little to search well.
  4. Dispatch — a search maps to a named template, an outing (A-to-B asks
     included: a named end) is drawn by the planner over the pack. The model
     never names a template and never sees Cypher.
  5. Grounded answer — the model writes prose over results it is handed. Every
     trail id in the response also appears in result_refs, so the frontend can
     render exactly what the graph returned.

Events are emitted as an async stream so the API layer can serve SSE without
knowing anything about the LLM.
"""

import asyncio
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

from chat.compile import Constraints, compile_outing
from chat.composer import (
    ComposedPlan,
    TrailSearchIntent,
    apply_delta,
    capped_difficulty,
    compose,
    drop_unsaid_places,
    standing_dump,
    standing_load,
)
from chat.intents import ClarifyIntent
from chat.llm import LLMClient, Usage, results_to_json
from chat.pack_state import PlannerState
from chat.planner import card_facts, plan_outing, resolve_place
from chat.readback import readback
from chat.sanitize import strip_links_stream
from chat.store import ConversationStore
from core.config import get_settings
from core.embeddings import Embedder
from core.text import lucene_escape
from graph.neo4j_client import Neo4jClient
from graph.trails import embedded_trail_count, search_params

logger = logging.getLogger(__name__)

# Two limits, deliberately different. The CARDS can show more than the PROSE
# should narrate: the graph returns up to CARD_RESULT_LIMIT rows (the client
# folds them behind "show more"), while the answer model is handed only the
# first ANSWER_RESULT_LIMIT so it writes five sentences, not twenty. The fold
# and the prose must reference the same ordering, so the trim is a prefix,
# never a re-sort.
ANSWER_RESULT_LIMIT = 5
CARD_RESULT_LIMIT = 20

# The vector index scores this many candidates before the structured filters
# cut them down, so a filtered semantic search still has enough to choose from.
SEMANTIC_CANDIDATE_POOL = 25

# ...and this is how far below the best match a candidate may still be called a
# match. db.index.vector.queryNodes has no notion of "nothing here is close":
# it returns its nearest neighbours however distant they are, so with the card
# limit at 20 against a pool of 25 nearly the whole pool shipped as "matching
# the theme" and the rows behind the fold were near-arbitrary.
#
# The cut is RELATIVE to the best match rather than an absolute floor. A
# normalized cosine score has no bright line to put a floor on, and a relative
# cut cannot empty a non-empty answer: the top match always survives and only
# the tail that falls away from it is dropped.
#
# Measured 2026-08-21 (scripts.calibrate_semantic_drop, 10 themes against the
# live index) and NOT yet calibratable, for a reason worth knowing: (:Trail)
# holds 5 rows. The OSM data is 104,812 segments and 3,195 POIs, but trails are
# still the Trailforks-shaped stub, so the semantic path searches five fixture
# documents and a 25-candidate pool comes back with five. Any floor fitted to
# that describes the fixture. 0.05 keeps a median of 2 of the 5 and behaves
# sanely, so it stays until there is a corpus to measure.
#
# The run did settle one thing the constant cannot fix. Off-corpus themes score
# LOW in absolute terms -- "a coral reef dive with sea turtles" tops out at
# 0.58 where a real match reaches 0.75-0.83 -- and a relative cut always keeps
# the top row, so "nothing here matches your theme" is unsayable by
# construction. That wants an ABSOLUTE floor beside this one, whose value is
# exactly what a real corpus would let us measure.
SEMANTIC_SCORE_DROP = 0.05


def _strong_matches(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The semantic rows that are close to the best one, in their own order.

    Rows arrive ordered by score DESC, so the result is a PREFIX of them —
    which matters, because the fold on screen and the prose the answer model
    writes must reference one ordering (see the limits above).
    """
    scores = [r["score"] for r in rows if r.get("score") is not None]
    if not scores:
        return rows
    floor = max(scores) - SEMANTIC_SCORE_DROP
    return [r for r in rows if r.get("score") is None or r["score"] >= floor]


#: What a drawn card carries for the map and the profile, never for prose.
BULK_CARD_KEYS = frozenset({"geometry", "profile", "spans"})


def _answer_view(results: dict[str, Any]) -> dict[str, Any]:
    """The results as the ANSWER model sees them: card lists cut to a prefix.

    The prompt tells the model to cover every route it is given, so handing it
    twenty produces twenty sentences. A prefix, never a re-sort: the prose and
    the cards above the fold must be the same routes in the same order.
    """
    view = dict(results)
    for key in ("loops", "trails"):
        if isinstance(view.get(key), list):
            # Geometry, the profile and the spans never reach the answer
            # model (docs/route-design.md: it receives facts, the assumptions
            # strip and the counts) — a coordinate list is thousands of
            # tokens the prose cannot use.
            view[key] = [
                {k: v for k, v in row.items() if k not in BULK_CARD_KEYS}
                for row in view[key][:ANSWER_RESULT_LIMIT]
            ]
    return view


def _clarified(
    question: str, suggestions: list[str], **extra: Any
) -> tuple[dict[str, Any], dict[str, Any]]:
    """A turn that asks instead of answers: the results block and no refs."""
    return {"clarification": question, "suggestions": suggestions, **extra}, {}


@dataclass
class ChatEvent:
    event: str
    data: dict[str, Any]


class QuotaExceeded(Exception):
    def __init__(self, used: int, limit: int) -> None:
        super().__init__(f"daily token quota exhausted ({used}/{limit})")
        self.used = used
        self.limit = limit


async def check_quota(store: ConversationStore, user_id: str) -> None:
    """Refuse before any OpenAI call once the user's daily cap is spent
    (docs/decisions.md). Every endpoint that calls OpenAI runs this first."""
    limit = get_settings().daily_token_quota_per_user
    used = await store.tokens_used_today(user_id)
    if used >= limit:
        raise QuotaExceeded(used, limit)


class ChatOrchestrator:
    def __init__(
        self,
        db: Neo4jClient,
        llm: LLMClient,
        store: ConversationStore,
        embedder: Embedder | None = None,
        planner: PlannerState | None = None,
        outing_docs: dict[str, list[dict]] | None = None,
        catalogue: Any = None,
    ) -> None:
        self._catalogue = catalogue
        self._db = db
        self._llm = llm
        self._store = store
        self._embedder = embedder
        self._planner = planner
        # Per-conversation drawn documents, ordinal = 1-based list position.
        # Shared via app.state so it survives across requests (not restarts:
        # ponytail — a favourite after a redeploy asks the user to redraw).
        self._outing_docs = outing_docs if outing_docs is not None else {}

    async def run(
        self,
        user_id: str,
        message: str,
        conversation_id: str | None = None,
        near: tuple[float, float] | None = None,
        chip: dict | None = None,
    ) -> AsyncIterator[ChatEvent]:
        # `near` is the typed, coverage-validated "from here" point. It is
        # attached AFTER extraction — extract_plan below receives only the
        # message, history and standing plan, never a coordinate (pinned by
        # test). `chip` is a refinement tap: a typed, whitelisted delta that
        # skips BOTH model calls — the composer merges it and the planner
        # redraws, deterministically.
        settings = get_settings()

        await check_quota(self._store, user_id)

        conversation_id = await self._store.ensure_conversation(
            conversation_id, user_id
        )
        yield ChatEvent("conversation", {"conversation_id": conversation_id})

        history = [
            {"role": m.role, "content": m.content}
            for m in await self._store.history(conversation_id)
        ]
        await self._store.add_message(conversation_id, "user", message)

        # The conversation's standing plan: what earlier turns put in force.
        # The model sees it (to emit a delta against it); apply_delta merges
        # it (latest-wins, in Python). Both halves read the same jsonb.
        last_intent = await self._store.last_standing(conversation_id)
        standing_raw = (last_intent or {}).get("standing")

        refined = False
        subqueries: list = []
        plan_usage = Usage()
        if chip is not None:
            # No model in the loop: the chip IS the delta, already typed and
            # bounded (api/routes/chat.py whitelists the fields). It lands on
            # the standing outing exactly as a spoken refinement would.
            standing = standing_load(standing_raw)
            if standing is None or standing.outing is None:
                plan = ComposedPlan(
                    clarify=ClarifyIntent(
                        question=(
                            "There is no outing to refine yet — ask for one first."
                        )
                    )
                )
            else:
                updates = dict(chip)
                if (
                    settings.route_mode == "catalogue"
                    and "surface_exclusions" in updates
                ):
                    updates["surface_exclusions"] = list(
                        dict.fromkeys(
                            [
                                *standing.outing.surface_exclusions,
                                *updates["surface_exclusions"],
                            ]
                        )
                    )
                plan = ComposedPlan(outing=standing.outing.model_copy(update=updates))
                refined = True
        else:
            plan_result = await self._llm.extract_plan(
                message, history, standing=standing_raw
            )
            plan_usage = plan_result.usage
            subqueries = drop_unsaid_places(plan_result.envelope.subqueries, message)
            # Catalogue mode must preserve every explicit structured bound,
            # including zero. The legacy pack composer sanitizes in place.
            raw_searches = (
                [
                    s.model_copy(deep=True)
                    for s in subqueries
                    if isinstance(s, TrailSearchIntent)
                ]
                if settings.route_mode == "catalogue"
                else []
            )
            plan = compose(subqueries)
            if raw_searches and not plan.is_clarify:
                from chat.composer import merge_searches

                plan.search = merge_searches(raw_searches)
            # reset discards the plan in force BEFORE refine is considered: it
            # is the only way to clear a constraint (a delta can change one
            # but not unset it), and it must also stop a clarify turn carrying
            # the old plan forward below.
            if plan_result.envelope.reset:
                standing_raw = None
            if plan_result.envelope.refine and not plan.is_clarify:
                standing = standing_load(standing_raw)
                if standing is not None:
                    plan = apply_delta(standing, plan)
                    if settings.route_mode == "catalogue":
                        if standing.outing and plan.outing:
                            plan.outing = plan.outing.model_copy(
                                update={
                                    "surface_exclusions": list(
                                        dict.fromkeys(
                                            [
                                                *standing.outing.surface_exclusions,
                                                *plan.outing.surface_exclusions,
                                            ]
                                        )
                                    )
                                }
                            )
                        if standing.search and plan.search:
                            plan.search = plan.search.model_copy(
                                update={
                                    "surface_exclusions": list(
                                        dict.fromkeys(
                                            [
                                                *standing.search.surface_exclusions,
                                                *plan.search.surface_exclusions,
                                            ]
                                        )
                                    )
                                }
                            )
                    refined = True
        if (
            settings.route_mode == "catalogue"
            and refined
            and plan.outing
            and (plan.outing.refine_from or plan.outing.relative_distance)
        ):
            from chat.catalogue import refine_selected

            prior_cards = (last_intent or {}).get("catalogue_cards", [])
            if not isinstance(prior_cards, list):
                prior_cards = []
            # References survive backend restart. Rehydrate their exact version
            # before deriving a new limit from a selected route's old metrics.
            if prior_cards and self._catalogue is not None:
                from fastapi import HTTPException

                try:
                    index = (
                        plan.outing.refine_from - 1
                        if plan.outing.refine_from
                        else min(
                            range(len(prior_cards)),
                            key=lambda i: prior_cards[i]["distance_m"],
                        )
                    )
                    if 0 <= index < len(prior_cards):
                        reference = prior_cards[index]
                        document = await self._catalogue.store.document(
                            reference["route_id"], reference["version"]
                        )
                        prior_cards = list(prior_cards)
                        prior_cards[index] = {
                            **reference,
                            "distance_m": document["measures"]["distance_m"],
                            "start_name": document["catalogue"]["start_name"],
                            "character": document["catalogue"]["character"],
                        }
                except HTTPException as exc:
                    if exc.status_code != 404:
                        raise
                    plan = ComposedPlan(
                        clarify=ClarifyIntent(
                            question=(
                                "That approved route version is no longer available. "
                                "Ask again before refining it."
                            )
                        )
                    )
            if not plan.is_clarify:
                plan = refine_selected(plan, prior_cards)
        if settings.route_mode == "catalogue" and refined and near is None:
            saved_near = (last_intent or {}).get("catalogue_near")
            if isinstance(saved_near, (list, tuple)) and len(saved_near) == 2:
                lat, lon = saved_near
                if (
                    isinstance(lat, (int, float))
                    and not isinstance(lat, bool)
                    and isinstance(lon, (int, float))
                    and not isinstance(lon, bool)
                    and -90 <= lat <= 90
                    and -180 <= lon <= 180
                ):
                    near = (lat, lon)
        plan.near = near
        yield ChatEvent("intent", {"subqueries": [s.model_dump() for s in subqueries]})
        logger.info(
            "plan composed",
            extra={
                "conversation_id": conversation_id,
                "subqueries": len(subqueries),
                "clarify": plan.is_clarify,
                "refined": refined,
                "chip": chip is not None,
                "outing": plan.outing is not None,
                "theme": bool(plan.theme),
            },
        )

        # The theme search's embedding, if the turn makes one.
        embed_usage = Usage()
        results, refs = await self._execute(plan, conversation_id, embed_usage)
        # answered_count is where the client folds the card list: the prose
        # narrates the first N, the rest sit behind "show more".
        yield ChatEvent(
            "results",
            {
                "kind": self._result_kind(plan),
                "answered_count": ANSWER_RESULT_LIMIT,
                # What the plan actually did, in the walker's own words. Note
                # it describes the EXECUTED plan, not the model's subqueries:
                # the composer's own decisions (a widened distance band, a
                # dropped duration, a capped difficulty) are the interesting
                # half, and the only place they are visible.
                **readback(plan),
                **results,
            },
        )

        # A clarify can arrive from the model (plan.clarify) or from Python —
        # compile's coverage refusal, the planner's built-from-counts question.
        # Either way it is streamed verbatim and the turn runs no answer model.
        turn_clarify = plan.is_clarify or "clarification" in results

        answer_parts: list[str] = []
        # This turn's own record: a clarify or a chip spends nothing, so it
        # stays at zero; the answer stream fills it.
        answer_usage = Usage()
        if turn_clarify:
            question = (
                plan.clarify.question if plan.is_clarify else results["clarification"]
            )
            answer_parts.append(question)
            yield ChatEvent("token", {"delta": question})
        elif results.get("catalogue"):
            # Outcome/readback are deterministic; an answer model cannot turn
            # an alternative into a match or invent a route/opening claim.
            text = results["catalogue_answer"]
            answer_parts.append(text)
            yield ChatEvent("token", {"delta": text})
        elif chip is not None:
            # A chip turn spends nothing: the answer is a count, and the count
            # is Python's.
            drawn = results.get("loops") or []
            text = f"I drew {len(drawn)} routes for the refined ask."
            if results.get("relaxed"):
                text += f" {results['relaxed'].capitalize()}."
            answer_parts.append(text)
            yield ChatEvent("token", {"delta": text})
        else:
            # Links are stripped here, not asked for in the prompt: a live
            # smoke had the model linking every route name to trailforks.com,
            # a domain no result comes from (chat/sanitize.py).
            async for delta in strip_links_stream(
                self._llm.stream_answer(
                    message,
                    results_to_json(_answer_view(results)),
                    history,
                    answer_usage,
                )
            ):
                answer_parts.append(delta)
                yield ChatEvent("token", {"delta": delta})

        answer = "".join(answer_parts)
        # A clarify turn carries the PREVIOUS standing forward: the question
        # did not change what is in force, and last_standing reads only the
        # newest assistant row — dropping it here would end the conversation's
        # memory at every clarification.
        message_id = await self._store.add_message(
            conversation_id,
            "assistant",
            answer,
            intent={
                "subqueries": [s.model_dump() for s in subqueries],
                "standing": (standing_dump(plan) if not turn_clarify else standing_raw),
                **(
                    {
                        "catalogue_cards": refs.get(
                            "catalogue_refinement_cards",
                            (
                                (last_intent or {}).get("catalogue_cards", [])
                                if standing_raw is not None
                                else []
                            ),
                        ),
                        "catalogue_near": (
                            list(plan.near)
                            if plan.near is not None
                            else (
                                (last_intent or {}).get("catalogue_near")
                                if turn_clarify and standing_raw is not None
                                else None
                            )
                        ),
                    }
                    if settings.route_mode == "catalogue"
                    else {}
                ),
            },
            result_refs=refs,
        )

        total_in = plan_usage.input_tokens + answer_usage.input_tokens
        total_out = plan_usage.output_tokens + answer_usage.output_tokens
        await self._store.record_usage(
            user_id, message_id, settings.intent_model, total_in, total_out
        )
        # Its own ledger row: a different model, priced differently.
        if embed_usage.input_tokens:
            await self._store.record_usage(
                user_id,
                message_id,
                settings.embedding_model,
                embed_usage.input_tokens,
                0,
            )

        yield ChatEvent(
            "done",
            {
                "conversation_id": conversation_id,
                "message_id": message_id,
                "usage": {"input_tokens": total_in, "output_tokens": total_out},
            },
        )

    @staticmethod
    def _result_kind(plan: ComposedPlan) -> str:
        if plan.is_clarify:
            return "clarify"
        # A drawn-outing turn is a loop_search, not a trail_search. The label is
        # client-facing: mislabelling it makes the frontend render drawn routes
        # as if they were named trails, which they are not. The wire value keeps
        # its name now the catalogue is gone — the frontend contract is the
        # shape of the cards, not where they came from.
        if plan.outing is not None and not (plan.search or plan.theme):
            return "loop_search"
        return "trail_search"

    async def _execute(
        self,
        plan: ComposedPlan,
        conversation_id: str | None = None,
        embed_usage: Usage | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Composed plan -> named templates. The only place plans touch the graph."""
        if plan.is_clarify:
            assert plan.clarify is not None
            return _clarified(plan.clarify.question, plan.clarify.suggestions)

        if get_settings().route_mode == "catalogue":
            if self._catalogue is None:
                from fastapi import HTTPException

                raise HTTPException(503, "catalogue store unavailable")
            return await self._catalogue.search(plan)

        results: dict[str, Any] = {}
        refs: dict[str, Any] = {}

        # The on-demand path: an outing with a pack mounted is DRAWN, not
        # searched. compile owns the numbers; the planner draws and counts;
        # a Python clarify (coverage, infeasibility) poisons the turn like a
        # model clarify would — no other block runs beside it.
        if plan.outing is not None and self._planner is None:
            # No pack, no drawing — and with the catalogue retired (R7) there
            # is nothing behind it to fall back to. Say so rather than
            # streaming an empty result list, which reads as "nothing exists".
            # Production cannot reach this: REQUIRE_PACK refuses to boot.
            return _clarified(
                "I cannot draw routes right now — the route data is not "
                "loaded. Ask about a named trail instead, or try again "
                "shortly.",
                [],
            )

        if plan.outing is not None:
            # Coverage speaks with the pack's own gazetteer (R5): the areas
            # this network actually holds, not a name list in code.
            compiled = compile_outing(
                plan.outing, gazetteer=self._planner.gazetteer or None
            )
            if isinstance(compiled, ClarifyIntent):
                return _clarified(compiled.question, compiled.suggestions)
            anchor, unknown = await self._outing_anchor(plan, compiled)
            if unknown is not None:
                # A start nobody can place must be said: drawing from some
                # other start would answer a question that was not asked.
                return _clarified(
                    f"I do not know a place called {unknown!r} in the area "
                    "VaiVia covers. Try a nearby town or trailhead?",
                    ["a loop from Lecco", "a hike from Bergamo"],
                )
            drawn = await asyncio.to_thread(
                plan_outing, self._planner, compiled, anchor
            )
            if drawn.clarify is not None:
                return _clarified(
                    drawn.clarify.question,
                    drawn.clarify.suggestions,
                    counts=drawn.counts,
                )
            cards = [dict(r["card"]) for r in drawn.routes]
            ordinals = self._remember(
                conversation_id, [r["document"] for r in drawn.routes]
            )
            for card, ordinal in zip(cards, ordinals, strict=True):
                card["ordinal"] = ordinal
            results["loops"] = cards
            results["total_loops"] = len(cards)
            results["drawn"] = True
            results["assumptions"] = drawn.assumptions
            results["counts"] = drawn.counts
            if drawn.relaxed:
                results["relaxed"] = drawn.relaxed
            refs["loop_ids"] = [card["id"] for card in cards]
            # A drawn id is gone after the next draw, so a vote on a card is
            # read back by these facts, not the id (Phase 8 E2). Parallel to
            # loop_ids: loop_facts[i] is the card loop_ids[i] names.
            refs["loop_facts"] = [card_facts(card) for card in cards]
            refs["assumptions"] = drawn.assumptions

        wants_trails = plan.search is not None or plan.theme is not None
        trail_result = (
            await self._search(
                plan.search or TrailSearchIntent(), plan.theme, embed_usage
            )
            if wants_trails
            else None
        )

        if trail_result is not None:
            trails, semantic_unavailable = trail_result
            results["trails"] = trails
            # No estimate template for trails: the shown length is the count
            # (the trail graph is small and the page rarely fills its cap).
            results["total_trails"] = len(trails)
            if semantic_unavailable:
                results["semantic_unavailable"] = True
            refs["trail_ids"] = [r["id"] for r in trails]

        return results, refs

    #: Conversations whose drawn documents stay resident; oldest evicted.
    OUTING_CACHE_CONVERSATIONS = 50

    def _remember(
        self, conversation_id: str | None, documents: list[dict]
    ) -> list[int]:
        """Append this turn's documents; ordinals are 1-based positions in
        the conversation, stable for `refine_from` and favourite/share."""
        if conversation_id is None:
            return list(range(1, len(documents) + 1))
        docs = self._outing_docs.setdefault(conversation_id, [])
        first = len(docs) + 1
        docs.extend(documents)
        while len(self._outing_docs) > self.OUTING_CACHE_CONVERSATIONS:
            self._outing_docs.pop(next(iter(self._outing_docs)))
        return list(range(first, first + len(documents)))

    async def _outing_anchor(
        self, plan: ComposedPlan, compiled: Constraints
    ) -> tuple[tuple[float, float] | None, str | None]:
        """Where the ask is anchored, and a named START nothing could place.

        The validated `near` for "here"; otherwise the name, looked up in the
        pack's own places first (they are what the network reaches — the
        graph's POI list lacks most villages and peaks) and the graph's POIs
        second. An area name that places nowhere is not an error: coverage
        already answered for it, and its polygon bounds the starts."""
        if compiled.start_mode == "here" and plan.near is not None:
            return plan.near, None
        area = plan.outing.area if plan.outing else None
        for name in (compiled.start_name, area):
            if not name:
                continue
            if self._planner is not None:
                # ~30 ms of pure Python over every place name: off the loop.
                point = await asyncio.to_thread(resolve_place, self._planner.pack, name)
                if point is not None:
                    return point, None
            rows = await self._find_poi(name)
            if rows:
                return (rows[0]["lat"], rows[0]["lon"]), None
            if name == compiled.start_name:
                return None, name
        return plan.near, None

    async def _search(
        self,
        intent: TrailSearchIntent,
        theme: str | None,
        embed_usage: Usage | None = None,
    ) -> tuple[list[dict[str, Any]], bool]:
        """One structured or semantic+structured search; returns (rows, degraded)."""
        max_level = capped_difficulty(
            intent.max_difficulty_level, intent.family_friendly
        )

        params = search_params(intent, max_difficulty_level=max_level)

        # A theme with no embedder or an empty index is 503-until-populated
        # (docs/decisions.md): in a chat turn that means saying so, then
        # answering from the structured filters alone.
        semantic_unavailable = theme is not None
        rows: list[dict[str, Any]] | None = None
        if theme is not None and self._embedder is not None:
            if await embedded_trail_count(self._db):
                [embedding] = await self._embedder.embed_texts([theme], embed_usage)
                rows = _strong_matches(
                    await self._db.run_named(
                        "semantic_search_trails_filtered",
                        embedding=embedding,
                        candidate_pool=SEMANTIC_CANDIDATE_POOL,
                        limit=CARD_RESULT_LIMIT,
                        **params,
                    )
                )
                semantic_unavailable = False
        if rows is None:
            rows = await self._db.run_named(
                "search_trails", limit=CARD_RESULT_LIMIT, **params
            )

        # Duration is a post-filter: the graph stores per-activity durations, and
        # which one applies depends on the requested activity.
        if intent.max_duration_min is not None:
            key = (
                "duration_hike_min" if intent.activity == "hike" else "duration_mtb_min"
            )
            rows = [r for r in rows if (r.get(key) or 0) <= intent.max_duration_min]

        return rows, semantic_unavailable

    async def _find_poi(self, name: str) -> list[dict[str, Any]]:
        """Relevance-ranked full-text lookup, CONTAINS as the fallback."""
        query = lucene_escape(name).strip()
        if query:
            rows = await self._db.run_named(
                "poi_by_name_fulltext", query=query, limit=1
            )
            if rows:
                return rows
        return await self._db.run_named("poi_by_name", name=name, limit=1)
