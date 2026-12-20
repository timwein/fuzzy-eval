"""Command-line entry point: `fe`."""

from __future__ import annotations

import datetime as dt
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Annotated, Literal

import typer
from rich import box
from rich.console import Console
from rich.table import Table

from fuzzy_eval import __version__, privacy
from fuzzy_eval import forecasts as forecast_record
from fuzzy_eval.config import (
    API_KEY_ENV,
    DATA_ENV,
    EXAMPLES_DIR,
    REPO_ROOT,
    ConfigError,
    Defaults,
    ModelRegistry,
    load_defaults,
    load_models,
)
from fuzzy_eval.grading.ingest import Winner, ingest
from fuzzy_eval.grading.page import build_grading
from fuzzy_eval.io.data_repo import DataPathError, DataRepo, data_dir_from_env, open_data_repo
from fuzzy_eval.io.results import find_run, run_dir
from fuzzy_eval.io.snapshots import add_snapshot
from fuzzy_eval.report.build import (
    ALL,
    Row,
    build_report,
    collect_graded,
    interval_text,
    number,
    percent,
    side_by_side_rows,
    write_report,
)
from fuzzy_eval.runner.client import AnthropicClient, Client, ClientError
from fuzzy_eval.runner.cost import Estimate, approximate_tokens, estimate
from fuzzy_eval.runner.mock import MockClient
from fuzzy_eval.runner.run import Plan, execute, plan_run
from fuzzy_eval.schemas.forecasts import Forecast
from fuzzy_eval.schemas.runs import Arm, RunRecord
from fuzzy_eval.schemas.tasks import TaskStatus, ToolSetting
from fuzzy_eval.scoring.brier import MIN_REPORTABLE
from fuzzy_eval.validation import NOT_BUILT, Loaded, load_data

app = typer.Typer(name="fe", no_args_is_help=True, add_completion=False)
MARK_READY = "Inputs complete; set `status: ready` to include in runs"

snapshot_app = typer.Typer(no_args_is_help=True, help="Manage frozen input snapshots.")
cost_app = typer.Typer(no_args_is_help=True, help="Price a run before making it.")
grade_app = typer.Typer(no_args_is_help=True, help="Blind side-by-side grading.")
forecast_app = typer.Typer(no_args_is_help=True, help="The forecast record.")
app.add_typer(snapshot_app, name="snapshot")
app.add_typer(cost_app, name="cost")
app.add_typer(grade_app, name="grade")
app.add_typer(forecast_app, name="forecast")

SuiteOption = Annotated[str, typer.Option("--suite", help="The module whose tasks to run.")]
ModelsOption = Annotated[
    str, typer.Option("--models", help="Comma-separated names from config/models.yaml.")
]
ToolsOption = Annotated[
    ToolSetting | None,
    typer.Option("--tools", help="Tool setting for every call. Default: each task's own."),
]
ArmsOption = Annotated[
    str, typer.Option("--arms", help="Comma-separated arms: default, tools_on, tools_off.")
]
SamplesOption = Annotated[
    int | None,
    typer.Option("--n", min=1, help="Samples per task per model. Default: by grading method."),
]


def fail(message: str, code: int = 1) -> typer.Exit:
    typer.secho(f"error: {message}", fg=typer.colors.RED, err=True)
    return typer.Exit(code)


def pre_push_input() -> str:
    """What git gives a pre-push hook on standard input: a line for each branch or tag."""
    if sys.stdin.isatty():
        # Typed by hand, the command would wait for lines that never come.
        raise fail(
            "--push reads what git gives a pre-push hook on standard input; it is run by that hook",
            code=2,
        )
    # A name git allows need not be text in any encoding.
    return sys.stdin.buffer.read().decode("utf-8", errors="replace")


def shown(text: str) -> str:
    """Text as it can be printed. A file name need not be text in any encoding either."""
    return text.encode("utf-8", errors="backslashreplace").decode("utf-8")


def count(number: int, noun: str) -> str:
    """'1 pair', '3 pairs'."""
    return f"{number} {noun}" if number == 1 else f"{number} {noun}s"


def console() -> Console:
    # Built per call so output follows the current stdout. Task text is never markup.
    return Console(highlight=False, markup=False)


def open_repo() -> DataRepo:
    try:
        return open_data_repo()
    except DataPathError as exc:
        raise fail(str(exc)) from exc


def describe(repo: DataRepo) -> str:
    if repo.root == EXAMPLES_DIR:
        return f"examples/ ({DATA_ENV} is not set, so only the synthetic examples are available)"
    return str(repo.root)


