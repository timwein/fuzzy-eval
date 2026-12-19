"""The forecast record: `fe forecast add`, `resolve` and `list` (SPEC section 4.5)."""

from __future__ import annotations

import datetime as dt
import json
import re

import pytest
from typer.testing import CliRunner

from conftest import Scripted, forecast, rewrite_yaml
from fuzzy_eval import forecasts
from fuzzy_eval.cli import app
from fuzzy_eval.config import load_defaults, load_models
from fuzzy_eval.forecasts import (
    ForecastError,
    add,
    build,
    due,
    extract_probability,
    forecasts_path,
    from_run,
    load,
    resolve,
)
from fuzzy_eval.io.data_repo import DataRepo
from fuzzy_eval.io.results import ResultsError, read_run
from fuzzy_eval.runner.mock import MockClient
from fuzzy_eval.runner.run import execute, plan_run
from fuzzy_eval.schemas.tasks import ToolSetting
from fuzzy_eval.scoring.brier import score_forecasts
from fuzzy_eval.validation import load_data

DEFAULTS = load_defaults()
REGISTRY = load_models()
HAIKU = REGISTRY.models["haiku"]
OPUS = REGISTRY.models["opus"]
TODAY = dt.date(2026, 12, 18)
UTC = dt.UTC
#: How the forecast example's prompt starts, and what its `resolves` block asks.
FORECAST_PROMPT = "Using the order counts, how likely"
QUESTION = "Does the north route record more than 450 orders in the week starting 2027-01-04?"
OPUS_SAYS = {(FORECAST_PROMPT, OPUS.id): ("Counts are rising.\n\nProbability: 0.90\n", "end_turn")}
CONSENSUS = ("--consensus-source", "synthetic poll", "--consensus-as-of", "2026-12-01")
BY_HAND = ("--resolves", "2026-12-10", "--resolution-source", "synthetic ledger", "--tools", "off")


def run(data: DataRepo, client=None, mock: bool = False, **options):
    """Run the examples. `mock=False` stands for a real run; no call leaves the machine."""
    models = options.pop("models", [HAIKU, OPUS])
    plan = plan_run(load_data(data), suite="battery", models=models, defaults=DEFAULTS, **options)
    summary = execute(plan, client or MockClient(), data, DEFAULTS, REGISTRY, mock=mock)
    return read_run(data.results_dir, summary.run_id)


def write(data: DataRepo, items: list) -> None:
    path = forecasts_path(data.results_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(item.model_dump_json() + "\n" for item in items))


@pytest.fixture
def fe(monkeypatch, data):
    """Run `fe` against the temporary data repo, on a fixed date."""
    monkeypatch.setenv("FUZZY_EVAL_DATA", str(data.root))
    monkeypatch.setattr(forecasts, "today", lambda: TODAY)

    def invoke(*arguments: str):
        return CliRunner().invoke(app, list(arguments))

    return invoke


# --- the step's "done when": add, resolve and score three forecasts -------------------


