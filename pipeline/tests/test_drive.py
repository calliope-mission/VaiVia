"""curate.drive without a database: a dry run writes nothing, and a pack is
never exported over drive times that do not describe the network."""

from __future__ import annotations

import sys
from typing import Self

import pytest

from curate import drive
from export import pack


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


class LedgerConn:
    """Answers the queries check_current makes: drive_min's rows and runs,
    each run's recorded network, and the network source_map.edge holds now."""

    def __init__(self, rows: int, recorded: list[str] | None, network: list[str]):
        self.rows, self.recorded, self.network = rows, recorded, network
        self.sql: list[str] = []
        self._result: list = []

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_) -> None:
        pass

    def execute(self, sql: str, params=None) -> Self:
        self.sql.append(sql)
        if sql.startswith("SELECT count(*)"):
            self._result = [(self.rows,)]
        elif "network_run_id" in sql:
            self._result = [(self.recorded,)]
        elif "FROM source_map.drive_min" in sql:
            self._result = [("drive-1",)]
        else:  # NETWORK_RUNS
            self._result = [(r,) for r in self.network]
        return self

    def fetchone(self):
        return self._result[0]

    def __iter__(self):
        return iter(self._result)


@pytest.mark.parametrize(
    ("rows", "recorded", "expected"),
    [
        (0, None, 1),  # empty
        (5, None, 2),  # a run that never recorded its network
        (5, ["topology-old"], 2),  # built on a network since replaced
        (5, ["topology-new"], 0),  # current
    ],
)
def test_check_reads_drive_times_against_the_network(rows, recorded, expected):
    conn = LedgerConn(rows, recorded, ["topology-new"])
    assert drive.check(conn) == expected


def test_the_pack_export_refuses_stale_drive_times_before_writing(monkeypatch):
    conn = LedgerConn(5, ["topology-old"], ["topology-new"])
    monkeypatch.setattr(pack, "connect", lambda: conn)
    monkeypatch.setattr(sys, "argv", ["pack", "--dry-run"])

    with pytest.raises(SystemExit, match="curate.drive"):
        pack.main()
    # Refused first: no ledger row, no edges read.
    assert not any("INSERT" in s for s in conn.sql)
    assert pack.EDGES not in conn.sql