def writable_repo() -> DataRepo:
    """The data repo, for commands that write to it. The in-repo examples are read-only."""
    repo = open_repo()
    try:
        _ = repo.results_dir
    except DataPathError as exc:
        raise fail(str(exc)) from exc
    return repo


def print_issues(loaded: Loaded, err: bool = False) -> None:
    for issue in loaded.issues:
        typer.secho(f"issue: {issue}", fg=typer.colors.RED, err=err)


@app.callback()
def main() -> None:
    """Run, grade and score hard-to-grade model evaluations."""


@app.command()
def version() -> None:
    """Print the harness version."""
    typer.echo(__version__)


@app.command("privacy-check")
def privacy_check(
    staged: Annotated[
        bool,
        typer.Option("--staged", help="Check staged changes only, as the pre-commit hook does."),
    ] = False,
    message: Annotated[
        Path | None,
        typer.Option(
            "--message",
            help="Check a commit message file instead of the files, as the commit-msg hook does.",
        ),
    ] = None,
    push: Annotated[
        str | None,
        typer.Option(
            "--push",
            metavar="ADDRESS",
            help="Check every commit a push to this address would send, as the pre-push hook "
            "does. The address is the one git gives that hook, and what git gives it on "
            "standard input is read from there.",
        ),
    ] = None,
    require_data: Annotated[
        bool,
        typer.Option(
            "--require-data",
            help=f"Fail when {DATA_ENV} is not set, instead of checking paths only. "
            "The hooks ask for this.",
        ),
    ] = False,
    install_hook: Annotated[
        bool,
        typer.Option(
            "--install-hook",
            help="Install the check as the pre-commit, commit-msg and pre-push hooks.",
        ),
    ] = False,
) -> None:
    """Fail if this repo, a commit message or a push holds private paths, IDs or terms."""
    if sum((staged, message is not None, push is not None)) > 1:
        raise fail(
            "--staged, --message and --push check different things; give one of them", code=2
        )
    try:
        if install_hook:
            for hook in privacy.install_hooks(REPO_ROOT):
                typer.echo(f"Installed {hook.name} hook: {hook}")
            return
        try:
            data_dir = data_dir_from_env()
        except DataPathError as exc:
            raise fail(str(exc)) from exc
        if data_dir is None and require_data:
            raise fail(
                f"{DATA_ENV} is not set here, so private names and IDs could not be looked "
                "for. Nothing was checked. Set it in the environment that runs git (an editor "
                "or a git app has its own), then try again.",
                code=2,
            )
        terms = privacy.PrivateTerms.load(data_dir)
        advice: list[str] = []
        if message is not None:
            try:
                text = message.read_text(encoding="utf-8", errors="replace")
            except OSError as exc:
                raise fail(f"cannot read the commit message at {message}: {exc}", code=2) from exc
            findings = privacy.scan_message(text, terms)
            git_wrote = privacy.lines_git_wrote(text)
            if any(finding.line in git_wrote for finding in findings):
                advice.append(privacy.GIT_WROTE_ADVICE)
            scope = "the commit message"
        elif push is not None:
            sent = privacy.check_push(REPO_ROOT, terms, push, pre_push_input())
            findings = sent.findings
            if findings:
                advice.append(privacy.PUSH_ADVICE)
                if sent.not_fetched:
                    advice.append(privacy.NOT_FETCHED_ADVICE)
            scope = f"{count(sent.commits, 'commit')} to push"
        else:
            findings, checked = privacy.check_repo(REPO_ROOT, terms, staged=staged)
            scope = count(checked, "staged file" if staged else "file")
    except ConfigError as exc:
        raise fail(str(exc), code=2) from exc

    for finding in findings:
        typer.echo(shown(str(finding)))
    for note in advice:
        typer.echo(f"note: {note}")
    if data_dir is None:
        typer.echo(f"note: {DATA_ENV} is not set, so no denylist or private IDs were checked")
    if findings:
        typer.secho(
            f"privacy-check FAILED: {count(len(findings), 'finding')} in {scope}",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(1)
    typer.echo(f"privacy-check passed: {scope}, no findings")


@app.command()
def validate() -> None:
    """Check the manifest, the task files and the snapshot hashes."""
    repo = open_repo()
    loaded = load_data(repo)
    out = console()
    out.print(f"Data: {describe(repo)}")

    order = [status.value for status in TaskStatus]
    table = Table(box=box.SIMPLE_HEAD)
    for column in ("Task", "Capability", "Method", "Status", "Inputs ready", "Can run"):
        table.add_column(column)
    markable = []
    for task in sorted(loaded.tasks, key=lambda t: (order.index(t.status.value), t.key)):
        blockers = loaded.blockers(task)
        ready = sum(1 for i in task.inputs if i in loaded.inputs and loaded.inputs[i].usable)
        if task.status is TaskStatus.NEEDS_INPUTS and len(blockers) == 1:
            markable.append(task.label)
        table.add_row(
            task.label,
            task.capability.value,
            task.grading.method.value,
            task.status.value,
            f"{ready}/{len(task.inputs)}",
            "no" if blockers else "yes",
        )
    out.print(table)

    counts = Counter(task.status.value for task in loaded.tasks)
    by_status = ", ".join(f"{counts[status]} {status}" for status in order if counts[status])
    out.print(f"{len(loaded.tasks)} tasks by status: {by_status or 'none'}")
    usable = sum(1 for check in loaded.inputs.values() if check.usable)
    out.print(f"{usable} of {len(loaded.inputs)} inputs are snapshotted with a matching hash")
    if markable:
        out.print(f"{MARK_READY}: " + ", ".join(markable))
    for path in loaded.not_validated:
        out.print(f"{path}: {NOT_BUILT}")
    if loaded.issues:
        print_issues(loaded)
        raise fail(f"validation found {count(len(loaded.issues), 'issue')}")
    out.print("No issues.")


@snapshot_app.command("add")
def snapshot_add(
    input_id: Annotated[str, typer.Argument(help="The input's ID in inputs/MANIFEST.yaml.")],
    file: Annotated[Path, typer.Argument(help="The exported file to freeze.")],
) -> None:
    """Copy a file into the data repo's inputs/, record its SHA-256 and mark it ready."""
    repo = writable_repo()
    try:
        result = add_snapshot(repo, input_id, file)
    except ConfigError as exc:
        raise fail(str(exc)) from exc
    if not result.changed:
        typer.echo(f"{input_id} is already ready with this content; nothing changed")
        return
    typer.echo(f"{input_id}: copied to {result.path}, status ready")
    typer.echo(f"sha256 {result.sha256}")

    loaded = load_data(repo)
    users = [task for task in loaded.tasks if input_id in task.inputs]
    runnable = [task.label for task in users if not loaded.blockers(task)]
    markable = [
        task.label
        for task in users
        if task.status is TaskStatus.NEEDS_INPUTS and len(loaded.blockers(task)) == 1
    ]
    waiting = len(users) - len(runnable) - len(markable)
    if runnable:
        typer.echo("Can run now: " + ", ".join(runnable))
    if markable:
        typer.echo(f"{MARK_READY}: " + ", ".join(markable))
    if waiting:
        others = count(waiting, "other task")
        typer.echo(f"{others} using this input still cannot run; `fe validate` says why")


def make_plan(
    repo: DataRepo, suite: str, models: str, tools: ToolSetting | None, arms: str, n: int | None
) -> tuple[Plan, Defaults, ModelRegistry]:
    """Load the data repo and plan a run, reporting anything that is wrong on the way."""
    try:
        registry = load_models()
        defaults = load_defaults()
        specs = [registry.resolve(name.strip()) for name in models.split(",") if name.strip()]
        try:
            arm_list = [Arm(name.strip()) for name in arms.split(",") if name.strip()]
        except ValueError as exc:
            raise ConfigError(f"unknown arm: {exc}") from exc
        loaded = load_data(repo)
        print_issues(loaded, err=True)
        plan = plan_run(
            loaded, suite=suite, models=specs, defaults=defaults, arms=arm_list, tools=tools, n=n
        )
    except ConfigError as exc:
        raise fail(str(exc)) from exc
    if plan.skipped:
        typer.echo(f"Skipped {count(len(plan.skipped), 'task')} that cannot run yet:", err=True)
        for item in plan.skipped:
            reasons = "; ".join(item.reasons)
            typer.echo(f"  {item.task_id} v{item.task_version}: {reasons}", err=True)
    if plan.unreadable_results:
        typer.echo(
            "Some earlier results could not be read, so a prompt they froze may go unnoticed:",
            err=True,
        )
        for problem in plan.unreadable_results:
            typer.echo(f"  {problem}", err=True)
    return plan, defaults, registry


def price(
    plan: Plan, defaults: Defaults, registry: ModelRegistry, client: Client | None
) -> Estimate:
    """Estimate the plan's cost: exact input counts from the API if a client is given."""
    try:
        if client is None:
            return estimate(plan.calls, approximate_tokens, defaults, registry, exact=False)
        return estimate(plan.calls, client.count_tokens, defaults, registry, exact=True)
    except (ConfigError, ClientError) as exc:
        raise fail(f"could not count tokens: {exc}") from exc


#: What to do about a plan whose worst case is over the cap.
OVER_CAP_ADVICE = "Run fewer tasks, models or samples, or raise the cap in config/defaults.yaml."


def print_estimate(plan: Plan, result: Estimate, defaults: Defaults) -> None:
    out = console()
    models = "Models: " + ", ".join(f"{model.name} = {model.id}" for model in plan.models)
    if not plan.calls:
        out.print(models)
        out.print(
            f"0 tasks, 0 calls. Expected $0.00: no task in this suite is ready to run, so "
            f"there is nothing to price yet. Cap ${defaults.max_run_usd:,.2f} (max_run_usd)."
        )
        return
    table = Table(box=box.SIMPLE_HEAD)
    table.add_column("Model")
    for column in ("Calls", "Input", "Cache write", "Cache read", "Output", "Expected", "Worst"):
        table.add_column(column, justify="right")
    for row in result.rows:
        table.add_row(
            row.model.name,
            str(row.calls),
            f"{row.usage.input:,}",
            f"{row.usage.cache_write:,}",
            f"{row.usage.cache_read:,}",
            f"{row.usage.output:,}",
            f"${row.cost_usd:,.2f}",
            f"${row.worst_case_usd:,.2f}",
        )
    out.print(table)
    out.print(models)
    out.print(
        f"{len(plan.tasks)} tasks, {result.calls} calls. Expected ${result.cost_usd:,.2f}; "
        f"worst case ${result.worst_case_usd:,.2f}; cap ${defaults.max_run_usd:,.2f} "
        "(max_run_usd)."
    )
    counting = (
        "counted by the API"
        if result.exact
        else "approximated at three characters per token, which runs low for tables and "
        "numbers; exact counts come from the API"
    )
    out.print(
        f"Token columns are totals. Input tokens are {counting}. Expected assumes "
        f"{result.expected_output_tokens:,} output tokens per call, thinking included; worst "
        f"case assumes every call uses all {result.max_tokens:,}. Effort: {defaults.effort}."
    )
    if any("tools" in call.request.payload for call in plan.calls):
        out.print(
            "Tool calls are priced at their search limit; the tokens of search results are "
            "not known in advance and are not included."
        )


@cost_app.command("estimate")
def cost_estimate(
    models: ModelsOption,
    suite: SuiteOption = "battery",
    tools: ToolsOption = None,
    arms: ArmsOption = "default",
    n: SamplesOption = None,
    offline: Annotated[
        bool, typer.Option("--offline", help="Approximate token counts; send nothing.")
    ] = False,
) -> None:
    """Price a planned run from token counts of the inputs plus the expected output."""
    repo = open_repo()
    plan, defaults, registry = make_plan(repo, suite, models, tools, arms, n)
    typer.echo(f"Data: {describe(repo)}")
    client: Client | None = None
    if plan.calls and not offline:
        try:
            client = AnthropicClient(defaults.max_retries, defaults.max_pause_resumes)
        except ConfigError:
            typer.echo(f"note: {API_KEY_ENV} is not set, so token counts are approximate")
    result = price(plan, defaults, registry, client)
    print_estimate(plan, result, defaults)
    if result.worst_case_usd > defaults.max_run_usd:
        typer.echo(
            "The worst case is over the cap, so `fe run` would refuse this plan before making "
            f"a model call. {OVER_CAP_ADVICE}"
        )


@app.command()
def run(
    models: ModelsOption,
    suite: SuiteOption = "battery",
    tools: ToolsOption = None,
    arms: ArmsOption = "default",
    n: SamplesOption = None,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Print the exact requests; send and write nothing.")
    ] = False,
    mock: Annotated[
        bool, typer.Option("--mock", help="Use the offline mock client instead of the API.")
    ] = False,
) -> None:
    """Run a suite on the listed models and write the records under the data repo's results/."""
    repo = open_repo()
    plan, defaults, registry = make_plan(repo, suite, models, tools, arms, n)
    if not plan.calls:
        raise fail("nothing to run: no task in this suite is ready")

    if dry_run:
        requests: dict[str, dict] = {}
        for call in plan.calls:
            entry = requests.setdefault(
                f"{call.request.sha256}:{call.arm.value}",
                {
                    "task": call.task.label,
                    "model": call.model.id,
                    "arm": call.arm.value,
                    "tools": call.tools.value,
                    "samples": 0,
                    "messages_sent_sha256": call.request.sha256,
                    "request": call.request.payload,
                },
            )
            entry["samples"] += 1
        typer.echo(json.dumps(list(requests.values()), indent=2, ensure_ascii=False))
        return

    if not mock and plan.unreadable_results:
        # A dry run, a mock run and an estimate spend nothing, so they only warn. A real run
        # could send a changed prompt under a version that has already run.
        raise fail(
            "earlier results could not be read (listed above), so it cannot be told which "
            "prompts are frozen. No model call was made. Fix those files, then run again."
        )

    try:
        results_dir = repo.results_dir
        client: Client = (
            MockClient()
            if mock
            else AnthropicClient(defaults.max_retries, defaults.max_pause_resumes)
        )
    except ConfigError as exc:
        raise fail(str(exc)) from exc
    result = price(plan, defaults, registry, None if mock else client)
    print_estimate(plan, result, defaults)
    if not mock and result.worst_case_usd > defaults.max_run_usd:
        # Refused on the worst case, not the expected cost: a real run must not be able to
        # pass the cap even if every call runs to its limit.
        raise fail(
            f"the worst case of ${result.worst_case_usd:,.2f} is over max_run_usd "
            f"(${defaults.max_run_usd:,.2f}). No model call was made. {OVER_CAP_ADVICE}"
        )

    def progress(done: int, total: int, record: RunRecord) -> None:
        outcome = f"error: {record.error}" if record.error else (record.stop_reason or "ok")
        typer.echo(
            f"[{done}/{total}] {record.task_id} v{record.task_version} "
            f"{record.model_id_requested} sample {record.sample_index}: {outcome}, "
            f"{record.latency_s:.1f}s, ${record.cost_usd:.4f}"
        )

    try:
        summary = execute(
            plan,
            client,
            repo,
            defaults,
            registry,
            mock=mock,
            estimated_usd=result.cost_usd,
            worst_case_usd=result.worst_case_usd,
            progress=progress,
        )
    except ConfigError as exc:
        raise fail(str(exc)) from exc
    totals = summary.totals
    typer.echo(
        f"Run {summary.run_id}: {summary.status}. {totals.calls_made} of "
        f"{totals.calls_planned} calls made, {totals.errors} failed, ${totals.cost_usd:,.2f}"
        f"{' (mock client: no real spend)' if mock else ''}."
    )
    if totals.errors:
        typer.echo(
            "A failed call reports no usage, so each one is counted at the estimated input "
            "tokens of its request (usage_estimated in the records)."
        )
    if summary.note:
        typer.echo(f"Note: {summary.note}. Not sent: {count(len(summary.not_run), 'call')}.")
    if totals.model_id_mismatches:
        typer.echo(
            f"Warning: {totals.model_id_mismatches} calls were answered by a model ID other "
            "than the one requested; see model_id_returned in the records."
        )
    typer.echo(f"Records: {run_dir(results_dir, summary.run_id)}")
    if summary.status != "completed" or totals.errors:
        raise typer.Exit(1)


