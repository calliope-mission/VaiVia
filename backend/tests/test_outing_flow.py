"""The on-demand path end to end, offline: an outing intent from the stub
LLM is drawn over the fixture pack, a chip redraws with no model call, and
a coverage clarify poisons the turn before anything runs."""

import json

import pytest

from chat.orchestrator import ChatOrchestrator
from chat.store import InMemoryStore
from tests.test_chat_orchestrator import StubLLM, collect, results_of
from tests.test_planner import FIXTURE


@pytest.fixture(scope="module")
def planner():
    from chat.pack_state import load_planner

    return load_planner(str(FIXTURE))


OUTING = {
    "kind": "outing",
    "activity": "hike",
    "shape": "loop",
    "max_hours": 2,
    "start": {"mode": "here"},
}

NEAR = (45.855, 9.40)


def build(db, plan, planner, store=None, docs=None):
    llm = StubLLM([plan] if isinstance(plan, dict) else plan, "I drew routes.")
    store = store or InMemoryStore()
    orchestrator = ChatOrchestrator(
        db=db,
        llm=llm,
        store=store,
        planner=planner,
        outing_docs=docs if docs is not None else {},
    )
    return orchestrator, llm, store


async def test_an_outing_is_drawn_not_searched(db, planner):
    orchestrator, llm, _ = build(db, OUTING, planner)
    events = await collect(
        orchestrator, user_id="u1", message="a two hour loop from here", near=NEAR
    )
    results = results_of(events)
    assert results["drawn"] is True
    assert 1 <= len(results["loops"]) <= 3
    card = results["loops"][0]
    assert card["id"].startswith("vv2-")
    assert card["ordinal"] == 1
    assert card["geometry"]["type"] == "LineString"
    # The card carries its own profile and surface spans: /routes/{id}/detail
    # answers 404 until the route is kept, so the map panel reads from here.
    profile = card["profile"]
    assert len(profile["distance_m"]) == len(profile["elevation_m"]) >= 2
    spans = card["spans"]
    assert spans and abs(spans[-1]["to_m"] - card["distance_m"]) < 1.0
    assert all(spans[i]["to_m"] < spans[i + 1]["to_m"] for i in range(len(spans) - 1))
    assert results["assumptions"]
    assert "counts" in results
    # the answer model saw facts, never geometry, profile or spans
    _message, results_json = llm.answer_calls[0]
    seen = json.loads(results_json)["loops"][0]
    assert not {"geometry", "profile", "spans"} & seen.keys()


async def test_a_chip_redraws_with_no_model_call(db, planner):
    docs: dict = {}
    store = InMemoryStore()
    orchestrator, llm, _ = build(db, OUTING, planner, store=store, docs=docs)
    first = await collect(
        orchestrator, user_id="u1", message="a two hour loop from here", near=NEAR
    )
    conversation_id = first[0].data["conversation_id"]

    orchestrator2, llm2, _ = build(db, OUTING, planner, store=store, docs=docs)
    events = await collect(
        orchestrator2,
        user_id="u1",
        message="shorter",
        conversation_id=conversation_id,
        near=NEAR,
        chip={"max_hours": 1.0},
    )
    results = results_of(events)
    assert llm2.extract_calls == []  # no plan model
    assert llm2.answer_calls == []  # no answer model
    assert results.get("drawn") is True
    # ordinals continue across the conversation
    ordinals = [c["ordinal"] for c in results["loops"]]
    assert min(ordinals) == len(first and docs[conversation_id]) - len(ordinals) + 1
    # zero tokens billed for the chip turn
    done = [e for e in events if e.event == "done"][0]
    assert done.data["usage"] == {"input_tokens": 0, "output_tokens": 0}


async def test_a_chip_with_no_standing_outing_clarifies(db, planner):
    orchestrator, llm, _ = build(db, OUTING, planner)
    events = await collect(
        orchestrator,
        user_id="u1",
        message="shorter",
        chip={"max_hours": 1.0},
    )
    results = results_of(events)
    assert "clarification" in results
    assert llm.extract_calls == []


