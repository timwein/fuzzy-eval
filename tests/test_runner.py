"""The runner, offline: request assembly, records, failures, the cost cap and the estimate."""

from __future__ import annotations

import json
from pathlib import Path

import anthropic
import httpx2
import pytest
from anthropic.types import Message
from typer.testing import CliRunner

from conftest import rewrite_yaml
from fuzzy_eval import cli
from fuzzy_eval.cli import app
from fuzzy_eval.config import EXAMPLES_DIR, load_defaults, load_models
from fuzzy_eval.io.data_repo import DataRepo
from fuzzy_eval.io.results import ResultsError, read_run, run_dir
from fuzzy_eval.runner.client import API_BASE_URL, AnthropicClient, ClientError, ModelResponse
from fuzzy_eval.runner.context import canonical_json, request_sha256, sha256_text
from fuzzy_eval.runner.cost import approximate_tokens, call_cost, estimate
from fuzzy_eval.runner.mock import MockClient, mock_text
from fuzzy_eval.runner.run import Plan, RunError, execute, plan_run, resolve_tools
from fuzzy_eval.schemas.runs import Arm, Usage
from fuzzy_eval.schemas.tasks import ToolSetting
from fuzzy_eval.validation import load_data

DEFAULTS = load_defaults()
REGISTRY = load_models()
HAIKU = REGISTRY.models["haiku"]
OPUS = REGISTRY.models["opus"]

# Every field SPEC section 4.3 lists for a run record.
SPEC_FIELDS = {
    "run_id", "created_at", "harness_git_sha", "task_id", "task_version", "module",
    "capability", "arm", "model_id_requested", "model_id_returned", "params", "tools",
    "system_prompt_id", "prompt_sha256", "inputs_sha256", "sample_index",
    "messages_sent_sha256", "response_text", "tool_calls", "stop_reason", "usage",
    "usage_estimated", "cost_usd", "latency_s", "error",
}  # fmt: skip


def wrap(input_id: str, filename: str) -> str:
    body = (EXAMPLES_DIR / "inputs" / filename).read_text(encoding="utf-8")
    return f'<document id="{input_id}" title="{filename}">\n{body}</document>'


ORDERS = wrap("ex_bakery_orders", "ex-bakery-orders.md")
MEMO = wrap("ex_bakery_memo", "ex-bakery-memo.md")
# Manifest order, which is not the order EX1 lists its inputs in.
DOCUMENTS = {"EX1": f"{ORDERS}\n\n{MEMO}\n\n", "EX2": f"{MEMO}\n\n", "EX3": f"{ORDERS}\n\n"}


def plan(data: DataRepo, models=(HAIKU, OPUS), defaults=DEFAULTS, **options) -> Plan:
    return plan_run(
        load_data(data), suite="battery", models=list(models), defaults=defaults, **options
    )


def expected_request(task, model_id: str, cache: bool) -> dict:
    """The request as SPEC section 5 describes it, rebuilt here independently of the runner."""
    documents = {"type": "text", "text": DOCUMENTS[task.id]}
    if cache:
        documents["cache_control"] = {"type": "ephemeral"}
    return {
        "model": model_id,
        "max_tokens": DEFAULTS.max_tokens,
        "system": f"Today's date is {task.as_of.isoformat()}.",
        "messages": [
            {"role": "user", "content": [documents, {"type": "text", "text": task.prompt}]}
        ],
        "thinking": {"type": "adaptive"},
        "output_config": {"effort": DEFAULTS.effort},
    }


def test_request_is_the_system_prompt_the_documents_and_the_task_prompt(data):
    made = plan(data)
    assert [task.id for task in made.tasks] == ["EX1", "EX2", "EX3"]
    for call in made.calls:
        cached = call.task.id != "EX1"  # EX1 has one sample, so nothing reuses its documents
        assert call.request.payload == expected_request(call.task, call.model.id, cached)
        assert call.request.sha256 == sha256_text(canonical_json(call.request.payload))
        assert call.request.prompt_sha256 == sha256_text(call.task.prompt)


def test_documents_are_sent_in_manifest_order_and_hashed_in_that_order(data):
    loaded = load_data(data)
    call = plan(data).calls[0]
    assert call.task.id == "EX1" and call.task.inputs == ("ex_bakery_memo", "ex_bakery_orders")
    text = call.request.payload["messages"][0]["content"][0]["text"]
    assert text.index("ex_bakery_orders") < text.index("ex_bakery_memo")
    pairs = [f"{i}:{loaded.inputs[i].entry.sha256}" for i in ("ex_bakery_orders", "ex_bakery_memo")]
    assert call.request.inputs_sha256 == sha256_text("\n".join(pairs))


def test_no_sampling_parameters_and_no_tools_unless_the_run_asks(data):
    for call in plan(data).calls:
        assert "temperature" not in call.request.payload
        assert "tools" not in call.request.payload
    with_search = plan(data, tools=ToolSetting.SEARCH_CODE).calls[0]
    assert with_search.tools is ToolSetting.SEARCH_CODE
    assert with_search.request.payload["tools"] == DEFAULTS.tools["search_code"]


def test_samples_default_by_grading_method_and_n_overrides(data):
    def per_task(made: Plan) -> dict[str, int]:
        return {
            t.id: sum(c.task.id == t.id and c.model is HAIKU for c in made.calls)
            for t in made.tasks
        }

    assert per_task(plan(data)) == {"EX1": 1, "EX2": 3, "EX3": 3}
    assert per_task(plan(data, n=2)) == {"EX1": 2, "EX2": 2, "EX3": 2}
    order = [(c.task.id, c.model.name, c.sample_index) for c in plan(data, n=2).calls][:5]
    assert order == [
        ("EX1", "haiku", 0), ("EX1", "haiku", 1), ("EX1", "opus", 0), ("EX1", "opus", 1),
        ("EX2", "haiku", 0),
    ]  # fmt: skip


def test_documents_are_marked_for_caching_only_when_a_later_call_reuses_them(data):
    def marked(made: Plan) -> set[str]:
        return {
            call.task.id
            for call in made.calls
            if "cache_control" in call.request.payload["messages"][0]["content"][0]
        }

    assert marked(plan(data, n=1)) == set()
    assert marked(plan(data)) == {"EX2", "EX3"}
    assert marked(plan(data, n=3)) == {"EX1", "EX2", "EX3"}


def test_tool_setting_comes_from_the_run_and_the_arm(data):
    task = load_data(data).tasks[0]
    searching = task.model_copy(update={"tools": ToolSetting.SEARCH_CODE})
    assert resolve_tools(Arm.DEFAULT, task, None) is ToolSetting.NONE
    assert resolve_tools(Arm.DEFAULT, searching, None) is ToolSetting.SEARCH_CODE
    assert resolve_tools(Arm.DEFAULT, searching, ToolSetting.NONE) is ToolSetting.NONE
    assert resolve_tools(Arm.TOOLS_OFF, searching, ToolSetting.SEARCH) is ToolSetting.NONE
    assert resolve_tools(Arm.TOOLS_ON, task, None) is ToolSetting.SEARCH
    assert resolve_tools(Arm.TOOLS_ON, task, ToolSetting.NONE) is ToolSetting.SEARCH
    assert resolve_tools(Arm.TOOLS_ON, searching, None) is ToolSetting.SEARCH_CODE
    assert resolve_tools(Arm.TOOLS_ON, searching, ToolSetting.SEARCH) is ToolSetting.SEARCH

    both = plan(data, models=[HAIKU], arms=[Arm.TOOLS_ON, Arm.TOOLS_OFF], n=1)
    assert [(c.arm.value, "tools" in c.request.payload) for c in both.calls[:2]] == [
        ("tools_on", True),
        ("tools_off", False),
    ]


