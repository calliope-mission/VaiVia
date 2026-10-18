"""Render a conversation as markdown: the turns, the plans, the notes.

The log already exists — every turn's user text, assistant prose, intents and
result ids are in Supabase (messages.intent, messages.result_refs); what was
missing was the review surface. This renders it for reading in a terminal or
pasting into a review: per turn the message, the standing plan re-spoken
through readback.describe (a deterministic recompute, so the composer's own
decisions — the widened band, the capped difficulty — are on the record), and
the returned route ids.

A user message starting with BUG / FIX / NOTE is flagged as a heading, so a
problem typed mid-use ("BUG: the routes disappeared") is findable later with
the surrounding turns as its evidence.

A thumbs-down (message_feedback, migrations 0004-0006) prints under the answer
it judged: the comment, the expected text, and — for a vote on one route card —
that card's stored facts (result_refs.loop_facts). A drawn id is gone after the
next draw, so the facts say which route it was. Upvotes are not read.

--json prints one golden-shaped stub per downvoted answer (Phase 8 E2):
{"id": "fb-<message_id[:8]>", "question" | "turns", "expect": {}, "review": ...}.
"expect" stays empty on purpose: the owner writes it. "review" is reviewer
context — the standing plan, the cards' facts, the comment — and is deleted
once the expectation is written. Real question text may go into
golden_questions.json; never a user or conversation id, and personal details
are stripped by hand. fb-<message_id[:8]> is the only identifier that travels.

Run from backend/ (reads DATABASE_URL like apply_migrations):
    uv run python -m scripts.dump_conversation             # newest conversation
    uv run python -m scripts.dump_conversation --conversation <uuid>
    uv run python -m scripts.dump_conversation --all
    uv run python -m scripts.dump_conversation --downvotes         # with a thumbs-down
    uv run python -m scripts.dump_conversation --downvotes --json  # eval stubs
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
from typing import Any

import asyncpg

from chat.composer import standing_load
from chat.readback import describe
from core.pg import asyncpg_ssl
from scripts.apply_migrations import load_database_url

NOTE_PATTERN = re.compile(r"^(BUG|FIX|NOTE)\b", re.IGNORECASE)

CONVERSATIONS = """
SELECT id::text, title, created_at
FROM conversations
ORDER BY created_at DESC
"""

DOWNVOTED = """
SELECT c.id::text, c.title, c.created_at
FROM conversations c
WHERE EXISTS (
    SELECT 1 FROM message_feedback f
    WHERE f.conversation_id = c.id AND f.vote = -1
)
ORDER BY c.created_at DESC
"""

# Only the downvotes ride along: upvotes are not eval material (Phase 8 E2).
MESSAGES = """
SELECT m.id::text, m.role, m.content, m.intent, m.result_refs, m.created_at,
       (SELECT json_agg(json_build_object(
                    'route_id', f.route_id,
                    'comment', f.comment,
                    'expected', f.expected
                ) ORDER BY f.route_id)
        FROM message_feedback f
        WHERE f.message_id = m.id AND f.vote = -1) AS downvotes
