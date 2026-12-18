"""`fe score` and `fe report`: rows, change against the last report, spend, exclusions."""

from __future__ import annotations

import datetime as dt
import json
import re

import pytest
from typer.testing import CliRunner

from conftest import forecast, grades_file, rewrite_yaml, side_by_side_tasks
from fuzzy_eval.cli import app
from fuzzy_eval.config import load_defaults, load_models
from fuzzy_eval.grading.ingest import ingest, load_key
from fuzzy_eval.grading.page import build_grading
from fuzzy_eval.io.data_repo import DataRepo
from fuzzy_eval.io.results import read_json, read_run, write_json
from fuzzy_eval.report.build import (
    Report,
    ReportError,
    Row,
    build_report,
    collect_graded,
    render_markdown,
    write_report,
)
from fuzzy_eval.runner.mock import MockClient
from fuzzy_eval.runner.run import execute, plan_run
from fuzzy_eval.schemas.runs import ModelRef, RunSummary
from fuzzy_eval.scoring.side_by_side import binomial_p_at_least, wilson_interval
from fuzzy_eval.validation import load_data

DEFAULTS = load_defaults()
REGISTRY = load_models()
HAIKU = REGISTRY.models["haiku"]
OPUS = REGISTRY.models["opus"]
HAIKU_REF = ModelRef(name="haiku", id=HAIKU.id)
OPUS_REF = ModelRef(name="opus", id=OPUS.id)
CAPABILITIES = ["explanation"] * 4 + ["epistemics"] * 2


def run(data: DataRepo, mock: bool = False) -> RunSummary:
    """A run on two models. `mock=False` stands for a real run; no call leaves the machine."""
    plan = plan_run(load_data(data), suite="battery", models=[HAIKU, OPUS], defaults=DEFAULTS)
    summary = execute(plan, MockClient(), data, DEFAULTS, REGISTRY, mock=mock)
    return read_run(data.results_dir, summary.run_id)[0]


def grade(data: DataRepo, summary: RunSummary, outcomes: str, tmp_path, name="grades.json"):
    """Build a page for the run and ingest grades: W = candidate wins, L = loses, T = tie."""
    records = read_run(data.results_dir, summary.run_id)[1]
    built = build_grading(
        load_data(data), data.results_dir, summary.run_id, records, HAIKU, OPUS, grader="tim"
    )
    key = load_key(data.results_dir, built.grading_id)
    choices = {}
    for item, outcome in zip(key.items, outcomes, strict=False):
        candidate = "A" if item.a == OPUS.id else "B"
        baseline = "B" if candidate == "A" else "A"
        choices[item.pair_id] = {"W": candidate, "L": baseline, "T": "tie"}[outcome]
    ingest(data.results_dir, grades_file(tmp_path / name, key, choices), replace=True)
    return key


@pytest.fixture
def six(data):
    """Six side-by-side tasks: four on explanation, two on epistemics."""
    side_by_side_tasks(data, 6)

    def assign(tasks: list) -> None:
        for task, capability in zip(tasks, CAPABILITIES, strict=True):
            task["capability"] = capability

    rewrite_yaml(data.tasks_dir / "battery.yaml", assign)
    return data


def month_of(summary: RunSummary) -> str:
    return f"{summary.created_at:%Y-%m}"


