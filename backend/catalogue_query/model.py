(
    "Existing OpenAI SDK integration with explicit, per-call experiment "
    "budgets.\n\nStructured output reference: "
    "https://developers.openai.com/api/docs/guides/structured-outputs\nSDK "
    "retries are disabled so retries cannot escape the shared "
    "ledger/budgets.\n"
)

from __future__ import annotations

import asyncio
import json
import math
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict

from chat.intents import to_strict_schema
from core.usage import Usage


class ModelUnavailable(RuntimeError):
    pass


@dataclass
class SpendLedger:
    """Atomic run-wide reservations also cover concurrent S6 asks."""

    limit_usd: float
    committed_usd: float = 0
    reserved_usd: float = 0
    lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False)

    async def reserve(self, amount: float) -> None:
        if (
            not math.isfinite(amount)
            or not math.isfinite(self.limit_usd)
            or amount <= 0
            or self.limit_usd <= 0
        ):
            raise ModelUnavailable("invalid_spending_limit")
        async with self.lock:
            if self.committed_usd + self.reserved_usd + amount > self.limit_usd:
                raise ModelUnavailable("run_spending_limit")
            self.reserved_usd += amount

    async def settle(self, reservation: float, actual: float) -> None:
        if not all(math.isfinite(v) and v >= 0 for v in (reservation, actual)):
            raise ModelUnavailable("invalid_spending_settlement")
        async with self.lock:
            self.reserved_usd = max(0, self.reserved_usd - reservation)
            self.committed_usd += actual
            if actual > reservation + 1e-10:
                raise ModelUnavailable("token_reservation_exceeded")


@dataclass
class Budget:
    max_models: int = 6
    max_tools: int = 8
    max_repairs: int = 1
    deadline_seconds: float = 10
    models: int = 0
    tools: int = 0
    repairs: int = 0
    started: float = field(default_factory=time.perf_counter)
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0
    max_cost_usd: float | None = None
    input_usd_per_million: float | None = None
    output_usd_per_million: float | None = None
    events: list[dict] = field(default_factory=list)
    run_ledger: SpendLedger | None = None

    @property
    def remaining(self) -> float:
        value = self.deadline_seconds - (time.perf_counter() - self.started)
        if value <= 0:
            raise ModelUnavailable("turn_deadline")
        return value

    def model_call(
        self,
        stage: str,
        *,
        live: bool = False,
        input_bound: int = 64000,
        output_bound: int = 2000,
        prices: tuple[float, float] | None = None,
    ) -> float:
        _ = self.remaining
        if self.models >= self.max_models:
            raise ModelUnavailable("model_call_budget")
        worst = 0.0
        input_price, output_price = prices or (
            self.input_usd_per_million,
            self.output_usd_per_million,
        )
        if live:
            if (
                self.max_cost_usd is None
                or input_price is None
                or output_price is None
                or not all(
                    math.isfinite(v)
                    for v in (input_price, output_price, self.max_cost_usd)
                )
                or input_price <= 0
                or output_price < 0
                or self.max_cost_usd <= 0
            ):
                raise ModelUnavailable("live_calls_require_budget_and_frozen_prices")
            # Payload is separately bounded to <=50,000 UTF-8 bytes, including
            # schema. Reserve a deliberately conservative 64k input-token bound.
            worst = (
                input_bound * input_price + output_bound * output_price
            ) / 1_000_000
            if self.cost_usd + worst > self.max_cost_usd:
                raise ModelUnavailable("spending_limit")
        self.models += 1
        self.events.append(
            {
                "kind": "model",
                "stage": stage,
                "elapsed": time.perf_counter() - self.started,
            }
        )

        return worst

    def tool_call(self, name: str) -> None:
        _ = self.remaining
        if self.tools >= self.max_tools:
            raise ModelUnavailable("tool_call_budget")
        self.tools += 1
        self.events.append(
            {
                "kind": "tool",
                "name": name,
                "elapsed": time.perf_counter() - self.started,
            }
        )

    def repair(self) -> None:
        if self.repairs >= self.max_repairs:
            raise ModelUnavailable("repair_budget")
        self.repairs += 1

    def usage(self, usage: Usage, prices: tuple[float, float] | None = None) -> None:
        if min(usage.input_tokens, usage.output_tokens) < 0:
            raise ModelUnavailable("invalid_usage")
        self.input_tokens += usage.input_tokens
        self.output_tokens += usage.output_tokens
        input_price, output_price = prices or (
            self.input_usd_per_million,
            self.output_usd_per_million,
        )
        if input_price is not None and output_price is not None:
            self.cost_usd += (
                usage.input_tokens * input_price + usage.output_tokens * output_price
            ) / 1_000_000


class Model(Protocol):
    async def complete(
        self, stage: str, payload: dict, schema: type[BaseModel], budget: Budget
    ) -> BaseModel: ...


