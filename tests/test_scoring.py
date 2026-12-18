"""Scoring formulas against values worked out by hand (SPEC section 7)."""

from __future__ import annotations

import math

import pytest

from conftest import forecast
from fuzzy_eval.grading.ingest import Winner
from fuzzy_eval.scoring.brier import (
    MIN_REPORTABLE,
    bootstrap_interval,
    brier,
    score_forecasts,
    skill,
)
from fuzzy_eval.scoring.side_by_side import binomial_p_at_least, wilson_interval, win_rate

WIN, LOSS, TIE = Winner.CANDIDATE, Winner.BASELINE, Winner.TIE


def test_17_wins_of_24_is_significant_and_16_of_24_is_not():
    # P(X >= k) for 24 fair coin flips, as exact counts over 2^24 = 16,777,216.
    assert binomial_p_at_least(17, 24) == 536_155 / 16_777_216  # 0.03196
    assert binomial_p_at_least(16, 24) == 1_271_626 / 16_777_216  # 0.07579

    seventeen = win_rate([WIN] * 17 + [LOSS] * 7)
    assert (seventeen.wins, seventeen.losses, seventeen.ties, seventeen.n) == (17, 7, 0, 24)
    assert seventeen.rate == pytest.approx(17 / 24)
    assert seventeen.p_value == pytest.approx(0.031957, abs=1e-6) and seventeen.beats

    sixteen = win_rate([WIN] * 16 + [LOSS] * 8)
    assert sixteen.p_value == pytest.approx(0.075795, abs=1e-6) and not sixteen.beats


def test_binomial_test_is_one_sided_and_exact():
    assert binomial_p_at_least(0, 10) == 1.0
    assert binomial_p_at_least(10, 10) == 1 / 1024
    assert binomial_p_at_least(3, 4) == 5 / 16
    assert not win_rate([LOSS] * 24).beats  # losing badly is not a win for the candidate
    assert win_rate([LOSS] * 24).p_value == 1.0


def test_wilson_interval_matches_hand_computed_values():
    # 17 of 24: share 0.70833, z = 1.95996, z^2/n = 0.160061.
    # center = (0.70833 + 0.080030) / 1.160061 = 0.67959
    # half   = 1.95996 * sqrt(0.206597/24 + 3.841459/2304) / 1.160061 = 0.17127
    low, high = wilson_interval(17, 24)
    assert (low, high) == (pytest.approx(0.50832, abs=1e-4), pytest.approx(0.85085, abs=1e-4))
    # A textbook case: 8 of 10 gives 0.4902 to 0.9433.
    assert wilson_interval(8, 10) == (
        pytest.approx(0.4902, abs=1e-4),
        pytest.approx(0.9433, abs=1e-4),
    )
    # The interval stays inside 0 to 1 and is not degenerate at the edges.
    assert wilson_interval(0, 5) == (0.0, pytest.approx(0.4345, abs=1e-4))
    assert wilson_interval(5, 5) == (pytest.approx(0.5655, abs=1e-4), 1.0)
    assert win_rate([WIN] * 17 + [LOSS] * 7).interval == wilson_interval(17, 24)


def test_ties_are_left_out_of_the_win_rate():
    score = win_rate([WIN] * 6 + [LOSS] * 2 + [TIE] * 4)
    assert (score.wins, score.losses, score.ties, score.n) == (6, 2, 4, 8)
    assert score.rate == 0.75
    assert score.interval == wilson_interval(6, 8) and score.p_value == binomial_p_at_least(6, 8)


@pytest.mark.parametrize("winners", [[], [TIE], [TIE] * 5])
def test_no_decided_pair_gives_an_undefined_score_not_a_crash(winners):
    score = win_rate(winners)
    assert score.n == 0 and score.ties == len(winners)
    assert score.rate is None and score.interval is None and score.p_value is None
    assert score.beats is False


