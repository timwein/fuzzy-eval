"""Loading and validating a data repo's manifest and task files (SPEC section 4)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from fuzzy_eval.config import ConfigError, load_yaml
from fuzzy_eval.io.data_repo import DataRepo
from fuzzy_eval.io.snapshots import InputCheck, check_input
from fuzzy_eval.schemas.inputs import InputEntry
from fuzzy_eval.schemas.tasks import BUILT_MODULES, Module, Task, TaskStatus

NOT_BUILT = "not validated: module not built yet"


@dataclass(frozen=True)
class Issue:
    where: str
    message: str

    def __str__(self) -> str:
        return f"{self.where}: {self.message}"


@dataclass
class Loaded:
    """A data repo's manifest and built-module tasks, with everything wrong with them."""

    repo: DataRepo
    #: Input checks keyed by input ID, in manifest order.
    inputs: dict[str, InputCheck] = field(default_factory=dict)
    #: Schema-valid tasks from built modules, in file order.
    tasks: list[Task] = field(default_factory=list)
    #: Files in draft shapes for later phases, listed but not read.
    not_validated: list[str] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)
    _duplicates: set[tuple[str, int]] = field(default_factory=set)

    def suite(self, module: str) -> list[Task]:
        return [task for task in self.tasks if task.module == module]

    def blockers(self, task: Task) -> list[str]:
        """Why this task cannot run now. An empty list means it can."""
        reasons = []
        if task.key in self._duplicates:
            reasons.append("another task has the same id and version")
        for input_id in task.inputs:
            check = self.inputs.get(input_id)
            if check is None:
                reasons.append(f"input {input_id} is not in the manifest")
            elif not check.usable:
                reasons.append(f"input {input_id}: {check.problem}")
        if task.status is not TaskStatus.READY:
            hint = ""
            if task.status is TaskStatus.NEEDS_INPUTS and not reasons:
                hint = " (its inputs are all ready: set `status: ready` to run it)"
            reasons.insert(0, f"status is {task.status.value}{hint}")
        return reasons


def _describe(exc: ValidationError) -> str:
    parts = []
    for error in exc.errors():
        location = ".".join(str(part) for part in error["loc"])
        message = error["msg"].removeprefix("Value error, ")
        parts.append(f"{location}: {message}" if location else message)
    return "; ".join(parts)


def _relative(repo: DataRepo, path: Path) -> str:
    return path.relative_to(repo.root).as_posix()


def _load_manifest(loaded: Loaded) -> None:
    repo = loaded.repo
    where = _relative(repo, repo.manifest_path)
    if not repo.manifest_path.is_file():
        loaded.issues.append(Issue(where, "file not found"))
        return
    try:
        raw = load_yaml(repo.manifest_path)
    except ConfigError as exc:
        loaded.issues.append(Issue(where, str(exc)))
        return
    if not isinstance(raw, list):
        loaded.issues.append(Issue(where, "expected a list of input entries"))
        return
    for index, item in enumerate(raw):
        label = item.get("id", f"entry {index + 1}") if isinstance(item, dict) else index + 1
        try:
            entry = InputEntry.model_validate(item)
        except ValidationError as exc:
            loaded.issues.append(Issue(f"{where}: {label}", _describe(exc)))
            continue
        if entry.id in loaded.inputs:
            loaded.issues.append(Issue(f"{where}: {entry.id}", "duplicate input id"))
            continue
        check = check_input(repo, entry)
        loaded.inputs[entry.id] = check
        if check.broken:
            loaded.issues.append(Issue(f"{where}: {entry.id}", check.problem or ""))


def _task_items(raw: Any) -> list[Any] | None:
    """A task file holds one task or a list of tasks."""
    if isinstance(raw, dict):
        return [raw]
    if isinstance(raw, list):
        return raw
    return None


def _load_task_file(loaded: Loaded, path: Path, module: Module) -> None:
    where = _relative(loaded.repo, path)
    try:
        items = _task_items(load_yaml(path))
    except ConfigError as exc:
        loaded.issues.append(Issue(where, str(exc)))
        return
    if items is None:
        loaded.issues.append(Issue(where, "expected a task or a list of tasks"))
        return
    seen = {task.key for task in loaded.tasks}
    for index, item in enumerate(items):
        label = item.get("id", f"task {index + 1}") if isinstance(item, dict) else index + 1
        try:
            task = Task.model_validate(item)
        except ValidationError as exc:
            loaded.issues.append(Issue(f"{where}: {label}", _describe(exc)))
            continue
        here = f"{where}: {task.label}"
        if task.module is not module:
            loaded.issues.append(
                Issue(here, f"module is {task.module.value} but the file is {path.name}")
            )
            continue
        if task.key in seen:
            loaded._duplicates.add(task.key)
            loaded.issues.append(Issue(here, "duplicate id and version"))
            continue
        seen.add(task.key)
        loaded.tasks.append(task)
        _check_task(loaded, task, here)


def _check_task(loaded: Loaded, task: Task, here: str) -> None:
    if len(set(task.inputs)) != len(task.inputs):
        loaded.issues.append(Issue(here, "an input is listed more than once"))
    for input_id in task.inputs:
        check = loaded.inputs.get(input_id)
        if check is None:
            loaded.issues.append(Issue(here, f"input {input_id} is not in the manifest"))
        elif task.status is TaskStatus.READY and not check.usable:
            loaded.issues.append(
                Issue(here, f"status is ready but input {input_id} is not: {check.problem}")
            )


def load_data(repo: DataRepo) -> Loaded:
    """Read the manifest and every built module's task file, collecting issues as it goes.

    One file per module: tasks/<module>.yaml. Files for modules that are not built yet,
    and everything under framework/, are listed without being read.
    """
    loaded = Loaded(repo)
    _load_manifest(loaded)
    if not repo.tasks_dir.is_dir():
        loaded.issues.append(Issue(_relative(repo, repo.tasks_dir), "directory not found"))
    else:
        built = {module.value: module for module in BUILT_MODULES}
        for path in sorted(repo.tasks_dir.glob("*.y*ml")):
            if path.stem in built:
                _load_task_file(loaded, path, built[path.stem])
            else:
                loaded.not_validated.append(_relative(repo, path))
    if repo.framework_dir.is_dir():
        loaded.not_validated += [
            _relative(repo, path) for path in sorted(repo.framework_dir.glob("*.y*ml"))
        ]
    return loaded