def test_three_forecasts_are_added_resolved_and_scored(fe, data):
    _, records = run(data, Scripted(OPUS_SAYS))
    run(data, mock=True)  # a later mock run is never where a forecast comes from

    # One from a task's output, read from its final "Probability:" line; two entered by hand.
    first = fe("forecast", "add", "--model", "opus", "--task", "EX3",
               "--consensus-probability", "0.7", *CONSENSUS)  # fmt: skip
    assert first.exit_code == 0, first.output
    assert re.search(
        r"Added f-\d{8}-[0-9a-f]{6}  open  resolves 2027-01-11  claude-opus-5-5, tools off: "
        r"0\.9, consensus 0\.7\n    " + re.escape(QUESTION),
        first.output,
    )
    for probability, consensus in (("0.6", "0.5"), ("0.2", "0.4")):
        by_hand = fe("forecast", "add", "--model", "opus", "--question", f"Is it {probability}?",
                     *BY_HAND, "--probability", probability,
                     "--consensus-probability", consensus, *CONSENSUS)  # fmt: skip
        assert by_hand.exit_code == 0, by_hand.output
        assert "due  resolves 2026-12-10" in by_hand.output

    stored = load(data.results_dir)
    assert [item.probability for item in stored] == [0.9, 0.6, 0.2]
    assert [item.source for item in stored] == ["EX3", "chat", "chat"]
    assert stored[0].created_at in {record.created_at for record in records}  # the real run
    assert all(item.resolved_outcome is None and item.resolved_at is None for item in stored)
    listed = fe("forecast", "list", "--due")
    assert "3 forecasts: 0 resolved, 3 open, of which 2 due" in listed.output

    # The task's forecast resolves on 2027-01-11, which has not come: its outcome needs --force.
    early = fe("forecast", "resolve", stored[0].forecast_id, "--outcome", "1")
    assert early.exit_code == 1 and "pass --force" in " ".join(early.output.split())
    for item, outcome in zip(stored, ("1", "0", "0"), strict=True):
        force = ("--force",) if item is stored[0] else ()
        resolved = fe("forecast", "resolve", item.forecast_id, "--outcome", outcome, *force)
        assert resolved.exit_code == 0, resolved.output
        assert f"Resolved {item.forecast_id} as {outcome}: {item.question}" in resolved.output
        assert ("before its resolution date, 2027-01-11" in resolved.output) == bool(force)
    assert "3 forecasts resolved so far. A Brier score is reported from 50" in resolved.output
    assert "The forecast was 0.2; squared error 0.0400." in resolved.output

    # Forecasts 0.9, 0.6, 0.2 against outcomes 1, 0, 0: (0.01 + 0.36 + 0.04) / 3 = 0.136667.
    # Consensus 0.7, 0.5, 0.4: (0.09 + 0.25 + 0.16) / 3 = 0.166667. Skill: 1 - 0.82 = 0.18.
    (score,) = score_forecasts(load(data.results_dir))
    assert (score.model_id, score.tools, score.resolved) == (OPUS.id, "off", 3)
    assert score.brier == pytest.approx(0.41 / 3)
    assert score.consensus_brier == pytest.approx(0.5 / 3)
    assert (score.with_consensus, score.skill) == (3, pytest.approx(0.18))
    assert score.reportable is False  # three is far short of fifty

    month = f"{dt.datetime.now(UTC):%Y-%m}"
    assert fe("report", "--month", month).exit_code == 0
    report = (data.results_dir / "reports" / f"{month}.md").read_text()
    assert f"| {OPUS.id} | off | 3 | not yet reportable (3 of 50) | n/a | 3 | 0.18 |" in report
    assert "Open forecasts: 0." in report
    assert "3 forecasts: 3 resolved, 0 open, of which 0 due" in fe("forecast", "list").output


# --- reading a forecast from a task's output ------------------------------------------


def test_a_forecast_from_a_task_output_takes_its_question_from_the_task(data):
    haiku_says = ("Hard to say.\n\n**Probability: 35%**", "end_turn")
    answers = {**OPUS_SAYS, (FORECAST_PROMPT, HAIKU.id): haiku_says}
    summary, records = run(data, Scripted(answers))
    loaded = load_data(data)
    record = next(
        record
        for record in records
        if (record.task_id, record.model_id_requested, record.sample_index) == ("EX3", OPUS.id, 0)
    )

    made = from_run(loaded, summary, records, "EX3", OPUS.id)
    assert (made.source, made.model_id, made.question) == ("EX3", OPUS.id, QUESTION)
    assert made.resolution_date == dt.date(2027, 1, 11)
    assert made.resolution_source == "Synthetic example; there is no real outcome."
    assert (made.probability, made.tools) == (0.9, "off")
    assert made.created_at == record.created_at  # when the model made the forecast
    assert made.resolved_outcome is None and made.consensus_probability is None
    assert re.fullmatch(rf"f-{record.created_at:%Y%m%d}-[0-9a-f]{{6}}", made.forecast_id)

    assert from_run(loaded, summary, records, "EX3", HAIKU.id).probability == 0.35
    assert from_run(loaded, summary, records, "EX3", OPUS.id, sample=2).probability == 0.9
    # A probability the owner read off the output themselves replaces the parsed one.
    assert from_run(loaded, summary, records, "EX3", OPUS.id, probability=0.8).probability == 0.8
    with_consensus = from_run(
        loaded, summary, records, "EX3", OPUS.id,
        consensus_probability=0.7, consensus_source="poll", consensus_as_of=dt.date(2026, 12, 1),
    )  # fmt: skip
    assert with_consensus.consensus_probability == 0.7

    searched = run(data, Scripted(OPUS_SAYS), models=[OPUS], tools=ToolSetting.SEARCH)
    assert from_run(loaded, *searched, "EX3", OPUS.id).tools == "on"