@pytest.mark.parametrize(
    ("options", "message"),
    [
        ({"suite": "replay"}, "not built yet"),
        ({"suite": "nonsense"}, "not built yet"),
        ({"arms": [Arm.PUSHBACK_VALID]}, "not built yet"),
        ({"models": []}, "no models"),
        ({"models": [HAIKU, HAIKU]}, "more than once"),
        ({"n": 0}, "at least 1"),
    ],
)
def test_plans_that_cannot_be_run_are_refused(data, options, message):
    settings = {"suite": "battery", "models": [HAIKU], "defaults": DEFAULTS, **options}
    with pytest.raises(RunError, match=message):
        plan_run(load_data(data), **settings)


def test_example_suite_runs_on_two_mock_models_with_every_spec_field(data):
    made = plan(data)
    summary = execute(made, MockClient(), data, DEFAULTS, REGISTRY, mock=True)
    directory = run_dir(data.results_dir, summary.run_id)
    lines = (directory / "records.jsonl").read_text().splitlines()
    assert len(lines) == 14  # (1 + 3 + 3 samples) x 2 models

    for line, call in zip(lines, made.calls, strict=True):
        record = json.loads(line)
        assert set(record) == SPEC_FIELDS
        assert set(record["params"]) == {"max_tokens", "temperature", "effort_or_thinking"}
        assert set(record["usage"]) >= {"input", "output", "cache_read", "cache_write"}
        assert record["params"] == {
            "max_tokens": DEFAULTS.max_tokens,
            "temperature": None,
            "effort_or_thinking": {"thinking": "adaptive", "effort": DEFAULTS.effort},
        }
        assert record["run_id"] == summary.run_id
        assert record["harness_git_sha"] == summary.harness_git_sha != "unknown"
        assert (record["task_id"], record["task_version"]) == call.task.key
        assert (record["module"], record["capability"]) == ("battery", call.task.capability.value)
        assert record["model_id_requested"] == record["model_id_returned"] == call.model.id
        assert (record["arm"], record["tools"]) == ("default", "none")
        assert record["system_prompt_id"] == "neutral-v1"
        assert record["sample_index"] == call.sample_index
        assert record["prompt_sha256"] == sha256_text(call.task.prompt)
        assert record["response_text"] == mock_text(call.request.sha256)
        assert (record["stop_reason"], record["error"], record["tool_calls"]) == (
            "end_turn",
            None,
            [],
        )
        assert record["cost_usd"] > 0 and record["latency_s"] >= 0
        assert record["usage_estimated"] is False  # the usage is the client's own report

        # The request is stored alongside, and it is exactly what the hash covers.
        stored = json.loads(
            (directory / "requests" / f"{record['messages_sent_sha256']}.json").read_text()
        )
        assert stored == call.request.payload
        assert request_sha256(stored) == record["messages_sent_sha256"]

    saved, records = read_run(data.results_dir, summary.run_id)
    assert saved.status == "completed" and saved.finished_at is not None
    assert saved.config.mock is True and saved.config.suite == "battery"
    assert [m.id for m in saved.config.models] == [HAIKU.id, OPUS.id]
    assert saved.tasks == ["EX1 v1", "EX2 v1", "EX3 v1"]
    assert saved.config.max_run_usd == DEFAULTS.max_run_usd  # the cap the run was held to
    assert (saved.totals.calls_planned, saved.totals.calls_made, saved.totals.errors) == (14, 14, 0)
    assert saved.totals.cost_usd == pytest.approx(sum(r.cost_usd for r in records))
    assert saved.totals.usage.output == sum(r.usage.output for r in records)
    assert saved.not_run == [] and saved.skipped == []


def test_a_failed_call_writes_a_record_with_the_error_and_the_run_goes_on(data):
    seen = []

    def second_call_fails(request: dict) -> bool:
        seen.append(request)
        return len(seen) == 2

    summary = execute(plan(data), MockClient(second_call_fails), data, DEFAULTS, REGISTRY)
    _, records = read_run(data.results_dir, summary.run_id)
    assert len(records) == 14 and summary.status == "completed"
    failed = [record for record in records if record.error]
    assert len(failed) == 1 and failed[0] is records[1]
    assert failed[0].error == "MockError: simulated failure"
    assert failed[0].response_text is None and failed[0].model_id_returned is None
    assert summary.totals.errors == 1

    # The failed request reported no usage. It is counted at its estimated input tokens,
    # at the model's input price, and the record says the figure is an estimate.
    tokens = approximate_tokens(seen[1])
    assert tokens > 100 and failed[0].usage == Usage(input=tokens)
    assert failed[0].model_id_requested == OPUS.id
    assert failed[0].cost_usd == pytest.approx(tokens * 4 / 1e6)
    assert [record.usage_estimated for record in records] == [False, True] + [False] * 12
    assert summary.totals.cost_usd == pytest.approx(sum(r.cost_usd for r in records))
    assert summary.totals.usage.input == sum(r.usage.input for r in records)


def test_run_stops_at_the_cost_cap_and_lists_what_was_not_sent(data):
    capped = DEFAULTS.model_copy(update={"max_run_usd": 0.01})
    made = plan(data, defaults=capped)
    client = MockClient(output_tokens=100_000)  # 100,000 tokens of haiku output is $0.05
    summary = execute(made, client, data, capped, REGISTRY)
    assert summary.status == "stopped_at_cap"
    assert summary.totals.calls_made == 1 and len(client.requests) == 1
    assert summary.totals.cost_usd >= 0.05
    assert len(summary.not_run) == 13
    assert summary.not_run[0].model_dump(mode="json") == {
        "task_id": "EX1", "task_version": 1, "model_id": OPUS.id, "arm": "default",
        "sample_index": 0,
    }  # fmt: skip
    saved, records = read_run(data.results_dir, summary.run_id)
    assert len(records) == 1 and len(saved.not_run) == 13 and "cap" in saved.note


def test_run_gives_up_after_repeated_failures_rather_than_failing_every_call(data):
    client = MockClient(fail_when=lambda request: True)
    summary = execute(plan(data), client, data, DEFAULTS, REGISTRY)
    assert summary.status == "aborted"
    assert summary.totals.calls_made == summary.totals.errors == 3
    assert len(summary.not_run) == 11
    assert len(read_run(data.results_dir, summary.run_id)[1]) == 3


