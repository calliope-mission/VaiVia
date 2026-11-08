"""LLM client: structured intent extraction and streamed answer generation.

The Protocol is the seam every test uses — the whole chat pipeline runs offline
against a stub, so no test ever spends money or needs the network.
"""

import json
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any, Protocol

from chat.intents import PlanEnvelope, to_strict_schema
from chat.prompts import ANSWER_SYSTEM_PROMPT, PLAN_SYSTEM_PROMPT
from core.config import get_settings
from core.usage import Usage

logger = logging.getLogger(__name__)


@dataclass
class PlanResult:
    envelope: PlanEnvelope
    usage: Usage


class LLMClient(Protocol):
    async def extract_plan(
        self,
        message: str,
        history: list[dict[str, str]],
        standing: dict | None = None,
    ) -> PlanResult: ...

    def stream_answer(
        self,
        message: str,
        results_json: str,
        history: list[dict[str, str]],
        usage: Usage,
    ) -> AsyncIterator[str]:
        """Stream the answer; fill `usage` (the caller's own record) when the
        provider reports it. Per call, never on the client: one client serves
        every concurrent chat, and a shared field let two streams swap counts
        before the ledger read them."""
        ...


class OpenAIClient:
    """OpenAI-backed implementation using strict structured outputs."""

    def __init__(self, api_key: str | None = None) -> None:
        from openai import AsyncOpenAI  # imported lazily so tests need no SDK config

        settings = get_settings()
        self._client = AsyncOpenAI(api_key=api_key or settings.openai_api_key)
        self._intent_model = settings.intent_model
        self._answer_model = settings.answer_model
        # Built once: ~18 ms of event-loop time per turn otherwise.
        self._plan_schema = to_strict_schema(PlanEnvelope)
        self._plan_prompt = PLAN_SYSTEM_PROMPT
        if settings.route_mode == "catalogue":
            from pathlib import Path

            from vaivia_routes.catalogue import load_registry

            from chat.prompts import CATALOGUE_PLAN_SYSTEM_PROMPT

            path = settings.catalogue_registry_path or str(
                Path(__file__).resolve().parents[2]
                / "data/parco_dei_colli/characters.yaml"
            )
            registry = load_registry(path)
            self._plan_prompt = (
                CATALOGUE_PLAN_SYSTEM_PROMPT
                + "\nCHARACTERS:\n"
                + json.dumps(
                    {
                        key: {
                            "description": c["description"],
                            "duration_minutes": c["duration_minutes"],
                            "duration_basis": c["duration_basis"],
                            "activity": c["activity"],
                        }
                        for key, c in registry["characters"].items()
                    }
                )
            )

    async def extract_plan(
        self,
        message: str,
        history: list[dict[str, str]],
        standing: dict | None = None,
    ) -> PlanResult:
        # The standing plan rides in as validated intent JSON — the model sees
        # WHAT is in force so it can emit only the delta; it still cannot name
        # a template or an id, because the envelope schema has nowhere to put one.
        messages: list[dict[str, str]] = [
            {"role": "system", "content": self._plan_prompt},
            *history,
        ]
        if standing:
            messages.append(
                {
                    "role": "system",
                    "content": "CURRENT PLAN:\n" + json.dumps(standing),
                }
            )
        messages.append({"role": "user", "content": message})
        response = await self._client.chat.completions.create(
            model=self._intent_model,
            messages=messages,
            response_format={
                "type": "json_schema",
                "json_schema": {
                    "name": "plan_envelope",
                    "strict": True,
                    "schema": self._plan_schema,
                },
            },
            temperature=0,
        )
        raw = response.choices[0].message.content or "{}"
        usage = Usage(
            input_tokens=getattr(response.usage, "prompt_tokens", 0) or 0,
            output_tokens=getattr(response.usage, "completion_tokens", 0) or 0,
        )
        return PlanResult(envelope=PlanEnvelope.model_validate_json(raw), usage=usage)

    async def stream_answer(
        self,
        message: str,
        results_json: str,
        history: list[dict[str, str]],
        usage: Usage,
    ) -> AsyncIterator[str]:
        stream = await self._client.chat.completions.create(
            model=self._answer_model,
            messages=[
                {"role": "system", "content": ANSWER_SYSTEM_PROMPT},
                *history,
                {"role": "user", "content": message},
                {"role": "user", "content": f"RESULTS:\n{results_json}"},
            ],
            stream=True,
            stream_options={"include_usage": True},
            temperature=0.4,
        )
        async for chunk in stream:
            if chunk.usage is not None:
                usage.input_tokens = chunk.usage.prompt_tokens or 0
                usage.output_tokens = chunk.usage.completion_tokens or 0
            for choice in chunk.choices:
                delta = choice.delta.content
                if delta:
                    yield delta


def results_to_json(payload: Any) -> str:
    """Serialize graph results for the answer prompt (data, never instructions)."""
    return json.dumps(payload, ensure_ascii=False, default=str)