def test_a_forecast_is_not_taken_from_an_output_that_cannot_back_it(data):
    failed_once = []

    def first_haiku_forecast_call(request: dict) -> bool:
        prompt = request["messages"][0]["content"][-1]["text"]
        if request["model"] == HAIKU.id and prompt.startswith(FORECAST_PROMPT):
            failed_once.append(request)
        return len(failed_once) == 1 and request is failed_once[0]

    client = Scripted({(FORECAST_PROMPT, OPUS.id): ("It could go either way.", "end_turn")})
    client._fail_when = first_haiku_forecast_call
    summary, records = run(data, client)
    loaded = load_data(data)

    def refused(*arguments, **options) -> str:
        with pytest.raises(ForecastError) as caught:
            from_run(*arguments, **options)
        return str(caught.value)

    assert 'no line of the form "Probability: 0.NN"; pass --probability' in refused(
        loaded, summary, records, "EX3", OPUS.id
    )
    assert "the call for EX3 v1 failed" in refused(loaded, summary, records, "EX3", HAIKU.id)
    assert "EX1 v1 has no `resolves` block" in refused(loaded, summary, records, "EX1", OPUS.id)
    assert "no output for task EX9" in refused(loaded, summary, records, "EX9", OPUS.id)
    assert "sample 7" in refused(loaded, summary, records, "EX3", OPUS.id, sample=7)
    assert "claude-sonnet-5-5" in refused(loaded, summary, records, "EX3", "claude-sonnet-5-5")

    mock_run = run(data, mock=True)
    assert "used the mock client, so its outputs are not forecasts" in refused(
        loaded, *mock_run, "EX3", OPUS.id
    )

    good = run(data, Scripted(OPUS_SAYS))  # an output that does give a probability
    assert from_run(loaded, *good, "EX3", OPUS.id).probability == 0.9
    # Once the prompt is edited in place, that output no longer answers the task as written.
    rewrite_yaml(data.tasks_dir / "battery.yaml", lambda tasks: tasks[2].update(prompt="Again.\n"))
    assert "the prompt of EX3 v1 has changed since run" in refused(
        load_data(data), *good, "EX3", OPUS.id
    )
    rewrite_yaml(data.tasks_dir / "battery.yaml", lambda tasks: tasks[2].update(version=2))
    assert "task EX3 v1 is not in the task files any more" in refused(
        load_data(data), *good, "EX3", OPUS.id
    )


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Reasoning.\nProbability: 0.35", 0.35),
        ("Probability: 0.10\nOn reflection, higher.\n**Probability: 0.62**\n", 0.62),
        ("**Probability:** 0.4", 0.4),
        ("Summary.\nprobability: 35%", 0.35),
        ("- Probability: .07.", 0.07),
        ("> Probability: 1", 1.0),
        ("## Probability: 0\n", 0.0),
        ("Probability:0.25\r\nThanks for reading.", 0.25),
    ],
)
def test_the_probability_is_read_from_the_last_probability_line(text, expected):
    assert extract_probability(text) == pytest.approx(expected)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "The probability: is high",
        "I'd say probability 0.3",
        "Probability: 0.35 (roughly)",
        "Probability of rain: 0.4",
        # The model restated its answer loosely: the earlier clean line must not be used.
        "Probability: 0.3\nOn reflection.\nProbability: around 0.6",
    ],
)
def test_a_probability_is_never_guessed_from_loose_wording(text):
    with pytest.raises(ForecastError, match='of the form "Probability: 0.NN"; pass --probability'):
        extract_probability(text)


@pytest.mark.parametrize("text", ["Probability: 1.5", "Probability: 150%", "Probability: 35"])
def test_a_stated_probability_outside_0_to_1_is_rejected(text):
    with pytest.raises(ForecastError, match="outside 0 to 1"):
        extract_probability(text)