class Action(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal[
        "finish", "inspect", "semantic_rank", "diagnose_no_match", "clarify"
    ]
    card: int | None = None
    question: str | None = None
    decision_summary: str = ""


class AuthoredQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str


class GroundedAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str


class OpenAIModel:
    def __init__(
        self,
        api_key: str,
        model: str,
        *,
        before_call: Callable[[], Awaitable[None]] | None = None,
        after_call: Callable[[Usage, str], Awaitable[None]] | None = None,
        strict_snapshot: bool = False,
    ):
        from openai import AsyncOpenAI

        self.client = AsyncOpenAI(api_key=api_key, max_retries=0)
        self.model = model
        self.before_call = before_call
        self.after_call = after_call
        self.strict_snapshot = strict_snapshot

    async def complete(
        self, stage: str, payload: dict, schema: type[BaseModel], budget: Budget
    ) -> BaseModel:
        from .prompts import PROMPTS

        shaped = to_strict_schema(schema)
        body = json.dumps(payload, ensure_ascii=False, allow_nan=False)
        if len(body.encode()) + len(json.dumps(shaped).encode()) > 50000:
            raise ModelUnavailable("model_payload_budget")
        if self.before_call:
            await self.before_call()
        reservation = budget.model_call(stage, live=True)
        if budget.run_ledger:
            await budget.run_ledger.reserve(reservation)
        try:
            async with asyncio.timeout(budget.remaining):
                response = await self.client.chat.completions.create(
                    model=self.model,
                    temperature=0,
                    max_completion_tokens=2000,
                    messages=[
                        {"role": "system", "content": PROMPTS[stage]},
                        {"role": "user", "content": body},
                    ],
                    response_format={
                        "type": "json_schema",
                        "json_schema": {
                            "name": "catalogue_" + stage,
                            "strict": True,
                            "schema": shaped,
                        },
                    },
                )
        except Exception as exc:
            if budget.run_ledger:
                await budget.run_ledger.settle(reservation, reservation)
            budget.cost_usd += reservation
            budget.events.append(
                {"kind": "cost_uncertain", "reserved_usd": reservation}
            )
            # Keys, provider bodies and raw requests must not enter public errors.
            raise ModelUnavailable("model_provider_unavailable") from exc
        usage = Usage(
            getattr(response.usage, "prompt_tokens", 0) or 0,
            getattr(response.usage, "completion_tokens", 0) or 0,
        )
        prior_cost = budget.cost_usd
        budget.usage(usage)
        if budget.run_ledger:
            await budget.run_ledger.settle(reservation, budget.cost_usd - prior_cost)
        if self.after_call:
            await self.after_call(usage, response.model)
        budget.events.append(
            {
                "kind": "usage",
                "model": response.model,
                "input_tokens": usage.input_tokens,
                "output_tokens": usage.output_tokens,
            }
        )
        if self.strict_snapshot and response.model != self.model:
            raise ModelUnavailable("model_snapshot_mismatch")
        if response.choices[0].message.refusal:
            raise ModelUnavailable("model_refused")
        if response.choices[0].finish_reason != "stop":
            raise ModelUnavailable("model_output_incomplete")
        try:
            return schema.model_validate_json(
                response.choices[0].message.content or "{}"
            )
        except ValueError as exc:
            raise ModelUnavailable("model_output_invalid") from exc

    async def embed(
        self,
        text: str,
        budget: Budget,
        price: float,
        model: str = "text-embedding-3-small",
        dimensions: int = 1536,
    ) -> list[float]:
        from vaivia_routes.catalogue_embedding import validate_vector

        if len(text.encode()) > 4096:
            raise ModelUnavailable("embedding_payload_budget")
        if self.before_call:
            await self.before_call()
        prices = (price, 0.0)
        reservation = budget.model_call(
            "semantic_embedding",
            live=True,
            input_bound=len(text.encode()) + 128,
            output_bound=0,
            prices=prices,
        )
        if budget.run_ledger:
            await budget.run_ledger.reserve(reservation)
        try:
            async with asyncio.timeout(budget.remaining):
                response = await self.client.embeddings.create(
                    model=model, dimensions=dimensions, input=[text]
                )
        except Exception as exc:
            if budget.run_ledger:
                await budget.run_ledger.settle(reservation, reservation)
            raise ModelUnavailable("embedding_provider_unavailable") from exc
        usage = Usage(response.usage.total_tokens, 0)
        old = budget.cost_usd
        budget.usage(usage, prices)
        if budget.run_ledger:
            await budget.run_ledger.settle(reservation, budget.cost_usd - old)
        if self.after_call:
            await self.after_call(usage, model)
        vector = response.data[0].embedding
        validate_vector(vector, dimensions)
        return vector

    async def aclose(self) -> None:
        await self.client.close()