RunOption = Annotated[
    str | None,
    typer.Option("--run", help="Run ID. Default: the latest real run that has what is needed."),
]


@grade_app.command("build")
def grade_build(
    compare: Annotated[
        tuple[str, str],
        typer.Option(
            "--compare",
            metavar="BASELINE CANDIDATE",
            help="The two models to compare. The score is the second one's win rate.",
        ),
    ],
    run: RunOption = None,
    tasks: Annotated[
        str | None, typer.Option("--tasks", help="Comma-separated task IDs to include.")
    ] = None,
) -> None:
    """Build the blind grading page for two models' outputs from one run."""
    repo = writable_repo()
    try:
        registry = load_models()
        defaults = load_defaults()
        baseline, candidate = (registry.resolve(name) for name in compare)
        summary, records = find_run(repo.results_dir, run, [baseline.id, candidate.id])
        only = {name.strip() for name in tasks.split(",") if name.strip()} if tasks else None
        built = build_grading(
            load_data(repo),
            repo.results_dir,
            summary.run_id,
            records,
            baseline,
            candidate,
            grader=defaults.grader,
            only=only,
        )
    except ConfigError as exc:
        raise fail(str(exc)) from exc

    selection = built.selection
    typer.echo(
        f"Grading {built.grading_id}: {count(len(selection.pairs), 'pair')} "
        f"from run {summary.run_id}"
    )
    if summary.config.mock:
        typer.echo("note: this run used the mock client, so its grades are left out of reports")
    if summary.status != "completed":
        typer.echo(f"note: the run is {summary.status}; some of its calls were never made")
    if selection.left_out:
        typer.echo(f"Left out ({len(selection.left_out)}):")
        for label, reason in selection.left_out:
            typer.echo(f"  {label}: {reason}")
    if selection.other_methods:
        typer.echo(
            f"Not on the page, because graded another way: {count(selection.other_methods, 'task')}"
        )
    for warning in selection.warnings:
        typer.echo(f"warning: {warning}")
    typer.echo(f"Page: {built.page_path}")
    typer.echo(f"Key:  {built.key_path} (says which model is A and B; do not open it first)")
    typer.echo("Open the page in a browser, grade, download the grades, then `fe grade ingest`.")


