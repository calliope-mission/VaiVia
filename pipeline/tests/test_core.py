"""Settings resolution: the pipeline finds its database without a live server."""

import core


def test_env_var_wins(monkeypatch) -> None:
    monkeypatch.setenv("PIPELINE_DATABASE_URL", "postgresql://x:y@127.0.0.1:5433/z")
    assert core.database_url() == "postgresql://x:y@127.0.0.1:5433/z"


def test_derived_from_postgis_vars(monkeypatch, tmp_path) -> None:
    monkeypatch.delenv("PIPELINE_DATABASE_URL", raising=False)
    (tmp_path / ".env").write_text(
        "POSTGIS_PASSWORD=pw\nPOSTGIS_PORT=5433\n# comment=ignored\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(core, "REPO_ROOT", tmp_path)
    assert core.database_url() == "postgresql://vaivia:pw@127.0.0.1:5433/vaivia_geo"


def test_regions_match_backend() -> None:
    # The pipeline and backend must agree on what the two provinces are; a
    # drifted bbox silently builds a pack for a different place.
    assert core.REGIONS["Lecco"] == (45.8, 9.3, 46.0, 9.6)
    assert core.REGIONS["Bergamo"] == (45.68, 9.55, 45.92, 9.85)


def test_crs_pair() -> None:
    assert core.CRS_STORAGE == 4326
    assert core.CRS_METRIC == 32632


def test_sqlalchemy_url_selects_psycopg3(monkeypatch) -> None:
    # A bare postgresql:// resolves to psycopg2, which is not installed and is
    # not the driver this pipeline uses.
    monkeypatch.setenv("PIPELINE_DATABASE_URL", "postgresql://u:p@127.0.0.1:5433/db")
    assert core.sqlalchemy_url() == "postgresql+psycopg://u:p@127.0.0.1:5433/db"


def test_sqlalchemy_url_leaves_an_explicit_dialect_alone(monkeypatch) -> None:
    monkeypatch.setenv("PIPELINE_DATABASE_URL", "postgresql+psycopg://u:p@h/db")
    assert core.sqlalchemy_url() == "postgresql+psycopg://u:p@h/db"


def test_finish_run_stamps_the_wall_clock_not_the_transaction_start():
    """A run is one transaction; now() there is its start, so every run in
    the ledger would last 0 s."""

    class Recorder:
        sql = ""

        def execute(self, sql, params):
            self.sql = sql

    conn = Recorder()
    core.finish_run(conn, "run-1", {"rows": 1})
    assert "finished_at = clock_timestamp()" in conn.sql
    assert "now()" not in conn.sql