def test_report_has_a_row_per_capability_with_score_interval_n_models_and_change(six, tmp_path):
    summary = run(six)
    grade(six, summary, "WWWLWT", tmp_path)  # explanation: 3 wins, 1 loss; epistemics: 1 win, 1 tie
    earlier = Report(
        month="2000-01",
        generated_at=dt.datetime(2000, 2, 1, tzinfo=dt.UTC),
        harness_git_sha="abc",
        previous_month=None,
        capabilities=[
            Row(
                capability="explanation",
                baseline=HAIKU_REF,
                candidate=OPUS_REF,
                wins=2,
                losses=2,
                ties=0,
                n=4,
                win_rate=0.5,
                interval=(0.15, 0.85),
                p_value=0.6875,
                candidate_beats_baseline=False,
            )
        ],  # fmt: skip
        overall=[],
        forecasts=[],
        forecasts_open=0,
        spend_usd=1.0,
        runs=[],
        notes=[],
    )
    write_json(six.results_dir / "reports" / "2000-01.json", earlier)

    report = build_report(six.results_dir, month_of(summary))
    explanation, epistemics = report.capabilities
    assert (explanation.capability, explanation.wins, explanation.losses, explanation.ties) == (
        "explanation", 3, 1, 0,
    )  # fmt: skip
    assert (explanation.n, explanation.win_rate) == (4, 0.75)
    assert explanation.interval == pytest.approx(wilson_interval(3, 4))
    assert explanation.p_value == binomial_p_at_least(3, 4) == 5 / 16
    assert (explanation.baseline.id, explanation.candidate.id) == (HAIKU.id, OPUS.id)
    assert explanation.change == pytest.approx(0.25) and report.previous_month == "2000-01"
    assert not explanation.candidate_beats_baseline

    assert (epistemics.capability, epistemics.wins, epistemics.losses, epistemics.ties) == (
        "epistemics", 1, 0, 1,
    )  # fmt: skip
    assert (epistemics.n, epistemics.win_rate, epistemics.change) == (1, 1.0, None)

    (overall,) = report.overall
    assert (overall.capability, overall.wins, overall.losses, overall.ties) == ("all", 4, 1, 1)
    assert overall.win_rate == 0.8 and overall.p_value == binomial_p_at_least(4, 5)

    markdown_path, json_path = write_report(six.results_dir, report)
    assert markdown_path == six.results_dir / "reports" / f"{report.month}.md"
    assert json.loads(json_path.read_text()) == report.model_dump(mode="json")
    assert read_json(json_path, Report) == report
    text = markdown_path.read_text()
    row = f"| explanation | {OPUS.id} vs {HAIKU.id} | 75% | 30% to 95% | 4 | 0 | 0.312 | +25 pts |"
    assert row in text
    assert (
        f"| epistemics | {OPUS.id} vs {HAIKU.id} | 100% | 21% to 100% | 1 | 1 | 0.500 | n/a |"
        in text
    )
    assert f"| **All** | {OPUS.id} vs {HAIKU.id} | 80% | 38% to 96% | 5 | 1 | 0.188 | n/a |" in text
    assert "Change is measured against the 2000-01 report." in text
    assert (
        "- **explanation**, claude-opus-5-5 vs claude-haiku-5-5: (no verdict written yet)" in text
    )
    assert text == render_markdown(report)


def test_report_spend_is_the_cost_of_the_months_real_runs(six, tmp_path):
    first, second = run(six), run(six)
    run(six, mock=True)
    report = build_report(six.results_dir, month_of(first))
    assert [spend.run_id for spend in report.runs] == [first.run_id, second.run_id]  # oldest first
    assert report.spend_usd == pytest.approx(first.totals.cost_usd + second.totals.cost_usd)
    assert report.spend_usd > 0 and report.runs[0].calls_made == 12
    text = render_markdown(report)
    assert f"${report.spend_usd:,.2f} across 2 real runs this month." in text
    assert "No grades have been ingested for this month's runs." in text
    assert "No graded side-by-side comparisons this month." in text


def test_report_leaves_out_mock_runs_and_other_months(six, tmp_path):
    mock = run(six, mock=True)
    grade(six, mock, "WWWWWW", tmp_path)
    report = build_report(six.results_dir, month_of(mock))
    assert report.capabilities == [] and report.runs == [] and report.spend_usd == 0
    assert report.notes == ["No real run was made in this month."]

    real = run(six)
    grade(six, real, "LLLLLL", tmp_path)
    assert build_report(six.results_dir, month_of(real)).overall[0].wins == 0  # only the real run
    other_month = build_report(six.results_dir, "1999-12")
    assert other_month.capabilities == [] and other_month.runs == []
    assert "$0.00: no real run this month." in render_markdown(other_month)


def test_a_pair_graded_on_two_pages_counts_once_and_the_later_page_wins(six, tmp_path):
    summary = run(six)
    grade(six, summary, "WWWWWW", tmp_path, "first.json")
    assert build_report(six.results_dir, month_of(summary)).overall[0].wins == 6
    grade(six, summary, "LL", tmp_path, "second.json")  # a later page regrades two of them
    graded = collect_graded(six.results_dir, {summary.run_id})
    assert len(graded) == 6 and len({item.grading_id for item in graded}) == 2
    (overall,) = build_report(six.results_dir, month_of(summary)).overall
    assert (overall.wins, overall.losses, overall.n) == (4, 2, 6)


