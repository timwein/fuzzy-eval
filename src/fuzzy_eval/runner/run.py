"""The runner: which tasks can run, the plan of calls, and running it (SPEC section 5)."""

from __future__ import annotations

import datetime as dt
import json
import secrets
import subprocess
import time
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fuzzy_eval.config import REPO_ROOT, ConfigError, Defaults, ModelRegistry, ModelSpec
from fuzzy_eval.io.data_repo import DataPathError, DataRepo, inside_harness
from fuzzy_eval.io.results import frozen_prompts, run_dir, write_json
from fuzzy_eval.runner import context
from fuzzy_eval.runner.client import Client, ClientError
from fuzzy_eval.runner.cost import approximate_tokens, call_cost
from fuzzy_eval.schemas.runs import (
    Arm,
    CallRef,
    ModelRef,
    RunConfig,
    RunParams,
    RunRecord,
    RunSummary,
    SkippedTask,
    Usage,
)
from fuzzy_eval.schemas.tasks import BUILT_MODULES, GradingMethod, Privacy, Task, ToolSetting
from fuzzy_eval.validation import Loaded

#: Arms the phase 1 runner can produce. The others belong to modules that are not built yet.
BUILT_ARMS = (Arm.DEFAULT, Arm.TOOLS_ON, Arm.TOOLS_OFF)

#: A run gives up after this many failed calls in a row (a bad key, a rejected setting).
MAX_CONSECUTIVE_FAILURES = 3


class RunError(ConfigError):
    """A run could not be planned or started."""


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


def resolve_tools(arm: Arm, task: Task, override: ToolSetting | None) -> ToolSetting:
    """The tool setting for one call. It comes from the run and the arm, never from the model."""
    if arm is Arm.TOOLS_OFF:
        return ToolSetting.NONE
    if arm is Arm.TOOLS_ON:
        for candidate in (override, task.tools):
            if candidate is not None and candidate is not ToolSetting.NONE:
                return candidate
        return ToolSetting.SEARCH
    return task.tools if override is None else override


@dataclass(frozen=True)
class Request:
    payload: dict[str, Any]
    #: SHA-256 of the payload's canonical JSON.
    sha256: str
    prompt_sha256: str
    inputs_sha256: str
    #: Identifies the cacheable prefix: model, tools, system prompt and documents.
    cache_key: str


@dataclass(frozen=True)
class PlannedCall:
    task: Task
    model: ModelSpec
    arm: Arm
    tools: ToolSetting
    sample_index: int
    request: Request

    @property
    def ref(self) -> CallRef:
        return CallRef(
            task_id=self.task.id,
            task_version=self.task.version,
            model_id=self.model.id,
            arm=self.arm,
            sample_index=self.sample_index,
        )


@dataclass(frozen=True)
class _Draft:
    """A task on a model in an arm, before its request is built."""

    task: Task
    model: ModelSpec
    arm: Arm
    tools: ToolSetting
    samples: int
    system: str
    documents: context.Documents
    cache_key: str


@dataclass
class Plan:
    suite: str
    models: list[ModelSpec]
    arms: list[Arm]
    tools: ToolSetting | None
    n: int | None
    tasks: list[Task]
    skipped: list[SkippedTask]
    #: In sending order: task, then model, then arm, then sample.
    calls: list[PlannedCall]
    #: Earlier results that could not be read. A prompt they froze would go unnoticed, so a
    #: real run must not start while there are any.
    unreadable_results: list[str] = field(default_factory=list)


