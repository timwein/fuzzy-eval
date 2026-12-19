"""Validation rules from SPEC section 4, each broken on purpose in a copy of the examples."""

from __future__ import annotations

import datetime as dt

import pytest
from typer.testing import CliRunner

from conftest import rewrite_yaml
from fuzzy_eval.cli import app
from fuzzy_eval.config import EXAMPLES_DIR
from fuzzy_eval.io.data_repo import DataRepo
from fuzzy_eval.schemas.tasks import GradingMethod
from fuzzy_eval.validation import NOT_BUILT, load_data


def issues(data: DataRepo) -> list[str]:
    return [str(issue) for issue in load_data(data).issues]


def battery(data: DataRepo):
    return data.tasks_dir / "battery.yaml"


def test_examples_validate_cleanly_and_can_all_run():
    loaded = load_data(DataRepo(EXAMPLES_DIR))
    assert loaded.issues == []
    assert [task.id for task in loaded.tasks] == ["EX1", "EX2", "EX3"]
    assert {task.grading.method for task in loaded.tasks} == {
        GradingMethod.SIDE_BY_SIDE,
        GradingMethod.ANSWER_KEY_JUDGE,
        GradingMethod.BRIER,
    }
    assert all(loaded.blockers(task) == [] for task in loaded.tasks)
    assert list(loaded.inputs) == ["ex_bakery_orders", "ex_bakery_memo"]
    assert all(check.usable for check in loaded.inputs.values())


def test_duplicate_id_and_version_is_caught(data):
    rewrite_yaml(battery(data), lambda tasks: tasks.append(dict(tasks[0])))
    assert issues(data) == ["tasks/battery.yaml: EX1 v1: duplicate id and version"]
    loaded = load_data(data)
    assert "another task has the same id and version" in loaded.blockers(loaded.tasks[0])


def test_same_id_with_a_new_version_is_allowed(data):
    rewrite_yaml(battery(data), lambda tasks: tasks.append({**tasks[0], "version": 2}))
    loaded = load_data(data)
    assert loaded.issues == []
    assert [task.label for task in loaded.tasks if task.id == "EX1"] == ["EX1 v1", "EX1 v2"]


def test_input_missing_from_the_manifest_is_caught(data):
    rewrite_yaml(battery(data), lambda tasks: tasks[0]["inputs"].append("ex_missing"))
    assert issues(data) == ["tasks/battery.yaml: EX1 v1: input ex_missing is not in the manifest"]


def test_hash_mismatch_is_caught(data):
    memo = data.inputs_dir / "ex-bakery-memo.md"
    memo.write_bytes(memo.read_bytes() + b" ")
    found = issues(data)
    assert found[0].startswith("inputs/MANIFEST.yaml: ex_bakery_memo: hash mismatch")
    # Ready tasks that depend on the changed input are flagged too.
    assert sum("status is ready but input ex_bakery_memo is not" in text for text in found) == 2


def test_missing_answer_key_is_caught(data):
    rewrite_yaml(battery(data), lambda tasks: tasks[1]["grading"].pop("answer_key"))
    assert issues(data) == [
        "tasks/battery.yaml: EX2: grading.answer_key is required for answer_key_judge "
        "and replay tasks"
    ]


@pytest.mark.parametrize("method", ["brier", "consensus_skill"])
@pytest.mark.parametrize("left", ["out", "null"])
def test_a_forecast_task_without_a_resolves_block_is_caught(data, method, left):
    def strip(tasks):
        tasks[2]["grading"]["method"] = method
        if left == "out":
            del tasks[2]["resolves"]
        else:
            tasks[2]["resolves"] = None

    rewrite_yaml(battery(data), strip)
    assert issues(data) == [
        "tasks/battery.yaml: EX3: resolves is required for brier and consensus_skill tasks: "
        "a forecast needs a date, a question and a source"
    ]
    # A task that fails the check is not loaded, so it can be neither run nor estimated.
    assert [task.id for task in load_data(data).tasks] == ["EX1", "EX2"]


def test_a_resolves_block_is_optional_for_the_other_methods(data):
    block = {"date": dt.date(2027, 3, 31), "question": "Synthetic?", "source": "synthetic"}

    def edit(tasks):
        tasks[0]["resolves"] = block  # graded side by side, with a question that resolves
        tasks[2]["grading"]["method"] = "side_by_side"  # keeps its block under another method

    assert [task.resolves is None for task in load_data(data).tasks] == [True, True, False]
    rewrite_yaml(battery(data), edit)
    loaded = load_data(data)
    assert loaded.issues == []
    assert [task.resolves is None for task in loaded.tasks] == [False, True, False]

    # The same block is what a forecast method asks for.
    rewrite_yaml(battery(data), lambda tasks: tasks[0]["grading"].update(method="consensus_skill"))
    assert issues(data) == []


def test_cli_fails_a_forecast_task_without_a_resolves_block(monkeypatch, data):
    monkeypatch.setenv("FUZZY_EVAL_DATA", str(data.root))
    rewrite_yaml(battery(data), lambda tasks: tasks[2].pop("resolves"))
    result = CliRunner().invoke(app, ["validate"])
    assert result.exit_code == 1
    assert (
        "issue: tasks/battery.yaml: EX3: resolves is required for brier and consensus_skill tasks"
    ) in " ".join(result.output.split())
    assert "validation found 1 issue" in result.output
    assert "EX3 v1" not in result.output  # it is not in the table of tasks