def test_report_shows_the_owners_verdicts_and_notes_unknown_capabilities(six, tmp_path):
    summary = run(six)
    grade(six, summary, "WWWWWW", tmp_path)
    month = month_of(summary)
    verdicts = six.results_dir / "reports" / f"{month}.verdicts.yaml"
    verdicts.parent.mkdir(parents=True, exist_ok=True)
    verdicts.write_text(
        "explanation: |\n  Clear win on the harder items.\n  Easy items were ties.\nvibes: none\n"
    )
    report = build_report(six.results_dir, month)
    explanation, epistemics = report.capabilities
    assert explanation.verdict == "Clear win on the harder items.\nEasy items were ties."
    assert epistemics.verdict is None and not explanation.verdict_is_draft
    assert report.notes == [
        f"{month}.verdicts.yaml has a verdict for 'vibes', which is not a capability"
    ]
    text = render_markdown(report)
    assert "claude-haiku-5-5: Clear win on the harder items.\nEasy items were ties." in text
    assert "- **epistemics**, claude-opus-5-5 vs claude-haiku-5-5: (no verdict written yet)" in text

    verdicts.write_text("- just a list\n")
    with pytest.raises(ReportError, match="must map capability names"):
        build_report(six.results_dir, month)


def write_forecasts(data: DataRepo, forecasts: list) -> None:
    path = data.results_dir / "forecasts" / "forecasts.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(item.model_dump_json() + "\n" for item in forecasts))


def test_report_holds_back_the_brier_score_until_fifty_forecasts_have_resolved(data):
    few = [
        forecast(1, 0.9, 1, consensus_probability=0.7),
        forecast(2, 0.6, 0, consensus_probability=0.5),
        forecast(3, 0.2, 0, consensus_probability=0.4),
        forecast(4, 0.5, None),
    ]
    write_forecasts(data, few)
    report = build_report(data.results_dir, "2026-12")
    (row,) = report.forecasts
    assert (row.resolved, row.reportable, row.with_consensus) == (3, False, 3)
    assert row.brier is None and row.brier_interval is None  # held back in the JSON too
    assert row.skill == pytest.approx(0.18) and row.consensus_brier == pytest.approx(0.5 / 3)
    assert report.forecasts_open == 1
    text = render_markdown(report)
    assert "| claude-opus-5-5 | off | 3 | not yet reportable (3 of 50) | n/a | 3 | 0.18 |" in text
    assert "0.137" not in text and "Open forecasts: 1." in text

    write_forecasts(data, [forecast(i, 0.7, i % 2) for i in range(50)])
    report = build_report(data.results_dir, "2026-12")
    assert report.forecasts[0].reportable
    assert report.forecasts[0].brier == pytest.approx(0.29)
    assert report.forecasts[0].brier_interval is not None
    assert "| claude-opus-5-5 | off | 50 | 0.290 |" in render_markdown(report)
    assert "No forecast has resolved yet." in render_markdown(
        build_report(DataRepo(data.root / "nowhere").results_dir, "2026-12")
    )


def test_report_scores_the_forecast_record_as_it_stood_at_the_end_of_the_month(data):
    december = dt.datetime(2026, 12, 20, tzinfo=dt.UTC)
    january = dt.datetime(2027, 1, 5, tzinfo=dt.UTC)
    write_forecasts(
        data,
        [
            forecast(1, 0.9, 1, resolved_at=december),
            forecast(2, 0.6, 0, resolved_at=january),  # resolved after December ended
            forecast(3, 0.2, None),
            forecast(4, 0.5, None, created_at=january),  # made after December ended
            forecast(5, 0.5, 1, created_at=january, resolved_at=january, tools="on"),
        ],
    )
    in_december = build_report(data.results_dir, "2026-12")
    assert [(row.tools, row.resolved) for row in in_december.forecasts] == [("off", 1)]
    assert in_december.forecasts_open == 2  # the second and third; the others did not exist yet

    in_january = build_report(data.results_dir, "2027-01")
    assert [(row.tools, row.resolved) for row in in_january.forecasts] == [("off", 2), ("on", 1)]
    assert in_january.forecasts_open == 2

    # Every forecast here was made on or after 1 December, so November's record is empty.
    in_november = build_report(data.results_dir, "2026-11")
    assert in_november.forecasts == [] and in_november.forecasts_open == 0
    assert "as it stood at the end of the month" in render_markdown(in_january)


