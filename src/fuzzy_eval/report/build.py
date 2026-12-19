"""Scores for a run and the monthly report (SPEC sections 7 and 8)."""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from pathlib import Path

from fuzzy_eval import forecasts as forecast_record
from fuzzy_eval.config import ConfigError, load_yaml
from fuzzy_eval.grading.ingest import Judged, grades_path, judge
from fuzzy_eval.grading.pairs import GradingError
from fuzzy_eval.io.results import list_runs, read_json, write_json
from fuzzy_eval.runner.run import harness_git_sha
from fuzzy_eval.schemas.base import Record
from fuzzy_eval.schemas.forecasts import Forecast
from fuzzy_eval.schemas.grades import Grades, GradingKey
from fuzzy_eval.schemas.runs import ModelRef
from fuzzy_eval.schemas.tasks import Capability
from fuzzy_eval.scoring.brier import MIN_REPORTABLE, score_forecasts
from fuzzy_eval.scoring.side_by_side import win_rate

MONTH = re.compile(r"\d{4}-(0[1-9]|1[0-2])")
ALL = "all"
NO_VERDICT = "(no verdict written yet)"


class ReportError(ConfigError):
    """A report could not be built."""


@dataclass(frozen=True)
class Graded:
    """One graded pair and where it came from."""

    run_id: str
    grading_id: str
    graded_at: dt.datetime
    baseline: ModelRef
    candidate: ModelRef
    judged: Judged


def collect_graded(results_dir: Path, run_ids: Collection[str]) -> list[Graded]:
    """Every graded pair from the given runs.

    A pair that was graded on more than one page counts once: the latest page wins.
    """
    latest: dict[tuple, Graded] = {}
    for key_file in sorted((results_dir / "grading").glob("*/key.json")):
        key = read_json(key_file, GradingKey)
        stored = grades_path(results_dir, key.grading_id)
        if key.run_id not in run_ids or not stored.is_file():
            continue
        try:
            judgments = judge(read_json(stored, Grades), key)
        except GradingError as exc:
            # Named, because there may be many grades files and only this one is at fault.
            # It is not left out instead: a report missing a grading would look complete.
            raise GradingError(f"the stored grades at {stored} cannot be scored: {exc}") from exc
        for judged in judgments:
            item = judged.item
            identity = (
                key.run_id,
                key.baseline.id,
                key.candidate.id,
                item.task_id,
                item.task_version,
                item.sample_index,
            )
            graded = Graded(
                key.run_id, key.grading_id, key.created_at, key.baseline, key.candidate, judged
            )
            if identity not in latest or latest[identity].graded_at < graded.graded_at:
                latest[identity] = graded
    return list(latest.values())


class Row(Record):
    """One comparison within one capability, or across all of them."""

    capability: str
    baseline: ModelRef
    candidate: ModelRef
    wins: int
    losses: int
    ties: int
    #: Decided pairs: wins plus losses.
    n: int
    win_rate: float | None
    interval: tuple[float, float] | None
    p_value: float | None
    candidate_beats_baseline: bool
    #: Win rate minus the same row's win rate in the previous report.
    change: float | None = None
    verdict: str | None = None
    verdict_is_draft: bool = False


def _row(capability: str, graded: Iterable[Graded]) -> Row:
    graded = list(graded)
    score = win_rate(item.judged.winner for item in graded)
    return Row(
        capability=capability,
        baseline=graded[0].baseline,
        candidate=graded[0].candidate,
        wins=score.wins,
        losses=score.losses,
        ties=score.ties,
        n=score.n,
        win_rate=score.rate,
        interval=score.interval,
        p_value=score.p_value,
        candidate_beats_baseline=score.beats,
    )


def side_by_side_rows(graded: list[Graded]) -> tuple[list[Row], list[Row]]:
    """Rows per capability and comparison, then one overall row per comparison."""
    order = [capability.value for capability in Capability]
    comparisons: dict[tuple[str, str], list[Graded]] = {}
    for item in graded:
        comparisons.setdefault((item.baseline.id, item.candidate.id), []).append(item)
    by_capability, overall = [], []
    for _, items in sorted(comparisons.items()):
        overall.append(_row(ALL, items))
        capabilities = sorted(
            {item.judged.item.capability for item in items},
            key=lambda name: (order.index(name) if name in order else len(order), name),
        )
        for capability in capabilities:
            by_capability.append(
                _row(capability, (i for i in items if i.judged.item.capability == capability))
            )
    by_capability.sort(
        key=lambda row: order.index(row.capability) if row.capability in order else len(order)
    )
    return by_capability, overall