def test_brier_score_and_skill_match_the_hand_computed_example():
    # Forecasts 0.9, 0.6, 0.2 with outcomes 1, 0, 0:
    #   (0.1^2 + 0.6^2 + 0.2^2) / 3 = (0.01 + 0.36 + 0.04) / 3 = 0.136667
    model = [(0.9, 1), (0.6, 0), (0.2, 0)]
    assert brier(model) == pytest.approx(0.41 / 3)
    # Consensus 0.7, 0.5, 0.4: (0.09 + 0.25 + 0.16) / 3 = 0.166667
    assert brier([(0.7, 1), (0.5, 0), (0.4, 0)]) == pytest.approx(0.5 / 3)
    # Skill = 1 - 0.136667 / 0.166667 = 0.18
    assert skill([(0.9, 0.7, 1), (0.6, 0.5, 0), (0.2, 0.4, 0)]) == pytest.approx(0.18)

    assert brier([(0.5, 1), (0.5, 0)]) == 0.25  # a coin flip
    assert brier([(1.0, 1), (0.0, 0)]) == 0.0  # perfect
    assert brier([(0.0, 1)]) == 1.0  # as wrong as possible


def test_skill_is_negative_when_worse_than_consensus_and_undefined_when_consensus_is_perfect():
    assert skill([(0.5, 0.9, 1)]) == pytest.approx(1 - 0.25 / 0.01)
    assert skill([(0.9, 1.0, 1), (0.2, 0.0, 0)]) is None


def test_bootstrap_intervals_are_reproducible_and_bracket_the_estimate():
    pairs = [(p / 20, int(p % 3 == 0)) for p in range(1, 20)]
    first = bootstrap_interval(pairs, brier)
    assert first == bootstrap_interval(pairs, brier)  # same seed, same interval
    assert first != bootstrap_interval(pairs, brier, seed=1)
    low, high = first
    assert low < brier(pairs) < high and low >= 0 and high <= 1
    assert bootstrap_interval(pairs[:1], brier) is None  # one forecast cannot be resampled
    assert bootstrap_interval([], brier) is None


def test_forecasts_are_scored_when_resolved_per_model_and_tool_setting():
    forecasts = [
        forecast(1, 0.9, 1, consensus_probability=0.7),
        forecast(2, 0.6, 0, consensus_probability=0.5),
        forecast(3, 0.2, 0, consensus_probability=0.4),
        forecast(4, 0.8, None),  # still open: not scored
        forecast(5, 0.5, 1, tools="on"),
        forecast(6, 0.3, 0, model_id="claude-haiku-5-5"),
    ]
    haiku, opus_off, opus_on = score_forecasts(forecasts)
    assert (haiku.model_id, haiku.resolved, haiku.brier) == (
        "claude-haiku-5-5",
        1,
        pytest.approx(0.09),
    )
    assert (opus_on.tools, opus_on.resolved, opus_on.brier) == ("on", 1, 0.25)
    assert (opus_off.tools, opus_off.resolved, opus_off.with_consensus) == ("off", 3, 3)
    assert opus_off.brier == pytest.approx(0.41 / 3)
    assert opus_off.consensus_brier == pytest.approx(0.5 / 3)
    assert opus_off.skill == pytest.approx(0.18)
    assert opus_off.brier_interval is not None and opus_off.skill_interval is not None
    # No consensus recorded: a Brier score but no skill.
    assert (haiku.with_consensus, haiku.skill, haiku.skill_interval) == (0, None, None)
    assert haiku.brier_interval is None  # a single forecast has no interval
    assert score_forecasts([forecast(1, 0.8, None)]) == []


def test_brier_score_is_reportable_only_from_fifty_resolved_forecasts():
    assert MIN_REPORTABLE == 50

    def scored(count: int):
        (row,) = score_forecasts([forecast(i, 0.7, i % 2) for i in range(count)])
        return row

    assert scored(49).reportable is False and scored(49).brier is not None
    assert scored(50).reportable is True
    assert scored(50).brier == pytest.approx((0.49 + 0.09) / 2)
    assert math.isclose(sum(scored(50).brier_interval) / 2, 0.29, abs_tol=0.05)