FROM messages m
WHERE m.conversation_id = $1::uuid
ORDER BY m.created_at
"""


def _jsonb(value: Any) -> dict | None:
    """asyncpg returns jsonb as text (no codec registered); tolerate both."""
    if value is None or isinstance(value, dict):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return None


def _jsonb_list(value: Any) -> list:
    """The json_agg column: text or a list, NULL when there is no row."""
    if value is None or isinstance(value, list):
        return value or []
    try:
        loaded = json.loads(value)
    except (TypeError, ValueError):
        return []
    return loaded if isinstance(loaded, list) else []


def _stored_routes(refs: Any) -> list[dict[str, Any]]:
    facts = (_jsonb(refs) or {}).get("loop_facts") or []
    return [f for f in facts if isinstance(f, dict)]


def route_facts(refs: Any, route_id: str) -> dict[str, Any] | None:
    """The stored facts of the card a vote named, without its id. A turn from
    before loop_facts was stored still says WHICH card: its position."""
    for facts in _stored_routes(refs):
        if facts.get("id") == route_id:
            return {k: v for k, v in facts.items() if k != "id"}
    ids = (_jsonb(refs) or {}).get("loop_ids") or []
    if route_id in ids:
        return {"ordinal": ids.index(route_id) + 1, "facts": "not stored"}
    return None


def _facts_line(facts: dict[str, Any]) -> str:
    parts = []
    if facts.get("ordinal") is not None:
        parts.append(f"#{facts['ordinal']}")
    if facts.get("distance_m") is not None:
        parts.append(f"{facts['distance_m'] / 1000:.1f} km")
    if facts.get("ascent_m") is not None:
        parts.append(f"+{facts['ascent_m']:.0f} m")
    for key in ("shape", "surface_dominant", "destination_name"):
        if facts.get(key):
            parts.append(str(facts[key]))
    return ", ".join(parts)


def render_downvote(vote: dict[str, Any], refs: Any) -> str:
    """One thumbs-down -> one markdown line."""
    route_id = vote.get("route_id") or ""
    if not route_id:
        target = "answer"
    else:
        facts = route_facts(refs, route_id)
        if not facts:
            target = "route (not in this answer's results)"
        else:
            target = f"route {_facts_line(facts)}"
            if facts.get("facts") == "not stored":
                target += " (facts not stored)"
    line = f"- 👎 {target}"
    if vote.get("comment"):
        line += f" — wrong: {vote['comment']}"
    if vote.get("expected"):
        line += f" — expected: {vote['expected']}"
    return line


def render_message(
    role: str, content: str, intent: Any, refs: Any, downvotes: Any = None
) -> list[str]:
    """One turn -> markdown lines. Pure, so it is tested."""
    lines: list[str] = []
    if role == "user":
        if NOTE_PATTERN.match(content.strip()):
            lines.append(f"### 🏷 {content.strip()}")
        else:
            lines.append(f"**user:** {content}")
        return lines

    lines.append(f"**assistant:** {content}")
    data = _jsonb(intent) or {}
    subqueries = data.get("subqueries") or []
    if subqueries:
        kinds = ", ".join(s.get("kind", "?") for s in subqueries)
        lines.append(f"- intents: {kinds}")
    plan = standing_load(data.get("standing"))
    if plan is not None:
        for row in describe(plan):
            lines.append(f"- {row['key']}: {row['value']}")
    refs_data = _jsonb(refs) or {}
    ids = (refs_data.get("loop_ids") or []) + (refs_data.get("trail_ids") or [])
    if ids:
        lines.append(f"- results: {', '.join(ids)}")
    for vote in _jsonb_list(downvotes):
        lines.append(render_downvote(vote, refs))
    return lines


def downvote_stubs(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One golden-shaped stub per downvoted answer. Pure, so it is tested.

    The turns are every user message before that answer, so the eval replays
    the conversation as it was. "expect" stays empty: the owner writes it."""
    stubs: list[dict[str, Any]] = []
    turns: list[str] = []
    for message in messages:
        if message["role"] == "user":
            turns.append(message["content"])
            continue
        votes = _jsonb_list(message.get("downvotes"))
        if not votes or not turns:
            continue
        refs = message.get("result_refs")
        standing = (_jsonb(message.get("intent")) or {}).get("standing")
        plan = standing_load(standing)
        outing = (standing or {}).get("outing") if isinstance(standing, dict) else None
        review: dict[str, Any] = {
            "plan": (
                [f"{r['key']}: {r['value']}" for r in describe(plan)] if plan else []
            ),
            # describe() reads back the trail side only; an outing is the
            # request as the model read it — what "expect" is written against.
            "outing": (
                {k: v for k, v in outing.items() if v not in (None, [], {})}
                if isinstance(outing, dict)
                else None
            ),
            "answer": message["content"],
            "routes": [
                {k: v for k, v in facts.items() if k != "id"}
                for facts in _stored_routes(refs)
            ],
            "assumptions": (_jsonb(refs) or {}).get("assumptions") or [],
            "votes": [
                {
                    "route": (
                        route_facts(refs, vote["route_id"])
                        if vote.get("route_id")
                        else "answer"
                    ),
                    "comment": vote.get("comment"),
                    "expected": vote.get("expected"),
                }
                for vote in votes
            ],
        }
        stub: dict[str, Any] = {"id": f"fb-{message['id'][:8]}"}
        if len(turns) == 1:
            stub["question"] = turns[0]
        else:
            stub["turns"] = list(turns)
        stub["expect"] = {}
        stub["review"] = review
        stubs.append(stub)
    return stubs


def render_conversation(
    conversation: dict[str, Any], messages: list[dict[str, Any]]
) -> str:
    title = conversation.get("title") or "(untitled)"
    day = str(conversation["created_at"])[:19]
    out = [f"## {title} — {day}", ""]
    for message in messages:
        out.extend(
            render_message(
                message["role"],
                message["content"],
                message.get("intent"),
                message.get("result_refs"),
                message.get("downvotes"),
            )
        )
        out.append("")
    return "\n".join(out)


async def main() -> None:
    # Windows consoles default to a legacy codepage; the dump is UTF-8 prose.
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--conversation", help="one conversation by id")
    parser.add_argument("--all", action="store_true", help="every conversation")
    parser.add_argument(
        "--downvotes",
        action="store_true",
        help="every conversation holding a thumbs-down",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="print eval stubs for the downvoted answers instead of markdown",
    )
    args = parser.parse_args()

    url = load_database_url()
    conn = await asyncpg.connect(url, ssl=asyncpg_ssl(url), statement_cache_size=0)
    try:
        query = DOWNVOTED if args.downvotes else CONVERSATIONS
        rows = [dict(r) for r in await conn.fetch(query)]
        if args.conversation:
            rows = [r for r in rows if r["id"] == args.conversation]
            if not rows:
                raise SystemExit(f"no conversation {args.conversation}")
        elif not (args.all or args.downvotes):
            rows = rows[:1]  # --latest is the default
        if not rows:
            raise SystemExit("no downvotes" if args.downvotes else "no conversations")
        stubs: list[dict[str, Any]] = []
        for conversation in rows:
            messages = [dict(r) for r in await conn.fetch(MESSAGES, conversation["id"])]
            if args.json:
                stubs.extend(downvote_stubs(messages))
            else:
                print(render_conversation(conversation, messages))
        if args.json:
            print(json.dumps(stubs, indent=1, ensure_ascii=False))
    finally:
        await conn.close()


if __name__ == "__main__":
    asyncio.run(main())