class ForecastRow(Record):
    model_id: str
    tools: str
    resolved: int
    brier: float | None
    brier_interval: tuple[float, float] | None
    reportable: bool
    with_consensus: int
    consensus_brier: float | None
    skill: float | None
    skill_interval: tuple[float, float] | None


class RunSpend(Record):
    run_id: str
    calls_made: int
    cost_usd: float


class Report(Record):
    """results/reports/<month>.json."""

    month: str
    generated_at: dt.datetime
    harness_git_sha: str
    #: The report the "change" figures are measured against.
    previous_month: str | None
    capabilities: list[Row]
    overall: list[Row]
    forecasts: list[ForecastRow]
    forecasts_open: int
    spend_usd: float
    runs: list[RunSpend]
    notes: list[str]


def forecast_rows(forecasts: list[Forecast]) -> list[ForecastRow]:
    """Report rows. A Brier score is left out, in the JSON too, until it is reportable."""
    rows = []
    for score in score_forecasts(forecasts):
        row = ForecastRow(**vars(score))
        if not row.reportable:
            row.brier = row.brier_interval = None
        rows.append(row)
    return rows


def _previous(reports_dir: Path, month: str) -> Report | None:
    earlier = sorted(
        path
        for path in reports_dir.glob("*.json")
        if MONTH.fullmatch(path.stem) and path.stem < month
    )
    return read_json(earlier[-1], Report) if earlier else None


def _verdicts(reports_dir: Path, month: str, notes: list[str]) -> dict[str, str]:
    """Verdicts the owner wrote in <month>.verdicts.yaml: capability -> text."""
    path = reports_dir / f"{month}.verdicts.yaml"
    if not path.is_file():
        return {}
    raw = load_yaml(path)
    if not isinstance(raw, dict):
        raise ReportError(f"{path} must map capability names to verdict text")
    known = {capability.value for capability in Capability}
    for name in sorted(set(raw) - known):
        notes.append(f"{path.name} has a verdict for {name!r}, which is not a capability")
    return {name: str(text).strip() for name, text in raw.items() if name in known and text}


def build_report(results_dir: Path, month: str, now: dt.datetime | None = None) -> Report:
    """Score the month's graded runs, the forecast record, and the month's spend.

    The month's runs are the real runs created in it (UTC). Mock runs never count. The
    forecast record is cumulative: it is scored as it stood at the end of the month.
    """
    if not MONTH.fullmatch(month):
        raise ReportError(f"{month!r} is not a month; use YYYY-MM")
    notes: list[str] = []
    runs = [
        summary
        for summary in list_runs(results_dir)
        if not summary.config.mock and f"{summary.created_at:%Y-%m}" == month
    ]
    graded = collect_graded(results_dir, {summary.run_id for summary in runs})
    by_capability, overall = side_by_side_rows(graded)

    reports_dir = results_dir / "reports"
    previous = _previous(reports_dir, month)
    if previous is not None:
        before = {
            (row.capability, row.baseline.id, row.candidate.id): row.win_rate
            for row in [*previous.capabilities, *previous.overall]
        }
        for row in [*by_capability, *overall]:
            earlier = before.get((row.capability, row.baseline.id, row.candidate.id))
            if earlier is not None and row.win_rate is not None:
                row.change = row.win_rate - earlier
    verdicts = _verdicts(reports_dir, month, notes)
    for row in by_capability:
        row.verdict = verdicts.get(row.capability)

    if not runs:
        notes.append("No real run was made in this month.")
    elif not graded:
        notes.append("No grades have been ingested for this month's runs.")
    year, number_of_month = (int(part) for part in month.split("-"))
    month_end = dt.datetime(
        year + number_of_month // 12, number_of_month % 12 + 1, 1, tzinfo=dt.UTC
    )
    forecasts = forecast_record.as_of(forecast_record.load(results_dir), month_end)
    return Report(
        month=month,
        generated_at=now or dt.datetime.now(dt.UTC),
        harness_git_sha=harness_git_sha(),
        previous_month=previous.month if previous else None,
        capabilities=by_capability,
        overall=overall,
        forecasts=forecast_rows(forecasts),
        forecasts_open=sum(1 for forecast in forecasts if forecast.resolved_outcome is None),
        spend_usd=sum(summary.totals.cost_usd for summary in runs),
        runs=[
            RunSpend(
                run_id=summary.run_id,
                calls_made=summary.totals.calls_made,
                cost_usd=summary.totals.cost_usd,
            )
            for summary in runs
        ],
        notes=notes,
    )


def percent(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.0%}"


def interval_text(interval: tuple[float, float] | None) -> str:
    return "n/a" if interval is None else f"{interval[0]:.0%} to {interval[1]:.0%}"


def change_text(change: float | None) -> str:
    return "n/a" if change is None else f"{change * 100:+.0f} pts"