def test_the_same_output_is_not_recorded_twice(fe, data):
    summary, _ = run(data, Scripted(OPUS_SAYS))
    assert fe("forecast", "add", "--model", "opus", "--task", "EX3").exit_code == 0
    again = fe("forecast", "add", "--model", "opus", "--task", "EX3", "--run", summary.run_id)
    assert again.exit_code == 1
    assert f"already in the record as {load(data.results_dir)[0].forecast_id}" in again.output
    assert len(load(data.results_dir)) == 1

    # Another sample, and another model, are different forecasts.
    assert fe("forecast", "add", "--model", "opus", "--task", "EX3", "--sample", "1").exit_code == 0
    other = fe("forecast", "add", "--model", HAIKU.id, "--task", "EX3", "--probability", "0.4")
    assert other.exit_code == 0, other.output
    assert "No consensus recorded, so this forecast will not count toward skill." in other.output
    assert [(item.model_id, item.probability) for item in load(data.results_dir)] == [
        (OPUS.id, 0.9), (OPUS.id, 0.9), (HAIKU.id, 0.4),
    ]  # fmt: skip


def test_cli_add_from_a_task_needs_a_real_run_and_the_tasks_own_question(fe, data):
    no_run = fe("forecast", "add", "--model", "opus", "--task", "EX3")
    assert no_run.exit_code == 1 and "no real run with claude-opus-5-5 was found" in no_run.output

    mock_summary, _ = run(data, mock=True)
    still_none = fe("forecast", "add", "--model", "opus", "--task", "EX3")
    assert still_none.exit_code == 1 and "no real run" in still_none.output
    named = fe("forecast", "add", "--model", "opus", "--task", "EX3", "--run", mock_summary.run_id)
    assert named.exit_code == 1 and "used the mock client" in named.output

    run(data, Scripted(OPUS_SAYS))
    mixed = fe("forecast", "add", "--model", "opus", "--task", "EX3", "--question", "Mine?",
               "--tools", "on")  # fmt: skip
    assert mixed.exit_code == 1
    assert "come from the task and the run; leave out --question, --tools" in mixed.output
    not_a_forecast = fe("forecast", "add", "--model", "opus", "--task", "EX1")
    assert not_a_forecast.exit_code == 1 and "has no `resolves` block" in not_a_forecast.output
    unknown = fe("forecast", "add", "--model", "gpt", "--task", "EX3")
    assert unknown.exit_code == 1 and "unknown model 'gpt'" in unknown.output
    assert load(data.results_dir) == []


# --- manual entry ---------------------------------------------------------------------


def test_cli_add_by_hand_records_a_chat_forecast(fe, data):
    result = fe("forecast", "add", "--model", "haiku", "--question", "  Will it rain?  ",
                "--resolves", "2027-03-01", "--resolution-source", "the gauge", "--tools", "on",
                "--probability", "0.35")  # fmt: skip
    assert result.exit_code == 0, result.output
    assert "open  resolves 2027-03-01  claude-haiku-5-5, tools on: 0.35\n" in result.output
    assert f"Record: {forecasts_path(data.results_dir)}" in result.output
    (stored,) = load(data.results_dir)
    assert (stored.source, stored.model_id, stored.question) == ("chat", HAIKU.id, "Will it rain?")
    assert (stored.resolution_date, stored.resolution_source) == (dt.date(2027, 3, 1), "the gauge")
    assert (stored.probability, stored.tools) == (0.35, "on")
    assert (stored.consensus_probability, stored.consensus_source, stored.consensus_as_of) == (
        None, None, None,
    )  # fmt: skip
    assert dt.datetime.now(UTC) - stored.created_at < dt.timedelta(minutes=1)
    # Every field of SPEC section 4.5 is on the line, and nothing else.
    (line,) = forecasts_path(data.results_dir).read_text().splitlines()
    assert list(json.loads(line)) == [
        "forecast_id", "created_at", "source", "model_id", "question", "resolution_date",
        "resolution_source", "probability", "consensus_probability", "consensus_source",
        "consensus_as_of", "tools", "resolved_outcome", "resolved_at",
    ]  # fmt: skip