def plan_run(
    loaded: Loaded,
    *,
    suite: str,
    models: Sequence[ModelSpec],
    defaults: Defaults,
    arms: Sequence[Arm] = (Arm.DEFAULT,),
    tools: ToolSetting | None = None,
    n: int | None = None,
) -> Plan:
    """Work out every call a run would make, without making any."""
    if suite not in {module.value for module in BUILT_MODULES}:
        raise RunError(f"suite {suite!r} is not built yet; phase 1 runs: battery")
    if not models:
        raise RunError("no models given")
    if len({model.id for model in models}) != len(models):
        raise RunError("a model is listed more than once")
    for arm in arms:
        if arm not in BUILT_ARMS:
            raise RunError(f"arm {arm.value!r} belongs to a module that is not built yet")
    if len(set(arms)) != len(arms) or not arms:
        raise RunError("arms must be distinct and at least one must be given")
    if n is not None and n < 1:
        raise RunError("--n must be at least 1")

    runnable, skipped = select_tasks(loaded, suite)
    try:
        frozen, unreadable = frozen_prompts(loaded.repo.results_dir)
    except DataPathError:
        frozen, unreadable = {}, []  # the examples inside this repository keep no results
    tasks: list[Task] = []
    drafts: list[_Draft] = []
    for task in runnable:
        ran_with, ran_in = frozen.get(task.key, (None, None))
        if ran_with is not None and ran_with != context.sha256_text(task.prompt):
            # A prompt is frozen once it has run: outputs are only compared within a version.
            reason = (
                f"its prompt has changed since run {ran_in}, which ran this version; "
                f"give the changed task a new version (version: {task.version + 1}) "
                "or put the prompt back"
            )
            skipped.append(
                SkippedTask(task_id=task.id, task_version=task.version, reasons=[reason])
            )
            continue
        try:
            docs = context.documents(loaded, task)
        except context.ContextError as exc:
            skipped.append(
                SkippedTask(task_id=task.id, task_version=task.version, reasons=[str(exc)])
            )
            continue
        tasks.append(task)
        system = context.system_prompt(defaults.system_prompt_id, task.as_of)
        by_method = (
            defaults.samples.side_by_side
            if task.grading.method is GradingMethod.SIDE_BY_SIDE
            else defaults.samples.automated
        )
        for model in models:
            for arm in arms:
                setting = resolve_tools(arm, task, tools)
                # The cache is per model and covers the tools, the system prompt and the
                # documents, in that order.
                prefix = [model.id, defaults.tools[setting.value], system, docs.text]
                cache_key = context.sha256_text(json.dumps(prefix, sort_keys=True))
                drafts.append(
                    _Draft(task, model, arm, setting, n or by_method, system, docs, cache_key)
                )

    # Mark the documents for caching only where a later call will reuse them. A cache write
    # costs more than plain input, so caching a prefix that is used once would waste money.
    uses: Counter[str] = Counter()
    for draft in drafts:
        uses[draft.cache_key] += draft.samples
    calls: list[PlannedCall] = []
    for draft in drafts:
        payload = context.build_request(
            model_id=draft.model.id,
            system=draft.system,
            documents_text=draft.documents.text,
            prompt=draft.task.prompt,
            tools=defaults.tools[draft.tools.value],
            max_tokens=defaults.max_tokens,
            effort=defaults.effort,
            cache=uses[draft.cache_key] > 1,
        )
        request = Request(
            payload=payload,
            sha256=context.request_sha256(payload),
            prompt_sha256=context.sha256_text(draft.task.prompt),
            inputs_sha256=draft.documents.sha256,
            cache_key=draft.cache_key,
        )
        calls += [
            PlannedCall(draft.task, draft.model, draft.arm, draft.tools, sample, request)
            for sample in range(draft.samples)
        ]
    return Plan(suite, list(models), list(arms), tools, n, tasks, skipped, calls, unreadable)