def test_month_must_be_a_month(data):
    for bad in ("2026-13", "2026-1", "December", "2026-12-01", "../2026-12"):
        with pytest.raises(ReportError, match="is not a month"):
            build_report(data.results_dir, bad)


# --- command line ---------------------------------------------------------------------


def test_cli_score_and_report_follow_a_graded_run(monkeypatch, six, tmp_path):
    monkeypatch.setenv("FUZZY_EVAL_DATA", str(six.root))
    summary = run(six)
    ungraded = CliRunner().invoke(app, ["score"])
    assert ungraded.exit_code == 1 and "no grades are stored for run" in ungraded.output

    grade(six, summary, "WWWLWT", tmp_path)
    run(six, mock=True)  # `fe score` without --run still means the latest real run
    result = CliRunner().invoke(app, ["score"])
    assert result.exit_code == 0, result.output
    flat = " ".join(result.output.split())
    assert f"Run {summary.run_id} (completed)" in flat
    assert "claude-opus-5-5 over claude-haiku-5-5" in flat
    assert "explanation 3 1 0 75% 30% to 95% 0.312" in flat
    assert "epistemics 1 0 1 100% 21% to 100% 0.500" in flat
    assert "All 4 1 1 80% 38% to 96% 0.188" in flat
    assert "No significant difference: claude-opus-5-5 won 4 of 5 decided pairs" in flat

    month = month_of(summary)
    result = CliRunner().invoke(app, ["report", "--month", month])
    assert result.exit_code == 0, result.output
    assert f"Report for {month}: 2 capability rows, 0 forecast rows, spend $" in result.output
    reports = six.results_dir / "reports"
    assert sorted(path.name for path in reports.iterdir()) == [f"{month}.json", f"{month}.md"]
    assert json.loads((reports / f"{month}.json").read_text())["overall"][0]["win_rate"] == 0.8

    default_month = CliRunner().invoke(app, ["report"])
    assert default_month.exit_code == 0 and re.search(
        r"Report for \d{4}-\d{2}:", default_month.output
    )
    bad = CliRunner().invoke(app, ["report", "--month", "2026-13"])
    assert bad.exit_code == 1 and "is not a month" in bad.output


def test_cli_score_says_when_the_candidate_beats_the_baseline(monkeypatch, data, tmp_path):
    monkeypatch.setenv("FUZZY_EVAL_DATA", str(data.root))
    side_by_side_tasks(data, 24)
    summary = run(data)
    grade(data, summary, "W" * 17 + "L" * 7, tmp_path)
    flat = " ".join(CliRunner().invoke(app, ["score", "--run", summary.run_id]).output.split())
    assert "All 17 7 0 71% 51% to 85% 0.032" in flat
    assert (
        "claude-opus-5-5 beats claude-haiku-5-5: it won 17 of 24 decided pairs, p = 0.032" in flat
    )

    grade(data, summary, "W" * 16 + "L" * 8, tmp_path)
    flat = " ".join(CliRunner().invoke(app, ["score", "--run", summary.run_id]).output.split())
    assert "All 16 8 0 67% 47% to 82% 0.076" in flat
    assert "No significant difference: claude-opus-5-5 won 16 of 24 decided pairs" in flat


def test_cli_score_names_what_it_does_not_score_and_flags_mock_runs(monkeypatch, data, tmp_path):
    monkeypatch.setenv("FUZZY_EVAL_DATA", str(data.root))
    summary = run(data, mock=True)  # the examples: one side-by-side, one answer-key, one brier
    grade(data, summary, "T", tmp_path)
    result = CliRunner().invoke(app, ["score", "--run", summary.run_id])
    assert result.exit_code == 0, result.output
    flat = " ".join(result.output.split())
    assert "this run used the mock client; these are not real scores" in flat
    assert "No decided pair, so there is no win rate." in flat and "All 0 0 1 n/a n/a n/a" in flat
    assert "graded another way: answer_key_judge (1 task), brier (1 task)" in flat


def test_cli_score_and_report_need_a_data_directory():
    for arguments in (["score"], ["report", "--month", "2026-12"]):
        result = CliRunner().invoke(app, arguments)
        assert result.exit_code == 1
        assert "Results never live in this repository" in result.output
