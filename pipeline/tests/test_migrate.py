"""The replay rebuilds every chain view, so a later view never blocks an earlier drop."""

import migrate


def test_finds_plain_views_in_first_seen_order() -> None:
    texts = [
        "DROP VIEW IF EXISTS qa.v_start;\nCREATE VIEW qa.v_start AS SELECT 1;",
        "create or replace view QA.Latest_Run as select 2;",
        (
            "DROP VIEW IF EXISTS qa.v_drive_start;\n"
            "CREATE VIEW qa.v_drive_start AS SELECT * FROM qa.v_start;"
        ),
        "CREATE VIEW qa.v_start AS SELECT 3;",  # recreated later: listed once
    ]
    assert migrate.chain_views(texts) == [
        "qa.v_start",
        "qa.latest_run",
        "qa.v_drive_start",
    ]


def test_materialized_views_and_comments_are_not_dropped() -> None:
    texts = [
        "CREATE MATERIALIZED VIEW IF NOT EXISTS source_map.vertex_degree AS SELECT 1;",
        "-- CREATE VIEW qa.v_only_in_a_comment AS SELECT 1;",
        "CREATE VIEW qa.v_real AS SELECT 1; -- CREATE VIEW qa.v_trailing",
    ]
    assert migrate.chain_views(texts) == ["qa.v_real"]


def test_one_statement_drops_them_all() -> None:
    # Named together, Postgres resolves the order among the views itself.
    assert (
        migrate.drop_views_statement(["qa.v_start", "qa.v_drive_start"])
        == "DROP VIEW IF EXISTS qa.v_start, qa.v_drive_start"
    )
    assert migrate.drop_views_statement([]) is None


def test_the_real_chain_owns_the_view_that_broke_the_replay() -> None:
    texts = [
        p.read_text(encoding="utf-8") for p in sorted(migrate.MIGRATIONS.glob("*.sql"))
    ]
    views = migrate.chain_views(texts)
    assert {"qa.v_start", "qa.v_drive_start"} <= set(views)
    assert "source_map.vertex_degree" not in views