def number(value: float | None, digits: int = 3) -> str:
    return "n/a" if value is None else f"{value:.{digits}f}"


def _range(interval: tuple[float, float] | None, digits: int = 3) -> str:
    if interval is None:
        return "n/a"
    return f"{interval[0]:.{digits}f} to {interval[1]:.{digits}f}"


def _table(headers: list[str], rows: list[list[str]]) -> list[str]:
    lines = ["| " + " | ".join(headers) + " |", "| " + " | ".join("---" for _ in headers) + " |"]
    return lines + ["| " + " | ".join(row) + " |" for row in rows]


def render_markdown(report: Report) -> str:
    lines = [
        f"# fuzzy-eval report: {report.month}",
        "",
        f"Generated {report.generated_at:%Y-%m-%d %H:%M} UTC by harness "
        f"`{report.harness_git_sha}`. Scores are point estimates with 95% intervals.",
        "",
        "## Side by side",
        "",
    ]
    if report.capabilities:
        basis = "no earlier report"
        if report.previous_month:
            basis = f"the {report.previous_month} report"
        lines += [
            "Win rate of the candidate over the baseline, ties left out. Interval: Wilson. "
            "p: one-sided exact binomial test against 50%; the candidate beats the baseline "
            f"when p < 0.05. Change is measured against {basis}.",
            "",
        ]
        headers = ["Capability", "Candidate vs baseline", "Win rate", "95% interval"]
        lines += _table(
            [*headers, "n", "Ties", "p", "Change"],
            [
                [
                    "**All**" if row.capability == ALL else row.capability,
                    f"{row.candidate.id} vs {row.baseline.id}",
                    percent(row.win_rate),
                    interval_text(row.interval),
                    str(row.n),
                    str(row.ties),
                    number(row.p_value),
                    change_text(row.change),
                ]
                for row in [*report.capabilities, *report.overall]
            ],
        )
        lines += ["", "### Verdicts", ""]
        for row in report.capabilities:
            draft = " (draft)" if row.verdict_is_draft else ""
            lines.append(
                f"- **{row.capability}**, {row.candidate.id} vs {row.baseline.id}{draft}: "
                f"{row.verdict or NO_VERDICT}"
            )
        lines += [
            "",
            f"Verdicts are the owner's, read from `{report.month}.verdicts.yaml` next to this "
            "file (capability name, then the text).",
        ]
    else:
        lines.append("No graded side-by-side comparisons this month.")

    lines += ["", "## Forecasts", ""]
    if report.forecasts:
        lines += [
            "Brier score: mean squared error of the probability, over resolved forecasts; "
            f"lower is better. It is reported once {MIN_REPORTABLE} forecasts have resolved. "
            "Skill: 1 minus the model's Brier score over the consensus's, on forecasts with a "
            "recorded consensus; above zero beats consensus. Intervals: bootstrap. The "
            "record is cumulative, as it stood at the end of the month.",
            "",
        ]
        rows = []
        for row in report.forecasts:
            held_back = f"not yet reportable ({row.resolved} of {MIN_REPORTABLE})"
            rows.append(
                [
                    row.model_id,
                    row.tools,
                    str(row.resolved),
                    number(row.brier) if row.reportable else held_back,
                    _range(row.brier_interval) if row.reportable else "n/a",
                    str(row.with_consensus),
                    number(row.skill, 2),
                    _range(row.skill_interval, 2),
                ]
            )
        headers = ["Model", "Tools", "Resolved", "Brier", "95% interval"]
        lines += _table([*headers, "With consensus", "Skill", "95% interval"], rows)
    else:
        lines.append("No forecast has resolved yet.")
    lines += ["", f"Open forecasts: {report.forecasts_open}."]

    lines += ["", "## Spend", ""]
    if report.runs:
        lines += [
            f"${report.spend_usd:,.2f} across {len(report.runs)} real runs this month.",
            "",
            *_table(
                ["Run", "Calls", "Cost"],
                [[run.run_id, str(run.calls_made), f"${run.cost_usd:,.2f}"] for run in report.runs],
            ),
        ]
    else:
        lines.append("$0.00: no real run this month.")
    if report.notes:
        lines += ["", "## Notes", ""] + [f"- {note}" for note in report.notes]
    return "\n".join(lines) + "\n"


def write_report(results_dir: Path, report: Report) -> tuple[Path, Path]:
    """Write <month>.md and <month>.json under results/reports/."""
    reports_dir = results_dir / "reports"
    json_path = reports_dir / f"{report.month}.json"
    write_json(json_path, report)
    markdown_path = reports_dir / f"{report.month}.md"
    markdown_path.write_text(render_markdown(report), encoding="utf-8")
    return markdown_path, json_path