def harness_git_sha() -> str:
    """The commit this harness is running from, marked when the working tree has changes."""
    try:
        sha = subprocess.run(
            ["git", "-C", str(REPO_ROOT), "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        dirty = subprocess.run(
            ["git", "-C", str(REPO_ROOT), "status", "--porcelain"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"
    return f"{sha}-dirty" if dirty else sha


def now_utc() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def new_run_id() -> str:
    return f"{now_utc():%Y%m%d-%H%M%S}-{secrets.token_hex(2)}"


def execute(
    plan: Plan,
    client: Client,
    repo: DataRepo,
    defaults: Defaults,
    registry: ModelRegistry,
    *,
    results_dir: Path | None = None,
    mock: bool = False,
    estimated_usd: float | None = None,
    worst_case_usd: float | None = None,
    progress: Callable[[int, int, RunRecord], None] | None = None,
) -> RunSummary:
    """Make the plan's calls in order, writing one record per call and run.json alongside.

    A failed call still writes a record, with `error` set, and counts toward spend at the
    estimated input tokens of its request. The run stops once spend reaches the cap; calls
    that were never sent are listed in run.json, so there is no silent gap.
    """
    results_dir = results_dir or repo.results_dir
    if inside_harness(results_dir):
        raise RunError("Results never live in this repository")
    private = [task.label for task in plan.tasks if task.privacy is Privacy.PRIVATE]
    if private and results_dir.resolve() != repo.results_dir.resolve():
        raise RunError(
            "outputs of private tasks can only be written under the data repo's results/ "
            f"(private tasks in this run: {', '.join(private)})"
        )

    while True:  # two runs started in the same second must not share a directory
        run_id = new_run_id()
        directory = run_dir(results_dir, run_id)
        try:
            directory.mkdir(parents=True)
            break
        except FileExistsError:
            continue
    (directory / "requests").mkdir()
    git_sha = harness_git_sha()
    summary = RunSummary(
        run_id=run_id,
        created_at=now_utc(),
        harness_git_sha=git_sha,
        config=RunConfig(
            suite=plan.suite,
            models=[ModelRef(name=model.name, id=model.id) for model in plan.models],
            arms=plan.arms,
            tools=plan.tools,
            n=plan.n,
            system_prompt_id=defaults.system_prompt_id,
            max_tokens=defaults.max_tokens,
            effort=defaults.effort,
            max_run_usd=defaults.max_run_usd,
            estimated_usd=estimated_usd,
            worst_case_usd=worst_case_usd,
            mock=mock,
        ),
        tasks=[task.label for task in plan.tasks],
        skipped=plan.skipped,
    )
    totals = summary.totals
    totals.calls_planned = len(plan.calls)
    write_json(directory / "run.json", summary)

    params = RunParams(
        max_tokens=defaults.max_tokens,
        effort_or_thinking={"thinking": "adaptive", "effort": defaults.effort},
    )
    failures_in_a_row = 0
    sent = 0
    try:
        with (directory / "records.jsonl").open("a", encoding="utf-8") as records:
            for call in plan.calls:
                if totals.cost_usd >= defaults.max_run_usd:
                    summary.status = "stopped_at_cap"
                    summary.note = f"spend reached the cap of ${defaults.max_run_usd:g}"
                    break
                if failures_in_a_row >= MAX_CONSECUTIVE_FAILURES:
                    summary.status = "aborted"
                    summary.note = f"{failures_in_a_row} calls failed in a row"
                    break
                request_path = directory / "requests" / f"{call.request.sha256}.json"
                if not request_path.exists():
                    request_path.write_text(
                        json.dumps(call.request.payload, indent=2, ensure_ascii=False) + "\n",
                        encoding="utf-8",
                    )
                record = _send(call, client, registry, run_id, git_sha, params, defaults)
                sent += 1
                records.write(record.model_dump_json() + "\n")
                records.flush()

                failures_in_a_row = failures_in_a_row + 1 if record.error else 0
                totals.calls_made += 1
                totals.errors += 1 if record.error else 0
                returned = record.model_id_returned
                totals.model_id_mismatches += 1 if returned not in (None, call.model.id) else 0
                totals.usage = totals.usage + record.usage
                totals.cost_usd += record.cost_usd
                if progress is not None:
                    progress(sent, len(plan.calls), record)
            else:
                summary.status = "completed"
    finally:
        if summary.status == "running":
            summary.status = "interrupted"
        summary.not_run = [call.ref for call in plan.calls[sent:]]
        summary.finished_at = now_utc()
        write_json(directory / "run.json", summary)
    return summary


def _send(
    call: PlannedCall,
    client: Client,
    registry: ModelRegistry,
    run_id: str,
    git_sha: str,
    params: RunParams,
    defaults: Defaults,
) -> RunRecord:
    created_at = now_utc()
    started = time.monotonic()
    response = None
    error = None
    estimated = False
    try:
        response = client.send(call.request.payload)
        usage = response.usage
    except ClientError as exc:
        error = str(exc)
        # The request that failed reports no usage, yet it may be billed: a stream that drops
        # part-way is. Count its input at the offline estimate, so the cost cap does not run
        # low. Output written before the failure is not known and is not counted.
        usage = [*exc.usage, Usage(input=approximate_tokens(call.request.payload))]
        estimated = True
    latency = time.monotonic() - started
    return RunRecord(
        run_id=run_id,
        created_at=created_at,
        harness_git_sha=git_sha,
        task_id=call.task.id,
        task_version=call.task.version,
        module=call.task.module.value,
        capability=call.task.capability.value,
        arm=call.arm,
        model_id_requested=call.model.id,
        model_id_returned=response.model if response else None,
        params=params,
        tools=call.tools,
        system_prompt_id=defaults.system_prompt_id,
        prompt_sha256=call.request.prompt_sha256,
        inputs_sha256=call.request.inputs_sha256,
        sample_index=call.sample_index,
        messages_sent_sha256=call.request.sha256,
        response_text=response.text if response else None,
        tool_calls=response.tool_calls if response else [],
        stop_reason=response.stop_reason if response else None,
        usage=sum(usage, Usage()),
        usage_estimated=estimated,
        # Each API request is priced on its own, then the amounts are added.
        cost_usd=sum(call_cost(call.model, part, registry) for part in usage),
        latency_s=round(latency, 3),
        error=error,
    )