@grade_app.command("ingest")
def grade_ingest(
    file: Annotated[Path, typer.Argument(help="The grades file downloaded from the page.")],
    replace: Annotated[
        bool, typer.Option("--replace", help="Overwrite grades already stored for this page.")
    ] = False,
) -> None:
    """Validate a downloaded grades file and store it under the data repo's results/grades/."""
    repo = writable_repo()
    try:
        result = ingest(repo.results_dir, file, replace=replace)
    except ConfigError as exc:
        raise fail(str(exc)) from exc
    graded = {item.grade.pair_id for item in result.judged}
    missing = [item.pair_id for item in result.key.items if item.pair_id not in graded]
    ties = sum(1 for item in result.judged if item.winner is Winner.TIE)
    state = "Stored" if result.changed else "Already stored, unchanged:"
    typer.echo(
        f"{state} grades for {result.grades.grading_id}: {len(graded)} of "
        f"{len(result.key.items)} pairs graded by {result.grades.grader}, {count(ties, 'tie')}"
    )
    if missing:
        typer.echo(f"Not graded yet: {', '.join(missing)}")
    typer.echo(f"File: {result.path}")
    typer.echo(f"Next: fe score --run {result.key.run_id}")


def print_comparison(rows: list[Row], overall: Row) -> None:
    """One comparison's scores: a row per capability, then all of them together."""
    out = console()
    out.print(f"{overall.candidate.id} over {overall.baseline.id}")
    table = Table(box=box.SIMPLE_HEAD)
    table.add_column("Capability")
    for column in ("Wins", "Losses", "Ties", "Win rate", "95% interval", "p"):
        table.add_column(column, justify="right")
    for row in [*rows, overall]:
        table.add_row(
            "All" if row.capability == ALL else row.capability,
            str(row.wins),
            str(row.losses),
            str(row.ties),
            percent(row.win_rate),
            interval_text(row.interval),
            number(row.p_value),
        )
    out.print(table)
    if overall.n == 0:
        out.print("No decided pair, so there is no win rate.")
    elif overall.candidate_beats_baseline:
        out.print(
            f"{overall.candidate.id} beats {overall.baseline.id}: it won {overall.wins} of "
            f"{count(overall.n, 'decided pair')}, p = {number(overall.p_value)} (below 0.05)."
        )
    else:
        out.print(
            f"No significant difference: {overall.candidate.id} won {overall.wins} of "
            f"{count(overall.n, 'decided pair')}, p = {number(overall.p_value)} (not below 0.05)."
        )