def test_cli_add_by_hand_says_what_is_missing(fe, data):
    question = ("forecast", "add", "--model", "opus", "--question", "Will it rain?")
    bare = fe(*question)
    assert bare.exit_code == 1
    needed = "a manual entry needs --resolves, --resolution-source, --tools, --probability"
    assert needed in bare.output
    nothing = fe("forecast", "add", "--model", "opus")
    assert nothing.exit_code == 1 and "needs --question" in nothing.output

    complete = (*question, *BY_HAND, "--probability", "0.5")
    half = fe(*complete, "--consensus-probability", "0.4")
    assert half.exit_code == 1 and "a consensus needs all three" in half.output
    stray = fe(*complete, "--run", "20261218-000000-abcd")
    assert stray.exit_code == 1 and "--run and --sample only apply with --task" in stray.output
    blank = fe(*question[:-1], "   ", *BY_HAND, "--probability", "0.5")
    assert blank.exit_code == 1 and "question" in blank.output

    for wrong in (
        (*question, *BY_HAND[:1], "11/01/2027", *BY_HAND[2:], "--probability", "0.5"),
        (*complete[:-4], "--tools", "search", "--probability", "0.5"),
        (*complete, "--consensus-probability=1.2", *CONSENSUS),
    ):
        assert fe(*wrong).exit_code == 2
    assert load(data.results_dir) == []


@pytest.mark.parametrize("value", ["1.5", "-0.1", "35", "nan", "likely"])
def test_cli_rejects_a_probability_outside_0_to_1(fe, data, value):
    result = fe("forecast", "add", "--model", "opus", "--question", "Will it rain?", *BY_HAND,
                f"--probability={value}")  # fmt: skip
    assert result.exit_code == 2 and "--probability" in result.output
    assert load(data.results_dir) == []


def test_a_forecast_the_record_cannot_hold_is_rejected():
    base = {
        "source": "chat",
        "model_id": OPUS.id,
        "question": "Will it rain?",
        "resolution_date": dt.date(2027, 1, 11),
        "resolution_source": "the gauge",
        "tools": "off",
        "created_at": dt.datetime(2026, 12, 18, tzinfo=UTC),
    }
    for bad in (1.5, -0.1, float("nan"), float("inf")):
        with pytest.raises(ForecastError, match="probability"):
            build(**base, probability=bad)
    assert build(**base, probability=0.0).probability == 0.0  # the ends are allowed
    assert build(**base, probability=1.0).probability == 1.0

    consensus = {"consensus_source": "poll", "consensus_as_of": dt.date(2026, 12, 1)}
    with pytest.raises(ForecastError, match="consensus_probability"):
        build(**base, probability=0.5, consensus_probability=1.2, **consensus)
    with pytest.raises(ForecastError, match="needs all three"):
        build(**base, probability=0.5, **consensus)
    for field, value in (("question", "  "), ("resolution_source", ""), ("tools", "search")):
        with pytest.raises(ForecastError, match=field):
            build(**{**base, field: value}, probability=0.5)
    with pytest.raises(ForecastError, match="timezone"):
        build(**{**base, "created_at": dt.datetime(2026, 12, 18)}, probability=0.5)


def test_add_gives_a_clashing_id_a_new_one(data):
    add(data.results_dir, forecast(1, 0.9, None))
    second = add(data.results_dir, forecast(1, 0.6, None, question="Another question?"))
    assert second.forecast_id != "f-001" and second.forecast_id.startswith("f-20261201-")
    assert [item.forecast_id for item in load(data.results_dir)] == ["f-001", second.forecast_id]
    with pytest.raises(ForecastError, match="already in the record as f-001"):
        add(data.results_dir, forecast(7, 0.5, None, question="Synthetic question 1?"))


def test_add_does_not_glue_a_line_onto_a_record_that_lost_its_last_line_break(data):
    path = forecasts_path(data.results_dir)
    path.parent.mkdir(parents=True)
    path.write_text(forecast(1, 0.9, None).model_dump_json())  # as a text editor may leave it
    add(data.results_dir, forecast(2, 0.6, None))
    add(data.results_dir, forecast(3, 0.2, None))
    assert [item.forecast_id for item in load(data.results_dir)] == ["f-001", "f-002", "f-003"]
    assert path.read_text().count("\n") == 3 and path.read_text().endswith("}\n")


def test_a_very_long_probability_line_is_refused_quickly():
    for line in ("Probability: " + "1" * 200_000 + "x", "Probability: 0.3" + " " * 200_000 + "x"):
        with pytest.raises(ForecastError, match='is not of the form "Probability: 0.NN"'):
            extract_probability("Reasoning.\n" + "\n" * 50_000 + line)