def test_an_interrupted_run_says_so_and_keeps_what_it_had(data):
    class Interrupting(MockClient):
        def send(self, request: dict) -> ModelResponse:
            if len(self.requests) == 2:
                raise KeyboardInterrupt
            return super().send(request)

    with pytest.raises(KeyboardInterrupt):
        execute(plan(data), Interrupting(), data, DEFAULTS, REGISTRY)
    (run,) = (data.results_dir / "runs").iterdir()
    saved, records = read_run(data.results_dir, run.name)
    assert saved.status == "interrupted" and len(records) == 2 and len(saved.not_run) == 12


def test_returned_model_id_is_recorded_and_a_mismatch_is_counted(data):
    class Substituting(MockClient):
        def send(self, request: dict) -> ModelResponse:
            response = super().send(request)
            return ModelResponse("some-other-model", response.text, "end_turn", response.usage, [])

    summary = execute(plan(data, models=[OPUS], n=1), Substituting(), data, DEFAULTS, REGISTRY)
    _, records = read_run(data.results_dir, summary.run_id)
    assert {record.model_id_requested for record in records} == {OPUS.id}
    assert {record.model_id_returned for record in records} == {"some-other-model"}
    assert summary.totals.model_id_mismatches == 3


def test_partial_usage_from_a_failed_resume_is_still_recorded_and_priced(data):
    class FailsAfterSpending(MockClient):
        def send(self, request: dict) -> ModelResponse:
            raise ClientError("APIConnectionError: dropped", [Usage(input=1000, output=500)])

    summary = execute(
        plan(data, models=[OPUS], n=1), FailsAfterSpending(), data, DEFAULTS, REGISTRY
    )
    record = read_run(data.results_dir, summary.run_id)[1][0]
    # What the API did report is kept, and the request that failed is added at its estimate.
    tokens = approximate_tokens(plan(data, models=[OPUS], n=1).calls[0].request.payload)
    assert record.error and record.usage_estimated
    assert record.usage == Usage(input=1000 + tokens, output=500)
    assert record.cost_usd == pytest.approx((1000 * 4 + 500 * 20 + tokens * 4) / 1e6)


def test_failed_calls_count_toward_the_cost_cap(data):
    made = plan(data, models=[OPUS], n=1)
    one_failure = approximate_tokens(made.calls[0].request.payload) * 4 / 1e6
    capped = DEFAULTS.model_copy(update={"max_run_usd": one_failure / 2})
    client = MockClient(fail_when=lambda request: True)
    summary = execute(
        plan(data, models=[OPUS], n=1, defaults=capped), client, data, capped, REGISTRY
    )
    # Uncounted, three failures in a row would have ended the run as "aborted" instead.
    assert summary.status == "stopped_at_cap" and len(client.requests) == 1
    assert (summary.totals.calls_made, summary.totals.errors) == (1, 1)
    assert summary.totals.cost_usd == pytest.approx(one_failure)
    assert len(summary.not_run) == len(made.calls) - 1