@app.command("score")
def score_run(run: RunOption = None) -> None:
    """Score a run's graded side-by-side pairs: win rate, interval and significance."""
    repo = writable_repo()
    try:
        summary, records = find_run(repo.results_dir, run)
        graded = collect_graded(repo.results_dir, {summary.run_id})
        loaded = load_data(repo)
    except ConfigError as exc:
        raise fail(str(exc)) from exc
    typer.echo(f"Run {summary.run_id} ({summary.status})")
    if summary.config.mock:
        typer.echo("note: this run used the mock client; these are not real scores")
    if not graded:
        raise fail(
            f"no grades are stored for run {summary.run_id}. Build a page with "
            "`fe grade build`, grade it, then `fe grade ingest` the download."
        )
    typer.echo(
        "Win rate = wins / (wins + losses), ties left out. Interval: Wilson, 95%. "
        "p: one-sided exact binomial test against 50%."
    )
    by_capability, overall = side_by_side_rows(graded)
    for total in overall:
        same = (total.baseline.id, total.candidate.id)
        rows = [row for row in by_capability if (row.baseline.id, row.candidate.id) == same]
        print_comparison(rows, total)

    methods = {task.key: task.grading.method.value for task in loaded.tasks}
    others = Counter(
        methods.get(key, "unknown")
        for key in {(record.task_id, record.task_version) for record in records}
    )
    others.pop("side_by_side", None)
    if others:
        listed = ", ".join(f"{name} ({count(n, 'task')})" for name, n in sorted(others.items()))
        typer.echo(f"Not scored by this command, graded another way: {listed}")