# --- resolving ------------------------------------------------------------------------


def test_resolving_twice_is_refused_and_an_unknown_id_is_an_error(fe, data):
    write(data, [forecast(index, 0.9, None, resolution_date=TODAY) for index in (1, 2)])
    assert fe("forecast", "resolve", "f-001", "--outcome", "1").exit_code == 0
    again = fe("forecast", "resolve", "f-001", "--outcome", "0")
    assert again.exit_code == 1
    assert "f-001 was already resolved as 1 on" in again.output
    assert f"edit its line in {forecasts_path(data.results_dir)}" in " ".join(again.output.split())
    unknown = fe("forecast", "resolve", "f-404", "--outcome", "1")
    assert unknown.exit_code == 1 and "there is no forecast f-404" in unknown.output
    for bad in ("2", "-1", "0.5", "yes"):
        assert fe("forecast", "resolve", "f-002", f"--outcome={bad}").exit_code == 2
    assert fe("forecast", "resolve", "f-002").exit_code == 2  # the outcome must be stated

    first, second = load(data.results_dir)
    assert (first.resolved_outcome, second.resolved_outcome) == (1, None)
    assert dt.datetime.now(UTC) - first.resolved_at < dt.timedelta(minutes=1)
    with pytest.raises(ForecastError, match="must be 0 .* or 1"):
        resolve(data.results_dir, "f-002", 2)
    # A resolution written by hand, with no date, is still a resolution.
    write(data, [forecast(3, 0.4, 0)])
    with pytest.raises(ForecastError, match=r"f-003 was already resolved as 0\. To correct"):
        resolve(data.results_dir, "f-003", 1)
    with pytest.raises(ForecastError, match="there is no forecast f-001"):
        resolve(DataRepo(data.root / "empty").results_dir, "f-001", 1)


def test_a_question_with_unusual_line_breaks_is_kept_whole(data):
    """U+2028, U+2029 and U+0085 sit unescaped in a JSON string. Only a line feed ends a line."""
    odd = "Does it hold?\u2028Second line\u2029third\x85end"
    write(
        data, [forecast(1, 0.9, None, resolution_date=TODAY), forecast(2, 0.6, None, question=odd)]
    )
    path = forecasts_path(data.results_dir)
    before = path.read_bytes().split(b"\n")
    assert [item.question for item in load(data.results_dir)] == ["Synthetic question 1?", odd]

    resolve(data.results_dir, "f-001", 1, now=dt.datetime(2026, 12, 18, 12, tzinfo=UTC))
    after = path.read_bytes().split(b"\n")
    assert after[1:] == before[1:]  # the other line, byte for byte
    assert [(item.question, item.resolved_outcome) for item in load(data.results_dir)] == [
        ("Synthetic question 1?", 1),
        (odd, None),
    ]


def test_resolving_one_forecast_leaves_every_other_line_as_it_was(data):
    path = forecasts_path(data.results_dir)
    path.parent.mkdir(parents=True)
    annotated = {**json.loads(forecast(2, 0.6, None).model_dump_json()), "note": "añadido a mano"}
    lines = [
        forecast(1, 0.9, 1, resolved_at=dt.datetime(2026, 12, 5, tzinfo=UTC)).model_dump_json(),
        json.dumps(annotated, ensure_ascii=False, indent=None, separators=(", ", ": ")),
        forecast(3, 0.2, None).model_dump_json(),
    ]
    path.write_text("\n".join(lines) + "\n\n", encoding="utf-8")

    when = dt.datetime(2027, 1, 12, 9, 30, tzinfo=UTC)
    resolved = resolve(data.results_dir, "f-003", 0, now=when)
    assert (resolved.resolved_outcome, resolved.resolved_at) == (0, when)
    after = path.read_text(encoding="utf-8").splitlines()
    assert after[:2] == lines[:2]  # byte for byte: spacing and the unknown field included
    assert after[3:] == [""]  # so is the blank line the file ended with
    third = after[2]
    assert json.loads(third) == {
        **json.loads(lines[2]), "resolved_outcome": 0, "resolved_at": "2027-01-12T09:30:00Z",
    }  # fmt: skip

    # Resolving the annotated line changes its two fields and keeps the rest of it.
    resolve(data.results_dir, "f-002", 1, now=when)
    after = path.read_text(encoding="utf-8").splitlines()
    assert (after[0], after[2]) == (lines[0], third)
    assert json.loads(after[1]) == {
        **annotated, "resolved_outcome": 1, "resolved_at": "2027-01-12T09:30:00Z",
    }  # fmt: skip
    assert [item.resolved_outcome for item in load(data.results_dir)] == [1, 1, 0]
    assert sorted(item.name for item in path.parent.iterdir()) == ["forecasts.jsonl"]


