"""Frozen run contracts and source/artifact checks; no credentials in manifests."""

from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, model_validator

from catalogue_query.prompts import PROMPTS

ROOT = Path(__file__).resolve().parents[2]
IMAGE = (
    "neo4j:5.26.29-community@sha256:d9dd3dc7d1c78fa959191ff02dbdcbefadceaf83eee23"
    "428fb92a58cac8ad3fe"
)
PREREG = "docs/adr/query-builder-preregistration.md"


def sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def source_hashes() -> dict[str, str]:
    paths = []
    for folder in (
        "backend/catalogue_query",
        "backend/evals",
        "pipeline/catalogue",
        "shared/routes/vaivia_routes",
    ):
        paths.extend((ROOT / folder).glob("*.py"))
    paths.extend((ROOT / "backend/graph").glob("catalogue*"))
    paths.extend((ROOT / "infra/catalogue-guard").glob("*"))
    paths.extend((ROOT / "pipeline/sql/v2").glob("*.sql"))
    paths.extend((ROOT / "backend/scripts").glob("*catalogue*.py"))
    paths.extend((ROOT / "docs/parco-dei-colli").glob("*.md"))
    paths += [
        ROOT / "data/parco_dei_colli/characters.yaml",
        ROOT / "backend/fixtures/catalogue-registry.synthetic.yaml",
        ROOT / PREREG,
        ROOT / "docs/parco-dei-colli/fixture.json",
        ROOT / "docs/parco-dei-colli/gold_cases.json",
        ROOT / "docs/parco-dei-colli/reference_eval.py",
    ]
    return {
        p.relative_to(ROOT).as_posix(): sha(p) for p in sorted(paths) if p.is_file()
    }


class Manifest(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    run_id: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,79}$")
    git_commit: str = Field(pattern=r"^[0-9a-f]{40}$")
    preregistration_commit: str = Field(pattern=r"^[0-9a-f]{40}$")
    snapshot: dict
    ontology_version: str
    character_rules_version: str
    defaults_version: str
    embedding: dict
    model: dict
    prompts_sha256: dict[str, str]
    policy: dict
    budgets: dict
    repeats_k: int = 5
    split: str
    suites: list[str]
    sources_sha256: dict[str, str]
    artifacts: dict[str, str]
    gold_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    oracle: dict
    thresholds: dict
    prices: dict
    seed: int = 0

    @model_validator(mode="after")
    def complete(self):
        required = {
            "snapshot": (
                "release",
                "postgis_dump_sha256",
                "neo4j_dump_sha256",
                "fit_table_sha256",
                "variant",
            ),
            "embedding": ("model", "dimensions", "index_sha256"),
            "model": ("id", "temperature", "max_tokens"),
            "policy": ("guard", "grammar_artifact", "fragment_registry", "ir"),
            "budgets": (
                "model_calls",
                "tool_calls",
                "repairs",
                "candidates",
                "payload_kib",
                "query_ms",
                "deadline_s",
            ),
            "prices": (
                "input_usd_per_million",
                "output_usd_per_million",
                "embedding_usd_per_million",
            ),
            "oracle": ("status", "author", "cross_checked_cases", "soft_label_status"),
        }
        for field, keys in required.items():
            if any(k not in getattr(self, field) for k in keys):
                raise ValueError("manifest missing " f"{field}" " fields")
        if self.repeats_k != 5 or self.thresholds != {"X": 10, "Y": 2, "Z": 5}:
            raise ValueError("approved decision rule is fixed per run " "set")
        if self.split not in ("dev", "test") or self.snapshot["variant"] not in (
            "clean",
            "canary",
        ):
            raise ValueError("invalid split/snapshot " "variant")
        if self.model["temperature"] != 0 or self.model["max_tokens"] != 2000:
            raise ValueError("model settings differ from shared " "adapters")
        approved = {
            "model_calls": 6,
            "tool_calls": 8,
            "repairs": 1,
            "candidates": 100,
            "payload_kib": 128,
            "query_ms": 500,
            "deadline_s": 10,
        }
        if self.budgets != approved:
            raise ValueError("shared budgets differ from " "pre-registration")
        if not self.suites or set(self.suites) - {("S" f"{i}") for i in range(7)}:
            raise ValueError("unsupported " "suite")
        if (
            not self.sources_sha256
            or not self.artifacts
            or set(self.prompts_sha256) != set(PROMPTS)
        ):
            raise ValueError("missing frozen source/prompt/artifact " "hashes")
        if self.split == "test" and (
            self.oracle["status"] != "reviewed-independent"
            or self.oracle["cross_checked_cases"] < 30
            or self.oracle["soft_label_status"] != "two-label-adjudicated"
        ):
            raise ValueError(
                "held-out runs require independent oracle review and adjudicated "
                "soft labels"
            )
        if any(
            type(v) not in (int, float) or not 0 < v < 10000
            for v in self.prices.values()
        ):
            raise ValueError("positive frozen model prices " "required")
        if self.policy["grammar_artifact"] != IMAGE:
            raise ValueError("pinned grammar image " "required")
        return self


def verify(manifest: Manifest, gold: Path) -> None:
    if sha(gold) != manifest.gold_sha256:
        raise ValueError("gold file changed after " "freeze")
    if source_hashes() != manifest.sources_sha256:
        raise ValueError("implementation changed after " "freeze")
    prompts = {k: hashlib.sha256(v.encode()).hexdigest() for k, v in PROMPTS.items()}
    if prompts != manifest.prompts_sha256:
        raise ValueError("prompt settings changed")
    current = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
    ).strip()
    if current != manifest.git_commit:
        raise ValueError("run commit changed")
    committed = subprocess.check_output(
        ["git", "show", manifest.preregistration_commit + ":" + PREREG], cwd=ROOT
    )
    if committed.decode("utf-8").replace("\r\n", "\n") != (ROOT / PREREG).read_text(
        encoding="utf-8"
    ):
        raise ValueError("pre-registration differs from its committed " "version")
    for key, path in manifest.artifacts.items():
        expected = (
            manifest.embedding["index_sha256"]
            if key == "embedding_index"
            else manifest.snapshot.get(key + "_sha256")
        )
        if expected is None or sha(Path(path)) != expected:
            raise ValueError("snapshot artifact changed: " + key)
