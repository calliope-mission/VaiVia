"""The conversation dump's renderer. Pure — no database."""

import json

from scripts.dump_conversation import (
    downvote_stubs,
    render_conversation,
    render_message,
)

STANDING = {
    "search": {"kind": "trail_search", "activity": "hike", "max_distance_m": 10000.0},
    "theme": None,
    "routes": [],
}


def test_a_bug_note_becomes_a_flagged_heading():
    lines = render_message("user", "BUG: the routes disappeared", None, None)
    assert lines[0].startswith("### ")
    assert "BUG: the routes disappeared" in lines[0]


def test_a_plain_user_turn_is_not_flagged():
    lines = render_message("user", "a 10 km loop", None, None)
    assert lines == ["**user:** a 10 km loop"]


def test_an_assistant_turn_carries_plan_and_results():
    intent = {"subqueries": [{"kind": "outing"}], "standing": STANDING}
    refs = {"loop_ids": ["vv2-aaaa", "vv2-bbbb"]}
    lines = render_message("assistant", "Two loops.", intent, refs)
    assert lines[0] == "**assistant:** Two loops."
    assert any("intents: outing" in line for line in lines)
    # The standing plan re-spoken through readback: composer decisions on record.
    assert any("10" in line and "km" in line for line in lines)
    assert any("vv2-aaaa, vv2-bbbb" in line for line in lines)


def test_jsonb_arrives_as_text_and_still_renders():

    lines = render_message(
        "assistant",
        "ok",
        json.dumps({"subqueries": [{"kind": "trail_search"}]}),
        json.dumps({"trail_ids": ["t1"]}),
    )
    assert any("intents: trail_search" in line for line in lines)
    assert any("t1" in line for line in lines)


def test_malformed_intent_never_breaks_the_dump():
    lines = render_message("assistant", "ok", "{not json", None)
    assert lines[0] == "**assistant:** ok"


def test_conversation_renders_whole():
    text = render_conversation(
        {"title": None, "created_at": "2026-08-26 10:00:00"},
        [
            {"role": "user", "content": "hi", "intent": None, "result_refs": None},
            {
                "role": "assistant",
                "content": "hello",
                "intent": None,
                "result_refs": None,
            },
        ],
    )
    assert text.startswith("## (untitled) — 2026-08-26 10:00:00")
    assert "**user:** hi" in text


REFS = {
    "loop_ids": ["vv2-aaaa", "vv2-bbbb"],
    "loop_facts": [
        {"ordinal": 1, "distance_m": 7719.5, "ascent_m": 273.2},
        {"ordinal": 2, "distance_m": 5090.5, "shape": "loop"},
    ],
    "assumptions": ["start at Lecco station"],
}


def test_a_downvote_prints_under_its_answer_with_the_cards_facts():
    votes = [
        {"route_id": "", "comment": "too long", "expected": "under 5 km"},
        {"route_id": "vv2-bbbb", "comment": "all asphalt", "expected": None},
    ]
    lines = render_message("assistant", "Two loops.", None, REFS, votes)
    assert "- 👎 answer — wrong: too long — expected: under 5 km" in lines
    assert "- 👎 route #2, 5.1 km, loop — wrong: all asphalt" in lines


def test_a_vote_on_a_card_without_stored_facts_still_renders():
    lines = render_message(
        "assistant", "ok", None, {"loop_ids": ["vv2-old"]}, '[{"route_id": "vv2-old"}]'
    )
    assert lines[-1] == "- 👎 route 1 of the answer (facts not stored)"


def test_stubs_replay_the_earlier_turns_and_leave_expect_empty():
    messages = [
        {"id": "11111111-aaaa", "role": "user", "content": "a 15 km loop near Lecco"},
        {"id": "22222222-bbbb", "role": "assistant", "content": "One loop."},
        {"id": "33333333-cccc", "role": "user", "content": "shorter"},
        {
            "id": "44444444-dddd",
            "role": "assistant",
            "content": "Two loops.",
            "intent": {"standing": STANDING},
            "result_refs": REFS,
            "downvotes": [{"route_id": "vv2-aaaa", "comment": "not shorter"}],
        },
    ]
    [stub] = downvote_stubs(messages)
    assert stub["id"] == "fb-44444444"
    assert stub["turns"] == ["a 15 km loop near Lecco", "shorter"]
    assert stub["expect"] == {}
    review = stub["review"]
    assert review["votes"] == [
        {
            "route": {
                "position": 1,
                "facts": {"ordinal": 1, "distance_m": 7719.5, "ascent_m": 273.2},
            },
            "comment": "not shorter",
            "expected": None,
        }
    ]
    assert review["assumptions"] == ["start at Lecco station"]
    assert review["plan"]
    # No route id travels into the stub: it would mean nothing after the next draw.
    assert "vv2-" not in json.dumps(stub)


def test_a_single_turn_stub_uses_question_and_answers_without_votes_are_skipped():
    messages = [
        {"id": "a1", "role": "user", "content": "a hike"},
        {"id": "a2", "role": "assistant", "content": "ok", "downvotes": None},
        {"id": "a3", "role": "user", "content": "a ride"},
        {"id": "a4aaaaaaaa", "role": "assistant", "content": "ok", "downvotes": "[{}]"},
    ]
    [stub] = downvote_stubs(messages)
    assert stub["turns"] == ["a hike", "a ride"]
    [only] = downvote_stubs(messages[:1] + messages[3:])
    assert only["question"] == "a hike"
    assert only["review"]["votes"][0]["route"] == "answer"


def test_a_stub_carries_the_outing_as_the_model_read_it():
    standing = {
        "outing": {
            "kind": "outing",
            "activity": "hike",
            "max_hours": 2,
            "surface_exclusions": ["asphalt"],
            "near": None,
        }
    }
    messages = [
        {"id": "b1", "role": "user", "content": "a 2 h hike, no asphalt"},
        {
            "id": "b2bbbbbbbb",
            "role": "assistant",
            "content": "3 routes",
            "intent": {"standing": standing},
            "downvotes": [{"route_id": ""}],
        },
    ]
    [stub] = downvote_stubs(messages)
    outing = stub["review"]["outing"]
    # The checked intent, not the raw jsonb: what eval_golden's keys address.
    assert outing["activity"] == "hike"
    assert outing["max_hours"] == 2
    assert outing["surface_exclusions"] == ["asphalt"]
    assert "near" not in outing
