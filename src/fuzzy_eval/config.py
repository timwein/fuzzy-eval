"""Harness configuration: paths, the model registry and run defaults."""

from __future__ import annotations

import datetime as dt
import os
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError

REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = REPO_ROOT / "config"
EXAMPLES_DIR = REPO_ROOT / "examples"

DATA_ENV = "FUZZY_EVAL_DATA"
API_KEY_ENV = "FUZZY_EVAL_API_KEY"

TOOL_SETTINGS = ("none", "search", "search_code")


class ConfigError(Exception):
    """A problem with the harness configuration or its environment."""


def load_yaml(path: Path) -> Any:
    """Parse a YAML file with the safe loader. Duplicate keys are an error."""
    try:
        return YAML(typ="safe").load(path.read_text(encoding="utf-8"))
    except (OSError, YAMLError) as exc:
        raise ConfigError(f"cannot read {path}: {exc}") from exc


class _Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Prices(_Frozen):
    """USD per million tokens."""

    input: float = Field(ge=0)
    output: float = Field(ge=0)
    cache_write_5m: float = Field(ge=0)
    cache_read: float = Field(ge=0)


class LongPromptTier(_Frozen):
    over_input_tokens: int = Field(gt=0)
    prices: Prices


class ModelSpec(_Frozen):
    name: str
    id: str
    prices: Prices
    long_prompt: LongPromptTier | None = None

    def prices_for(self, prompt_tokens: int) -> Prices:
        """Rates for one request, given its prompt size (input plus cache reads and writes)."""
        tier = self.long_prompt
        if tier is not None and prompt_tokens > tier.over_input_tokens:
            return tier.prices
        return self.prices


class ModelRegistry(_Frozen):
    checked: dt.date
    web_search_usd_per_1000: float = Field(ge=0)
    models: dict[str, ModelSpec]

    def resolve(self, name_or_id: str) -> ModelSpec:
        """Look a model up by registry name or by exact API ID. Nothing else is accepted."""
        if name_or_id in self.models:
            return self.models[name_or_id]
        for spec in self.models.values():
            if spec.id == name_or_id:
                return spec
        known = ", ".join(f"{spec.name} ({spec.id})" for spec in self.models.values())
        raise ConfigError(f"unknown model {name_or_id!r}; config/models.yaml lists: {known}")

    def by_id(self, model_id: str) -> ModelSpec | None:
        return next((spec for spec in self.models.values() if spec.id == model_id), None)


class Samples(_Frozen):
    side_by_side: int = Field(ge=1)
    automated: int = Field(ge=1)


class Defaults(_Frozen):
    system_prompt_id: str
    max_tokens: int = Field(gt=0)
    effort: Literal["low", "medium", "high", "xhigh", "max"]
    samples: Samples
    max_run_usd: float = Field(gt=0)
    max_retries: int = Field(ge=0)
    max_pause_resumes: int = Field(ge=0)
    expected_output_tokens: int = Field(gt=0)
    tools: dict[str, list[dict[str, Any]]]
    grader: str

    @field_validator("tools")
    @classmethod
    def _every_tool_setting(cls, value: dict[str, Any]) -> dict[str, Any]:
        if set(value) != set(TOOL_SETTINGS):
            raise ValueError(f"tools must define exactly: {', '.join(TOOL_SETTINGS)}")
        return value


def load_models(path: Path | None = None) -> ModelRegistry:
    path = path or CONFIG_DIR / "models.yaml"
    raw = load_yaml(path)
    try:
        for name, spec in raw["models"].items():
            spec["name"] = name
        return ModelRegistry.model_validate(raw)
    except (KeyError, TypeError, AttributeError, ValidationError) as exc:
        raise ConfigError(f"{path} is not a valid model registry: {exc}") from exc


def load_defaults(path: Path | None = None) -> Defaults:
    path = path or CONFIG_DIR / "defaults.yaml"
    try:
        return Defaults.model_validate(load_yaml(path))
    except ValidationError as exc:
        raise ConfigError(f"{path} is not valid: {exc}") from exc


def api_key() -> str:
    """The API key, from the shell environment only. The harness never reads a .env file."""
    key = os.environ.get(API_KEY_ENV, "").strip()
    if not key:
        raise ConfigError(f"{API_KEY_ENV} is not set; export it in your shell before a real run")
    return key
