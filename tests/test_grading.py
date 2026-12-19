"""The blind grading page: what it hides, what it leaves out, and reading grades back."""

from __future__ import annotations

import base64
import hashlib
import json
import re

import pytest
from typer.testing import CliRunner

from conftest import Scripted, grades_file, rewrite_yaml, side_by_side_tasks
from fuzzy_eval import cli
from fuzzy_eval.cli import app
from fuzzy_eval.config import load_defaults, load_models
from fuzzy_eval.grading.ingest import Winner, grades_path, ingest, judge, load_key
from fuzzy_eval.grading.page import build_grading, render_markdown
from fuzzy_eval.grading.pairs import GradingError, orientations
from fuzzy_eval.io.data_repo import DataRepo
from fuzzy_eval.io.results import ResultsError, find_run, read_json, read_run
from fuzzy_eval.report.build import collect_graded
from fuzzy_eval.runner.mock import MockClient
from fuzzy_eval.runner.run import execute, plan_run
from fuzzy_eval.schemas.grades import Grades
from fuzzy_eval.schemas.runs import RunRecord, RunSummary
from fuzzy_eval.validation import load_data

DEFAULTS = load_defaults()
REGISTRY = load_models()
HAIKU = REGISTRY.models["haiku"]
OPUS = REGISTRY.models["opus"]
MODEL_WORDS = ("claude-haiku-5-5", "claude-opus-5-5", "haiku", "opus", "sonnet", "fable")
SEED = 4041975


def run_mock(data: DataRepo, client=None, mock: bool = True) -> tuple[RunSummary, list[RunRecord]]:
    plan = plan_run(load_data(data), suite="battery", models=[HAIKU, OPUS], defaults=DEFAULTS)
    summary = execute(plan, client or MockClient(), data, DEFAULTS, REGISTRY, mock=mock)
    return read_run(data.results_dir, summary.run_id)


def build(data: DataRepo, records: list[RunRecord], run_id: str = "r1", **options):
    options.setdefault("grader", "tim")
    return build_grading(load_data(data), data.results_dir, run_id, records, HAIKU, OPUS, **options)


def embedded(page: str) -> dict:
    block = re.search(
        r'<script type="application/json" id="grading-data">(.*?)</script>', page, re.S
    )
    assert block is not None
    return json.loads(block.group(1))


@pytest.fixture
def graded(data):
    """Twelve side-by-side tasks, run on two mock models, with the page built from SEED."""
    side_by_side_tasks(data, 12)
    summary, records = run_mock(data)
    built = build(data, records, summary.run_id, seed=SEED)
    return data, records, built, load_key(data.results_dir, built.grading_id)


def test_page_is_one_file_that_loads_nothing_and_blocks_the_network(graded):
    _, _, built, _ = graded
    assert built.page_path.name == "grade.html"
    assert sorted(path.name for path in built.page_path.parent.iterdir()) == [
        "grade.html",
        "key.json",
    ]
    page = built.page_path.read_text()

    # Nothing is fetched: no external address, no linked sheet, script, image or frame.
    assert not re.search(r"https?://", page)
    for tag in ("<link", "<img", "<iframe", "<object", "<embed", "@import", "url("):
        assert tag not in page
    assert "src=" not in page

    policy = re.search(r'http-equiv="Content-Security-Policy" content="([^"]+)"', page).group(1)
    assert policy.startswith("default-src 'none';")
    assert "connect-src" not in policy and "unsafe-eval" not in policy
    # The policy allows exactly the one script that is in the page.
    (script,) = re.findall(r"<script>(.*?)</script>", page, re.S)
    digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
    assert f"script-src 'sha256-{digest}'" in policy


def test_page_says_nothing_about_which_model_wrote_what(graded):
    _, _, built, key = graded
    page = built.page_path.read_text().lower()
    for word in MODEL_WORDS:
        assert word not in page
    for word in ("baseline", "candidate", "model_id", str(key.seed)):
        assert word not in page
    assert not any(word in built.grading_id for word in MODEL_WORDS)

    # The mapping is in key.json, which is a separate file.
    stored = json.loads(built.key_path.read_text())
    assert (stored["baseline"]["id"], stored["candidate"]["id"]) == (HAIKU.id, OPUS.id)
    assert {frozenset((item["a"], item["b"])) for item in stored["items"]} == {
        frozenset((HAIKU.id, OPUS.id))
    }
    assert set(embedded(built.page_path.read_text())) == {"grading_id", "grader", "items"}
    assert set(embedded(built.page_path.read_text())["items"][0]) == {
        "pair_id", "task_id", "prompt", "a_html", "b_html", "notes",
    }  # fmt: skip