@app.command("report")
def report_month(
    month: Annotated[
        str | None, typer.Option("--month", help="YYYY-MM. Default: the current month (UTC).")
    ] = None,
) -> None:
    """Write the month's report, Markdown and JSON, under the data repo's results/reports/."""
    repo = writable_repo()
    month = month or f"{dt.datetime.now(dt.UTC):%Y-%m}"
    try:
        report = build_report(repo.results_dir, month)
        markdown_path, json_path = write_report(repo.results_dir, report)
    except ConfigError as exc:
        raise fail(str(exc)) from exc
    typer.echo(
        f"Report for {month}: {count(len(report.capabilities), 'capability row')}, "
        f"{count(len(report.forecasts), 'forecast row')}, spend ${report.spend_usd:,.2f}"
    )
    for note in report.notes:
        typer.echo(f"note: {note}")
    typer.echo(f"Markdown: {markdown_path}")
    typer.echo(f"JSON:     {json_path}")


DateOption = dt.datetime | None  # Typer parses YYYY-MM-DD into a datetime at midnight


def forecast_line(forecast: Forecast, today: dt.date) -> str:
    if forecast.resolved_outcome is not None:
        state = f"resolved {forecast.resolved_outcome}"
    elif forecast.resolution_date <= today:
        state = "due"
    else:
        state = "open"
    consensus = ""
    if forecast.consensus_probability is not None:
        consensus = f", consensus {forecast.consensus_probability:g}"
    return (
        f"{forecast.forecast_id}  {state}  resolves {forecast.resolution_date}  "
        f"{forecast.model_id}, tools {forecast.tools}: {forecast.probability:g}{consensus}"
    )


