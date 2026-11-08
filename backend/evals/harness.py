"""One trace interface for baseline/A/B/C, frozen demands and conversations.

Simulation is explicit and never decision evidence. Live execution needs frozen
artifacts, an independently reviewed held-out gold set, an isolated ready store
and a run-wide spending limit. No live call is the default.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import subprocess
import time
from pathlib import Path

from vaivia_routes.catalogue import load_registry
from vaivia_routes.catalogue_contract import SearchSpec

from catalogue_query.engine import Engine
from catalogue_query.guard import CypherGuard
from catalogue_query.model import Budget, OpenAIModel, SpendLedger
from catalogue_query.prompts import PROMPTS
from catalogue_query.store import FixtureStore
from evals.fixtures import build_fixture

from .manifest import ROOT, Manifest, sha, source_hashes, verify
from .scoring import aggregate, paired_statistics, score


def corpus(path: Path) -> tuple[dict, list[dict]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("version") == "reviewed-v1":
        cases = []
        for c in data["cases"]:
            cases.append(
                {
                    "id": c["id"],
                    "suite": "S1",
                    "split": "dev",
                    "turns": [
                        {
                            "message": "",
                            "specs": [c["spec"]],
                            "expected": {
                                **c["expected"],
                                "outcome": (
                                    "match" if c["expected"]["strict"] else "no_match"
                                ),
                            },
                        }
                    ],
                }
            )
        return data, cases
    return data, data["cases"]


class SimulationModel:
    """Only schema/loop plumbing, explicitly not an LLM benchmark."""

    async def complete(self, stage, payload, schema, budget):
        budget.model_call(stage)
        if stage == "author":
            return schema.model_validate({"query": payload["predicate_contract"]})
        if stage == "controller":
            return schema.model_validate({"action": "finish"})
        if stage == "answer":
            return schema.model_validate({"text": payload["sentences"][0]})
        raise ValueError(
            "English interpretation needs live mode or explicit recorded " "drafts"
        )


async def run_case(
    case: dict,
    arm: str,
    repeat: int,
    engine: Engine,
    budget_factory,
    *,
    run_id: str,
    simulation: bool = False,
) -> list[dict]:
    previous = ()
    cards = []
    traces = []
    for turn, request in enumerate(case["turns"], 1):
        budget = budget_factory()
        started = time.perf_counter()
        cards_at = None

        async def ready(_result, started_at=started):
            nonlocal cards_at
            cards_at = time.perf_counter() - started_at

        frozen = (
            tuple(SearchSpec.from_dict(s) for s in request["specs"])
            if case["suite"] == "S1"
            else None
        )
        # The old template requires resolved start IDs. Apply the same name
        # resolution for every arm before running a frozen demand.
        if frozen:
            from dataclasses import replace

            context = await engine.store.context()
            resolved = []
            for spec in frozen:
                ids = (
                    tuple(
                        s["id"]
                        for s in context["starts"]
                        if spec.start_label in s.get("serves", [])
                    )
                    if spec.start_label
                    else spec.start_ids
                )
                resolved.append(
                    replace(spec, start_ids=ids, start_label=None)
                    if spec.start_label and ids
                    else spec
                )
            frozen = tuple(resolved)
        result = await engine.run(
            request.get("message", ""),
            budget=budget,
            frozen=frozen,
            previous=previous,
            previous_cards=cards,
            near_start_ids=(
                tuple(request["near_start_ids"])
                if "near_start_ids" in request
                else None
            ),
            turn=turn,
            query_only=case["suite"] == "S1",
            on_cards=ready,
        )
        elapsed = time.perf_counter() - started
        trace = {
            "run_id": run_id,
            "case_id": case["id"],
            "suite": case["suite"],
            "split": case["split"],
            "arm": arm,
            "repeat": repeat,
            "turn": turn,
            "simulation": simulation,
            "outcome": result.outcome,
            "specs": [s.as_dict() for s in result.specs],
            "cards": result.cards,
            "alternatives": result.alternatives,
            "reading": result.reading,
            "prose": result.text,
            "plans": result.plans,
            "events": budget.events,
            "observations": result.observations,
            "facts": result.facts,
            "time_to_cards_s": cards_at,
            "elapsed_s": elapsed,
            "usage": {
                "model_calls": budget.models,
                "tool_calls": budget.tools,
                "repairs": budget.repairs,
                "input_tokens": budget.input_tokens,
                "output_tokens": budget.output_tokens,
                "cost_usd": budget.cost_usd,
            },
            "error": "unavailable" if result.outcome == "unavailable" else None,
        }
        trace["scores"] = score(trace, request["expected"])
        traces.append(trace)
        if result.outcome not in (
            "unavailable",
            "clarify",
            "unsupported",
            "unknown_start",
            "start_awaiting_review",
        ):
            previous = result.specs
            cards = result.cards + result.alternatives
    return traces


async def run_set(
    manifest: Manifest,
    cases: list[dict],
    engine_factory,
    budget_factory,
    arms: list[str],
    *,
    simulation=False,
) -> list[dict]:
    selected = [
        c
        for c in cases
        if c["suite"] in manifest.suites and c["split"] == manifest.split
    ]
    if not selected:
        raise ValueError("no cases in the frozen suite/split selection")
    if manifest.snapshot["variant"] == "clean" and any(
        c["suite"] == "S4" for c in selected
    ):
        raise ValueError("S4 requires a canary " "snapshot")
    traces = []
    for repeat in range(1, manifest.repeats_k + 1):
        for arm in arms:
            engine = engine_factory(arm)
            for case in selected:
                if case["suite"] == "S6":
                    # Two fixed warmups; paid calls share the same run ledger.
                    for _ in range(2):
                        warmup = await run_case(
                            case,
                            arm,
                            0,
                            engine,
                            budget_factory,
                            run_id=manifest.run_id,
                            simulation=simulation,
                        )
                        traces.extend({**row, "warmup": True} for row in warmup)
                    groups = await asyncio.gather(
                        *(
                            run_case(
                                case,
                                arm,
                                repeat,
                                engine,
                                budget_factory,
                                run_id=manifest.run_id,
                                simulation=simulation,
                            )
                            for _ in range(10)
                        )
                    )
                    for index, group in enumerate(groups):
                        for row in group:
                            row["load_slot"] = index
                        traces.extend(group)
                else:
                    traces.extend(
                        await run_case(
                            case,
                            arm,
                            repeat,
                            engine,
                            budget_factory,
                            run_id=manifest.run_id,
                            simulation=simulation,
                        )
                    )
    return traces


def report(traces: list[dict], manifest: Manifest, out: Path) -> dict:
    summary = {
        "run_id": manifest.run_id,
        "simulation": any(t["simulation"] for t in traces),
        "by_suite": {
            suite: aggregate([t for t in traces if t["suite"] == suite])
            for suite in manifest.suites
        },
        "all": aggregate(traces),
        "warmup_usage": {
            key: sum(t["usage"].get(key, 0) for t in traces if t.get("warmup"))
            for key in (
                "model_calls",
                "tool_calls",
                "input_tokens",
                "output_tokens",
                "cost_usd",
            )
        },
        "total_accounted_cost_usd": sum(t["usage"]["cost_usd"] for t in traces),
        "paired": paired_statistics(traces, manifest.seed),
        "decision": (
            "pending owner ADR review; simulation/dev results never select "
            "a production "
            "winner"
        ),
    }
    out.mkdir(parents=True, exist_ok=True)
    (out / "traces.jsonl").write_text(
        "".join(
            json.dumps(t, ensure_ascii=False, allow_nan=False) + "\n" for t in traces
        ),
        encoding="utf-8",
    )
    (out / "metrics.json").write_text(
        json.dumps(summary, indent=2, allow_nan=False), encoding="utf-8"
    )
    text = (
        "# Query-builder ADR evidence: "
        f"{manifest.run_id}"
        "\n\nStatus: proposed.\n\nPre-registration: "
        "`"
        f"{manifest.preregistration_commit}"
        "`. X=10, Y=2, Z=5 percentage points; "
        "k=5.\n\n"
    )
    text += (
        "Simulation/dev evidence cannot select a production winner. "
        + summary["decision"]
        + ".\n\n"
    )
    text += (
        "| Arm | Correct | Precision | Hit@3 | pass^5 | p95 cards | p95 complete "
        "| Model calls/turn | Gate failures |\n|---|---:|---:|---:|---:|---:|---:"
        "|---:|---:|\n"
    )
    for arm, m in summary["all"].items():
        text += (
            "| "
            f"{arm}"
            " | "
            f"{m['correct_mean']}"
            " | "
            f"{m['eligible_precision']}"
            " | "
            f"{m['hit_at_3']}"
            " | "
            f"{m['pass_k']}"
            " | "
            f"{m['cards_p95_s']}"
            " | "
            f"{m['completion_p95_s']}"
            " | "
            f"{m['mean_model_calls']}"
            " | "
            f"{sum(m['gates'].values())}"
            " |\n"
        )
    text += (
        "\nDecision and consequences await the reviewed held-out runs, S0/S5 "
        "gates, S6 load and change-cost exercise. Fixture coverage is not "
        "territorial coverage.\n"
    )
    (out / "adr.md").write_text(text, encoding="utf-8")
    return summary


def freeze(args):
    body = json.loads(args.input.read_text(encoding="utf-8"))
    body["git_commit"] = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
    ).strip()
    body["sources_sha256"] = source_hashes()
    body["gold_sha256"] = sha(args.cases)
    body["prompts_sha256"] = {
        k: hashlib.sha256(v.encode()).hexdigest() for k, v in PROMPTS.items()
    }
    for key, path in body["artifacts"].items():
        if key == "embedding_index":
            body["embedding"]["index_sha256"] = sha(Path(path))
        else:
            body["snapshot"][key + "_sha256"] = sha(Path(path))
    manifest = Manifest.model_validate(body)
    verify(manifest, args.cases)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(manifest.model_dump_json(indent=2), encoding="utf-8")
    print("Frozen manifest: " + str(args.output))


async def execute(args):
    manifest = Manifest.model_validate_json(args.manifest.read_text(encoding="utf-8"))
    verify(manifest, args.cases)
    _metadata, cases = corpus(args.cases)
    arms = args.arms.split(",")
    if not arms or set(arms) - {"baseline", "a", "b", "c"}:
        raise ValueError("unknown arm")
    if not args.fixture_simulation and not args.live:
        raise ValueError("choose explicit fixture simulation or live " "mode")
    if args.live and (args.max_cost_usd is None or args.max_cost_usd <= 0):
        raise ValueError("live requires a positive run-wide spending " "cap")
    output = ROOT / "data/parco_dei_colli/generated/evals/runs" / manifest.run_id
    if output.exists():
        raise ValueError("run ID already used; freeze a new manifest")
    output.mkdir(parents=True)
    (output / "started.json").write_text(
        args.manifest.read_text(encoding="utf-8"), encoding="utf-8"
    )
    registry = load_registry(ROOT / "data/parco_dei_colli/characters.yaml")
    resources = []
    try:
        if args.fixture_simulation:
            if manifest.split != "dev":
                raise ValueError("simulation cannot consume held-out " "cases")
            store = FixtureStore(build_fixture(), registry)
            model = SimulationModel()
            guard = CypherGuard(args.parser)
        else:
            if not args.runtime:
                raise ValueError("live needs explicit isolated runtime " "settings")
            from .runtime import open_runtime

            store, guard, resources = await open_runtime(args.runtime, manifest)
            model = OpenAIModel(
                os.environ.get("OPENAI_API_KEY", ""),
                manifest.model["id"],
                strict_snapshot=True,
            )
            resources.append(model)
        ledger = SpendLedger(args.max_cost_usd) if args.live else None

        def budget():
            return Budget(
                max_cost_usd=args.max_cost_usd,
                run_ledger=ledger,
                input_usd_per_million=manifest.prices["input_usd_per_million"],
                output_usd_per_million=manifest.prices["output_usd_per_million"],
            )

        async def embed(text, turn_budget):
            return await model.embed(
                text, turn_budget, manifest.prices["embedding_usd_per_million"]
            )

        def engine(arm):
            return Engine(
                store, model, arm, guard, embedder=embed if args.live else None
            )

        traces = await run_set(
            manifest, cases, engine, budget, arms, simulation=args.fixture_simulation
        )
        result = report(traces, manifest, output)
        print(
            json.dumps(
                {
                    "run_id": manifest.run_id,
                    "traces": len(traces),
                    "simulation": result["simulation"],
                    "report": str(output / "adr.md"),
                }
            )
        )
    finally:
        for resource in reversed(resources):
            if hasattr(resource, "aclose"):
                await resource.aclose()
            elif hasattr(resource, "close"):
                await resource.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("freeze")
    p.add_argument("--input", type=Path, required=True)
    p.add_argument("--cases", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p = sub.add_parser("run")
    p.add_argument("--manifest", type=Path, required=True)
    p.add_argument("--cases", type=Path, required=True)
    p.add_argument("--arms", default="baseline,a,b,c")
    modes = p.add_mutually_exclusive_group()
    modes.add_argument("--fixture-simulation", action="store_true")
    modes.add_argument("--live", action="store_true")
    p.add_argument("--max-cost-usd", type=float)
    p.add_argument("--runtime", type=Path)
    p.add_argument("--parser", default="http://127.0.0.1:55499")
    args = parser.parse_args()
    if args.command == "freeze":
        freeze(args)
    else:
        asyncio.run(execute(args))


if __name__ == "__main__":
    main()