async def test_uncovered_area_clarifies_before_anything_runs(db, planner):
    outing = dict(OUTING, area="Tuscany")
    orchestrator, _llm, store = build(db, outing, planner)
    events = await collect(
        orchestrator, user_id="u1", message="a loop in Tuscany", near=NEAR
    )
    results = results_of(events)
    assert "Tuscany" in results["clarification"]
    assert db.calls == []  # nothing ran beside the refusal
    # the answer streamed is the clarify question, no model call
    tokens = [e.data["delta"] for e in events if e.event == "token"]
    assert "Tuscany" in "".join(tokens)


async def test_without_a_pack_the_turn_says_so_rather_than_answering_empty(db):
    """R7 retired the catalogue, so a missing pack has nothing behind it.

    An empty result list would read as "no such route exists", which is a lie
    about the network; the turn refuses in words instead. Production never
    reaches this — REQUIRE_PACK refuses to boot without a pack.
    """
    orchestrator, _llm, _ = build(db, OUTING, planner=None)
    events = await collect(
        orchestrator, user_id="u1", message="a two hour loop from here", near=NEAR
    )
    results = results_of(events)
    assert "drawn" not in results
    assert "not loaded" in results["clarification"]
    assert db.calls == []


TO_A_PEAK = {
    "kind": "outing",
    "activity": "hike",
    "start": {"mode": "named", "name": "Lecco"},
    "waypoints": [{"kind": None, "name": "Colle Santo Stefano", "role": "end"}],
}


async def test_an_a_to_b_ask_is_drawn_there_and_back_over_the_pack(db, planner):
    """RouteIntent is retired: "from Lecco to Colle Santo Stefano" is an
    outing with a named start and a named end, and both names resolve from
    the pack's own places — the graph's POI list is never asked."""
    orchestrator, _llm, _ = build(db, TO_A_PEAK, planner)
    events = await collect(
        orchestrator, user_id="u1", message="from Lecco to Colle Santo Stefano"
    )
    results = results_of(events)
    assert results.get("drawn") is True, results.get("clarification")
    assert results["loops"]
    for card in results["loops"]:
        assert card["destination_name"] == "Colle Santo Stefano"
        assert card["shape"] == "out_and_back"
    assert db.calls == []  # names resolved in the pack, no graph lookup


async def test_an_unknown_start_is_said_not_swapped(db, planner):
    outing = dict(TO_A_PEAK, start={"mode": "named", "name": "Atlantis"})
    orchestrator, llm, _ = build(db, outing, planner)
    events = await collect(orchestrator, user_id="u1", message="from Atlantis")
    results = results_of(events)
    assert "Atlantis" in results["clarification"]
    assert "loops" not in results
    assert llm.answer_calls == []


async def test_an_unknown_destination_is_said_not_swapped(db, planner):
    outing = dict(
        TO_A_PEAK, waypoints=[{"kind": None, "name": "Parco dei Colli", "role": "end"}]
    )
    orchestrator, _llm, _ = build(db, outing, planner)
    events = await collect(orchestrator, user_id="u1", message="to Parco dei Colli")
    results = results_of(events)
    assert "Parco dei Colli" in results["clarification"]
    assert "loops" not in results


class RefsStore(InMemoryStore):
    """Keeps what the in-memory store drops: each message's result_refs."""

    def __init__(self) -> None:
        super().__init__()
        self.refs: list[dict | None] = []

    async def add_message(
        self, conversation_id, role, content, intent=None, result_refs=None
    ):
        self.refs.append(result_refs)
        return await super().add_message(
            conversation_id, role, content, intent, result_refs
        )


async def test_a_drawn_turn_stores_each_cards_facts_for_feedback(db, planner):
    store = RefsStore()
    orchestrator, _, _ = build(db, OUTING, planner, store=store)
    events = await collect(
        orchestrator, user_id="u1", message="a two hour loop from here", near=NEAR
    )
    cards = results_of(events)["loops"]
    refs = [r for r in store.refs if r][-1]
    # A drawn id is gone after the next draw: the facts say which route it was.
    assert len(refs["loop_facts"]) == len(refs["loop_ids"])  # parallel lists
    first = refs["loop_facts"][0]
    assert first["distance_m"] == cards[0]["distance_m"]
    assert first["ordinal"] == 1
    assert not {"id", "geometry", "profile", "spans", "start_vertex_id"} & first.keys()
    assert refs["assumptions"] == results_of(events)["assumptions"]
