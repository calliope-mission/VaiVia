"""Populate an isolated offline embedding cache, then rebuild a new release.

Default is a free dry run. Live requires --live, --max-cost-usd, --usd-per-million
and an existing API key. Never updates an active/immutable route record.
"""

import argparse
import asyncio
import json
import os
from urllib.parse import urlparse

import asyncpg
from vaivia_routes.catalogue_embedding import DIMENSIONS, MODEL, source, validate_vector


async def run(args):
    url = os.environ.get("PARCO_DATABASE_URL", "")
    parsed = urlparse(url)
    if (
        parsed.hostname not in ("localhost", "127.0.0.1")
        or parsed.port != 55433
        or parsed.path != "/vaivia_parco"
    ):
        raise ValueError("explicit isolated database URL required")
    conn = await asyncpg.connect(url)
    try:
        rows = await conn.fetch(
            (
                "SELECT body FROM catalogue.release_record WHERE release_id=$1 "
                "ORDER BY route_id"
            ),
            args.release,
        )
        if not rows:
            raise ValueError("release not found")
        pending = {}
        for row in rows:
            record = (
                json.loads(row["body"]) if isinstance(row["body"], str) else row["body"]
            )
            text, digest = source(record)
            if not await conn.fetchval(
                (
                    "SELECT 1 FROM catalogue.embedding_cache WHERE text_hash=$1 "
                    "AND model=$2 AND "
                    "dimensions=$3"
                ),
                digest,
                MODEL,
                DIMENSIONS,
            ):
                pending[digest] = text
        print(
            json.dumps(
                {
                    "model": MODEL,
                    "dimensions": DIMENSIONS,
                    "uncached": len(pending),
                    "live": args.live,
                }
            )
        )
        if not args.live:
            return
        if (
            args.max_cost_usd is None
            or args.usd_per_million is None
            or min(args.max_cost_usd, args.usd_per_million) <= 0
        ):
            raise ValueError("positive spending cap and frozen price required")
        from openai import AsyncOpenAI

        client = AsyncOpenAI(api_key=os.environ.get("OPENAI_API_KEY"), max_retries=0)
        spent = 0
        for digest, text in pending.items():
            upper = len(text.encode()) + 128
            if spent + upper * args.usd_per_million / 1e6 > args.max_cost_usd:
                raise ValueError("embedding run spending limit reached")
            response = await client.embeddings.create(
                model=MODEL, dimensions=DIMENSIONS, input=[text], timeout=10
            )
            vector = response.data[0].embedding
            validate_vector(vector)
            spent += response.usage.total_tokens * args.usd_per_million / 1e6
            await conn.execute(
                (
                    "INSERT INTO catalogue.embedding_cache(text_hash,model,dimens"
                    "ions,embedding) VALUES($1,$2,$3,$4::jsonb) ON CONFLICT DO "
                    "NOTHING"
                ),
                digest,
                MODEL,
                DIMENSIONS,
                json.dumps(vector),
            )
        await client.close()
        print(
            json.dumps(
                {
                    "cached": len(pending),
                    "cost_usd": spent,
                    "next": (
                        "Rebuild to create a new release containing the pinned "
                        "embeddings."
                    ),
                }
            )
        )
    finally:
        await conn.close()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--release", required=True)
    p.add_argument("--live", action="store_true")
    p.add_argument("--max-cost-usd", type=float)
    p.add_argument("--usd-per-million", type=float)
    asyncio.run(run(p.parse_args()))


if __name__ == "__main__":
    main()
