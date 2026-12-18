"""The runner: which tasks can run, and running them (SPEC section 5)."""

from __future__ import annotations

from fuzzy_eval.schemas.runs import SkippedTask
from fuzzy_eval.schemas.tasks import Task
from fuzzy_eval.validation import Loaded


def select_tasks(loaded: Loaded, suite: str) -> tuple[list[Task], list[SkippedTask]]:
    """Split a suite into the tasks that can run now and the ones that cannot, with reasons.

    A task runs only if its status is ready and every input is snapshotted with a matching
    hash. Nothing else is ever sent to a model.
    """
    runnable: list[Task] = []
    skipped: list[SkippedTask] = []
    for task in loaded.suite(suite):
        reasons = loaded.blockers(task)
        if reasons:
            skipped.append(SkippedTask(task_id=task.id, task_version=task.version, reasons=reasons))
        else:
            runnable.append(task)
    return runnable, skipped