@forecast_app.command("add")
def forecast_add(
    model: Annotated[
        str,
        typer.Option("--model", help="Who made the forecast: a name from config/models.yaml."),
    ],
    task: Annotated[
        str | None,
        typer.Option("--task", help="Take the forecast from this task's output in a run."),
    ] = None,
    run: RunOption = None,
    sample: Annotated[
        int, typer.Option("--sample", min=0, help="With --task: which sample to read.")
    ] = 0,
    probability: Annotated[
        float | None,
        typer.Option(
            "--probability",
            min=0,
            max=1,
            help="The forecast, 0 to 1. With --task the default is the output's final "
            '"Probability: 0.NN" line.',
        ),
    ] = None,
    question: Annotated[
        str | None,
        typer.Option("--question", help="Manual entry: the question, answerable yes or no."),
    ] = None,
    resolves: Annotated[
        DateOption,
        typer.Option(
            "--resolves",
            formats=["%Y-%m-%d"],
            metavar="YYYY-MM-DD",
            help="Manual entry: the date the question resolves.",
        ),
    ] = None,
    resolution_source: Annotated[
        str | None,
        typer.Option("--resolution-source", help="Manual entry: where the outcome is read from."),
    ] = None,
    tools: Annotated[
        Literal["on", "off"] | None,
        typer.Option("--tools", help="Manual entry: whether the model had tools."),
    ] = None,
    consensus_probability: Annotated[
        float | None,
        typer.Option("--consensus-probability", min=0, max=1, help="The consensus, 0 to 1."),
    ] = None,
    consensus_source: Annotated[
        str | None, typer.Option("--consensus-source", help="Where the consensus comes from.")
    ] = None,
    consensus_as_of: Annotated[
        DateOption,
        typer.Option(
            "--consensus-as-of",
            formats=["%Y-%m-%d"],
            metavar="YYYY-MM-DD",
            help="The date the consensus was read.",
        ),
    ] = None,
) -> None:
    """Add a forecast to the record: from a task's output (--task), or by hand (--question)."""
    repo = writable_repo()
    manual = {
        "--question": question,
        "--resolves": resolves,
        "--resolution-source": resolution_source,
        "--tools": tools,
    }
    consensus = {
        "consensus_probability": consensus_probability,
        "consensus_source": consensus_source,
        "consensus_as_of": consensus_as_of.date() if consensus_as_of else None,
    }
    try:
        spec = load_models().resolve(model)
        if task is not None:
            given = [name for name, value in manual.items() if value is not None]
            if given:
                raise fail(
                    f"with --task, the question, date, source and tool setting come from the "
                    f"task and the run; leave out {', '.join(given)}"
                )
            summary, records = find_run(repo.results_dir, run, [spec.id])
            forecast = forecast_record.from_run(
                load_data(repo), summary, records, task, spec.id, sample, probability, **consensus
            )
        else:
            missing = [
                name
                for name, value in {**manual, "--probability": probability}.items()
                if value is None
            ]
            if missing:
                raise fail(
                    f"a manual entry needs {', '.join(missing)}. To read a task's output "
                    "instead, pass --task"
                )
            if run is not None or sample:
                raise fail("--run and --sample only apply with --task")
            forecast = forecast_record.build(
                source="chat",
                model_id=spec.id,
                question=question,
                resolution_date=resolves.date(),
                resolution_source=resolution_source,
                probability=probability,
                tools=tools,
                created_at=dt.datetime.now(dt.UTC),
                **consensus,
            )
        forecast = forecast_record.add(repo.results_dir, forecast)
    except ConfigError as exc:
        raise fail(str(exc)) from exc
    typer.echo(f"Added {forecast_line(forecast, forecast_record.today())}")
    typer.echo(f"    {forecast.question}")
    if forecast.consensus_probability is None:
        typer.echo("    No consensus recorded, so this forecast will not count toward skill.")
    typer.echo(f"Record: {forecast_record.forecasts_path(repo.results_dir)}")


