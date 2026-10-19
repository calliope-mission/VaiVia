"""The answer-stage eval checks are themselves code, so they get checked.

check_answer grades the RAW model answer against the code-checkable rules of
ANSWER_SYSTEM_PROMPT (no links, no trailforks, no headers, the totals stated).
Production repairs links after the fact (sanitize.strip_links_stream); the
eval measures whether the model obeyed BEFORE the repair — which is why these
detectors must not false-positive on ordinary trail prose.
"""

from types import SimpleNamespace

import pytest

from chat.planner import card_facts
from chat.sanitize import find_link
from scripts.eval_golden import (
    check_answer,
    check_plan,
    outcome,
    select,
    tally,
)


def test_a_markdown_link_is_found() -> None:
    assert find_link("take the [Sentiero del Viandante](https://x.com/v)") is not None


def test_a_bare_domain_with_a_path_is_found() -> None:
    """The 2026-08-21 live smoke: the model typed trailforks.com links from
    nothing; the domain shape must be caught even without a scheme."""
    assert find_link("details at trailforks.com/trails/lecco") is not None


def test_ordinary_prose_with_dotted_measurements_is_not_a_link() -> None:
    """`Monte Misma, 1.161 m.s.l.m.` reads like a domain to a naive regex and
    is exactly the prose a trail answer contains."""
    assert find_link("Monte Misma, 1.161 m.s.l.m. above the valley") is None


def test_a_linked_answer_fails() -> None:
    problems = check_answer("See www.example.com for the route.", {})
    assert any("link" in p for p in problems)


def test_naming_trailforks_fails_even_without_a_link() -> None:
    """The prompt bans the word, not just the URL: naming Trailforks would
    misattribute OSM data (docs/licensing.md)."""
    problems = check_answer("As Trailforks describes it, a fine ridge.", {})
    assert any("trailforks" in p for p in problems)


def test_a_markdown_header_fails() -> None:
    problems = check_answer("# Best trails\nA fine walk by the lake.", {})
    assert any("header" in p for p in problems)


def test_a_missing_count_fails() -> None:
    """The count rule (2026-08-27): when the view carries the true total, the
    answer must state it as digits — a count the cards contradict is worse
    than none."""
    view = {"total_loops": 12, "loops": [{"id": "vv2-abc", "name": "Anello"}]}
    problems = check_answer("I found several routes for your request.", view)
    assert any("count missing" in p for p in problems)


def test_the_stated_count_passes() -> None:
    view = {"total_loops": 12, "loops": [{"id": "vv2-abc", "name": "Anello"}]}
    answer = "I found 12 routes — add a distance to narrow them down."
    assert check_answer(answer, view) == []


def test_a_count_hiding_inside_another_number_fails() -> None:
    """Digit-bounded, not substring: total 5 is not stated by "15 routes" or
    by a "12.5 km" distance — those were the false passes of the naive `in`."""
    view = {"total_loops": 5, "loops": []}
    assert check_answer("I found 15 routes for you.", view) != []
    assert check_answer("A fine outing of 12.5 km.", view) != []


def test_a_comma_grouped_count_still_passes() -> None:
    view = {"total_loops": 1035, "loops": []}
    assert check_answer("I found 1,035 routes — narrow them down.", view) == []


def test_the_trails_total_is_checked_too() -> None:
    """The prompt demands total_trails as digits exactly like total_loops."""
    view = {"total_trails": 7, "trails": [{"id": "t1"}]}
    problems = check_answer("I found some nice trails.", view)
    assert any("count missing" in p for p in problems)
    assert check_answer("I found 7 named trails.", view) == []


def test_a_zero_total_needs_no_digit() -> None:
    """An emptied search answers with the empty-block prose ("nothing
    matched..."), which the count rule must not punish."""
    view = {"total_loops": 0, "loops": []}
    answer = "Nothing matched all of that — try relaxing the distance."
    assert check_answer(answer, view) == []


def test_no_total_means_no_count_requirement() -> None:
    """A view without total_loops (a trails-only or routes answer) imposes no
    count on the reply."""
    view = {"loops": [{"id": "vv2-abc", "name": "Anello"}]}
    assert check_answer("A fine walk by the lake.", view) == []


def test_a_clean_answer_passes() -> None:
    view = {"total_loops": 5, "loops": [{"id": "vv2-abc", "name": "Anello"}]}
    answer = "I found 5 routes for your request."
    assert check_answer(answer, view) == []


