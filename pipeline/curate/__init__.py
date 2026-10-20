"""Curate: rows derived from the network. Shared: is a curated table still
built against the network that source_map.edge holds now?"""

NETWORK_RUNS = "SELECT DISTINCT run_id FROM source_map.edge"


def network_runs_of(conn, run_id: str) -> list[str]:
    """The network run ids a given curate run recorded itself as built against."""
    row = conn.execute(
        "SELECT parameters -> 'network_run_id' FROM provenance.build_run WHERE run_id = %s",
        (run_id,),
    ).fetchone()
    if not row or row[0] is None:
        return []
    return list(row[0])


def check_current(
    conn, table: str, module: str, stale_words: str, current_words: str
) -> int:
    """Report whether `table` still describes the network. 0 = current,
    1 = empty, 2 = stale. `stale_words` / `current_words` finish the sentences
    ("links were built against" / "links against")."""
    (rows,) = conn.execute(f"SELECT count(*) FROM {table}").fetchone()
    if rows == 0:
        print(f"{table} is empty - run `python -m {module}`")
        return 1

    built_against: set[str] = set()
    for (run_id,) in conn.execute(f"SELECT DISTINCT run_id FROM {table}"):
        built_against.update(network_runs_of(conn, run_id))

    network = {r for (r,) in conn.execute(NETWORK_RUNS)}
    unseen = network - built_against
    if unseen:
        print(
            f"STALE: {rows:,} {stale_words} {sorted(built_against)}, "
            f"but source_map.edge now holds edges from {sorted(unseen)}.\n"
            f"Re-run `python -m {module}`."
        )
        return 2

    print(f"current: {rows:,} {current_words} network run(s) {sorted(built_against)}")
    return 0
