"""Apply the pipeline/sql/v2 migrations in filename order against PostGIS.

Every migration must be idempotent — re-running is the normal case, not an
error (the same rule backend/scripts/apply_migrations.py enforces for the
Supabase schema). The whole replay runs in one transaction, so a failure rolls
the store back to exactly what it was.

Views are rebuilt, never patched (``DROP VIEW IF EXISTS`` + ``CREATE VIEW``),
but an earlier file cannot know about a view a later file stacks on top: 0010's
``qa.v_drive_start`` reads ``qa.v_start``, which 0001-0003 drop, so a plain
replay on a store at head failed in 0001. The replay therefore first drops
every plain view the chain creates, in one statement (Postgres resolves the
order among views named together), and the files recreate them all. A view
the chain does not own that depends on one of them still stops the run: that
is a dependency to look at, not to cascade away. Materialized views hold data
and are left to the files that own them.

``sql/v2/`` is the only chain. Its baseline creates the layout (staging /
source_map / catalogue / qa / provenance) from scratch and stamps
``provenance.chain_version``, which the run checks afterwards.

There was a v1 chain, and a one-shot ``convert_v2.py`` that renamed a v1 store
into this layout. Both were deleted once every store had been converted; git
holds them if a pre-cutover backup ever surfaces.

Run from pipeline/:
    uv run python migrate.py
    uv run python migrate.py --dry-run
"""

from __future__ import annotations

import argparse
import re
from pathlib import Path

from core import connect

MIGRATIONS = Path(__file__).resolve().parent / "sql" / "v2"
CHAIN_VERSION = 2

# `CREATE VIEW x` / `CREATE OR REPLACE VIEW x`, not `CREATE MATERIALIZED VIEW`.
_CREATE_VIEW = re.compile(
    r"\bCREATE\s+(?:OR\s+REPLACE\s+)?VIEW\s+(?:IF\s+NOT\s+EXISTS\s+)?"
    r"([A-Za-z_]\w*\.[A-Za-z_]\w*)",
    re.IGNORECASE,
)
_LINE_COMMENT = re.compile(r"--[^\n]*")


def chain_views(sql_texts: list[str]) -> list[str]:
    """Every schema-qualified plain view the chain creates, first-seen order."""
    seen: dict[str, None] = {}
    for text in sql_texts:
        for name in _CREATE_VIEW.findall(_LINE_COMMENT.sub("", text)):
            seen.setdefault(name.lower(), None)
    return list(seen)


def drop_views_statement(views: list[str]) -> str | None:
    """One DROP for all of them, so their order among themselves never matters."""
    return f"DROP VIEW IF EXISTS {', '.join(views)}" if views else None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    files = sorted(MIGRATIONS.glob("*.sql"))
    if not files:
        raise SystemExit(f"no .sql files under {MIGRATIONS}")

    texts = [path.read_text(encoding="utf-8") for path in files]
    views = chain_views(texts)
    drop = drop_views_statement(views)

    if args.dry_run:
        print(f"would drop {len(views)} chain view(s) for the rebuild")
        for path, text in zip(files, texts):
            print(f"would apply v2/{path.name} ({len(text)} bytes)")
        return

    with connect() as conn:
        with conn.transaction():
            if drop:
                conn.execute(drop)
                print(f"dropped {len(views)} chain view(s) for the rebuild")
            for path, text in zip(files, texts):
                conn.execute(text)
                print(f"applied v2/{path.name}")

        version = conn.execute(
            "SELECT max(version) FROM provenance.chain_version"
        ).fetchone()[0]
        if version != CHAIN_VERSION:
            raise SystemExit(f"chain stamp reads {version}, expected {CHAIN_VERSION}")

        rows = conn.execute("""
            SELECT n.nspname, count(c.relname)
            FROM pg_namespace n
            LEFT JOIN pg_class c ON c.relnamespace = n.oid AND c.relkind = 'r'
            WHERE n.nspname IN
                ('staging', 'source_map', 'catalogue', 'qa', 'provenance')
            GROUP BY n.nspname ORDER BY n.nspname
            """).fetchall()
        print("\nschema now:")
        for schema, tables in rows:
            print(f"  {schema:<11} {tables} table(s)")


if __name__ == "__main__":
    main()