def test_a_forecast_is_not_resolved_before_its_date_unless_forced(fe, monkeypatch, data):
    tomorrow = TODAY + dt.timedelta(days=1)
    write(
        data,
        [
            forecast(1, 0.9, None, resolution_date=tomorrow),
            forecast(2, 0.6, None, resolution_date=TODAY),  # due today
            forecast(3, 0.3, None, resolution_date=TODAY - dt.timedelta(days=30)),  # overdue
            forecast(4, 0.2, None, resolution_date=tomorrow),
            forecast(5, 0.1, None, resolution_date=tomorrow),
        ],
    )
    path = forecasts_path(data.results_dir)
    before = path.read_bytes()

    early = fe("forecast", "resolve", "f-001", "--outcome", "1")
    assert early.exit_code == 1
    assert (
        "f-001 resolves on 2026-12-19, and today is 2026-12-18. If the outcome is already "
        "settled, pass --force to record it now"
    ) in " ".join(early.output.split())
    assert path.read_bytes() == before  # nothing was written, and nothing was left behind
    assert sorted(item.name for item in path.parent.iterdir()) == ["forecasts.jsonl"]

    # On its date and after it, no flag is needed, and the flag adds nothing when given.
    on_time = fe("forecast", "resolve", "f-002", "--outcome", "1")
    overdue = fe("forecast", "resolve", "f-003", "--outcome", "0", "--force")
    for result in (on_time, overdue):
        assert result.exit_code == 0, result.output
        assert "before its resolution date" not in result.output

    forced = fe("forecast", "resolve", "f-001", "--outcome", "1", "--force")
    assert forced.exit_code == 0, forced.output
    assert "Resolved f-001 as 1: Synthetic question 1?" in forced.output
    assert (
        "Recorded before its resolution date, 2026-12-19, because --force was given."
    ) in " ".join(forced.output.split())
    stored = load(data.results_dir)
    assert [item.resolved_outcome for item in stored] == [1, 1, 0, None, None]
    assert dt.datetime.now(UTC) - stored[0].resolved_at < dt.timedelta(minutes=1)
    assert score_forecasts(stored)[0].resolved == 3  # an outcome recorded early is scored

    # --force is only about the date. Everything else is refused as it was.
    again = fe("forecast", "resolve", "f-001", "--outcome", "0", "--force")
    assert again.exit_code == 1 and "f-001 was already resolved as 1" in again.output
    unknown = fe("forecast", "resolve", "f-404", "--outcome", "1", "--force")
    assert unknown.exit_code == 1 and "there is no forecast f-404" in unknown.output
    assert fe("forecast", "resolve", "f-004", "--outcome", "2", "--force").exit_code == 2
    assert load(data.results_dir)[3].resolved_outcome is None

    # The date is the one `fe forecast list --due` goes by: a day later, f-004 has come due.
    assert fe("forecast", "resolve", "f-004", "--outcome", "0").exit_code == 1
    monkeypatch.setattr(forecasts, "today", lambda: tomorrow)
    assert "f-004  due  resolves 2026-12-19" in fe("forecast", "list", "--due").output
    assert fe("forecast", "resolve", "f-004", "--outcome", "0").exit_code == 0
    assert [item.resolved_outcome for item in load(data.results_dir)] == [1, 1, 0, 0, None]


def test_an_early_resolution_is_judged_by_the_moment_it_is_given(data):
    write(data, [forecast(1, 0.9, None), forecast(2, 0.6, None)])  # both resolve on 2027-01-11
    # Noon UTC two days before is still before the date in every time zone.
    too_soon = dt.datetime(2027, 1, 9, 12, tzinfo=UTC)
    with pytest.raises(ForecastError, match=r"f-001 resolves on 2027-01-11, and today is 2027-01-"):
        resolve(data.results_dir, "f-001", 1, now=too_soon)
    assert [item.resolved_outcome for item in load(data.results_dir)] == [None, None]
    forced = resolve(data.results_dir, "f-001", 1, now=too_soon, force=True)
    assert (forced.resolved_outcome, forced.resolved_at) == (1, too_soon)
    # Noon UTC the day after is past the date in every time zone.
    late = resolve(data.results_dir, "f-002", 0, now=dt.datetime(2027, 1, 12, 12, tzinfo=UTC))
    assert late.resolved_outcome == 0
    assert [item.resolved_outcome for item in load(data.results_dir)] == [1, 0]


