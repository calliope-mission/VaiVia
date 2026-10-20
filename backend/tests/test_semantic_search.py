"""Semantic search: the 503-until-populated rule, and the embedding plumbing."""

from core.embeddings import embedding_input, input_sha
from scripts.embed_trails import plan
from tests.conftest import TRAIL_ROW

USER = {"x-user-id": "u1"}


def scored_row(**overrides):
    row = {**TRAIL_ROW, "score": 0.91}
    row.update(overrides)
    return row


def test_unpopulated_index_returns_503_not_empty(client, db):
    db.when("count_embedded_trails", [{"trails": 3, "embedded": 0}])
    response = client.post(
        "/trails/semantic-search", json={"query": "lake views"}, headers=USER
    )
    assert response.status_code == 503
    assert "unpopulated" in response.json()["detail"]
    # The refusal must happen before any embedding is spent.
    assert all(name != "semantic_search_trails" for name, _ in db.calls)


def test_search_embeds_the_query_and_returns_scored_trails(client, db, embedder):
    db.when("count_embedded_trails", [{"trails": 3, "embedded": 3}])
    db.when("semantic_search_trails", [scored_row()])

    response = client.post(
        "/trails/semantic-search",
        json={"query": "quiet forest ride", "limit": 3},
        headers=USER,
    )
    assert response.status_code == 200
    body = response.json()
    assert body["count"] == 1
    assert body["trails"][0]["id"] == "tf_001"
    assert body["trails"][0]["score"] == 0.91

    # The user's text was embedded, and the vector — not the text — hit the db.
    assert embedder.calls == [["quiet forest ride"]]
    params = db.params_for("semantic_search_trails")
    assert params["limit"] == 3
    assert isinstance(params["embedding"], list) and len(params["embedding"]) == 1536


def test_query_shorter_than_three_chars_is_rejected(client):
    response = client.post(
        "/trails/semantic-search", json={"query": "ok"}, headers=USER
    )
    assert response.status_code == 422


def test_limit_is_capped(client):
    response = client.post(
        "/trails/semantic-search",
        json={"query": "anything", "limit": 100},
        headers=USER,
    )
    assert response.status_code == 422


def test_semantic_search_needs_a_user(client):
    response = client.post("/trails/semantic-search", json={"query": "lake views"})
    assert response.status_code == 401


def test_spent_daily_cap_refuses_before_any_embedding(client, db, embedder):
    # Embedding the query is an OpenAI call: the cap is checked first, as /chat
    # checks it, so a user past the cap cannot keep spending here.
    import asyncio

    from api.main import app
    from core.config import get_settings

    limit = get_settings().daily_token_quota_per_user
    asyncio.run(app.state.store.record_usage("u1", None, "m", limit, 0))
    db.when("count_embedded_trails", [{"trails": 3, "embedded": 3}])

    response = client.post(
        "/trails/semantic-search", json={"query": "lake views"}, headers=USER
    )
    assert response.status_code == 429
    assert embedder.calls == []
    assert db.calls == []


def test_the_query_embedding_is_billed_to_the_user(client, db):
    # The cap is checked before the call; the tokens must also count after,
    # or embeddings are free under it forever.
    import asyncio

    from api.main import app

    db.when("count_embedded_trails", [{"trails": 3, "embedded": 3}])
    db.when("semantic_search_trails", [])
    response = client.post(
        "/trails/semantic-search", json={"query": "quiet forest ride"}, headers=USER
    )
    assert response.status_code == 200
    # FakeEmbedder bills one token per word.
    assert asyncio.run(app.state.store.tokens_used_today("u1")) == 3


# ── Embedding job planning (pure functions, no db) ────────────────────────────


def _trail(**overrides):
    base = {
        "id": "tf_001",
        "description": "A scenic loop.",
        "landscape_description": "Lakeside gravel.",
        "difficulty_notes": "Two rock gardens.",
        "embedded_sha": None,
    }
    base.update(overrides)
    return base


def test_embedding_input_is_the_ratified_concatenation():
    text = embedding_input("A loop.", "Gravel.", "Rocky.")
    assert text == "A loop.\nGravel.\nRocky."
    # Missing parts drop out rather than injecting empty lines.
    assert embedding_input("A loop.", None, "  ") == "A loop."


def test_embedding_input_includes_ontology_and_pois_when_given():
    text = embedding_input(
        "A loop.",
        None,
        None,
        activity="mtb",
        difficulty="Intermediate",
        best_seasons=["spring", "summer"],
        pois=[
            {"name": "Lago di Como", "type": "lake"},
            {"name": None, "type": "hut"},
            {"name": "ghost", "type": None},  # typeless placeholders drop out
        ],
    )
    assert "Intermediate mtb" in text
    assert "Best seasons: spring, summer." in text
    assert "Along the way: Lago di Como (lake), hut." in text
    assert "ghost" not in text


def test_plan_embeds_new_and_changed_skips_unchanged_and_empty():
    unchanged_text = embedding_input(
        "A scenic loop.", "Lakeside gravel.", "Two rock gardens."
    )
    trails = [
        _trail(id="new"),
        _trail(id="same", embedded_sha=input_sha(unchanged_text)),
        _trail(id="edited", embedded_sha="stale-sha"),
        _trail(
            id="blank",
            description=None,
            landscape_description=None,
            difficulty_notes=None,
        ),
    ]
    to_embed, unchanged, empty = plan(trails)
    assert [t["id"] for t in to_embed] == ["new", "edited"]
    assert unchanged == 1
    assert empty == 1
    # Each planned row carries the text to embed and the sha to store.
    assert all(t["text"] and t["sha"] == input_sha(t["text"]) for t in to_embed)
