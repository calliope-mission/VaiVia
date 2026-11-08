"""Catalogue acceptance: 48 named-start examples plus 20 language variations.

Default is deterministic/offline intent compilation. --live-llm explicitly
spends model calls; --graph checks the approved isolated catalogue. The latter
cannot pass until owner-approved real routes have been released.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import time
from pathlib import Path
from statistics import quantiles

import yaml
from vaivia_routes.catalogue import load_registry

from chat.catalogue import compile_ask, refine_selected
from chat.composer import (
    ComposedPlan,
    apply_delta,
    compose,
    drop_unsaid_places,
    standing_dump,
)
from chat.intents import OutingIntent

ROOT = Path(__file__).resolve().parents[2]
DATASET = ROOT / "backend/fixtures/catalogue_questions.json"


def check(row: dict, plan: ComposedPlan, registry: dict, starts: dict) -> list[str]:
    if plan.is_clarify:
        return (
            []
            if row["expected"].get("clarification")
            else ["unexpected model/composer clarification"]
        )
    ask = compile_ask(plan, registry, starts)
    expected = row["expected"]
    if expected.get("clarification"):
        return [] if ask.clarification else ["missing location clarification"]
    failures = []
    if ask.clarification:
        failures.append(ask.clarification)
    if expected.get("character") not in ask.characters:
        failures.append("wrong character/activity")
    if "starts" in expected and ask.starts != expected["starts"]:
        failures.append("wrong named start")
    if "start_count" in expected and len(ask.starts) != expected["start_count"]:
        failures.append("wrong nearest-start count")
    for key, field in (
        ("asphalt_max", "asphalt_upper_share"),
        ("distance_max", "distance_m"),
        ("time_max", "estimated_minutes"),
    ):
        if key not in expected:
            continue
        values = [
            r["value"] for r in ask.rules if r["field"] == field and r["op"] == "max"
        ]
        if not values or min(values) != expected[key]:
            failures.append("lost/twisted constraint: " + key)
    if "destination" in expected and not any(
        r["field"] in ("destination_key", "place_keys")
        and r["value"] == expected["destination"]
        for r in ask.rules
    ):
        failures.append("lost named destination")
    if "feature" in expected and not any(
        r["field"] == "features"
        and expected["feature"]
        in (r["value"] if isinstance(r["value"], list) else [r["value"]])
        for r in ask.rules
    ):
        failures.append("lost mandatory feature")
    return failures


async def evaluate(args: argparse.Namespace) -> int:
    registry = load_registry(ROOT / "data/parco_dei_colli/characters.yaml")
    starts = yaml.safe_load(
        (ROOT / "data/parco_dei_colli/start_points.yaml").read_text(encoding="utf-8")
    )
    rows = json.loads(DATASET.read_text(encoding="utf-8"))
    if args.only:
        rows = [r for r in rows if r["id"] in args.only.split(",")]
    client = None
    if args.live_llm:
        from chat.llm import OpenAIClient
        from core.config import get_settings

        get_settings().route_mode = "catalogue"
        client = OpenAIClient()
    service = None
    pool = driver = None
    if args.graph:
        from urllib.parse import urlparse

        import asyncpg
        from neo4j import AsyncGraphDatabase

        from chat.catalogue import CatalogueService, CatalogueStore
        from graph.query_loader import get_query

        url = os.environ.get("PARCO_DATABASE_URL", "")
        parsed = urlparse(url)
        if (
            parsed.hostname not in ("localhost", "127.0.0.1")
            or parsed.port != 55433
            or parsed.path != "/vaivia_parco"
        ):
            raise ValueError("--graph requires the isolated Parco database/port")
        pool = await asyncpg.create_pool(url, min_size=1, max_size=10)
        driver = AsyncGraphDatabase.driver(
            "bolt://127.0.0.1:57687", auth=("neo4j", os.environ["PARCO_NEO4J_PASSWORD"])
        )

        class Graph:
            async def run_named(self, name, **params):
                records, _, _ = await driver.execute_query(
                    get_query(name), params, database_="neo4j", routing_="r"
                )
                return [r.data() for r in records]

        service = CatalogueService(Graph(), CatalogueStore(pool))
    failures = 0
    timings = []
    plans = []
    try:
        for row in rows:
            base = (
                ComposedPlan(outing=OutingIntent(**row["standing"]))
                if row.get("standing")
                else None
            )
            if client:
                result = await client.extract_plan(
                    row["question"], [], standing_dump(base) if base else None
                )
                plan = compose(
                    drop_unsaid_places(result.envelope.subqueries, row["question"])
                )
                if result.envelope.refine and base:
                    plan = apply_delta(base, plan)
            else:
                plan = ComposedPlan(outing=OutingIntent(**row["intent"]))
                if base:
                    plan = apply_delta(base, plan)
            if row.get("previous_cards"):
                plan = refine_selected(plan, row["previous_cards"])
            plan.near = tuple(row["near"]) if row.get("near") else None
            errors = check(row, plan, registry, starts)
            if service and not errors:
                t = time.perf_counter()
                result, _ = await service.search(plan)
                timings.append((time.perf_counter() - t) * 1000)
                if not row["expected"].get("clarification"):
                    if len(result.get("loops", [])) > 3:
                        errors.append("over three matches")
                    if not result.get("loops") and not result.get("no_match_reasons"):
                        errors.append("none without explanation")
                    for card in result.get("loops", []) + result.get(
                        "alternatives", []
                    ):
                        doc = await service.store.document(card["id"], card["version"])
                        if len(doc["geometry"]["coordinates"]) < 2 or not doc.get(
                            "profile"
                        ):
                            errors.append("missing geometry/profile")
                    plans.append(plan)
            failures += bool(errors)
            print(
                ("FAIL " if errors else "PASS ")
                + row["id"]
                + (": " + "; ".join(errors) if errors else ""),
                flush=True,
            )
        if service and plans:

            async def timed(plan):
                t = time.perf_counter()
                await service.search(plan)
                return (time.perf_counter() - t) * 1000

            concurrent = await asyncio.gather(
                *(timed(plans[i % len(plans)]) for i in range(10))
            )
            print(
                f"10 warm concurrent graph+PostGIS asks: "
                f"p95={quantiles(concurrent,n=20)[18]:.1f}ms (no model)"
            )
        print(
            f"{len(rows)-failures}/{len(rows)} passed; "
            f"live_llm={args.live_llm}; real_catalogue={args.graph}"
        )
        if timings:
            print(
                "Sequential graph+PostGIS "
                f"median={sorted(timings)[len(timings)//2]:.1f}ms"
            )
    finally:
        if pool:
            await pool.close()
        if driver:
            await driver.close()
    return failures


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live-llm", action="store_true")
    parser.add_argument("--graph", action="store_true")
    parser.add_argument("--only")
    args = parser.parse_args()
    raise SystemExit(bool(asyncio.run(evaluate(args))))


if __name__ == "__main__":
    main()