def test_private_task_outputs_are_refused_anywhere_but_the_data_repo_results(data, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    public = execute(plan(data, n=1), MockClient(), data, DEFAULTS, REGISTRY, results_dir=elsewhere)
    assert run_dir(elsewhere, public.run_id).is_dir()

    rewrite_yaml(data.tasks_dir / "battery.yaml", lambda tasks: tasks[1].update(privacy="private"))
    client = MockClient()
    with pytest.raises(RunError, match="private tasks in this run: EX2 v1"):
        execute(plan(data, n=1), client, data, DEFAULTS, REGISTRY, results_dir=elsewhere)
    assert client.requests == []  # refused before anything was sent
    assert execute(plan(data, n=1), client, data, DEFAULTS, REGISTRY).status == "completed"


def test_results_are_never_written_inside_this_repository(data):
    with pytest.raises(RunError, match="Results never live in this repository"):
        execute(plan(data, n=1), MockClient(), data, DEFAULTS, REGISTRY, results_dir=EXAMPLES_DIR)
    assert not (EXAMPLES_DIR / "runs").exists()


def test_a_task_whose_input_changed_is_left_out_of_the_plan(data):
    memo = data.inputs_dir / "ex-bakery-memo.md"
    memo.write_bytes(memo.read_bytes().replace(b"342", b"343"))
    made = plan(data)
    assert [task.id for task in made.tasks] == ["EX3"]
    assert {item.task_id for item in made.skipped} == {"EX1", "EX2"}
    assert all("hash mismatch" in item.reasons[0] for item in made.skipped)


def edit_task(data: DataRepo, task_id: str, **fields) -> None:
    def change(tasks: list) -> None:
        for task in tasks:
            if task["id"] == task_id:
                task.update(fields)

    rewrite_yaml(data.tasks_dir / "battery.yaml", change)


def test_a_prompt_changed_after_a_real_run_needs_a_new_version(data):
    original = {task.id: task.prompt for task in load_data(data).tasks}
    edit_task(data, "EX1", prompt=original["EX1"] + "Use plain words.\n")
    assert not plan(data, n=1).skipped  # nothing has run yet, so nothing is frozen
    edit_task(data, "EX1", prompt=original["EX1"])

    first = execute(plan(data, n=1), MockClient(), data, DEFAULTS, REGISTRY)
    execute(plan(data, n=1), MockClient(), data, DEFAULTS, REGISTRY)  # a later run
    assert not plan(data, n=1).skipped

    edit_task(data, "EX2", prompt=original["EX2"] + "Be brief.\n")
    made = plan(data, n=1)
    assert [task.id for task in made.tasks] == ["EX1", "EX3"]
    assert {call.task.id for call in made.calls} == {"EX1", "EX3"}
    (skipped,) = made.skipped
    assert (skipped.task_id, skipped.task_version) == ("EX2", 1)
    assert skipped.reasons == [
        f"its prompt has changed since run {first.run_id}, which ran this version; "
        "give the changed task a new version (version: 2) or put the prompt back"
    ]

    # With a new version the changed task is a new task, and runs.
    edit_task(data, "EX2", version=2)
    assert [task.key for task in plan(data, n=1).tasks] == [("EX1", 1), ("EX2", 2), ("EX3", 1)]
    # So does the old version with its prompt put back.
    edit_task(data, "EX2", version=1, prompt=original["EX2"])
    assert not plan(data, n=1).skipped


def test_mock_runs_and_failed_calls_do_not_freeze_a_prompt(data):
    execute(plan(data, n=1), MockClient(), data, DEFAULTS, REGISTRY, mock=True)
    failing = MockClient(fail_when=lambda request: True)
    failed = execute(plan(data, n=1), failing, data, DEFAULTS, REGISTRY)
    assert failed.totals.errors == failed.totals.calls_made == 3
    edit_task(data, "EX1", prompt="A different question about the harbor route.\n")
    made = plan(data, n=1)
    assert not made.skipped and len(made.tasks) == 3


def test_a_run_that_stopped_before_its_first_call_freezes_nothing(data):
    summary = execute(plan(data, n=1), MockClient(), data, DEFAULTS, REGISTRY)
    (run_dir(data.results_dir, summary.run_id) / "records.jsonl").unlink()
    edit_task(data, "EX1", prompt="A different question about the harbor route.\n")
    assert not plan(data, n=1).skipped


def real_run(data: DataRepo, client: MockClient | None = None):
    """A run that counts as real, so its outputs freeze prompts. Nothing leaves the machine."""
    return execute(plan(data, n=1), client or MockClient(), data, DEFAULTS, REGISTRY)


def test_a_record_cut_off_mid_write_is_reported_and_the_rest_still_count(data):
    """A run stopped while writing leaves half a line. It must not lock out every later plan."""
    first = real_run(data)
    records = run_dir(data.results_dir, first.run_id) / "records.jsonl"
    whole = records.read_text(encoding="utf-8")
    lines = whole.splitlines()
    # Half a line, ending inside a two-byte character.
    half = lines[0][: len(lines[0]) // 2].encode() + "\u00e9".encode()[:1]
    records.write_bytes(whole.encode() + half)

    made = plan(data, n=1)
    (problem,) = made.unreadable_results
    cut_off = len(lines) + 1
    assert problem.startswith(f"{records}: line {cut_off} cannot be read as a record")
    assert f"ends partway through line {cut_off}" in problem and "delete that line" in problem
    assert not made.skipped and len(made.tasks) == 3

    # The lines that can be read still freeze their prompts.
    edit_task(data, "EX2", prompt="A different question about the memo.\n")
    assert [item.task_id for item in plan(data, n=1).skipped] == ["EX2"]
    # Reading that one run for grading is still refused, and says why.
    with pytest.raises(ResultsError, match="records.jsonl is not valid UTF-8"):
        read_run(data.results_dir, first.run_id)


def test_damaged_records_are_reported_by_line_and_the_others_are_used(data):
    records = run_dir(data.results_dir, real_run(data).run_id) / "records.jsonl"
    lines = records.read_text(encoding="utf-8").splitlines()
    ex2 = [index for index, line in enumerate(lines) if json.loads(line)["task_id"] == "EX2"]
    lines[ex2[0]] = "{not a record"
    records.write_text("\n".join(lines) + "\n", encoding="utf-8")
    (problem,) = plan(data, n=1).unreadable_results
    assert problem == f"{records}: line {ex2[0] + 1} cannot be read as a record"

    lines[ex2[1]] = lines[ex2[1]].replace('"task_version":1', '"task_version":"one"')
    records.write_text("\n".join(lines) + "\n", encoding="utf-8")
    (problem,) = plan(data, n=1).unreadable_results
    assert problem == (
        f"{records}: 2 lines cannot be read as records, the first at line {ex2[0] + 1}"
    )
    # Both of EX2's records are gone, so nothing shows that its prompt is frozen...
    edit_task(data, "EX2", prompt="A different question about the memo.\n")
    made = plan(data, n=1)
    assert not made.skipped and len(made.unreadable_results) == 1
    # ...while a task whose records can be read is still held to its prompt.
    edit_task(data, "EX1", prompt="A different question about the harbor route.\n")
    assert [item.task_id for item in plan(data, n=1).skipped] == ["EX1"]


def test_a_damaged_run_summary_is_reported_and_its_records_are_not_trusted(data):
    path = run_dir(data.results_dir, real_run(data).run_id) / "run.json"
    path.write_text(path.read_text(encoding="utf-8")[:60], encoding="utf-8")
    (problem,) = plan(data, n=1).unreadable_results
    assert problem == (
        f"{path}: cannot be read as a run summary, so its records were not used: "
        "it is not known whether that run was a mock"
    )


def test_records_left_without_their_run_summary_are_reported(data):
    directory = run_dir(data.results_dir, real_run(data).run_id)
    (directory / "run.json").unlink()
    (problem,) = plan(data, n=1).unreadable_results
    assert problem.startswith(f"{directory}: has records but no run.json")

    # A directory with neither file is not a run, and one that is not a directory is ignored.
    (directory / "records.jsonl").unlink()
    (data.results_dir / "runs" / "notes.txt").write_text("not a run\n")
    assert plan(data, n=1).unreadable_results == []


def test_a_renamed_run_directory_still_freezes_its_prompts(data):
    first = real_run(data)
    run_dir(data.results_dir, first.run_id).rename(run_dir(data.results_dir, "kept-for-later"))
    edit_task(data, "EX2", prompt="A different question about the memo.\n")
    made = plan(data, n=1)
    assert made.unreadable_results == []
    (skipped,) = made.skipped
    assert skipped.task_id == "EX2"
    assert "its prompt has changed since run kept-for-later" in skipped.reasons[0]


def test_an_output_with_unusual_line_breaks_is_read_back_whole(data):
    """U+2028, U+2029 and U+0085 sit unescaped in a JSON string. Only a line feed ends a record."""
    text = "First part.\u2028Second part.\u2029Third part.\x85Fourth part.\nLast line."

    class Odd(MockClient):
        def send(self, request: dict) -> ModelResponse:
            response = super().send(request)
            return ModelResponse(response.model, text, response.stop_reason, response.usage, [])

    summary = real_run(data, Odd())
    _, records = read_run(data.results_dir, summary.run_id)
    assert len(records) == 6 and {record.response_text for record in records} == {text}
    assert plan(data, n=1).unreadable_results == []
    edit_task(data, "EX2", prompt="A different question about the memo.\n")
    assert [item.task_id for item in plan(data, n=1).skipped] == ["EX2"]


def test_cli_refuses_a_real_run_while_earlier_results_cannot_be_read(monkeypatch, data):
    sent = []

    class Recording(MockClient):
        def __init__(self, *args, **kwargs) -> None:
            super().__init__()

        def send(self, request: dict) -> ModelResponse:
            sent.append(request)
            return super().send(request)

    monkeypatch.setenv("FUZZY_EVAL_DATA", str(data.root))
    first = real_run(data)
    records = run_dir(data.results_dir, first.run_id) / "records.jsonl"
    with records.open("a", encoding="utf-8") as file:
        file.write('{"run_id": "cut off he')
    monkeypatch.setattr(cli, "AnthropicClient", Recording)
    warning = "Some earlier results could not be read"
    problem = f"{records}: line 7 cannot be read as a record"

    real = CliRunner().invoke(app, ["run", "--models", "haiku", "--n", "1"])
    assert real.exit_code == 1
    flat = " ".join(real.output.split())
    assert warning in flat and problem in flat
    assert "so it cannot be told which prompts are frozen. No model call was made." in flat
    assert sent == []
    assert [path.name for path in (data.results_dir / "runs").iterdir()] == [first.run_id]

    # Nothing is spent by these, so they go ahead and say what could not be read.
    dry = CliRunner().invoke(app, ["run", "--models", "haiku", "--n", "1", "--dry-run"])
    assert dry.exit_code == 0, dry.output
    assert warning in " ".join(dry.stderr.split()) and len(json.loads(dry.stdout)) == 3
    priced = CliRunner().invoke(app, ["cost", "estimate", "--models", "haiku", "--offline"])
    assert priced.exit_code == 0, priced.output
    assert warning in " ".join(priced.output.split()) and problem in " ".join(priced.output.split())
    mocked = CliRunner().invoke(app, ["run", "--models", "haiku", "--n", "1", "--mock"])
    assert mocked.exit_code == 0, mocked.output
    flat = " ".join(mocked.output.split())
    assert warning in flat and "completed. 3 of 3 calls made" in flat
    assert sent == []

    # With the cut-off line deleted, as the message says, a real run goes ahead.
    whole = records.read_text(encoding="utf-8")
    records.write_text(whole[: whole.rindex("\n") + 1], encoding="utf-8")
    again = CliRunner().invoke(app, ["run", "--models", "haiku", "--n", "1"])
    assert again.exit_code == 0, again.output
    assert warning not in again.output and len(sent) == 3


def test_cli_names_the_run_that_froze_a_changed_prompt(monkeypatch, data):
    monkeypatch.setenv("FUZZY_EVAL_DATA", str(data.root))
    forbid_real_client(monkeypatch)
    first = execute(plan(data, n=1), MockClient(), data, DEFAULTS, REGISTRY)
    edit_task(data, "EX2", prompt="A different question about the memo.\n")
    refusal = f"EX2 v1: its prompt has changed since run {first.run_id}"

    dry = CliRunner().invoke(app, ["run", "--models", "haiku", "--dry-run", "--n", "1"])
    assert dry.exit_code == 0, dry.output
    assert refusal in " ".join(dry.stderr.split())
    assert [entry["task"].split()[0] for entry in json.loads(dry.stdout)] == ["EX1", "EX3"]

    priced = CliRunner().invoke(app, ["cost", "estimate", "--models", "haiku", "--offline"])
    assert priced.exit_code == 0, priced.output
    flat = " ".join(priced.output.split())
    assert refusal in flat and "2 tasks, " in flat

    ran = CliRunner().invoke(app, ["run", "--models", "haiku", "--mock", "--n", "1"])
    assert ran.exit_code == 0, ran.output
    flat = " ".join(ran.output.split())
    assert refusal in flat and "completed. 2 of 2 calls made" in flat
    (second,) = (
        path for path in (data.results_dir / "runs").iterdir() if path.name != first.run_id
    )
    saved, records = read_run(data.results_dir, second.name)
    assert [item.task_id for item in saved.skipped] == ["EX2"]
    assert {record.task_id for record in records} == {"EX1", "EX3"}


def test_call_cost_uses_each_models_prices_and_cache_rates():
    usage = Usage(input=1_000_000, output=1_000_000, cache_write=1_000_000, cache_read=1_000_000)
    assert call_cost(OPUS, usage, REGISTRY) == pytest.approx(4 + 20 + 5 + 0.20)
    assert call_cost(REGISTRY.models["sonnet"], usage, REGISTRY) == pytest.approx(
        2 + 10 + 2.5 + 0.1
    )
    assert call_cost(REGISTRY.models["fable"], usage, REGISTRY) == pytest.approx(8 + 40 + 10 + 0.2)
    searching = Usage(input=1000, web_searches=3)
    assert call_cost(OPUS, searching, REGISTRY) == pytest.approx(0.004 + 0.03)


def test_haiku_long_prompts_are_priced_at_the_higher_tier():
    short = Usage(input=40_000, cache_read=60_000, output=1000)  # prompt of exactly 100,000
    assert call_cost(HAIKU, short, REGISTRY) == pytest.approx(
        (40_000 * 0.10 + 60_000 * 0.01 + 1000 * 0.50) / 1e6
    )
    long = Usage(input=40_001, cache_read=60_000, output=1000)
    assert call_cost(HAIKU, long, REGISTRY) == pytest.approx(
        (40_001 * 0.50 + 60_000 * 0.05 + 1000 * 2.50) / 1e6
    )


def test_estimate_prices_a_cache_write_then_reads_plus_expected_output(data):
    calls = [c for c in plan(data, n=3).calls if c.task.id == "EX3" and c.model is OPUS]

    def count(request: dict) -> int:
        whole = len(request["messages"][0]["content"]) == 2
        return 2300 if whole else 2000  # 2,000 tokens of documents, 300 of prompt

    result = estimate(calls, count, DEFAULTS, REGISTRY, exact=True)
    (row,) = result.rows
    assert (row.calls, row.usage.input, row.usage.cache_write, row.usage.cache_read) == (
        3, 900, 2000, 4000,
    )  # fmt: skip
    out = DEFAULTS.expected_output_tokens
    first = (300 * 4 + 2000 * 5 + out * 20) / 1e6
    later = (300 * 4 + 2000 * 0.20 + out * 20) / 1e6
    assert result.cost_usd == pytest.approx(first + 2 * later)
    # The worst case assumes the cache expired every time and every call ran to the limit.
    worst = (300 * 4 + 2000 * 5 + DEFAULTS.max_tokens * 20) / 1e6
    assert result.worst_case_usd == pytest.approx(3 * worst)


def test_estimate_treats_a_prefix_too_short_to_cache_as_plain_input(data):
    calls = [c for c in plan(data, n=3).calls if c.task.id == "EX3" and c.model is OPUS]
    result = estimate(calls, lambda request: 400, DEFAULTS, REGISTRY, exact=True)
    (row,) = result.rows
    assert (row.usage.input, row.usage.cache_write, row.usage.cache_read) == (1200, 0, 0)


def test_estimate_prices_tool_calls_at_their_search_limit(data):
    calls = plan(data, models=[OPUS], n=1, tools=ToolSetting.SEARCH).calls[:1]
    result = estimate(calls, lambda request: 0, DEFAULTS, REGISTRY, exact=False)
    limit = DEFAULTS.tools["search"][0]["max_uses"]
    assert result.cost_usd == pytest.approx(
        limit * 0.01 + DEFAULTS.expected_output_tokens * 20 / 1e6
    )


def test_mock_client_is_deterministic_and_names_no_model(data):
    request = plan(data).calls[0].request.payload
    first, second = MockClient().send(request), MockClient().send(request)
    assert first.text == second.text == mock_text(request_sha256(request))
    other = MockClient().send({**request, "model": OPUS.id})
    assert other.text != first.text
    for model in REGISTRY.models.values():
        assert model.id not in first.text and model.name not in first.text.lower()
    assert first.usage[0].input == approximate_tokens(request) > 0


# --- command line ---------------------------------------------------------------------


def forbid_real_client(monkeypatch) -> None:
    def refuse(*args, **kwargs):
        raise AssertionError("the real API client must not be built here")

    monkeypatch.setattr(cli, "AnthropicClient", refuse)


def test_dry_run_prints_the_exact_requests_and_sends_and_writes_nothing(monkeypatch, data):
    monkeypatch.setenv("FUZZY_EVAL_DATA", str(data.root))
    forbid_real_client(monkeypatch)
    result = CliRunner().invoke(app, ["run", "--models", "haiku,opus", "--dry-run"])
    assert result.exit_code == 0, result.output
    printed = json.loads(result.stdout)
    tasks = {task.id: task for task in load_data(data).tasks}
    assert [(e["task"], e["model"], e["samples"]) for e in printed] == [
        ("EX1 v1", HAIKU.id, 1), ("EX1 v1", OPUS.id, 1), ("EX2 v1", HAIKU.id, 3),
        ("EX2 v1", OPUS.id, 3), ("EX3 v1", HAIKU.id, 3), ("EX3 v1", OPUS.id, 3),
    ]  # fmt: skip
    for entry in printed:
        task = tasks[entry["task"].split()[0]]
        # Nothing beyond the system prompt, the inputs and the task prompt.
        assert entry["request"] == expected_request(task, entry["model"], task.id != "EX1")
        assert entry["messages_sent_sha256"] == request_sha256(entry["request"])
    for never_sent in ("A strong answer", "With time and a half on 6 hours", "no real outcome"):
        assert never_sent not in result.stdout
    assert not data.results_dir.exists()


def test_dry_run_works_on_the_examples_without_a_data_directory(monkeypatch):
    forbid_real_client(monkeypatch)
    result = CliRunner().invoke(app, ["run", "--models", "fable", "--dry-run", "--n", "1"])
    assert result.exit_code == 0, result.output
    assert {entry["model"] for entry in json.loads(result.stdout)} == {"claude-fable-5-2"}


def test_cli_mock_run_writes_records_under_the_data_repo(monkeypatch, data):
    monkeypatch.setenv("FUZZY_EVAL_DATA", str(data.root))
    forbid_real_client(monkeypatch)
    result = CliRunner().invoke(app, ["run", "--models", "haiku,opus", "--mock", "--n", "3"])
    assert result.exit_code == 0, result.output
    assert "completed. 18 of 18 calls made, 0 failed" in result.output
    assert "mock client: no real spend" in result.output
    (run,) = (data.results_dir / "runs").iterdir()
    saved, records = read_run(data.results_dir, run.name)
    assert len(records) == 18 and saved.config.mock and saved.config.n == 3
    # The estimate saved with the run is the estimator's figure for the plan that ran, and it
    # is more than the expected output of those 18 calls alone.
    priced = estimate(plan(data, n=3).calls, approximate_tokens, DEFAULTS, REGISTRY, exact=False)
    output_alone = 9 * sum(
        call_cost(model, Usage(output=DEFAULTS.expected_output_tokens), REGISTRY)
        for model in (HAIKU, OPUS)
    )
    assert saved.config.estimated_usd == pytest.approx(priced.cost_usd)
    assert saved.config.estimated_usd > output_alone > 0
    # So is the worst case, which is what a real run is checked against.
    assert saved.config.worst_case_usd == pytest.approx(priced.worst_case_usd)
    assert saved.config.worst_case_usd > saved.config.estimated_usd


def test_cli_run_needs_a_data_directory_for_results(monkeypatch):
    forbid_real_client(monkeypatch)
    result = CliRunner().invoke(app, ["run", "--models", "haiku", "--mock"])
    assert result.exit_code == 1
    assert "Results never live in this repository" in result.output


def test_cli_real_run_needs_the_api_key_from_the_environment(monkeypatch, data):
    monkeypatch.setenv("FUZZY_EVAL_DATA", str(data.root))
    result = CliRunner().invoke(app, ["run", "--models", "haiku"])
    assert result.exit_code == 1
    assert "FUZZY_EVAL_API_KEY is not set" in result.output
    assert not data.results_dir.exists()


def test_cli_refuses_a_real_run_whose_estimate_is_over_the_cap(monkeypatch, data):
    class CountsOnly(MockClient):
        def __init__(self, *args, **kwargs) -> None:
            super().__init__()

        def send(self, request: dict) -> ModelResponse:
            raise AssertionError("nothing may be sent when the estimate is over the cap")

    monkeypatch.setenv("FUZZY_EVAL_DATA", str(data.root))
    monkeypatch.setattr(cli, "AnthropicClient", CountsOnly)
    monkeypatch.setattr(
        cli, "load_defaults", lambda: DEFAULTS.model_copy(update={"max_run_usd": 1})
    )
    result = CliRunner().invoke(app, ["run", "--models", "opus", "--n", "3"])
    assert result.exit_code == 1
    assert "over max_run_usd ($1.00). No model call was made." in result.output.replace("\n", " ")
    assert not data.results_dir.exists()


def between_expected_and_worst(data: DataRepo, arguments: list[str]):
    """Defaults whose cap the plan's expected cost is under and its worst case is over."""
    models = [
        REGISTRY.resolve(name) for name in arguments[arguments.index("--models") + 1].split(",")
    ]
    n = int(arguments[arguments.index("--n") + 1])
    priced = estimate(
        plan(data, models=models, n=n).calls, approximate_tokens, DEFAULTS, REGISTRY, exact=False
    )
    cap = (priced.cost_usd + priced.worst_case_usd) / 2
    assert priced.cost_usd < cap < priced.worst_case_usd
    return DEFAULTS.model_copy(update={"max_run_usd": cap}), priced


def test_cli_refuses_a_real_run_whose_worst_case_is_over_the_cap(monkeypatch, data):
    """Expected cost under the cap is not enough: the worst case has to fit as well."""
    sent = []

    class Recording(MockClient):
        def __init__(self, *args, **kwargs) -> None:
            super().__init__()

        def send(self, request: dict) -> ModelResponse:
            sent.append(request)
            return super().send(request)

    arguments = ["run", "--models", "opus", "--n", "3"]
    capped, priced = between_expected_and_worst(data, arguments)
    monkeypatch.setenv("FUZZY_EVAL_DATA", str(data.root))
    monkeypatch.setattr(cli, "AnthropicClient", Recording)
    monkeypatch.setattr(cli, "load_defaults", lambda: capped)
    result = CliRunner().invoke(app, arguments)
    assert result.exit_code == 1
    flat = " ".join(result.output.split())
    assert (
        f"the worst case of ${priced.worst_case_usd:,.2f} is over max_run_usd "
        f"(${capped.max_run_usd:,.2f}). No model call was made."
    ) in flat
    assert f"Expected ${priced.cost_usd:,.2f}" in flat
    assert sent == [] and not data.results_dir.exists()

    # The same plan as a mock run spends nothing, so it is not held to the worst case.
    mocked = CliRunner().invoke(app, [*arguments, "--mock"])
    assert mocked.exit_code == 0, mocked.output
    assert "No model call was made" not in mocked.output and "9 of 9 calls made" in mocked.output


def test_cli_real_run_whose_worst_case_is_exactly_the_cap_goes_ahead(monkeypatch, data):
    """The refusal is for a worst case over the cap. One that only reaches it may start."""
    arguments = ["run", "--models", "opus", "--n", "3"]
    calls = plan(data, models=[OPUS], n=3).calls
    worst = estimate(calls, approximate_tokens, DEFAULTS, REGISTRY, exact=True).worst_case_usd
    monkeypatch.setenv("FUZZY_EVAL_DATA", str(data.root))
    monkeypatch.setattr(cli, "AnthropicClient", lambda *args, **kwargs: MockClient())

    monkeypatch.setattr(
        cli, "load_defaults", lambda: DEFAULTS.model_copy(update={"max_run_usd": worst})
    )
    at_the_cap = CliRunner().invoke(app, arguments)
    assert at_the_cap.exit_code == 0, at_the_cap.output
    assert "No model call was made" not in at_the_cap.output
    assert "9 of 9 calls made" in at_the_cap.output

    just_under = DEFAULTS.model_copy(update={"max_run_usd": worst * (1 - 1e-9)})
    monkeypatch.setattr(cli, "load_defaults", lambda: just_under)
    over = CliRunner().invoke(app, arguments)
    assert over.exit_code == 1
    assert "No model call was made" in " ".join(over.output.split())


def test_cli_real_run_is_held_to_the_token_count_the_api_gives(monkeypatch, data):
    """A real run is priced from the API's count of its requests, not from their length."""

    class CountsHigh(MockClient):
        def __init__(self, *args, **kwargs) -> None:
            super().__init__()

        def count_tokens(self, request: dict) -> int:
            return 2_000_000

        def send(self, request: dict) -> ModelResponse:
            raise AssertionError("nothing may be sent when the worst case is over the cap")

    arguments = ["run", "--models", "haiku", "--n", "1"]
    monkeypatch.setenv("FUZZY_EVAL_DATA", str(data.root))
    monkeypatch.setattr(cli, "AnthropicClient", CountsHigh)
    monkeypatch.setattr(
        cli, "load_defaults", lambda: DEFAULTS.model_copy(update={"max_run_usd": 1})
    )
    by_length = estimate(
        plan(data, models=[HAIKU], n=1).calls, approximate_tokens, DEFAULTS, REGISTRY, exact=False
    )
    assert by_length.worst_case_usd < 1  # by its length alone, this plan would fit the cap

    result = CliRunner().invoke(app, arguments)
    assert result.exit_code == 1
    flat = " ".join(result.output.split())
    assert "is over max_run_usd ($1.00). No model call was made." in flat
    assert not data.results_dir.exists()
    # A mock run sends nothing to count, so it is priced by length and goes ahead.
    mocked = CliRunner().invoke(app, [*arguments, "--mock"])
    assert mocked.exit_code == 0, mocked.output


def test_cli_cost_estimate_says_when_a_run_would_be_refused(monkeypatch, data):
    monkeypatch.setenv("FUZZY_EVAL_DATA", str(data.root))
    forbid_real_client(monkeypatch)
    arguments = ["cost", "estimate", "--models", "opus", "--n", "3", "--offline"]
    fits = CliRunner().invoke(app, arguments)
    assert fits.exit_code == 0 and "would refuse" not in fits.output

    capped, _ = between_expected_and_worst(data, arguments)
    monkeypatch.setattr(cli, "load_defaults", lambda: capped)
    over = CliRunner().invoke(app, arguments)
    assert over.exit_code == 0, over.output
    flat = " ".join(over.output.split())
    assert "The worst case is over the cap, so `fe run` would refuse this plan" in flat


def test_cli_real_run_under_the_cap_goes_ahead(monkeypatch, data):
    monkeypatch.setenv("FUZZY_EVAL_DATA", str(data.root))
    monkeypatch.setattr(cli, "AnthropicClient", lambda *args, **kwargs: MockClient())
    result = CliRunner().invoke(app, ["run", "--models", "haiku", "--n", "1"])
    assert result.exit_code == 0, result.output
    assert "[3/3] EX3 v1 claude-haiku-5-5 sample 0: end_turn" in result.output
    assert "A failed call reports no usage" not in result.output
    (run,) = (data.results_dir / "runs").iterdir()
    assert read_run(data.results_dir, run.name)[0].config.mock is False


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        (["--models", "gpt"], "unknown model 'gpt'"),
        (["--models", "claude-opus"], "unknown model 'claude-opus'"),
        (["--models", "haiku", "--arms", "prompted"], "not built yet"),
        (["--models", "haiku", "--arms", "sideways"], "unknown arm"),
        (["--models", "haiku", "--suite", "replay"], "not built yet"),
    ],
)
def test_cli_rejects_models_and_arms_it_does_not_know(monkeypatch, arguments, message):
    forbid_real_client(monkeypatch)
    result = CliRunner().invoke(app, ["run", "--dry-run", *arguments])
    assert result.exit_code == 1
    assert message in result.output


