"""Side-by-side score: the candidate's win rate over the baseline (SPEC section 7).

Win rate = wins / (wins + losses), with ties left out; a Wilson 95% interval; and an exact
one-sided binomial test against 0.5. The candidate "beats" the baseline when p < 0.05.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass

from fuzzy_eval.grading.ingest import Winner

#: The 97.5th percentile of the standard normal: a two-sided 95% interval.
Z_95 = 1.959963984540054
ALPHA = 0.05


def wilson_interval(successes: int, n: int, z: float = Z_95) -> tuple[float, float]:
    """Wilson score interval for a proportion. `n` must be positive."""
    share = successes / n
    denominator = 1 + z * z / n
    center = (share + z * z / (2 * n)) / denominator
    half = z * math.sqrt(share * (1 - share) / n + z * z / (4 * n * n)) / denominator
    return max(0.0, center - half), min(1.0, center + half)


def binomial_p_at_least(successes: int, n: int) -> float:
    """Exact P(X >= successes) for X ~ Binomial(n, 0.5): the one-sided test against 0.5."""
    return sum(math.comb(n, k) for k in range(successes, n + 1)) / 2**n


@dataclass(frozen=True)
class WinRate:
    wins: int
    losses: int
    ties: int

    @property
    def n(self) -> int:
        """Decided pairs. Ties are not part of the score."""
        return self.wins + self.losses

    @property
    def rate(self) -> float | None:
        return self.wins / self.n if self.n else None

    @property
    def interval(self) -> tuple[float, float] | None:
        return wilson_interval(self.wins, self.n) if self.n else None

    @property
    def p_value(self) -> float | None:
        return binomial_p_at_least(self.wins, self.n) if self.n else None

    @property
    def beats(self) -> bool:
        """Whether the candidate beats the baseline at p < 0.05."""
        return self.n > 0 and binomial_p_at_least(self.wins, self.n) < ALPHA


def win_rate(winners: Iterable[Winner]) -> WinRate:
    """Score a set of graded pairs. With no decided pair the rate is undefined, not an error."""
    tally = {Winner.CANDIDATE: 0, Winner.BASELINE: 0, Winner.TIE: 0}
    for winner in winners:
        tally[winner] += 1
    return WinRate(tally[Winner.CANDIDATE], tally[Winner.BASELINE], tally[Winner.TIE])