@forecast_app.command("resolve")
def forecast_resolve(
    forecast_id: Annotated[str, typer.Argument(help="The forecast's ID, from `fe forecast list`.")],
    outcome: Annotated[
        int,
        typer.Option("--outcome", min=0, max=1, help="1 if it happened, 0 if it did not."),
    ],
    force: Annotated[
        bool,
        typer.Option("--force", help="Record the outcome before the forecast's resolution date."),
    ] = False,
) -> None:
    """Record how a forecast turned out. Before its resolution date this needs --force."""
    repo = writable_repo()
    try:
        forecast = forecast_record.resolve(repo.results_dir, forecast_id, outcome, force=force)
        resolved = sum(
            1
            for other in forecast_record.load(repo.results_dir)
            if other.resolved_outcome is not None
        )
    except ConfigError as exc:
        raise fail(str(exc)) from exc
    typer.echo(f"Resolved {forecast.forecast_id} as {outcome}: {forecast.question}")
    if forecast.resolution_date > forecast_record.today():
        typer.echo(
            f"    Recorded before its resolution date, {forecast.resolution_date}, "
            "because --force was given."
        )
    typer.echo(
        f"    The forecast was {forecast.probability:g}; squared error "
        f"{(forecast.probability - outcome) ** 2:.4f}."
    )
    typer.echo(
        f"{count(resolved, 'forecast')} resolved so far. A Brier score is reported from "
        f"{MIN_REPORTABLE}; see `fe report`."
    )


@forecast_app.command("list")
def forecast_list(
    due: Annotated[
        bool,
        typer.Option("--due", help="Only unresolved forecasts whose date has arrived."),
    ] = False,
) -> None:
    """List the forecast record, earliest resolution date first."""
    repo = writable_repo()
    try:
        forecasts = forecast_record.load(repo.results_dir)
    except ConfigError as exc:
        raise fail(str(exc)) from exc
    today = forecast_record.today()
    waiting = forecast_record.due(forecasts, today)
    shown = waiting if due else sorted(forecasts, key=lambda f: (f.resolution_date, f.created_at))
    for forecast in shown:
        typer.echo(forecast_line(forecast, today))
        typer.echo(f"    {forecast.question}")
        typer.echo(f"    Outcome from: {forecast.resolution_source}")
    resolved = sum(1 for forecast in forecasts if forecast.resolved_outcome is not None)
    typer.echo(
        f"{count(len(forecasts), 'forecast')}: {resolved} resolved, "
        f"{len(forecasts) - resolved} open, of which {len(waiting)} due"
    )
    if waiting:
        typer.echo("Resolve a due forecast with `fe forecast resolve <id> --outcome 0|1`.")
    elif due:
        typer.echo("No forecast is due.")