def test_cli_run_with_nothing_ready_lists_why_and_exits_one(monkeypatch, data):
    monkeypatch.setenv("FUZZY_EVAL_DATA", str(data.root))
    forbid_real_client(monkeypatch)

    def wait(tasks):
        for task in tasks:
            task["status"] = "needs_inputs"

    rewrite_yaml(data.tasks_dir / "battery.yaml", wait)
    result = CliRunner().invoke(app, ["run", "--models", "haiku", "--mock"])
    assert result.exit_code == 1
    assert "Skipped 3 tasks that cannot run yet" in result.output
    assert "EX1 v1: status is needs_inputs" in result.output
    assert "nothing to run" in result.output

    estimate_result = CliRunner().invoke(app, ["cost", "estimate", "--models", "haiku,opus"])
    assert estimate_result.exit_code == 0
    flat = " ".join(estimate_result.output.split())
    assert "Skipped 3 tasks that cannot run yet" in flat
    assert "Models: haiku = claude-haiku-5-5, opus = claude-opus-5-5" in flat
    assert "0 tasks, 0 calls. Expected $0.00: no task in this suite is ready to run" in flat
    cap = f"Cap ${DEFAULTS.max_run_usd:,.2f} (max_run_usd)."
    assert cap in flat and "Worst" not in flat  # no empty table