def test_ab_order_is_random_per_item_and_reproducible_from_the_seed(graded):
    data, records, built, key = graded
    assert key.seed == SEED and len(key.items) == 12
    shown_as_a = [item.a == OPUS.id for item in key.items]
    assert shown_as_a == orientations(12, SEED)  # the key's order follows from its seed
    assert True in shown_as_a and False in shown_as_a  # and it is not the same every time
    assert orientations(12, SEED) != orientations(12, SEED + 1)

    # Each side of the page is the output of the model the key names for it.
    text = {(r.task_id, r.model_id_requested): r.response_text for r in records}
    for item, shown in zip(key.items, embedded(built.page_path.read_text())["items"], strict=True):
        assert (shown["pair_id"], shown["task_id"]) == (item.pair_id, item.task_id)
        assert shown["a_html"] == render_markdown(text[item.task_id, item.a])
        assert shown["b_html"] == render_markdown(text[item.task_id, item.b])
        assert shown["a_html"] != shown["b_html"]

    again = build(data, records, seed=SEED)
    assert [i.a for i in load_key(data.results_dir, again.grading_id).items] == [
        i.a for i in key.items
    ]


def test_notes_are_held_back_until_the_page_script_reveals_them(graded):
    _, _, built, _ = graded
    page = built.page_path.read_text()
    data_block = re.search(r'<script type="application/json".*?</script>', page, re.S).group(0)
    outside = page.replace(data_block, "")
    assert "Notes for question 1: recompute 18 x 24." in data_block
    assert "Notes for question" not in outside  # not in the markup the browser first draws
    assert '<section class="card" id="notes-card" hidden>' in outside
    assert '<section class="card" id="json-card" hidden>' in outside  # the copy-as-text fallback
    # The script fills the notes in only for a confirmed item.
    assert 'byId("notes").textContent = graded.confirmed ?' in outside
    assert embedded(page)["items"][0]["prompt"].startswith("Question 1:")


def test_ingest_stores_grades_and_maps_choices_back_through_the_key(graded, tmp_path):
    data, _, built, key = graded
    # Pick the candidate for the first four pairs, the baseline for the next four, then ties.
    choices = {}
    for index, item in enumerate(key.items):
        candidate_label = "A" if item.a == OPUS.id else "B"
        baseline_label = "B" if candidate_label == "A" else "A"
        choices[item.pair_id] = (candidate_label, baseline_label, "tie")[index // 4]
    assert {"A", "B", "tie"} == set(choices.values())

    result = ingest(data.results_dir, grades_file(tmp_path / "grades.json", key, choices))
    assert result.changed and result.path == grades_path(data.results_dir, built.grading_id)
    assert result.path == data.results_dir / "grades" / f"{built.grading_id}.json"
    stored = read_json(result.path, Grades)
    assert stored.grader == "tim" and len(stored.items) == 12
    assert stored.items[0].reason == "because p01" and stored.items[0].seconds_spent == 42.5

    winners = [judged.winner for judged in result.judged]
    assert winners == [Winner.CANDIDATE] * 4 + [Winner.BASELINE] * 4 + [Winner.TIE] * 4
    assert judge(stored, key) == result.judged


def test_ingest_accepts_a_partly_graded_page(graded, tmp_path):
    data, _, _, key = graded
    file = grades_file(tmp_path / "grades.json", key, {"p01": "A", "p05": "tie"})
    result = ingest(data.results_dir, file)
    assert [judged.item.pair_id for judged in result.judged] == ["p01", "p05"]


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda doc: doc.update(grading_id="g-20260101-ffffff"), "unknown grading ID"),
        (lambda doc: doc.update(grading_id="../../outside"), "is not a grading ID"),
        (lambda doc: doc["items"][0].update(pair_id="p99"), "pair p99 is not part of grading"),
        (lambda doc: doc["items"][0].update(choice="C"), "not a valid grades file: items.0.choice"),
        (lambda doc: doc["items"].append(dict(doc["items"][0])), "graded more than once"),
        (lambda doc: doc["items"][0].update(task_id="T09"), "is task T01 in the key but T09"),
        (lambda doc: doc["items"][0].update(seconds_spent=-1), "items.0.seconds_spent"),
        (lambda doc: doc["items"][0].update(model="x"), "items.0.model"),
        (lambda doc: doc.update(grader=""), "grader"),
        (lambda doc: doc.pop("created_at"), "created_at"),
    ],
)
def test_ingest_rejects_a_grades_file_that_does_not_match_its_key(
    graded, tmp_path, change, message
):
    data, _, built, key = graded
    file = grades_file(tmp_path / "grades.json", key, {"p01": "A", "p02": "B"})
    document = json.loads(file.read_text())
    change(document)
    file.write_text(json.dumps(document))
    with pytest.raises(GradingError, match=message):
        ingest(data.results_dir, file)
    assert not grades_path(data.results_dir, built.grading_id).exists()


