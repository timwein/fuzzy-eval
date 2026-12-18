"""Pricing: what a call cost, and what a planned run is expected to cost."""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from fuzzy_eval.config import Defaults, ModelRegistry, ModelSpec
from fuzzy_eval.runner.context import cacheable_prefix
from fuzzy_eval.schemas.runs import Usage

if TYPE_CHECKING:
    from fuzzy_eval.runner.run import PlannedCall

MILLION = 1_000_000

#: The API does not cache a prefix shorter than this; such a prefix is billed as plain input.
MIN_CACHEABLE_TOKENS = 512


def call_cost(model: ModelSpec, usage: Usage, registry: ModelRegistry) -> float:
    """USD for one API request, from its usage and the registry's prices."""
    prices = model.prices_for(usage.prompt_tokens)
    tokens = (
        usage.input * prices.input
        + usage.output * prices.output
        + usage.cache_write * prices.cache_write_5m
        + usage.cache_read * prices.cache_read
    )
    return tokens / MILLION + usage.web_searches * registry.web_search_usd_per_1000 / 1000


def approximate_tokens(request: dict[str, Any]) -> int:
    """Offline stand-in for the token-counting endpoint: about three characters per token."""
    chars = len(request.get("system") or "")
    for message in request["messages"]:
        chars += sum(len(block.get("text", "")) for block in message["content"])
    return math.ceil(chars / 3)


def _max_searches(request: dict[str, Any]) -> int:
    return sum(
        tool.get("max_uses", 0)
        for tool in request.get("tools", [])
        if tool.get("type", "").startswith("web_search")
    )


@dataclass
class ModelEstimate:
    model: ModelSpec
    calls: int = 0
    usage: Usage = field(default_factory=Usage)
    cost_usd: float = 0.0
    worst_case_usd: float = 0.0


@dataclass
class Estimate:
    rows: list[ModelEstimate]
    #: True when input tokens came from the API's counter rather than the approximation.
    exact: bool
    expected_output_tokens: int
    max_tokens: int

    @property
    def cost_usd(self) -> float:
        return sum(row.cost_usd for row in self.rows)

    @property
    def worst_case_usd(self) -> float:
        return sum(row.worst_case_usd for row in self.rows)

    @property
    def calls(self) -> int:
        return sum(row.calls for row in self.rows)


def estimate(
    calls: Sequence[PlannedCall],
    count: Callable[[dict[str, Any]], int],
    defaults: Defaults,
    registry: ModelRegistry,
    exact: bool,
) -> Estimate:
    """Price a planned run from token counts of the inputs plus the expected output.

    Calls run in order, so the first call with a given cached prefix pays to write it and
    later ones read it. The worst case assumes the cache never helps (it expires after five
    minutes, and one long call can outlast that) and that every call uses all of
    `max_tokens`. A tool-using call is priced at its search limit; the tokens of the search
    results themselves are not known in advance and are not included.
    """
    counted: dict[str, tuple[int, int]] = {}
    cached: set[str] = set()
    rows: dict[str, ModelEstimate] = {}
    for call in calls:
        request = call.request
        if request.sha256 not in counted:
            prefix = cacheable_prefix(request.payload)
            total = count(request.payload)
            prefix_tokens = min(total, count(prefix)) if prefix else 0
            if prefix_tokens < MIN_CACHEABLE_TOKENS:
                prefix_tokens = 0
            counted[request.sha256] = (total, prefix_tokens)
        total, prefix_tokens = counted[request.sha256]
        searches = _max_searches(request.payload)
        expected = Usage(
            input=total - prefix_tokens,
            output=defaults.expected_output_tokens,
            web_searches=searches,
        )
        if prefix_tokens and request.cache_key in cached:
            expected.cache_read = prefix_tokens
        elif prefix_tokens:
            expected.cache_write = prefix_tokens
            cached.add(request.cache_key)
        worst = Usage(
            input=total - prefix_tokens,
            output=defaults.max_tokens,
            cache_write=prefix_tokens,
            web_searches=searches,
        )
        row = rows.setdefault(call.model.id, ModelEstimate(call.model))
        row.calls += 1
        row.usage = row.usage + expected
        row.cost_usd += call_cost(call.model, expected, registry)
        row.worst_case_usd += call_cost(call.model, worst, registry)
    return Estimate(
        rows=list(rows.values()),
        exact=exact,
        expected_output_tokens=defaults.expected_output_tokens,
        max_tokens=defaults.max_tokens,
    )