def test_cli_cost_estimate_offline_prices_the_examples(monkeypatch):
    forbid_real_client(monkeypatch)
    arguments = ["cost", "estimate", "--models", "haiku,opus", "--n", "3", "--offline"]
    result = CliRunner().invoke(app, arguments)
    assert result.exit_code == 0, result.output
    made = plan(DataRepo(EXAMPLES_DIR), n=3)
    expected = estimate(made.calls, approximate_tokens, DEFAULTS, REGISTRY, exact=False)
    flat = " ".join(result.output.split())
    assert f"3 tasks, 18 calls. Expected ${expected.cost_usd:,.2f}" in flat
    cap = f"cap ${DEFAULTS.max_run_usd:,.2f} (max_run_usd)."
    assert f"worst case ${expected.worst_case_usd:,.2f}; {cap}" in flat
    assert "haiku = claude-haiku-5-5, opus = claude-opus-5-5" in flat
    assert "approximated at three characters per token" in flat


def test_cli_cost_estimate_counts_with_the_api_when_a_key_is_set(monkeypatch):
    counted = []

    class Counting(MockClient):
        def __init__(self, *args, **kwargs) -> None:
            super().__init__()

        def count_tokens(self, request: dict) -> int:
            counted.append(request)
            return 5000

    monkeypatch.setattr(cli, "AnthropicClient", Counting)
    result = CliRunner().invoke(app, ["cost", "estimate", "--models", "opus", "--n", "1"])
    assert result.exit_code == 0, result.output
    assert len(counted) == 3 and "counted by the API" in " ".join(result.output.split())