def test_ingest_rejects_files_it_cannot_read(graded, tmp_path):
    data, _, _, _ = graded
    (tmp_path / "broken.json").write_text("{not json")
    with pytest.raises(GradingError, match="is not JSON"):
        ingest(data.results_dir, tmp_path / "broken.json")
    with pytest.raises(GradingError, match="cannot read"):
        ingest(data.results_dir, tmp_path / "missing.json")


def test_ingest_does_not_overwrite_different_grades_unless_asked(graded, tmp_path):
    data, _, _, key = graded
    first = grades_file(tmp_path / "first.json", key, {"p01": "A"})
    assert ingest(data.results_dir, first).changed
    assert not ingest(data.results_dir, first).changed  # the same file again changes nothing

    second = grades_file(tmp_path / "second.json", key, {"p01": "A", "p02": "B"})
    with pytest.raises(GradingError, match="pass --replace"):
        ingest(data.results_dir, second)
    assert len(ingest(data.results_dir, second, replace=True).grades.items) == 2


@pytest.mark.parametrize("grader", [OPUS.id, HAIKU.id, "opus", "Haiku", f"  {OPUS.id.upper()} "])
def test_ingest_rejects_a_grader_that_is_one_of_the_models_compared(graded, tmp_path, grader):
    data, _, built, key = graded
    file = grades_file(tmp_path / "grades.json", key, {"p01": "A", "p02": "B"}, grader=grader)
    with pytest.raises(GradingError, match="one of the models being compared"):
        ingest(data.results_dir, file)
    assert not grades_path(data.results_dir, built.grading_id).exists()


@pytest.mark.parametrize("grader", ["tim", REGISTRY.models["sonnet"].id, "sonnet", "opus-fan"])
def test_ingest_accepts_a_person_or_a_model_outside_the_comparison(graded, tmp_path, grader):
    data, _, _, key = graded
    file = grades_file(tmp_path / "grades.json", key, {"p01": "A"}, grader=grader)
    assert ingest(data.results_dir, file).grades.grader == grader


def test_a_page_is_not_built_for_a_grader_that_is_one_of_the_models_compared(data):
    summary, records = run_mock(data)
    for grader in (OPUS.id, "haiku"):
        with pytest.raises(GradingError, match="does not grade its own outputs"):
            build(data, records, summary.run_id, grader=grader)
    assert not (data.results_dir / "grading").exists()


def test_stored_grades_by_a_compared_model_are_not_scored(graded, tmp_path):
    """Grades that reached the store some other way are still refused when read back."""
    data, _, built, key = graded
    file = grades_file(tmp_path / "grades.json", key, {"p01": "A"}, grader=OPUS.id)
    stored = grades_path(data.results_dir, built.grading_id)
    stored.parent.mkdir(parents=True, exist_ok=True)
    stored.write_text(file.read_text())
    with pytest.raises(GradingError) as refused:
        collect_graded(data.results_dir, {key.run_id})
    # The file is named: there may be many, and only this one has to be dealt with.
    assert str(refused.value).startswith(
        f"the stored grades at {stored} cannot be scored: the grader {OPUS.id!r} is one of "
        "the models being compared"
    )


