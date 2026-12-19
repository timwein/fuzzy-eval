"""Choosing which outputs to compare, and which of the two is shown as A (SPEC 6.1)."""

from __future__ import annotations

import random
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field

from fuzzy_eval.config import ConfigError, ModelSpec
from fuzzy_eval.runner.context import sha256_text
from fuzzy_eval.schemas.grades import KeyItem
from fuzzy_eval.schemas.runs import Arm, ModelRef, RunRecord
from fuzzy_eval.schemas.tasks import GradingMethod, Task
from fuzzy_eval.validation import Loaded

#: The sample shown to the grader. Further samples are kept for variance checks.
GRADED_SAMPLE = 0


class GradingError(ConfigError):
    """A grading page could not be built, or a grades file could not be accepted."""


def check_grader(grader: str, *compared: ModelSpec | ModelRef) -> None:
    """Refuse a grader that is one of the models compared, named by ID or registry name.

    A model never grades a comparison it is part of. A person, or a model that is not in
    the comparison, may.
    """
    said = grader.strip().casefold()
    for model in compared:
        if said in (model.id.casefold(), model.name.casefold()):
            raise GradingError(
                f"the grader {grader.strip()!r} is one of the models being compared "
                f"({model.name} = {model.id}). A model does not grade its own outputs: "
                "grade as a person, or with a model that is not in the comparison."
            )


@dataclass(frozen=True)
class Pair:
    pair_id: str
    task: Task
    baseline: RunRecord
    candidate: RunRecord
    #: True when the candidate's output is shown as A.
    candidate_is_a: bool

    @property
    def a(self) -> RunRecord:
        return self.candidate if self.candidate_is_a else self.baseline

    @property
    def b(self) -> RunRecord:
        return self.baseline if self.candidate_is_a else self.candidate

    def key_item(self) -> KeyItem:
        return KeyItem(
            pair_id=self.pair_id,
            task_id=self.task.id,
            task_version=self.task.version,
            capability=self.task.capability.value,
            sample_index=GRADED_SAMPLE,
            a=self.a.model_id_requested,
            b=self.b.model_id_requested,
        )


@dataclass
class Selection:
    pairs: list[Pair] = field(default_factory=list)
    #: Side-by-side tasks that could not be paired, with the reason.
    left_out: list[tuple[str, str]] = field(default_factory=list)
    #: Tasks in the run that are graded some other way.
    other_methods: int = 0
    #: Things the grader should know that do not say which output is whose.
    warnings: list[str] = field(default_factory=list)


def orientations(count: int, seed: int) -> list[bool]:
    """For each pair in order, whether the candidate is shown as A. Reproducible from the seed."""
    rng = random.Random(seed)
    return [rng.random() < 0.5 for _ in range(count)]


def _usable(record: RunRecord | None) -> str | None:
    """Why this record cannot be shown, or None if it can."""
    if record is None:
        return "has no record"
    if record.error:
        return f"failed ({record.error})"
    if not (record.response_text or "").strip():
        return "returned no text"
    return None


def select_pairs(
    loaded: Loaded,
    records: Sequence[RunRecord],
    baseline: ModelSpec,
    candidate: ModelSpec,
    seed: int,
    only: Collection[str] | None = None,
) -> Selection:
    """Pair the baseline's and the candidate's first samples for each side-by-side task.

    A task is left out, and listed, unless both models produced an output for it from the
    same prompt and inputs, and that prompt is still the one in the task file.
    """
    if baseline.id == candidate.id:
        raise GradingError("--compare needs two different models")
    current = {task.key: task for task in loaded.tasks}
    by_task: dict[tuple[str, int], dict[str, RunRecord]] = {}
    for record in records:
        if record.arm is Arm.DEFAULT and record.sample_index == GRADED_SAMPLE:
            key = (record.task_id, record.task_version)
            by_task.setdefault(key, {})[record.model_id_requested] = record

    if only is not None:
        unknown = sorted(set(only) - {task_id for task_id, _ in by_task})
        if unknown:
            raise GradingError(
                f"--tasks names tasks that are not in this run: {', '.join(unknown)}"
            )

    selection = Selection()
    ready: list[tuple[Task, RunRecord, RunRecord]] = []
    for key, by_model in by_task.items():
        task_id, version = key
        if only is not None and task_id not in only:
            continue
        label = f"{task_id} v{version}"
        task = current.get(key)
        if task is None:
            selection.left_out.append((label, "this task version is not in the task files now"))
            continue
        if task.grading.method is not GradingMethod.SIDE_BY_SIDE:
            selection.other_methods += 1
            continue
        first, second = by_model.get(baseline.id), by_model.get(candidate.id)
        problems = [
            f"{model.id} {problem}"
            for model, problem in ((baseline, _usable(first)), (candidate, _usable(second)))
            if problem
        ]
        if problems:
            selection.left_out.append((label, "; ".join(problems)))
            continue
        assert first is not None and second is not None
        if first.prompt_sha256 != sha256_text(task.prompt):
            selection.left_out.append(
                (label, "the prompt has changed since the run; a changed task needs a new version")
            )
            continue
        like_for_like = ("prompt_sha256", "inputs_sha256", "system_prompt_id", "tools", "params")
        differing = [
            name for name in like_for_like if getattr(first, name) != getattr(second, name)
        ]
        if differing:
            selection.left_out.append(
                (label, f"the two calls differ in {', '.join(differing)}, so they do not compare")
            )
            continue
        ready.append((task, first, second))

    flips = orientations(len(ready), seed)
    width = max(2, len(str(len(ready))))
    for index, ((task, first, second), flip) in enumerate(zip(ready, flips, strict=True), start=1):
        pair = Pair(f"p{index:0{width}d}", task, first, second, candidate_is_a=flip)
        selection.pairs.append(pair)
        selection.warnings += _warnings(pair, (baseline, candidate))
    return selection


def _warnings(pair: Pair, models: Sequence[ModelSpec]) -> list[str]:
    """Notes for the grader. None of them says which output came from which model."""
    found = []
    stops = {pair.baseline.stop_reason, pair.candidate.stop_reason}
    if "max_tokens" in stops:
        found.append(f"{pair.pair_id}: an output was cut off at the token limit")
    if "refusal" in stops:
        found.append(f"{pair.pair_id}: an output is a refusal")
    names = {name.lower() for model in models for name in (model.id, model.name)}
    text = f"{pair.baseline.response_text}\n{pair.candidate.response_text}".lower()
    if any(name in text for name in names):
        found.append(
            f"{pair.pair_id}: an output contains the name of a compared model. If that gives "
            "away who wrote it, the item is not blind; rebuild with --tasks to leave it out"
        )
    return found
