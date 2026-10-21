"""curate.drive without a database: a dry run writes nothing."""

from __future__ import annotations

import sys
from typing import Self

from curate import drive


class FakeConn:
    """Records statements; commits on a clean exit unless rolled back, as
    psycopg's connection block does."""

    def __init__(self) -> None:
        self.sql: list[str] = []
        self.committed = False
        self.rolled_back = False

    def __enter__(self) -> Self:
        return self

    def __exit__(self, exc_type, *_) -> None:
        if exc_type is None and not self.rolled_back:
            self.committed = True

    def execute(self, sql: str, params=None) -> FakeConn:
        self.sql.append(sql)
        return self

    def fetchone(self) -> tuple[int]:
        return (1,)

    def fetchall(self) -> list:
        return []

    def rollback(self) -> None:
        self.rolled_back = True


def test_a_dry_run_rolls_back_the_noding_it_ran_to_count(monkeypatch):
    conn = FakeConn()
    monkeypatch.setattr(drive, "connect", lambda: conn)
    monkeypatch.setattr(sys, "argv", ["drive", "--dry-run"])

    drive.main()

    # It nodes car_edge to count real snaps, then undoes it.
    assert any("TRUNCATE staging.car_edge" in s for s in conn.sql)
    assert conn.rolled_back and not conn.committed
    # No ledger row, no matrix.
    assert not any("build_run" in s or "drive_min" in s for s in conn.sql)