def test_cli_score_names_the_stored_grades_it_cannot_score(monkeypatch, graded, tmp_path):
    data, _, built, key = graded
    monkeypatch.setenv("FUZZY_EVAL_DATA", str(data.root))
    stored = grades_path(data.results_dir, built.grading_id)
    stored.parent.mkdir(parents=True, exist_ok=True)
    by_a_model = grades_file(tmp_path / "grades.json", key, {"p01": "A"}, grader="opus")
    stored.write_text(by_a_model.read_text())
    result = CliRunner().invoke(app, ["score", "--run", key.run_id])
    assert result.exit_code == 1
    flat = " ".join(result.output.split())
    assert f"the stored grades at {stored} cannot be scored: the grader 'opus'" in flat

    # Any other fault in a stored file is named the same way.
    other = grades_file(tmp_path / "other.json", key, {"p01": "A"})
    document = json.loads(other.read_text())
    document["items"].append(dict(document["items"][0]))
    stored.write_text(json.dumps(document))
    result = CliRunner().invoke(app, ["score", "--run", key.run_id])
    assert result.exit_code == 1
    flat = " ".join(result.output.split())
    assert f"the stored grades at {stored} cannot be scored: pair p01 is graded more than once" in (
        flat
    )


def test_html_in_a_model_output_is_escaped(data):
    side_by_side_tasks(data, 1)
    attack = (
        '<script>alert("x")</script>\n\n<img src=x onerror=alert(1)>\n\n'
        "![pixel](https://tracker.invalid/p.png) and [a link](https://example.invalid/page)\n\n"
        "[click](javascript:alert(1)) </script><b>bold</b>"
    )
    _, records = run_mock(data, Scripted({("Question 1", OPUS.id): (attack, "end_turn")}))
    built = build(data, records, seed=1)
    page = built.page_path.read_text()
    assert page.count("<script") == 2 and page.count("</script>") == 2  # the page's own two
    assert "<img" not in page and "onerror=alert(1)>" not in page

    rendered = "".join(embedded(page)["items"][0][side] for side in ("a_html", "b_html"))
    assert "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;" in rendered
    assert (
        "&lt;img src=x onerror=alert(1)&gt;" in rendered and "&lt;b&gt;bold&lt;/b&gt;" in rendered
    )
    assert "<script" not in rendered and "<img" not in rendered and "<b>" not in rendered
    assert 'href="javascript' not in rendered
    # An image is not loaded; a link is kept, opens elsewhere and sends no referrer.
    assert (
        '<a href="https://example.invalid/page" target="_blank" rel="noreferrer noopener">'
        in rendered
    )


def test_tasks_without_an_output_from_both_models_are_left_out_and_listed(data):
    side_by_side_tasks(data, 4)
    client = Scripted({("Question 3", OPUS.id): ("   ", "end_turn")})
    client._fail_when = lambda request: (
        request["model"] == HAIKU.id and "Question 2" in str(request["messages"])
    )
    _, records = run_mock(data, client)

    def edit(tasks: list) -> None:
        tasks[3]["prompt"] = "Question 4, reworded after the run.\n"

    rewrite_yaml(data.tasks_dir / "battery.yaml", edit)
    built = build(data, records, seed=1)
    assert [pair.task.id for pair in built.selection.pairs] == ["T01"]
    assert built.selection.left_out == [
        ("T02 v1", "claude-haiku-5-5 failed (MockError: simulated failure)"),
        ("T03 v1", "claude-opus-5-5 returned no text"),
        ("T04 v1", "the prompt has changed since the run; a changed task needs a new version"),
    ]
    assert [item.task_id for item in load_key(data.results_dir, built.grading_id).items] == ["T01"]


def test_only_side_by_side_tasks_and_first_samples_are_paired(data):
    _, records = run_mock(data)  # the examples: one side-by-side task, two graded otherwise
    assert sum(record.sample_index > 0 for record in records) == 8
    built = build(data, records, seed=1)
    assert [pair.task.id for pair in built.selection.pairs] == ["EX1"]
    assert built.selection.other_methods == 2 and built.selection.left_out == []
    assert {pair.a.sample_index for pair in built.selection.pairs} == {0}


