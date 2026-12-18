"""fe snapshot add, and the runner's refusal of tasks whose inputs are not frozen and ready."""

from __future__ import annotations

import datetime as dt
import hashlib
from pathlib import Path

import pytest
from typer.testing import CliRunner

from conftest import rewrite_yaml
from fuzzy_eval.cli import app
from fuzzy_eval.config import load_yaml
from fuzzy_eval.io.data_repo import DataRepo
from fuzzy_eval.io.snapshots import SnapshotError, add_snapshot
from fuzzy_eval.runner.run import select_tasks
from fuzzy_eval.validation import load_data

CONTENT = b"Synthetic minutes of a meeting that never happened.\n"
FLOW_ENTRY = (
    '- {id: ex_minutes, kind: transcript, source: "synthetic: example", '
    "path: inputs/ex-minutes.md, status: to_export}"
)
NEW_ENTRIES = f"""\
# A comment the owner wrote, which must survive.
{FLOW_ENTRY}
- id: ex_later
  kind: document
  path: inputs/ex-later.md
  status: to_export   # still to do
"""


@pytest.fixture
def repo(data: DataRepo) -> DataRepo:
    """The examples plus one input that is not exported yet and one task that needs it."""
    with data.manifest_path.open("a") as handle:
        handle.write(NEW_ENTRIES)

    def add_task(tasks):
        tasks.append({**tasks[0], "id": "EX4", "inputs": ["ex_minutes"]})

    rewrite_yaml(data.tasks_dir / "battery.yaml", add_task)
    return data


@pytest.fixture
def export(tmp_path: Path) -> Path:
    path = tmp_path / "exported-minutes.md"
    path.write_bytes(CONTENT)
    return path


def runnable(repo: DataRepo) -> list[str]:
    tasks, _ = select_tasks(load_data(repo), "battery")
    return [task.id for task in tasks]


def skip_reasons(repo: DataRepo, task_id: str) -> list[str]:
    _, skipped = select_tasks(load_data(repo), "battery")
    return next(item.reasons for item in skipped if item.task_id == task_id)


def test_add_then_change_one_byte_and_the_runner_refuses_the_task(repo, export):
    # Before the snapshot exists, the dependent task is skipped and the list says why.
    assert runnable(repo) == ["EX1", "EX2", "EX3"]
    assert skip_reasons(repo, "EX4") == ["input ex_minutes: not exported yet (status: to_export)"]

    result = add_snapshot(repo, "ex_minutes", export, today=dt.date(2026, 12, 18))
    assert result.changed
    assert result.sha256 == hashlib.sha256(CONTENT).hexdigest()
    assert runnable(repo) == ["EX1", "EX2", "EX3", "EX4"]
    assert load_data(repo).issues == []

    snapshot = repo.inputs_dir / "ex-minutes.md"
    changed = bytearray(snapshot.read_bytes())
    changed[0] ^= 0x01  # one bit of one byte
    snapshot.write_bytes(bytes(changed))

    assert runnable(repo) == ["EX1", "EX2", "EX3"]
    assert skip_reasons(repo, "EX4") == [
        "input ex_minutes: hash mismatch: the snapshot file no longer matches its sha256"
    ]
    assert any("ex_minutes: hash mismatch" in str(issue) for issue in load_data(repo).issues)


def test_add_copies_the_file_and_fills_in_the_manifest_entry(repo, export):
    add_snapshot(repo, "ex_minutes", export, today=dt.date(2026, 12, 18))
    assert (repo.inputs_dir / "ex-minutes.md").read_bytes() == CONTENT
    entry = next(e for e in load_yaml(repo.manifest_path) if e["id"] == "ex_minutes")
    assert entry == {
        "id": "ex_minutes",
        "kind": "transcript",
        "source": "synthetic: example",
        "path": "inputs/ex-minutes.md",
        "snapshot_date": dt.date(2026, 12, 18),
        "sha256": hashlib.sha256(CONTENT).hexdigest(),
        "status": "ready",
    }


def test_add_leaves_the_rest_of_the_manifest_exactly_as_it_was(repo, export):
    before = repo.manifest_path.read_text().splitlines()
    add_snapshot(repo, "ex_minutes", export, today=dt.date(2026, 12, 18))
    after = repo.manifest_path.read_text().splitlines()
    assert len(after) == len(before)
    different = [(old, new) for old, new in zip(before, after, strict=True) if old != new]
    assert len(different) == 1
    old, new = different[0]
    assert old.startswith("- {id: ex_minutes,") and new.startswith("- {id: ex_minutes,")
    assert 'source: "synthetic: example"' in new  # quoting kept
    assert "# A comment the owner wrote, which must survive." in after
    assert "  status: to_export   # still to do" in after


