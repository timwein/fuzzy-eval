"""Forecast scores: Brier score and skill over consensus (SPEC section 7).

Brier = mean((p - o)^2) over resolved forecasts, reported only when n >= 50.
Skill = 1 - Brier_model / Brier_consensus, on forecasts with a recorded consensus.
Intervals are percentile bootstrap intervals from a fixed seed, so they are reproducible.
Forecasts are never scored on trading returns.
"""

from __future__ import annotations

import random
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import TypeVar

from fuzzy_eval.schemas.forecasts import Forecast

#: A Brier score is reported only once this many forecasts have resolved.
MIN_REPORTABLE = 50
BOOTSTRAP_SEED = 20261201
BOOTSTRAP_RESAMPLES = 2000

Item = TypeVar("Item")


def brier(pairs: Sequence[tuple[float, int]]) -> float:
    """Mean squared error of (probability, outcome) pairs. Lower is better; 0.25 is a coin."""
    return sum((probability - outcome) ** 2 for probability, outcome in pairs) / len(pairs)


def skill(triples: Sequence[tuple[float, float, int]]) -> float | None:
    """1 - Brier_model / Brier_consensus over (probability, consensus, outcome) triples.

    Positive means better than consensus. Undefined when the consensus was exactly right.
    """
    reference = brier([(consensus, outcome) for _, consensus, outcome in triples])
    if reference == 0:
        return None
    return 1 - brier([(probability, outcome) for probability, _, outcome in triples]) / reference


def bootstrap_interval(
    items: Sequence[Item],
    statistic: Callable[[Sequence[Item]], float | None],
    seed: int = BOOTSTRAP_SEED,
    resamples: int = BOOTSTRAP_RESAMPLES,
) -> tuple[float, float] | None:
    """95% percentile bootstrap interval. None when there is too little to resample."""
    if len(items) < 2:
        return None
    rng = random.Random(seed)
    values = []
    for _ in range(resamples):
        value = statistic(rng.choices(items, k=len(items)))
        if value is not None:
            values.append(value)
    if not values:
        return None
    values.sort()
    last = len(values) - 1
    return values[round(0.025 * last)], values[round(0.975 * last)]


@dataclass(frozen=True)
class ForecastScore:
    model_id: str
    tools: str
    resolved: int
    brier: float | None
    brier_interval: tuple[float, float] | None
    #: False until MIN_REPORTABLE forecasts have resolved; the Brier score is held back.
    reportable: bool
    #: Resolved forecasts that also have a recorded consensus.
    with_consensus: int
    consensus_brier: float | None
    skill: float | None
    skill_interval: tuple[float, float] | None


def score_forecasts(forecasts: Sequence[Forecast]) -> list[ForecastScore]:
    """Score the resolved forecasts, one row per model and tool setting."""
    groups: dict[tuple[str, str], list[Forecast]] = {}
    for forecast in forecasts:
        if forecast.resolved_outcome is not None:
            groups.setdefault((forecast.model_id, forecast.tools), []).append(forecast)
    scores = []
    for (model_id, tools), resolved in sorted(groups.items()):
        pairs = [(f.probability, int(f.resolved_outcome)) for f in resolved]  # type: ignore[arg-type]
        triples = [
            (f.probability, f.consensus_probability, int(f.resolved_outcome))  # type: ignore[arg-type]
            for f in resolved
            if f.consensus_probability is not None
        ]
        scores.append(
            ForecastScore(
                model_id=model_id,
                tools=tools,
                resolved=len(pairs),
                brier=brier(pairs),
                brier_interval=bootstrap_interval(pairs, brier),
                reportable=len(pairs) >= MIN_REPORTABLE,
                with_consensus=len(triples),
                consensus_brier=brier([(c, o) for _, c, o in triples]) if triples else None,
                skill=skill(triples) if triples else None,
                skill_interval=bootstrap_interval(triples, skill) if triples else None,
            )
        )
    return scores