# --- --only, the single-entry rerun -----------------------------------------
# The flag exists so one failure can be read again without paying for the other
# forty-nine. A typo in it must not read as a clean run.

ENTRIES = [{"id": "g01"}, {"id": "g27"}, {"id": "g49"}]


def test_no_only_runs_the_whole_dataset() -> None:
    assert select(ENTRIES, None) == ENTRIES
    assert select(ENTRIES, "") == ENTRIES


def test_only_keeps_dataset_order_not_the_order_asked_for() -> None:
    """The run log and the console read top to bottom; a rerun that shuffled
    the entries would not line up against the run before it."""
    assert [entry["id"] for entry in select(ENTRIES, "g49,g01")] == ["g01", "g49"]


def test_only_tolerates_spaces_around_the_commas() -> None:
    assert [entry["id"] for entry in select(ENTRIES, " g27 , g49 ")] == ["g27", "g49"]


def test_an_unknown_id_stops_the_run() -> None:
    """Silently selecting nothing would print 0/0 and read as a pass."""
    with pytest.raises(SystemExit) as caught:
        select(ENTRIES, "g27,g99")
    assert "g99" in str(caught.value)


# --- outcome, the empty-result rate (evals E1) --------------------------------
# A pass/fail cannot say how often an ask came back with nothing drawn; these
# marks can, and they must tell the planner's honest "nothing fits" (counts)
# from Python asking first (coverage, an unknown start).

OUTING = SimpleNamespace(outing=object(), search=None, theme=None)
TRAILS = SimpleNamespace(outing=None, search=object(), theme=None)
BOTH = SimpleNamespace(outing=object(), search=object(), theme=None)


def test_cards_are_a_draw() -> None:
    assert outcome(OUTING, {"loops": [{"id": "r1"}], "drawn": True}) == {
        "drawn": "drawn"
    }


def test_a_clarification_with_counts_is_the_planner_finding_nothing() -> None:
    results = {"clarification": "Nothing fits.", "counts": {"starts": 4}}
    assert outcome(OUTING, results) == {"drawn": "no_route"}


def test_a_clarification_without_counts_is_python_asking_first() -> None:
    results = {"clarification": "I do not know a place called 'X'."}
    assert outcome(OUTING, results) == {"drawn": "clarified"}


def test_no_cards_and_no_clarification_is_its_own_mark() -> None:
    assert outcome(OUTING, {"loops": []}) == {"drawn": "no_loops"}


def test_trails_found_or_empty() -> None:
    assert outcome(TRAILS, {"trails": [{"id": "t1"}]}) == {"trails": "found"}
    assert outcome(TRAILS, {"trails": []}) == {"trails": "empty"}


def test_a_clarification_poisons_the_trails_block() -> None:
    """No block runs beside a clarification, so trails is not 'empty'."""
    results = {"clarification": "Nothing fits.", "counts": {}}
    assert outcome(BOTH, results) == {"drawn": "no_route"}


def test_tally_counts_marks_per_block() -> None:
    marks = {
        "g01": {"drawn": "drawn"},
        "g02": {"drawn": "no_route", "trails": "empty"},
        "g03": {"drawn": "drawn", "trails": "found"},
    }
    assert tally(marks) == {
        "drawn": {"drawn": 2, "no_route": 1},
        "trails": {"empty": 1, "found": 1},
    }


def test_card_facts_keep_the_route_and_drop_ids_geometry_and_ranking() -> None:
    card = {
        "id": "r-1",
        "shape": "loop",
        "distance_m": 5090.5,
        "surface": {"asphalt": 0.6, "gravel": 0.4},
        "car_free": False,
        "geometry": {"type": "LineString"},
        "start_vertex_id": 44240,
        "score": 0.59,
    }
    assert card_facts(card) == {
        "shape": "loop",
        "distance_m": 5090.5,
        "surface": {"asphalt": 0.6, "gravel": 0.4},
        "car_free": False,
    }


def test_a_plan_band_reads_about_two_hours_as_a_window() -> None:
    expect = {"outing.max_hours": {"gte": 2, "lte": 3}}
    for hours, ok in ((2.0, True), (3.0, True), (1.5, False), (3.5, False)):
        plan = SimpleNamespace(
            is_clarify=False, search=None, outing=SimpleNamespace(max_hours=hours)
        )
        assert (check_plan(expect, plan) == []) is ok, hours