def test_path_helper_is_used(tmp_path: Path):
    assert run_dir(tmp_path, "r1") == tmp_path / "runs" / "r1"


# --- the real client, with the network stubbed out --------------------------------------


def api_message(text: str, stop_reason: str = "end_turn", **extra) -> Message:
    """A response in the SDK's own type, so these tests break if its fields are renamed."""
    usage = {"input_tokens": 100, "output_tokens": 20, **extra.pop("usage", {})}
    content = [*extra.pop("blocks", []), {"type": "text", "text": text}]
    return Message.model_validate(
        {
            "id": "msg_test",
            "type": "message",
            "role": "assistant",
            "model": "claude-haiku-5-5",
            "content": content,
            "stop_reason": stop_reason,
            "stop_sequence": None,
            "usage": usage,
            **extra,
        }
    )


class StubMessages:
    """Stands in for `client.messages`: replays canned responses and records what was sent."""

    def __init__(self, *responses) -> None:
        self.responses = list(responses)
        self.sent: list[dict] = []

    def stream(self, **params):
        self.sent.append(params)
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return _Stream(response)

    def count_tokens(self, **params):
        self.sent.append(params)
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


class _Stream:
    def __init__(self, message: Message) -> None:
        self._message = message

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> bool:
        return False

    def get_final_message(self) -> Message:
        return self._message