def test_existing_snapshot_date_is_kept(repo, export):
    def date_it(manifest):
        manifest[-1].update(snapshot_date=dt.date(2026, 11, 30))

    rewrite_yaml(repo.manifest_path, date_it)
    export_later = export.with_name("later.md")
    export_later.write_bytes(b"later\n")
    add_snapshot(repo, "ex_later", export_later, today=dt.date(2026, 12, 18))
    entry = next(e for e in load_yaml(repo.manifest_path) if e["id"] == "ex_later")
    assert entry["snapshot_date"] == dt.date(2026, 11, 30)
    assert entry["status"] == "ready"


def test_adding_the_same_content_again_changes_nothing(repo, export):
    add_snapshot(repo, "ex_minutes", export)
    before = repo.manifest_path.read_bytes()
    again = add_snapshot(repo, "ex_minutes", export)
    assert not again.changed
    assert repo.manifest_path.read_bytes() == before


def test_a_ready_input_cannot_be_given_different_content(repo, export):
    add_snapshot(repo, "ex_minutes", export)
    export.write_bytes(CONTENT + b"edited\n")
    with pytest.raises(SnapshotError, match="Inputs are frozen"):
        add_snapshot(repo, "ex_minutes", export)
    assert (repo.inputs_dir / "ex-minutes.md").read_bytes() == CONTENT


def test_a_file_already_in_place_is_hashed_where_it_is(repo):
    in_place = repo.inputs_dir / "ex-minutes.md"
    in_place.write_bytes(CONTENT)
    rewrite_yaml(repo.manifest_path, lambda manifest: manifest[2].update(status="exported"))
    result = add_snapshot(repo, "ex_minutes", in_place)
    assert result.changed and result.sha256 == hashlib.sha256(CONTENT).hexdigest()
    assert runnable(repo) == ["EX1", "EX2", "EX3", "EX4"]


def test_an_existing_different_file_is_never_overwritten(repo, export):
    in_place = repo.inputs_dir / "ex-minutes.md"
    in_place.write_bytes(b"something else\n")
    with pytest.raises(SnapshotError, match="already exists with different content"):
        add_snapshot(repo, "ex_minutes", export)
    assert in_place.read_bytes() == b"something else\n"


def test_unknown_input_and_missing_file_are_clear_errors(repo, export, tmp_path):
    with pytest.raises(SnapshotError, match="input ex_nope is not in inputs/MANIFEST.yaml"):
        add_snapshot(repo, "ex_nope", export)
    with pytest.raises(SnapshotError, match="is not a file"):
        add_snapshot(repo, "ex_minutes", tmp_path / "absent.md")


def test_skip_list_names_every_reason(repo):
    def more(tasks):
        tasks.append(
            {
                **tasks[0],
                "id": "EX5",
                "inputs": ["ex_minutes", "ex_later", "ex_bakery_memo"],
                "status": "needs_inputs",
            }
        )
        tasks.append({**tasks[0], "id": "EX6", "status": "retired"})

    rewrite_yaml(repo.tasks_dir / "battery.yaml", more)
    assert skip_reasons(repo, "EX5") == [
        "status is needs_inputs",
        "input ex_minutes: not exported yet (status: to_export)",
        "input ex_later: not exported yet (status: to_export)",
    ]
    assert skip_reasons(repo, "EX6") == ["status is retired"]


def test_cli_adds_a_snapshot_and_says_what_it_unblocked(monkeypatch, repo, export):
    monkeypatch.setenv("FUZZY_EVAL_DATA", str(repo.root))
    rewrite_yaml(
        repo.tasks_dir / "battery.yaml",
        lambda tasks: tasks.append(
            {**tasks[0], "id": "EX7", "inputs": ["ex_minutes"], "status": "needs_inputs"}
        ),
    )
    result = CliRunner().invoke(app, ["snapshot", "add", "ex_minutes", str(export)])
    assert result.exit_code == 0, result.output
    assert f"sha256 {hashlib.sha256(CONTENT).hexdigest()}" in result.output
    assert "Can run now: EX4 v1" in result.output
    assert "set `status: ready` to include in runs: EX7 v1" in result.output

    again = CliRunner().invoke(app, ["snapshot", "add", "ex_minutes", str(export)])
    assert again.exit_code == 0 and "nothing changed" in again.output
    unknown = CliRunner().invoke(app, ["snapshot", "add", "ex_nope", str(export)])
    assert unknown.exit_code == 1 and "not in inputs/MANIFEST.yaml" in unknown.output


def test_cli_will_not_write_snapshots_into_the_examples(export):
    result = CliRunner().invoke(app, ["snapshot", "add", "ex_bakery_memo", str(export)])
    assert result.exit_code == 1
    assert "FUZZY_EVAL_DATA" in result.output