def test_tasks_option_narrows_the_page_and_rejects_unknown_ids(data):
    side_by_side_tasks(data, 3)
    _, records = run_mock(data)
    built = build(data, records, seed=1, only={"T01", "T03"})
    assert [pair.task.id for pair in built.selection.pairs] == ["T01", "T03"]
    assert [pair.pair_id for pair in built.selection.pairs] == ["p01", "p02"]
    with pytest.raises(GradingError, match="not in this run: T77"):
        build(data, records, only={"T01", "T77"})


def test_nothing_to_grade_and_same_model_twice_are_errors(data):
    _, records = run_mock(data)
    with pytest.raises(GradingError, match="nothing to grade"):
        build(data, [record for record in records if record.model_id_requested == OPUS.id])
    with pytest.raises(GradingError, match="two different models"):
        build_grading(load_data(data), data.results_dir, "r1", records, OPUS, OPUS, grader="tim")
    assert not (data.results_dir / "grading").exists()


def test_warnings_flag_cut_off_refused_and_self_naming_outputs_without_naming_a_side(data):
    side_by_side_tasks(data, 4)
    client = Scripted(
        {
            ("Question 1", OPUS.id): ("Cut off mid", "max_tokens"),
            ("Question 2", HAIKU.id): ("I can't help with that.", "refusal"),
            ("Question 3", OPUS.id): ("As Claude Opus, I think the route is fine.", "end_turn"),
        }
    )
    _, records = run_mock(data, client)
    built = build(data, records, seed=1)
    warnings = built.selection.warnings
    assert len(built.selection.pairs) == 4 and len(warnings) == 3
    assert warnings[0] == "p01: an output was cut off at the token limit"
    assert warnings[1] == "p02: an output is a refusal"
    assert warnings[2].startswith("p03: an output contains the name of a compared model")
    for warning in warnings:
        assert not re.search(r"\b(A|B|haiku|opus|baseline|candidate)\b", warning)


# --- command line ---------------------------------------------------------------------


def test_cli_builds_from_the_latest_real_run_and_ingests_the_download(monkeypatch, data, tmp_path):
    monkeypatch.setenv("FUZZY_EVAL_DATA", str(data.root))
    side_by_side_tasks(data, 3)
    real, _ = run_mock(data, mock=False)
    run_mock(data)  # a later mock run must not be picked up by default

    result = CliRunner().invoke(app, ["grade", "build", "--compare", "haiku", "opus"])
    assert result.exit_code == 0, result.output
    assert f"3 pairs from run {real.run_id}" in result.output
    assert "mock client" not in result.output
    grading_id = re.search(r"Grading (g-\d{8}-[0-9a-f]{6}):", result.output).group(1)
    key = load_key(data.results_dir, grading_id)
    assert key.run_id == real.run_id and (key.baseline.name, key.candidate.name) == (
        "haiku",
        "opus",
    )
    page = data.results_dir / "grading" / grading_id / "grade.html"
    assert str(page) in result.output.replace("\n", "") and page.is_file()
    assert embedded(page.read_text())["grader"] == DEFAULTS.grader

    file = grades_file(tmp_path / "grades.json", key, {"p01": "A", "p02": "tie"})
    result = CliRunner().invoke(app, ["grade", "ingest", str(file)])
    assert result.exit_code == 0, result.output
    assert f"Stored grades for {grading_id}: 2 of 3 pairs graded by tim, 1 tie" in result.output
    assert "Not graded yet: p03" in result.output
    assert f"Next: fe score --run {real.run_id}" in result.output

    again = CliRunner().invoke(app, ["grade", "ingest", str(file)])
    assert again.exit_code == 0 and "Already stored, unchanged" in again.output
    fuller = grades_file(tmp_path / "fuller.json", key, {"p01": "A", "p02": "tie", "p03": "B"})
    refused = CliRunner().invoke(app, ["grade", "ingest", str(fuller)])
    assert refused.exit_code == 1 and "pass --replace" in refused.output
    replaced = CliRunner().invoke(app, ["grade", "ingest", str(fuller), "--replace"])
    assert replaced.exit_code == 0 and "3 of 3 pairs graded" in replaced.output