@pytest.fixture
def api(monkeypatch) -> AnthropicClient:
    monkeypatch.setenv("FUZZY_EVAL_API_KEY", "test-key-not-real")
    return AnthropicClient(max_retries=DEFAULTS.max_retries, max_pause_resumes=2)


def stub(client: AnthropicClient, *responses) -> StubMessages:
    messages = StubMessages(*responses)
    client._client = type("Stub", (), {"messages": messages})()
    return messages


def test_real_client_uses_only_the_harness_key_and_the_api_address(monkeypatch):
    with pytest.raises(Exception, match="FUZZY_EVAL_API_KEY is not set"):
        AnthropicClient(max_retries=5, max_pause_resumes=5)

    # Other Anthropic settings in the shell must not change the key or the destination.
    monkeypatch.setenv("FUZZY_EVAL_API_KEY", "test-key-not-real")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "some-other-key")
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "some-other-token")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://elsewhere.invalid")
    sdk = AnthropicClient(max_retries=5, max_pause_resumes=5)._client
    assert sdk.api_key == "test-key-not-real" and sdk.auth_token is None
    assert str(sdk.base_url).rstrip("/") == API_BASE_URL == "https://api.anthropic.com"
    assert sdk.max_retries == 5


def test_real_client_sends_the_request_as_planned_and_reads_the_response(api, data):
    request = plan(data).calls[-1].request.payload
    usage = {"cache_creation_input_tokens": 7, "cache_read_input_tokens": 9}
    messages = stub(api, api_message("The answer.", usage=usage))
    response = api.send(request)
    assert messages.sent == [request]
    assert response.text == "The answer." and response.stop_reason == "end_turn"
    assert response.model == "claude-haiku-5-5" and response.tool_calls == []
    assert response.usage == [Usage(input=100, output=20, cache_write=7, cache_read=9)]


def test_real_client_resumes_a_paused_turn_and_keeps_the_container(api, data):
    request = plan(data, tools=ToolSetting.SEARCH_CODE).calls[0].request.payload
    search = {
        "type": "server_tool_use",
        "id": "srvtoolu_1",
        "name": "web_search",
        "input": {"query": "alder lane"},
    }
    paused = api_message(
        "First part,",
        stop_reason="pause_turn",
        blocks=[search],
        container={"id": "container_1", "expires_at": "2026-12-18T00:00:00Z"},
        usage={"server_tool_use": {"web_search_requests": 2, "web_fetch_requests": 0}},
    )
    messages = stub(api, paused, api_message(" second part."))
    response = api.send(request)

    assert response.text == "First part, second part." and response.stop_reason == "end_turn"
    assert [(call.name, call.input) for call in response.tool_calls] == [
        ("web_search", {"query": "alder lane"})
    ]
    # One usage entry per API request, so each can be priced on its own.
    assert [(u.input, u.web_searches) for u in response.usage] == [(100, 2), (100, 0)]
    first, second = messages.sent
    assert "container" not in first and second["container"] == "container_1"
    assert second["messages"][:-1] == request["messages"]
    assert second["messages"][-1] == {"role": "assistant", "content": paused.content}
    assert len(request["messages"]) == 1  # the planned request itself is not changed


def test_real_client_stops_resuming_at_the_limit(api, data):
    request = plan(data).calls[0].request.payload
    pauses = [api_message("x", stop_reason="pause_turn") for _ in range(5)]
    messages = stub(api, *pauses)
    response = api.send(request)
    assert len(messages.sent) == 3  # the first request plus max_pause_resumes
    assert response.stop_reason == "pause_turn" and len(response.usage) == 3


def test_real_client_turns_every_failure_into_a_recorded_error(api, data):
    request = plan(data).calls[0].request.payload
    http = httpx2.Request("POST", f"{API_BASE_URL}/v1/messages")
    denied = httpx2.Response(401, request=http)
    failures = [
        (
            anthropic.AuthenticationError("bad key", response=denied, body=None),
            "AuthenticationError",
        ),
        (anthropic.APIConnectionError(request=http), "APIConnectionError: Connection error."),
        (httpx2.ReadError("stream dropped"), "ReadError: stream dropped"),
    ]
    for failure, message in failures:
        stub(api, failure)
        with pytest.raises(ClientError, match=message) as caught:
            api.send(request)
        assert caught.value.usage == []

    # Usage from requests that completed before the failure is kept, so it can be priced.
    stub(api, api_message("x", stop_reason="pause_turn"), httpx2.ReadError("dropped"))
    with pytest.raises(ClientError) as caught:
        api.send(request)
    assert [u.output for u in caught.value.usage] == [20]


def test_real_client_counts_tokens_with_the_fields_the_endpoint_accepts(api, data):
    request = plan(data).calls[-1].request.payload
    messages = stub(api, type("Count", (), {"input_tokens": 1234})())
    assert api.count_tokens(request) == 1234
    (sent,) = messages.sent
    assert "max_tokens" not in sent
    assert sent == {key: value for key, value in request.items() if key != "max_tokens"}
    stub(api, anthropic.APIConnectionError(request=httpx2.Request("POST", API_BASE_URL)))
    with pytest.raises(ClientError, match="APIConnectionError"):
        api.count_tokens(request)


def test_cli_run_with_a_failed_call_exits_one(monkeypatch, data):
    monkeypatch.setenv("FUZZY_EVAL_DATA", str(data.root))
    failing = MockClient(fail_when=lambda request: "harbor route is worth" in str(request))
    monkeypatch.setattr(cli, "AnthropicClient", lambda *args, **kwargs: failing)
    result = CliRunner().invoke(app, ["run", "--models", "haiku", "--n", "1"])
    assert result.exit_code == 1
    assert "completed. 3 of 3 calls made, 1 failed" in result.output
    assert "sample 0: error: MockError: simulated failure" in result.output
    # The total then holds an estimate, and the output says so.
    flat = " ".join(result.output.split())
    assert "A failed call reports no usage, so each one is counted at the estimated input" in flat
    assert "(usage_estimated in the records)" in flat