def test_ready_task_with_an_input_that_is_not_snapshotted_is_caught(data):
    def unexport(manifest):
        manifest[0].update(status="to_export", sha256=None)

    rewrite_yaml(data.manifest_path, unexport)
    assert issues(data) == [
        "tasks/battery.yaml: EX1 v1: status is ready but input ex_bakery_orders is not: "
        "not exported yet (status: to_export)",
        "tasks/battery.yaml: EX3 v1: status is ready but input ex_bakery_orders is not: "
        "not exported yet (status: to_export)",
    ]


def test_task_waiting_on_inputs_is_not_an_issue_but_cannot_run(data):
    def wait(tasks):
        tasks[0]["status"] = "needs_inputs"

    rewrite_yaml(battery(data), wait)
    loaded = load_data(data)
    assert loaded.issues == []
    assert loaded.blockers(loaded.tasks[0]) == [
        "status is needs_inputs (its inputs are all ready: set `status: ready` to run it)"
    ]


@pytest.mark.parametrize(
    ("field", "value", "expected"),
    [
        ("capability", "telepathy", "capability: Input should be"),
        ("status", "done", "status: Input should be"),
        ("module", "sideshow", "module: Input should be"),
        ("difficulty", "hard", "difficulty: Extra inputs are not permitted"),
        ("version", 0, "version: Input should be greater than or equal to 1"),
        ("prompt", "", "prompt: String should have at least 1 character"),
    ],
)
def test_bad_field_is_caught_and_names_the_file_and_task(data, field, value, expected):
    rewrite_yaml(battery(data), lambda tasks: tasks[2].update({field: value}))
    (found,) = issues(data)
    assert found.startswith("tasks/battery.yaml: EX3: ")
    assert expected in found


def test_module_must_match_its_file(data):
    rewrite_yaml(battery(data), lambda tasks: tasks[0].update(module="events"))
    assert issues(data) == [
        "tasks/battery.yaml: EX1 v1: module is events but the file is battery.yaml"
    ]


def test_manifest_problems_are_caught(data):
    def damage(manifest):
        manifest.append(dict(manifest[0]))  # duplicate id
        manifest.append(
            {"id": "ex_escape", "kind": "document", "path": "../x.md", "status": "to_export"}
        )
        manifest.append(
            {"id": "ex_gone", "kind": "document", "path": "inputs/gone.md", "status": "exported"}
        )
        manifest.append(
            {"id": "ex_typo", "kind": "podcast", "path": "inputs/a.md", "status": "ready"}
        )

    rewrite_yaml(data.manifest_path, damage)
    assert issues(data) == [
        "inputs/MANIFEST.yaml: ex_bakery_orders: duplicate input id",
        "inputs/MANIFEST.yaml: ex_escape: path must be relative and inside inputs/",
        "inputs/MANIFEST.yaml: ex_gone: snapshot file inputs/gone.md is missing",
        "inputs/MANIFEST.yaml: ex_typo: kind: Input should be 'document', 'transcript', "
        "'thread' or 'dataset'",
    ]


def test_draft_files_for_later_phases_are_listed_and_never_fail(data):
    (data.tasks_dir / "replay.yaml").write_text("drafts: {shape: [not, a, task, list]}\n")
    (data.tasks_dir / "pushback.yaml").write_text("this is: [not even valid: yaml\n")
    data.framework_dir.mkdir()
    (data.framework_dir / "claims-register.yaml").write_text("claims: []\n")
    loaded = load_data(data)
    assert loaded.issues == []
    assert loaded.not_validated == [
        "tasks/pushback.yaml",
        "tasks/replay.yaml",
        "framework/claims-register.yaml",
    ]
    assert len(loaded.tasks) == 3


def test_missing_manifest_and_tasks_directory_are_reported(tmp_path):
    assert issues(DataRepo(tmp_path)) == [
        "inputs/MANIFEST.yaml: file not found",
        "tasks: directory not found",
    ]


def test_cli_prints_tasks_by_status_and_exits_zero_on_the_examples():
    result = CliRunner().invoke(app, ["validate"])
    assert result.exit_code == 0, result.output
    assert "FUZZY_EVAL_DATA is not set" in result.output
    for expected in ("EX1 v1", "EX2 v1", "EX3 v1", "3 tasks by status: 3 ready", "No issues."):
        assert expected in result.output
    assert "2 of 2 inputs are snapshotted" in result.output


def test_cli_exits_one_and_lists_issues_and_draft_files(monkeypatch, data):
    monkeypatch.setenv("FUZZY_EVAL_DATA", str(data.root))
    (data.tasks_dir / "events.yaml").write_text("draft: true\n")
    rewrite_yaml(battery(data), lambda tasks: tasks[0].update(status="needs_inputs"))
    rewrite_yaml(battery(data), lambda tasks: tasks[1]["inputs"].append("ex_missing"))
    result = CliRunner().invoke(app, ["validate"])
    assert result.exit_code == 1
    assert f"tasks/events.yaml: {NOT_BUILT}" in result.output
    assert "1 needs_inputs" in result.output
    assert "set `status: ready` to include in runs: EX1 v1" in result.output
    assert "issue: tasks/battery.yaml: EX2 v1: input ex_missing is not in the manifest" in (
        result.output
    )
    assert "validation found 1 issue" in result.output