def test_cli_refuses_a_grader_that_is_being_compared_at_build_and_at_ingest(
    monkeypatch, data, tmp_path
):
    monkeypatch.setenv("FUZZY_EVAL_DATA", str(data.root))
    run_mock(data, mock=False)
    arguments = ["grade", "build", "--compare", "haiku", "opus"]
    as_opus = DEFAULTS.model_copy(update={"grader": "opus"})
    monkeypatch.setattr(cli, "load_defaults", lambda: as_opus)
    refused = CliRunner().invoke(app, arguments)
    assert refused.exit_code == 1
    flat = refused.output.replace("\n", " ")
    assert "one of the models being compared (opus = claude-opus-5-5)" in flat
    assert not (data.results_dir / "grading").exists()

    monkeypatch.setattr(cli, "load_defaults", lambda: DEFAULTS)
    built = CliRunner().invoke(app, arguments)
    assert built.exit_code == 0, built.output
    grading_id = re.search(r"Grading (g-\d{8}-[0-9a-f]{6}):", built.output).group(1)
    key = load_key(data.results_dir, grading_id)
    file = grades_file(tmp_path / "grades.json", key, {"p01": "A"}, grader=HAIKU.id)
    result = CliRunner().invoke(app, ["grade", "ingest", str(file)])
    assert result.exit_code == 1
    assert "does not grade its own outputs" in result.output.replace("\n", " ")
    assert not grades_path(data.results_dir, grading_id).exists()


def test_cli_build_can_name_a_run_and_says_when_it_is_a_mock(monkeypatch, data):
    monkeypatch.setenv("FUZZY_EVAL_DATA", str(data.root))
    summary, _ = run_mock(data)
    none = CliRunner().invoke(app, ["grade", "build", "--compare", "haiku", "opus"])
    assert none.exit_code == 1 and "no real run" in none.output and "pass --run" in none.output

    arguments = ["grade", "build", "--run", summary.run_id, "--compare", "haiku", "opus"]
    result = CliRunner().invoke(app, arguments)
    assert result.exit_code == 0, result.output
    assert "1 pair from run" in result.output and "used the mock client" in result.output
    assert "graded another way: 2 tasks" in result.output


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        (["--compare", "haiku", "gpt"], "unknown model 'gpt'"),
        (["--compare", "haiku", "haiku", "--run", "RUN"], "two different models"),
        (["--compare", "haiku", "opus", "--run", "20200101-000000-aaaa"], "not found"),
        (["--compare", "haiku", "opus", "--run", "../.."], "is not a run ID"),
        (
            ["--compare", "haiku", "sonnet"],
            "no real run with claude-haiku-5-5 and claude-sonnet-5-5",
        ),
        (
            ["--compare", "haiku", "opus", "--run", "RUN", "--tasks", "NOPE"],
            "not in this run: NOPE",
        ),
    ],
)
def test_cli_build_reports_what_is_wrong(monkeypatch, data, arguments, message):
    monkeypatch.setenv("FUZZY_EVAL_DATA", str(data.root))
    summary, _ = run_mock(data, mock=False)
    arguments = [summary.run_id if argument == "RUN" else argument for argument in arguments]
    result = CliRunner().invoke(app, ["grade", "build", *arguments])
    assert result.exit_code == 1
    assert message in result.output.replace("\n", " ")
    assert not (data.results_dir / "grading").exists()


def test_cli_grading_needs_a_data_directory(monkeypatch):
    for arguments in (["grade", "build", "--compare", "haiku", "opus"], ["grade", "ingest", "x"]):
        result = CliRunner().invoke(app, arguments)
        assert result.exit_code == 1
        assert "Results never live in this repository" in result.output


def test_find_run_prefers_the_latest_real_run_with_the_models(data):
    with pytest.raises(ResultsError, match="no real run"):
        find_run(data.results_dir, None, [HAIKU.id])
    first, _ = run_mock(data, mock=False)
    second, _ = run_mock(data, mock=False)
    run_mock(data)
    assert find_run(data.results_dir, None, [HAIKU.id, OPUS.id])[0].run_id in {
        first.run_id,
        second.run_id,
    }
    latest = max((first, second), key=lambda summary: summary.created_at)
    assert find_run(data.results_dir, None, [HAIKU.id])[0].run_id == latest.run_id
    assert find_run(data.results_dir, first.run_id)[0].run_id == first.run_id
    assert cli.find_run is find_run
