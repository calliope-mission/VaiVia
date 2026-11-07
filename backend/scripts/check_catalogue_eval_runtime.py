"""Real-store smoke evaluation with scripted author output, never paid calls.

This checks graph/SQL/geometry/card plumbing; it is not model accuracy evidence.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time
from pathlib import Path
from types import SimpleNamespace

from vaivia_routes.catalogue_contract import SearchSpec

from catalogue_query.engine import Engine
from catalogue_query.model import Budget
from evals.harness import SimulationModel
from evals.runtime import open_runtime

CASE_PATH = Path(__file__).resolve().parents[1] / "evals/cases/reviewed_contract.json"


async def main(path, selected_cases=()):
    data = json.loads(await asyncio.to_thread(path.read_text, encoding="utf-8"))
    if data.get("scope") != "fixture-evaluation-only":
        raise ValueError("only fictional evaluation runtimes accepted")
    manifest = SimpleNamespace(
        snapshot={"release": "fixture-reviewed-v1", "variant": data["snapshot_variant"]}
    )
    store, guard, resources = await open_runtime(path, manifest)
    try:
        cases = json.loads(
            await asyncio.to_thread(CASE_PATH.read_text, encoding="utf-8")
        )["cases"]
        if selected_cases:
            cases = [c for c in cases if c["id"] in selected_cases]
            if {c["id"] for c in cases} != set(selected_cases):
                raise ValueError("unknown integration case")
        counts = {"a": 0, "b": 0, "c": 0}
        warmups = []
        for case in cases:
            spec = SearchSpec.from_dict(case["spec"])
            expected = case["expected"]
            selected = {}
            for arm in ("a", "b", "c"):
                engine = Engine(store, SimulationModel(), arm, guard)
                # Fixed warm-up is reported separately; a cold timeout must
                # remain unavailable rather than become a false no-match.
                for index in range(2):
                    started = time.perf_counter()
                    cold = await engine.run("", frozen=(spec,), query_only=True)
                    warmups.append(
                        {
                            "case": case["id"],
                            "arm": arm,
                            "warmup": index,
                            "outcome": cold.outcome,
                            "elapsed_s": time.perf_counter() - started,
                        }
                    )
                budget = Budget()
                result = await engine.run(
                    "", budget=budget, frozen=(spec,), query_only=True
                )
                assert result.outcome == (
                    "match" if expected["strict"] else "no_match"
                ), (
                    case["id"],
                    arm,
                    result.outcome,
                    result.text,
                    result.observations,
                    budget.events,
                    {"elapsed_s": time.perf_counter() - budget.started},
                )
                ids = {c["id"] for c in result.cards}
                assert ids <= set(expected["strict"]) and bool(ids) == bool(
                    expected["strict"]
                ), (case["id"], arm, ids)
                assert all(
                    c["id"] in expected["alternatives"] for c in result.alternatives
                )
                selected[arm] = [c["id"] for c in result.cards]
                counts[arm] += 1
            assert selected["a"] == selected["b"] == selected["c"], (
                case["id"],
                selected,
            )
            print(case["id"], "real stores/card hydration PASS", flush=True)
        print(
            json.dumps(
                {
                    "passed": True,
                    "cases_by_arm": counts,
                    "simulation": True,
                    "paid_model_calls": 0,
                    "warmup_outcomes": warmups,
                }
            )
        )
    finally:
        for resource in reversed(resources):
            await resource.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", type=Path, required=True)
    parser.add_argument("--case", action="append", default=[])
    args = parser.parse_args()
    asyncio.run(main(args.runtime, args.case))