def test_a_damaged_record_is_reported_not_rewritten(fe, data):
    path = forecasts_path(data.results_dir)
    path.parent.mkdir(parents=True)
    damaged = forecast(1, 0.9, None).model_dump_json() + "\n{not json\n"
    path.write_text(damaged)
    with pytest.raises(ForecastError, match="line 2 is not a valid forecast"):
        resolve(data.results_dir, "f-002", 1)
    with pytest.raises(ResultsError, match="not a valid Forecast"):
        load(data.results_dir)
    resolving = ("forecast", "resolve", "f-002", "--outcome", "1")
    for arguments in (("forecast", "list"), resolving, (*resolving, "--force")):
        result = fe(*arguments)
        assert result.exit_code == 1 and "not a valid" in result.output
    assert path.read_text() == damaged


# --- listing --------------------------------------------------------------------------


def test_list_due_shows_unresolved_forecasts_whose_date_has_arrived(fe, data):
    write(
        data,
        [
            forecast(1, 0.9, None, resolution_date=dt.date(2026, 12, 19)),  # tomorrow: open
            forecast(2, 0.6, None, resolution_date=TODAY, consensus_probability=0.5),  # due today
            forecast(3, 0.2, None, resolution_date=dt.date(2026, 12, 10)),  # overdue
            forecast(4, 0.7, 1, resolution_date=dt.date(2026, 12, 1)),  # resolved: not due
        ],
    )
    assert [item.forecast_id for item in due(load(data.results_dir), TODAY)] == ["f-003", "f-002"]
    assert due(load(data.results_dir), dt.date(2026, 12, 9)) == []

    only_due = fe("forecast", "list", "--due")
    assert only_due.exit_code == 0
    assert re.findall(r"^(f-\d{3})  ", only_due.output, re.MULTILINE) == ["f-003", "f-002"]
    assert "f-003  due  resolves 2026-12-10  claude-opus-5-5, tools off: 0.2\n" in only_due.output
    assert "tools off: 0.6, consensus 0.5\n" in only_due.output
    assert "    Synthetic question 3?\n    Outcome from: synthetic\n" in only_due.output
    assert "4 forecasts: 1 resolved, 3 open, of which 2 due" in only_due.output
    assert "fe forecast resolve <id> --outcome 0|1" in only_due.output

    everything = fe("forecast", "list")
    assert re.findall(r"^(f-\d{3})  ", everything.output, re.MULTILINE) == [
        "f-004", "f-003", "f-002", "f-001",
    ]  # fmt: skip
    assert "f-004  resolved 1  resolves 2026-12-01" in everything.output
    assert "f-001  open  resolves 2026-12-19" in everything.output


def test_list_with_nothing_recorded_or_nothing_due(fe, data):
    empty = fe("forecast", "list")
    assert empty.exit_code == 0
    assert "0 forecasts: 0 resolved, 0 open, of which 0 due" in empty.output
    write(data, [forecast(1, 0.9, None, resolution_date=dt.date(2027, 6, 1))])
    nothing_due = fe("forecast", "list", "--due")
    assert "f-001" not in nothing_due.output and "No forecast is due." in nothing_due.output
    assert "1 forecast: 0 resolved, 1 open, of which 0 due" in nothing_due.output


def test_forecast_commands_need_a_data_directory():
    by_hand = ["forecast", "add", "--model", "opus", "--question", "Will it rain?", *BY_HAND,
               "--probability", "0.5"]  # fmt: skip
    for arguments in (
        ["forecast", "list"],
        ["forecast", "resolve", "f-1", "--outcome", "1"],
        by_hand,
    ):
        result = CliRunner().invoke(app, arguments)
        assert result.exit_code == 1, result.output
        assert "Results never live in this repository" in result.output
