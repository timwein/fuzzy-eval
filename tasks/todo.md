# Phase 1, steps 1 to 8: plan and verification rubric

The plan is `PHASE1.md`. This file tracks progress and holds the rubric each step is graded against.
Every rubric line names the test (or manual check) that proves it; each line was graded on its
own, by running only its tests. Nothing here refers to private data.

## Progress

- [x] Step 1: scaffold
- [x] Step 2: config, data path, privacy guard
- [x] Step 3: schemas and validation
- [x] Step 4: snapshots
- [x] Step 5: runner
- [x] Step 6: blind grading page
- [x] Step 7: scoring and report
- [x] Step 8: forecast record
- [x] Stop before step 9 with a cost estimate

## Rubric

### Step 1: scaffold

- [x] 1.1 `uv run fe --help` exits 0 and lists the commands. **Pass.** `test_cli.py`: `test_help_lists_commands`. Manual: the command exits 0 and lists every command, `forecast` included.
- [x] 1.2 `uv run ruff check .` and `uv run ruff format --check .` are clean. **Pass.** Manual: both commands are clean on all 50 files.
- [x] 1.3 `uv run pytest` passes with no network and no `FUZZY_EVAL_DATA`. **Pass.** Manual: 227 passed with both variables unset, again with both left set in the shell, and again inside a sandbox that denies all network access.
- [x] 1.4 `.gitignore` covers `results/`, `.env` and any path containing `fuzzy-eval-private`. **Pass.** Manual: `git check-ignore` matches `results/x.json`, `.env` and two paths that contain `fuzzy-eval-private`, and does not match a source file.
- [x] 1.5 CI runs lint, tests and the privacy check with no secrets and no data path. **Pass.** Manual: the workflow runs exactly those four commands and names no secret, key or data path; the same four pass locally in a clean environment. The action versions were the latest releases when checked. Regraded before the first push: the job's five commands pass in a fresh clone on a case-sensitive volume, with the variables GitHub Actions sets, in UTC and with no git identity. That run found two faults the first grading missed, both fixed: an action tag that does not exist, and five tests that failed once Typer forced colour (`test_cli.py`: `test_cli_output_stays_plain_when_typer_forces_a_terminal`). **The workflow's first run on GitHub is the pull request's.**

### Step 2: config, data path, privacy guard

- [x] 2.1 `config/models.yaml` holds exact IDs for the current Haiku, Sonnet, Opus and Fable models, confirmed against the API model list, with prices from the pricing page. **Pass.** `test_config.py`: `test_registry_lists_exact_ids_for_the_four_models`. The IDs matched the API's model list and the prices matched the pricing page, both on 2026-12-18. Live token counting later accepted both step 9 models.
- [x] 2.2 `config/defaults.yaml` holds `max_tokens`, default samples and `max_run_usd: 25`. **Pass.** `test_config.py`: `test_defaults_carry_the_phase_1_values`.
- [x] 2.3 Data path: unset means examples only; a missing directory is a clear error; a path inside this repo is a clear error. **Pass.** `test_config.py`: `test_data_path_unset_means_examples_only`, `test_data_path_outside_the_repo_is_used`, `test_data_path_that_does_not_exist_is_a_clear_error`, `test_data_path_inside_this_repo_is_a_clear_error`, `test_data_path_reached_through_a_symlink_is_still_caught`.
- [x] 2.4 Privacy check fails on a denylisted term (whole word, any case) and ignores the term inside a longer word. **Pass.** `test_privacy.py`: `test_denylisted_term_fails`, `test_denylist_ignores_case_and_spacing`, `test_denylist_matches_whole_words_only`.
- [x] 2.5 Privacy check fails on a file that contains a path under the data directory. **Pass.** `test_privacy.py`: `test_path_under_the_data_directory_fails`, `test_sibling_directory_with_a_longer_name_passes`, `test_home_relative_spelling_of_the_data_path_fails`.
- [x] 2.6 Privacy check fails on a private task ID or input ID. **Pass.** `test_privacy.py`: `test_private_task_and_input_ids_fail`, `test_private_ids_match_exact_tokens_only`.
- [x] 2.7 Privacy check passes on a clean repo, and with no data path at all (the CI case). **Pass.** `test_privacy.py`: `test_clean_repo_passes`, `test_no_data_directory_checks_structure_only`, `test_cli_passes_on_this_repo_without_a_data_directory`.
- [x] 2.8 `--staged` reads the index, so a staged term fails even when the working copy is clean. **Pass.** `test_privacy.py`: `test_staged_mode_reads_the_index_not_the_working_copy`, `test_staged_mode_checks_only_what_is_about_to_be_committed`.
- [x] 2.9 A tracked file under `results/` or named `.env` fails with no private data needed. **Pass.** `test_privacy.py`: `test_tracked_results_and_env_files_fail_without_any_private_data`.
- [x] 2.10 The pre-commit hook installs, blocks a bad commit, and does nothing in a checkout without the harness. **Pass.** `test_privacy.py`: `test_hook_installs_and_is_left_alone_when_foreign`, `test_hook_blocks_the_commit_when_the_check_fails`, `test_hook_does_nothing_in_a_checkout_without_the_harness`.
- [x] 2.11 The API key comes only from `FUZZY_EVAL_API_KEY`; a missing key is a clear error; no `.env` is read or written. **Pass.** `test_config.py`: `test_api_key_comes_from_the_environment_only`; `test_runner.py`: `test_cli_real_run_needs_the_api_key_from_the_environment`, `test_real_client_uses_only_the_harness_key_and_the_api_address`. Manual: nothing in `src/` or `pyproject.toml` loads a `.env` file, none exists, and none is tracked.

### Step 3: schemas and validation

- [x] 3.1 A duplicate ID and version is caught; the same ID with a new version is allowed. **Pass.** `test_validation.py`: `test_duplicate_id_and_version_is_caught`, `test_same_id_with_a_new_version_is_allowed`.
- [x] 3.2 An input missing from the manifest is caught. **Pass.** `test_validation.py`: `test_input_missing_from_the_manifest_is_caught`.
- [x] 3.3 A hash mismatch is caught. **Pass.** `test_validation.py`: `test_hash_mismatch_is_caught`.
- [x] 3.4 A missing answer key is caught. **Pass.** `test_validation.py`: `test_missing_answer_key_is_caught`.
- [x] 3.5 A `ready` task whose input has no snapshot is caught. **Pass.** `test_validation.py`: `test_ready_task_with_an_input_that_is_not_snapshotted_is_caught`.
- [x] 3.6 An unknown field or a bad enum value is caught, and the message names the file and task. **Pass.** `test_validation.py`: `test_bad_field_is_caught_and_names_the_file_and_task`.
- [x] 3.7 Draft-shaped files are listed as "not validated: module not built yet" and do not fail. **Pass.** `test_validation.py`: `test_draft_files_for_later_phases_are_listed_and_never_fail`.
- [x] 3.8 `fe validate` prints tasks by status, exits 1 on any issue and 0 otherwise. **Pass.** `test_validation.py`: `test_cli_prints_tasks_by_status_and_exits_zero_on_the_examples`, `test_cli_exits_one_and_lists_issues_and_draft_files`.
- [x] 3.9 The three example tasks (side-by-side, answer-key, forecast) validate, and their input hashes match. **Pass.** `test_validation.py`: `test_examples_validate_cleanly_and_can_all_run`. Manual: `uv run fe validate` exits 0 on the examples.

### Step 4: snapshots

- [x] 4.1 `fe snapshot add` copies the file, records the SHA-256, sets `status: ready` and `snapshot_date`. **Pass.** `test_snapshots.py`: `test_add_copies_the_file_and_fills_in_the_manifest_entry`, `test_cli_adds_a_snapshot_and_says_what_it_unblocked`.
- [x] 4.2 Comments and layout in the manifest survive the rewrite. **Pass.** `test_snapshots.py`: `test_add_leaves_the_rest_of_the_manifest_exactly_as_it_was`.
- [x] 4.3 After one byte changes, the runner refuses the dependent task and validation reports the mismatch. **Pass.** `test_snapshots.py`: `test_add_then_change_one_byte_and_the_runner_refuses_the_task`; `test_runner.py`: `test_a_task_whose_input_changed_is_left_out_of_the_plan`.
- [x] 4.4 Adding the same content again changes nothing; different content for a ready input is refused. **Pass.** `test_snapshots.py`: `test_adding_the_same_content_again_changes_nothing`, `test_a_ready_input_cannot_be_given_different_content`, `test_an_existing_different_file_is_never_overwritten`.
- [x] 4.5 An unknown input ID is a clear error. **Pass.** `test_snapshots.py`: `test_unknown_input_and_missing_file_are_clear_errors`.
- [x] 4.6 Tasks whose inputs are not all ready are skipped with a list that names the missing inputs. **Pass.** `test_snapshots.py`: `test_skip_list_names_every_reason`; `test_runner.py`: `test_cli_run_with_nothing_ready_lists_why_and_exits_one`.

### Step 5: runner

- [x] 5.1 The request holds the system prompt (with `as_of`), the documents in manifest order, and the task prompt, and nothing else. **Pass.** `test_runner.py`: `test_request_is_the_system_prompt_the_documents_and_the_task_prompt`, `test_documents_are_sent_in_manifest_order_and_hashed_in_that_order`, `test_no_sampling_parameters_and_no_tools_unless_the_run_asks`.
- [x] 5.2 `--dry-run` prints the exact request, sends nothing and writes nothing. **Pass.** `test_runner.py`: `test_dry_run_prints_the_exact_requests_and_sends_and_writes_nothing`, `test_dry_run_works_on_the_examples_without_a_data_directory`.
- [x] 5.3 Each record has every field in SPEC 4.3; `run.json` has the config and totals. **Pass.** `test_runner.py`: `test_example_suite_runs_on_two_mock_models_with_every_spec_field`.
- [x] 5.4 The example suite runs offline on two mock models. **Pass.** `test_runner.py`: `test_example_suite_runs_on_two_mock_models_with_every_spec_field`, `test_cli_mock_run_writes_records_under_the_data_repo`.
- [x] 5.5 A failed call writes a record with `error` set and the run continues. **Pass.** `test_runner.py`: `test_a_failed_call_writes_a_record_with_the_error_and_the_run_goes_on`, `test_real_client_turns_every_failure_into_a_recorded_error`.
- [x] 5.6 The run stops at the cost cap and `run.json` lists the calls that did not run. **Pass.** `test_runner.py`: `test_run_stops_at_the_cost_cap_and_lists_what_was_not_sent`.
- [x] 5.7 Cost: per-model prices, cache reads and writes, and the long-prompt price tier. **Pass.** `test_runner.py`: `test_call_cost_uses_each_models_prices_and_cache_rates`, `test_haiku_long_prompts_are_priced_at_the_higher_tier`; `test_config.py`: `test_long_prompt_tier_applies_above_the_threshold_only`.
- [x] 5.8 Samples default by grading method; `--n` overrides. **Pass.** `test_runner.py`: `test_samples_default_by_grading_method_and_n_overrides`.
- [x] 5.9 The tool setting comes from the run when given, otherwise from the task. **Pass.** `test_runner.py`: `test_tool_setting_comes_from_the_run_and_the_arm`.
- [x] 5.10 The cache marker is added only when a prefix repeats in the plan. **Pass.** `test_runner.py`: `test_documents_are_marked_for_caching_only_when_a_later_call_reuses_them`.
- [x] 5.11 Outputs of a private task are refused anywhere but the data repo's `results/`. **Pass.** `test_runner.py`: `test_private_task_outputs_are_refused_anywhere_but_the_data_repo_results`, `test_results_are_never_written_inside_this_repository`.
- [x] 5.12 The stored request hashes to `messages_sent_sha256`. **Pass.** `test_runner.py`: `test_example_suite_runs_on_two_mock_models_with_every_spec_field`, `test_dry_run_prints_the_exact_requests_and_sends_and_writes_nothing`.
- [x] 5.13 Models resolve to exact IDs from the registry; an unknown name is an error; the returned ID is recorded. **Pass.** `test_config.py`: `test_resolve_accepts_a_registry_name_or_an_exact_id_only`; `test_runner.py`: `test_cli_rejects_models_and_arms_it_does_not_know`, `test_returned_model_id_is_recorded_and_a_mismatch_is_counted`.
- [x] 5.14 `fe cost estimate` prices a planned run; a real run whose estimate exceeds the cap is refused. **Pass.** `test_runner.py`: `test_cli_cost_estimate_offline_prices_the_examples`, `test_estimate_prices_a_cache_write_then_reads_plus_expected_output`, `test_cli_refuses_a_real_run_whose_estimate_is_over_the_cap`, `test_cli_real_run_under_the_cap_goes_ahead`.
- [x] 5.15 The mock client is deterministic and keyed on the request hash. **Pass.** `test_runner.py`: `test_mock_client_is_deterministic_and_names_no_model`.

### Step 6: blind grading page

- [x] 6.1 The page is one file with no external URLs, and its content policy blocks network requests. **Pass.** `test_grading.py`: `test_page_is_one_file_that_loads_nothing_and_blocks_the_network`. Also checked in a real browser during step 6: the page ran under its content policy with no console errors.
- [x] 6.2 The page contains no model IDs; `key.json` is a separate file and is never embedded. **Pass.** `test_grading.py`: `test_page_says_nothing_about_which_model_wrote_what`.
- [x] 6.3 A/B order is random per item and reproducible from the seed in the key. **Pass.** `test_grading.py`: `test_ab_order_is_random_per_item_and_reproducible_from_the_seed`.
- [x] 6.4 Grading notes stay hidden until a choice is made. **Pass.** `test_grading.py`: `test_notes_are_held_back_until_the_page_script_reveals_them`. Also checked in a real browser: the notes are not in the page until Confirm is pressed, and the choice is locked from then on.
- [x] 6.5 Progress survives a reload; "Download grades" produces a file that `fe grade ingest` accepts. **Pass.** `test_grading.py`: `test_cli_builds_from_the_latest_real_run_and_ingests_the_download`. Also checked in a real browser: a reload restored the progress, and the JSON the Download button builds was accepted by `fe grade ingest`. **The browser's own file save was not triggered, and the page was not opened from `file://` or in Safari.**
- [x] 6.6 Ingest stores the grades and maps choices back to models through the key. **Pass.** `test_grading.py`: `test_ingest_stores_grades_and_maps_choices_back_through_the_key`, `test_ingest_accepts_a_partly_graded_page`.
- [x] 6.7 Ingest rejects an unknown grading ID, an unknown pair, a bad choice and a repeated pair. **Pass.** `test_grading.py`: `test_ingest_rejects_a_grades_file_that_does_not_match_its_key`, `test_ingest_rejects_files_it_cannot_read`, `test_ingest_does_not_overwrite_different_grades_unless_asked`.
- [x] 6.8 HTML in a model output is escaped. **Pass.** `test_grading.py`: `test_html_in_a_model_output_is_escaped`.
- [x] 6.9 Tasks without an output from both models are left out and listed. **Pass.** `test_grading.py`: `test_tasks_without_an_output_from_both_models_are_left_out_and_listed`.

### Step 7: scoring and report

- [x] 7.1 17 wins of 24 gives p < 0.05; 16 of 24 does not. **Pass.** `test_scoring.py`: `test_17_wins_of_24_is_significant_and_16_of_24_is_not`, `test_binomial_test_is_one_sided_and_exact`; `test_report.py`: `test_cli_score_says_when_the_candidate_beats_the_baseline`.
- [x] 7.2 The Wilson interval matches a hand-computed value. **Pass.** `test_scoring.py`: `test_wilson_interval_matches_hand_computed_values`.
- [x] 7.3 Ties are excluded; zero decided pairs gives an undefined score, not a crash. **Pass.** `test_scoring.py`: `test_ties_are_left_out_of_the_win_rate`, `test_no_decided_pair_gives_an_undefined_score_not_a_crash`.
- [x] 7.4 Brier score and skill over consensus match hand-computed values. **Pass.** `test_scoring.py`: `test_brier_score_and_skill_match_the_hand_computed_example`, `test_skill_is_negative_when_worse_than_consensus_and_undefined_when_consensus_is_perfect`.
- [x] 7.5 Bootstrap intervals are reproducible. **Pass.** `test_scoring.py`: `test_bootstrap_intervals_are_reproducible_and_bracket_the_estimate`.
- [x] 7.6 `fe report` writes Markdown and JSON with one row per capability (score, interval, n, models, change) and the spend. **Pass.** `test_report.py`: `test_report_has_a_row_per_capability_with_score_interval_n_models_and_change`, `test_report_spend_is_the_cost_of_the_months_real_runs`, `test_cli_score_and_report_follow_a_graded_run`, `test_report_leaves_out_mock_runs_and_other_months`.
- [x] 7.7 A Brier score with fewer than 50 forecasts is marked as not yet reportable. **Pass.** `test_report.py`: `test_report_holds_back_the_brier_score_until_fifty_forecasts_have_resolved`; `test_scoring.py`: `test_brier_score_is_reportable_only_from_fifty_resolved_forecasts`.

### Step 8: forecast record

- [x] 8.1 `fe forecast add` works from manual entry and from a task output. **Pass.** `test_forecasts.py`: `test_cli_add_by_hand_records_a_chat_forecast`, `test_a_forecast_from_a_task_output_takes_its_question_from_the_task`, `test_cli_add_from_a_task_needs_a_real_run_and_the_tasks_own_question`.
- [x] 8.2 `fe forecast resolve` records the outcome; `fe forecast list --due` shows what is due. **Pass.** `test_forecasts.py`: `test_three_forecasts_are_added_resolved_and_scored`, `test_list_due_shows_unresolved_forecasts_whose_date_has_arrived`, `test_list_with_nothing_recorded_or_nothing_due`.
- [x] 8.3 Three synthetic forecasts are added, resolved and scored. **Pass.** `test_forecasts.py`: `test_three_forecasts_are_added_resolved_and_scored`.
- [x] 8.4 A probability outside 0 to 1 is rejected; resolving twice is refused; an unknown ID is an error. **Pass.** `test_forecasts.py`: `test_cli_rejects_a_probability_outside_0_to_1`, `test_a_forecast_the_record_cannot_hold_is_rejected`, `test_a_stated_probability_outside_0_to_1_is_rejected`, `test_resolving_twice_is_refused_and_an_unknown_id_is_an_error`.
- [x] 8.5 Other records are unchanged when one is resolved. **Pass.** `test_forecasts.py`: `test_resolving_one_forecast_leaves_every_other_line_as_it_was`.

### Across all steps

- [x] X.1 `fe privacy-check` passes against the real denylist and IDs. **Pass.** Manual: `uv run fe privacy-check` with the real data path set reports no findings on all 63 files, and the pre-commit hook passed on every commit.
- [x] X.2 No test touches the network or reads the real data path. **Pass.** `conftest.py` unsets both variables and blocks `socket.connect` for every test; the suite also passes inside a no-network sandbox; no test reads either variable except to set or clear it.
- [x] X.3 Nothing in the data repo was written or changed during this build. **Pass.** Manual: in the data repo, `git status --ignored` is empty, there is no commit and no modified file or directory since this build began, and there is no `results/` directory. The status checks themselves made git create and remove its own lock file, which updated the timestamp of the `.git` directory and nothing else.

## Review

Graded on 2026-12-18 at the end of step 8. All 70 rubric lines pass: 67 step lines, each run on
its own, and the 3 lines that cut across steps. The suite had 227 tests then and has 228 now.

Line 1.5 was regraded before the first push, by running the CI job's commands in a fresh clone
under GitHub's environment. The first grading had passed it on weaker evidence and missed two
faults, which are fixed.

### Not verified

- **CI on GitHub.** The workflow's first run there is the pull request's. Its commands pass in
  a fresh clone under GitHub's environment.
- **A real model call.** No generation request has been sent; that is step 9. The API has
  accepted the harness's requests for token counting only (both step 9 models, with and without
  the tool definitions), which checks the key, the model IDs and the request fields, but not
  streaming or the response handling against a live response.
- **The grading page's file save.** The Download button's output was checked, the browser's own
  save was not, and the page was not opened from `file://` or in Safari. "Show as text" is the
  fallback if a download does not appear.

### Decisions made where the spec was silent (to confirm)

1. A task runs only when its `status` is `ready` and every input is snapshotted with a matching
   hash. After `fe snapshot add`, the owner sets `status: ready`; `fe validate` and
   `fe snapshot add` say which tasks are waiting only on that.
2. Privacy check: IDs match as whole tokens, case-sensitive; denylist terms as whole words, any
   case. It also covers untracked files that are not ignored, and fails on a tracked `results/`
   path or `.env` with no private data needed.
3. Capability names in task files: the spec lists eight capabilities but not their spellings;
   `multi_order_reasoning` and `market_macro_judgment` are this build's choice.
4. One task file per module, and the suite name is the module name.
5. `fe snapshot add` keeps an existing `snapshot_date`, never overwrites a different file, and
   refuses new content for an input that is already ready.
6. Run defaults: `effort: high` for every model, `max_tokens: 32000`, an expected 10,000 output
   tokens per call for estimates, `max_run_usd: 25`. No sampling parameters. No server-side model
   fallback, so a refusal is recorded as a refusal rather than answered by another model.
7. A document's title is its snapshot file name. A document that does not end in a line break is
   given one.
8. The system prompt `neutral-v1` is one line: today's date. Review it before the first real run.
9. The API client pins the API address, passes only the harness's key, and turns tracing off.
10. The cache marker is added only when the same documents are sent again for the same model.
    Caches are per model, so the saving is across samples, not across models.
11. Calls are sent one at a time. A run stops after 3 failed calls in a row, and at the cost cap.
    The cap check before a run uses the expected estimate, not the worst case.
12. `--mock` runs are flagged and are left out of reports, default run selection and forecasts.
13. Grading: `--compare` takes the baseline first and the candidate second; only side-by-side
    tasks, the default arm and the first sample are paired; partial grades are accepted;
    replacing stored grades needs `--replace`; an output that names a compared model is flagged,
    not dropped.
14. `fe score` scores side-by-side grades and lists the grading methods it did not score.
15. Report: one row per capability and model pair, plus a row for all capabilities. "Change" is
    measured against the most recent earlier report. A month is the UTC month a run was made in.
    A pair graded on two pages counts once, and the later page wins.
16. Verdicts are the owner's, read from `results/reports/<month>.verdicts.yaml`. Drafting them
    with a model is not built.
17. A Brier score is held back, in the Markdown and the JSON, until 50 forecasts have resolved.
    **Skill over consensus is shown at any n, with its n and interval, because the spec sets no
    threshold for it.** Say if it should wait for 50 as well.
18. Bootstrap intervals are percentile intervals from 2,000 resamples with a fixed seed.
19. Forecasts are scored per model and per tools on or off. The record is cumulative, and a
    month's report scores it as it stood at the end of that month.
20. A forecast from a task output is read from the default arm and the first sample unless
    `--sample` says otherwise. The probability is read only from the output's last
    "Probability: 0.NN" line (or "NN%"); anything looser needs `--probability`.
21. A forecast entered by hand needs `--tools on|off` and a model from `config/models.yaml`. A
    consensus needs its probability, source and date together.
22. A forecast is resolved once. A wrong resolution is corrected by editing its line.
23. "Due" in `fe forecast list --due` is measured against the local date.

### Not built in steps 1 to 8

The answer-key judge, rank-correlation scoring, batch mode, model-drafted verdicts, and a check
across runs that a task's prompt has not changed in place (it is checked when a grading page is
built and when a forecast is read from an output).

### Files changed that this build did not create

- `SPEC.md`: the example task and input identifiers are synthetic ones.
- `README.md`: the key variable is `FUZZY_EVAL_API_KEY`; the hook install line and a note that no
  `.env` file is read were added.
- `.gitignore`: rewritten to cover `results/`, `.env`, any path containing `fuzzy-eval-private`,
  and build and cache directories.
- The shared git hooks directory has a `pre-commit` hook that runs the privacy check. It does
  nothing in a checkout that lacks the harness.

# Review fixes after phase 1: plan and verification rubric

A review of steps 1 to 8 found five thin spots. This change fixes them. Every rubric line was
graded on 2026-12-18 against the test or command named beside it.

## Plan

- [x] F1 Privacy check: file names, more spellings of the data path, commit messages.
  `privacy.py`, `cli.py` (`privacy-check`), `tests/test_privacy.py`, `README.md`, `SPEC.md`
  section 3.
- [x] F2 Replace the assertion in `tests/test_runner.py` that compared a value with itself.
- [x] F3 A model that is being compared cannot be the grader. `grading/pairs.py`,
  `grading/ingest.py`, `grading/page.py`, `tests/test_grading.py`, `SPEC.md` section 6.1.
- [x] F4 `fe run` refuses a task whose prompt changed without a new version. `runner/run.py`,
  `io/results.py`, `tests/test_runner.py`, `tests/test_forecasts.py`, `SPEC.md` section 5.
- [x] F5 Cost cap: a failed call counts its estimated input tokens, and a real run is refused
  up front on the worst-case estimate. `runner/run.py`, `schemas/runs.py`, `cli.py`,
  `config/defaults.yaml` (comment), `SPEC.md` sections 4.3 and 5, `tests/test_runner.py`.

## Rubric, graded

### F1: privacy check (`tests/test_privacy.py`: 70 tests, 33 before)

- [x] 1.1 A file whose name holds a denylisted term fails, whether its words are joined by
  spaces, hyphens, underscores or dots, in any case. PASS:
  `test_denylisted_term_in_a_file_name_fails`, six names.
- [x] 1.2 A file whose name holds a private ID fails, as written and with `-` in place of `_`.
  PASS: `test_private_id_in_a_file_name_fails`, six names.
- [x] 1.3 Part of a word in a file name is not a match. PASS:
  `test_part_of_a_word_in_a_file_name_is_not_a_match`, eight names.
- [x] 1.4 The finding names the file and says the match is in its name. Staged mode checks
  names too. PASS: the 1.1 test reads the finding; `test_staged_mode_checks_file_names_too`.
- [x] 1.5 `$HOME/...` and `${HOME}/...` spellings of the data path fail. PASS:
  `test_home_relative_spelling_of_the_data_path_fails`, three spellings.
- [x] 1.6 A `../` path that ends in the data directory fails, with one `../` or several. A
  sibling directory with a longer name passes. PASS:
  `test_relative_spelling_of_the_data_path_fails`, `test_relative_paths_to_other_places_pass`.
- [x] 1.7 A data path that ends a sentence fails. The same path with a file extension added is
  a different name and passes. PASS:
  `test_data_path_that_ends_a_sentence_fails_and_a_longer_name_does_not`.
- [x] 1.8 `fe privacy-check --message FILE` fails on a denylisted term, a private ID or a data
  path in a commit message, names the line, and passes a clean message. PASS:
  `test_commit_message_is_checked_and_the_line_is_named`,
  `test_cli_checks_a_commit_message_file`.
- [x] 1.9 Text below git's scissors line is ignored. Comment lines above it are checked. PASS:
  `test_text_below_the_scissors_line_is_left_to_the_file_check`. Only the line git writes (a
  comment mark, then the scissors) cuts the message. *Superseded in part three (F9): git
  keeps that text unless the commit was started with `-v`, so every line is now checked.*
- [x] 1.10 With no data directory, the message check passes and says that nothing private was
  checked. PASS:
  `test_cli_message_check_without_a_data_directory_says_nothing_private_was_checked`.
- [x] 1.11 `--install-hook` installs `pre-commit` and `commit-msg`. A hook that is not ours is
  left alone and named. Installing again is fine. PASS:
  `test_hooks_install_and_one_that_is_not_ours_is_left_alone`, `test_cli_installs_both_hooks`.
- [x] 1.12 The `commit-msg` hook blocks a commit when the check fails, hands the check the
  message file, and does nothing in a checkout without the harness or with an older one.
  PASS: `test_commit_msg_hook_hands_over_the_message_and_blocks_when_the_check_fails`,
  `test_pre_commit_hook_blocks_the_commit_when_the_check_fails` (older harness),
  `test_hooks_do_nothing_in_a_checkout_without_the_harness`. By hand: the installed hook,
  run on a message that holds a private ID, exits 1; on a clean message, 0.
- [x] 1.13 `fe privacy-check` passes on this repo with no data directory (the CI case) and with
  the real one (manual). PASS: `test_cli_passes_on_this_repo_without_a_data_directory`; with
  the real data directory, "privacy-check passed: 64 files, no findings".
- [x] 1.14 The privacy tests that were there before still pass, with the hook tests updated for
  the second hook. PASS: all 70 pass.

### F2: the empty assertion

- [x] 2.1 The test compares the saved estimate with one worked out separately from the same
  plan, and it fails when the estimate is not saved. PASS:
  `test_cli_mock_run_writes_records_under_the_data_repo`; with the saved value forced to 0 the
  test fails ("assert 0.0 == 1.858...").

### F3: the grader (`tests/test_grading.py`: 46 tests, 34 before)

- [x] 3.1 `fe grade ingest` rejects a grades file whose grader is either compared model, by ID
  or registry name, in any case. Nothing is stored. PASS:
  `test_ingest_rejects_a_grader_that_is_one_of_the_models_compared`, five graders;
  `test_cli_refuses_a_grader_that_is_being_compared_at_build_and_at_ingest`.
- [x] 3.2 A person and a third model are accepted as graders. PASS:
  `test_ingest_accepts_a_person_or_a_model_outside_the_comparison`, four graders.
- [x] 3.3 `fe grade build` refuses to build a page whose grader is one of the compared models.
  PASS: `test_a_page_is_not_built_for_a_grader_that_is_one_of_the_models_compared` and the CLI
  test in 3.1. Grades that reach the store some other way are refused when read back:
  `test_stored_grades_by_a_compared_model_are_not_scored`.

### F4: a changed prompt

- [x] 4.1 After a real run, a task whose prompt changed without a new version is skipped by
  `fe run`, `fe cost estimate` and `--dry-run`, with the earlier run named. Other tasks run.
  PASS: `test_a_prompt_changed_after_a_real_run_needs_a_new_version`,
  `test_cli_names_the_run_that_froze_a_changed_prompt`.
- [x] 4.2 With a new version, the task runs. PASS: same test.
- [x] 4.3 With the original prompt restored, the task runs. PASS: same test.
- [x] 4.4 A mock run does not freeze a prompt, and neither does a call that failed. PASS:
  `test_mock_runs_and_failed_calls_do_not_freeze_a_prompt`,
  `test_a_run_that_stopped_before_its_first_call_freezes_nothing`.
- [x] 4.5 With no results yet, nothing is refused. PASS: first assertion of the 4.1 test, and
  `test_dry_run_works_on_the_examples_without_a_data_directory`.

### F5: the cost cap (`tests/test_runner.py`: 58 tests, 51 before)

- [x] 5.1 A failed call's record counts the estimated input tokens of the request that failed,
  priced at the model's input rate, and is marked `usage_estimated`. PASS:
  `test_a_failed_call_writes_a_record_with_the_error_and_the_run_goes_on`.
- [x] 5.2 Usage the API did report for a failed call is kept and added to. PASS:
  `test_partial_usage_from_a_failed_resume_is_still_recorded_and_priced`.
- [x] 5.3 A successful call's usage is the API's own, with `usage_estimated` false. PASS:
  `test_example_suite_runs_on_two_mock_models_with_every_spec_field`.
- [x] 5.4 Run totals and the cap include the estimate. PASS:
  `test_failed_calls_count_toward_the_cost_cap` and the totals lines of the 5.1 test. With the
  estimate removed, all three tests fail.
- [x] 5.5 A real run whose worst-case estimate is over `max_run_usd` is refused before any model
  call is made, including one whose expected estimate is under the cap. PASS:
  `test_cli_refuses_a_real_run_whose_worst_case_is_over_the_cap` (expected under, worst over),
  `test_cli_refuses_a_real_run_whose_estimate_is_over_the_cap` (both over). With the old
  comparison restored, the first of these fails.
- [x] 5.6 A real run whose worst case is under the cap goes ahead. A mock run is never refused.
  PASS: `test_cli_real_run_under_the_cap_goes_ahead`; the mock half of the 5.5 test.
- [x] 5.7 `fe cost estimate` says when `fe run` would refuse the plan. PASS:
  `test_cli_cost_estimate_says_when_a_run_would_be_refused`.
- [x] 5.8 `SPEC.md` sections 4.3 and 5 describe the new field and the cap rule, and the
  every-field test knows the new field. PASS: read; `SPEC_FIELDS` holds `usage_estimated`.

### Across the change

- [x] X.1 `uv run ruff check .`, `uv run ruff format --check .` and `uv run pytest` pass with no
  data directory and no key, and no test is skipped. PASS: 284 passed, 0 skipped, exit 0. Each
  of the six commits also passes on its own, checked out one at a time (228, 265, 265, 277,
  281, 284 tests).
- [x] X.2 `uv run fe privacy-check` passes with the real data directory. PASS: 64 files, no
  findings. `fe validate` on the real data: no issues.
- [x] X.3 The commands still work end to end on the examples with the mock client. PASS, on a
  copy of `examples/`: validate, estimate, dry run (wrote nothing), run (18 of 18 calls, 25
  fields a record), grade build (no model name and no outside address in the page), ingest,
  score, report. A compared model as grader was refused and nothing stored. With the copy's
  run marked as real and one prompt edited in place, estimate and run skipped that task and
  named the run; with its version bumped it ran.
- [x] X.4 CI passes on the pull request. PASS: both checks passed on the pull request's first
  push.

## Review

**What was checked by hand, beyond the tests.** With the real data directory: an untracked
file named after a denylisted term, one named after a private ID, and a file holding the data
path spelled four ways each produced a finding, and a sibling directory with a longer name
produced none. The probe files were removed. Both hooks ran on every commit of this change.

**Not covered. Each is a known limit, not an oversight.**

- No hook sees a pull request's title or description, or a commit message written on the
  hosting site. `git commit --no-verify` skips both hooks.
- In file names, words run together (`AcmeCorp.md`) are not split, and an ID with no letter in
  it is not looked for.
- Only the prompt is frozen at run time. A changed inputs list or grading spec is not caught.
- Output written before a call failed is not known and is not counted. The in-run stop is
  checked before each call, so the call that crosses the cap is not cut short.
- A call the API rejected outright is still counted at its input estimate. The record says so.
- The grader check compares names. A grades file can still claim to come from a person.
- No real model call has been made. Step 9 is the first.

**Decisions made where the request was silent.**

1. A `../` path is compared with every tail of the data directory's path, so `../<its name>`
   is a finding wherever it is written.
2. In a commit message, comment lines are checked, and only git's own scissors line cuts it.
   *Superseded in part three (F9): nothing cuts it.*
3. The `commit-msg` hook does nothing unless the checkout's privacy module says it can check a
   message, because the hooks directory is shared with older checkouts.
4. Stored grades by a compared model stop `fe score` and `fe report` with an error. They are
   not skipped quietly.
5. The first real run with an output freezes a prompt. A results file that cannot be read
   stops planning, with the file named, instead of being passed over. *Superseded in part
   three (F11): it stops a real run only, and the records that can be read are still used.*
6. A failed call is estimated at three characters per token, at the input price, in mock runs
   too.
7. `run.json` now also records the worst case the run was allowed on (`worst_case_usd`).
8. The worst-case refusal applies to real runs only. A mock run spends nothing.

# Review fixes, part two: two forecast guards

Two smaller gaps from the same review, added to the same pull request on 2026-12-18. Every
rubric line was graded that day against the test or command named beside it.

## Plan

- [x] F6 A task that is scored as a forecast must say what it resolves on. `schemas/tasks.py`,
  `tests/test_validation.py`, `SPEC.md` section 4.1.
- [x] F7 A forecast is not resolved before its date unless `--force` is given. `forecasts.py`,
  `cli.py` (`forecast resolve`), `tests/test_forecasts.py`, `SPEC.md` sections 4.5 and 9.

## Rubric, graded

### F6: a forecast task needs a `resolves` block (`tests/test_validation.py`: 26 tests, 20 before)

- [x] 6.1 A task whose method is `brier` or `consensus_skill` and that has no `resolves` block,
  left out or null, is an issue: `fe validate` exits 1 and names the file, the task and the rule.
  PASS: `test_a_forecast_task_without_a_resolves_block_is_caught` (both methods, both ways of
  leaving it out), `test_cli_fails_a_forecast_task_without_a_resolves_block`. With the rule
  switched off, all five fail; with `consensus_skill` left out of it, its two cases fail.
- [x] 6.2 Such a task is not loaded, so it cannot be run or estimated. PASS: last assertion of
  the first test in 6.1. By hand on a copy of `examples/`: `fe cost estimate` planned 2 tasks.
- [x] 6.3 The same task with its `resolves` block passes. A task with another method passes with
  a `resolves` block and without one. PASS:
  `test_a_resolves_block_is_optional_for_the_other_methods`,
  `test_examples_validate_cleanly_and_can_all_run`.
- [x] 6.4 The examples still validate, and `SPEC.md` 4.1 states the rule. PASS: the second test
  in 6.3; read.

### F7: no early resolution without `--force` (`tests/test_forecasts.py`: 41 tests, 39 before)

- [x] 7.1 Before its resolution date, `fe forecast resolve` exits 1, names the date and
  `--force`, and leaves the record byte for byte as it was. PASS:
  `test_a_forecast_is_not_resolved_before_its_date_unless_forced`. With the check switched off,
  three tests fail.
- [x] 7.2 On its resolution date and after it, a forecast resolves without `--force`. PASS: same
  test (due today, and 30 days overdue). With the check made to refuse on the date itself, two
  tests fail.
- [x] 7.3 With `--force` an early outcome is recorded, and the command says it was early. PASS:
  same test, and `test_three_forecasts_are_added_resolved_and_scored`, where the forced outcome
  is scored with the other two. With `--force` ignored, three tests fail.
- [x] 7.4 `--force` changes nothing else: an unknown ID, a second resolution, a bad outcome and a
  damaged record are refused as before. PASS: same test, and
  `test_a_damaged_record_is_reported_not_rewritten`.
- [x] 7.5 The date is the same "today" that `fe forecast list --due` uses. PASS: last part of
  the 7.1 test, which moves that date on by a day. With the system clock read directly instead,
  it fails. A caller that passes its own moment is judged by that moment:
  `test_an_early_resolution_is_judged_by_the_moment_it_is_given`.
- [x] 7.6 `SPEC.md` 4.5 and the command summary describe it. PASS: read.

### Across both

- [x] Y.1 `ruff check`, `ruff format --check` and `pytest` pass with no data directory and no
  key, and no test is skipped. PASS: 292 passed, 0 skipped, exit 0.
- [x] Y.2 `fe privacy-check` and `fe validate` pass with the real data directory. PASS: 64 files,
  no findings; no issues.
- [x] Y.3 CI passes on the pull request. PASS: both checks passed on the commit that added
  the two guards.

## Review

**Checked by hand, on a copy of `examples/`.** With the `resolves` block taken out of the
forecast example, `fe validate` exited 1 and named the task. A forecast added for a later date
was refused today with the record unchanged, recorded with `--force`, and refused a second time.

**Decisions made where the request was silent.**

1. A forecast task is one whose method is `brier` or `consensus_skill`. Both are scored from
   the forecast record, which takes its question, date and source from the `resolves` block.
2. The rule sits in the task schema, next to the answer-key rule, so every reader of a task file
   applies it. A task that breaks it is reported and left out, like any other schema error.
3. "Before its date" means today is earlier than the resolution date. On the date itself the
   outcome is accepted.
4. An outcome recorded with `--force` is scored like any other. Nothing in the record marks it
   as forced; its `resolved_at` is earlier than its `resolution_date`, which shows it.

**Not covered.** `fe forecast list` and the report do not flag an outcome that was recorded
early. Timestamps in the record are in UTC and "today" is the local date, so near midnight the
two can name different days.

# Review fixes, part three: what an independent review found

An independent reviewer read the first nine commits of this branch and tried to break them.
The two forecast guards of part two came after and were not part of that review.
It found nothing that blocks a merge, five things worth fixing, seven smaller ones, and seven
behaviours that no test held in place. Each one was first reproduced with a failing test, then
fixed or written down as a limit. One more fault turned up on the way (F12).

## Plan

- [x] F8. Find a private term inside an identifier or a slug, in file contents and commit
  messages as in file names.
- [x] F9. Read every line of a commit message file, and say so when a finding is on a line
  git may have written.
- [x] F10. Do not let a possessive hide a term in a file name.
- [x] F11. Keep planning when an earlier results file is damaged, and refuse a real run until
  it is fixed. Read a run's records from the directory its summary is in.
- [x] F12. Split results files at line feeds only.
- [x] F13. Name the stored grades file that cannot be scored.
- [x] F14. Pin the behaviours the tests did not hold.
- [x] F15. Write down the limits that stay.

## Rubric, graded

Each line says what must be true, then how it was shown.

**F8. A term is found by its words**

- [x] 8.1 A denylisted term inside an identifier, a path or a slug in a file's text fails the
  check, on the right line. PASS: `test_denylisted_term_inside_an_identifier_or_a_slug_fails`
  (6 cases).
- [x] 8.2 A private ID inside an identifier, or spelled with other separators, fails. PASS:
  `test_private_id_inside_an_identifier_or_a_slug_fails` (6 cases).
- [x] 8.3 Part of a longer word is still not a match, IDs keep their case, and an ID with no
  letter in it is only looked for as written. PASS: `test_denylist_matches_whole_words_only`,
  `test_private_ids_match_exact_tokens_only`,
  `test_file_names_drop_apostrophes_and_ignore_ids_without_a_letter`.
- [x] 8.4 The same holds in a commit message. PASS:
  `test_a_message_that_names_a_private_file_fails`.
- [x] 8.5 A term with punctuation inside it is found by its words, and a term with no letter or
  digit is still found as written. PASS: `test_a_term_with_punctuation_is_found_by_its_words`.
- [x] 8.6 A finding is one line of output and shows the text as it was written. PASS:
  `test_a_finding_is_reported_on_one_line_as_the_text_wrote_it`.
- [x] 8.7 Nothing that matched before stopped matching. PASS: the earlier patterns are kept and
  the new ones added beside them; every earlier privacy test passes unchanged, apart from two
  inputs (`Quuxley_2`, `ZQ7_old`) that moved from "no match" to "match" on purpose.
- [x] 8.8 This repository and its commit messages still pass with the real private terms. PASS:
  `fe privacy-check`, 64 files, no findings; each of the 30 messages on this branch and on main
  checked with `--message`, none flagged.

**F9. The whole message file**

- [x] 9.1 Text below a scissors line is checked, whatever mark starts the line and whoever
  wrote it. PASS: `test_every_line_of_the_message_file_is_checked` (5 marks).
- [x] 9.2 Comment lines are checked. PASS: the same test.
- [x] 9.3 When a finding is on a comment line or below a scissors line, the output says that
  git may drop such lines and how to commit without them. It says nothing of the kind for a
  finding in the author's own words. PASS: `test_cli_says_when_a_finding_is_on_a_line_git_wrote`.

**F10. Possessives**

- [x] 10.1 A term followed by an apostrophe in a file name is found, in the whole-repo check
  and in the staged check. PASS: `test_a_possessive_in_a_file_name_does_not_hide_the_term`
  (5 cases, straight and curly apostrophes, a term and an ID).
- [x] 10.2 A term listed with an apostrophe is found with it, without it, or with it written
  as a hyphen. A term listed without one is found in a name that has one. PASS:
  `test_file_names_drop_apostrophes_and_ignore_ids_without_a_letter`.

**F11. Damaged results**

- [x] 11.1 A record cut off mid-write, even inside a character, is reported with its file and
  line and with what to do about it. The records before it still freeze their prompts. PASS:
  `test_a_record_cut_off_mid_write_is_reported_and_the_rest_still_count`.
- [x] 11.2 Any other line that is not a record is reported by line, and several by their count.
  A task whose records can still be read is still held to its prompt. PASS:
  `test_damaged_records_are_reported_by_line_and_the_others_are_used`.
- [x] 11.3 A damaged `run.json`, and records left without one, are reported, and their records
  are not used. A directory with neither file is not a run. PASS:
  `test_a_damaged_run_summary_is_reported_and_its_records_are_not_trusted`,
  `test_records_left_without_their_run_summary_are_reported`.
- [x] 11.4 A real run is refused while anything is listed, before any model call, and writes
  nothing. A dry run, a mock run and an offline estimate go ahead and print the warning. With
  the cut-off line deleted, the real run goes ahead. PASS:
  `test_cli_refuses_a_real_run_while_earlier_results_cannot_be_read`.
- [x] 11.5 A renamed run directory still freezes its prompts, and is named as it is on disk.
  PASS: `test_a_renamed_run_directory_still_freezes_its_prompts`.
- [x] 11.6 Reading the damaged run itself, for grading or scoring, still fails, with an error
  that says why. PASS: the last lines of 11.1's test.

**F12. Line feeds only**

- [x] 12.1 A model output holding U+2028, U+2029 and U+0085 is written and read back whole, and
  its run still freezes prompts. PASS: `test_an_output_with_unusual_line_breaks_is_read_back_whole`.
  Before the fix the run could not be read at all.
- [x] 12.2 A forecast question holding them is read back whole, and resolving another forecast
  leaves its line as it was, byte for byte. PASS:
  `test_a_question_with_unusual_line_breaks_is_kept_whole`.

**F13. The grades file is named**

- [x] 13.1 Stored grades that break a rule stop `fe score` with an error that gives the file,
  for a grader that is a compared model and for any other fault. PASS:
  `test_stored_grades_by_a_compared_model_are_not_scored`,
  `test_cli_score_names_the_stored_grades_it_cannot_score`.

**F14. Behaviours now pinned**

- [x] 14.1 In a checkout without the harness neither hook runs the check. PASS:
  `test_hooks_do_nothing_in_a_checkout_without_the_harness`: a stand-in `uv` that would fail
  the commit is never called.
- [x] 14.2 A missing `uv` blocks the commit, in both hooks. PASS:
  `test_hooks_block_the_commit_when_uv_is_missing`.
- [x] 14.3 A worst case that only reaches the cap may start; a hair over is refused. PASS:
  `test_cli_real_run_whose_worst_case_is_exactly_the_cap_goes_ahead`.
- [x] 14.4 A real run is priced from the API's count of its requests, not from their length.
  PASS: `test_cli_real_run_is_held_to_the_token_count_the_api_gives`.
- [x] 14.5 The note about failed calls is printed when a call failed and not otherwise. PASS:
  `test_cli_run_with_a_failed_call_exits_one`, `test_cli_real_run_under_the_cap_goes_ahead`.

**Across the change**

- [x] Z.1 Each new behaviour fails a test when it is broken. PASS: 44 changes made to the
  source one at a time, every one caught, every file restored.
- [x] Z.2 `ruff check` and `ruff format --check` are clean, and 325 tests pass offline with none
  skipped.
- [x] Z.3 It works with real git, the real hook scripts and the real command, not only in unit
  tests. PASS: in a throwaway clone with invented terms, ten commits were tried and each was
  blocked or let through as expected: a slug in a message, a term inside an identifier, a
  message file with a hand-written scissors line, an editor commit on a branch named after a
  term, a possessive in a staged file name, a term inside a path in a staged file, and four
  clean ones.
- [x] Z.4 With the real data: `fe privacy-check` passes, `fe validate` reports no issues, and
  an offline estimate prints no warning about unreadable results.

## Review

**Decisions made where the review left a choice.**

1. Text is now matched the way file names already were, by one rule: a term's words in order,
   whatever joins them. The price is that punctuation at either end of a term is not looked
   for, so a term such as `C++` also matches the word `c`.
2. The message check reads everything and fails closed. The price is that a commit made in the
   editor is blocked when git's own comment lines hold a private term, for example on a branch
   named after one. The output says to redo it with `-m`.
3. Unreadable results stop a real run and nothing else. There is no flag to override that:
   the fix is to repair the file.
4. Records of a run whose summary cannot be read are not used, because nothing else says
   whether that run was a mock.
5. Stored grades at fault still stop scoring, as decided in part one. They are not left out
   with a note: a report missing a grading would look complete.
6. The line-break fault was fixed where files are read, not by escaping on write, so a file
   written before the fix reads correctly too.

**Which git commands run the hooks**, probed with git 2.50: `git commit`, with or without
`--amend`, runs both. A merge commit runs `commit-msg` only. `git cherry-pick`, `git revert`,
`git rebase`, `git am`, a fast-forward merge and `git commit --no-verify` run neither.

**Not covered.**

- Commits made by the commands that run no hook. A `pre-push` hook that re-reads the commits
  about to be pushed would cover them. It is not built.
- Where `FUZZY_EVAL_DATA` is not set in the environment git runs in, as in some editors and git
  apps, the hooks check paths only and print a note. A hook that was installed with a data
  directory could refuse instead. It is not built.
- A term that is mostly punctuation matches too much (decision 1). A term of several words is
  also matched across a directory boundary or the end of a sentence. Words run together
  (`AcmeCorp`) are still not split.
- A pull request's title and description are still read by hand.
- The figure for a failed call is rough, and a report's spend includes it without a mark.
- The worst case is a ceiling only with tools off.
- A damaged `run.json` still stops `fe score`, `fe report` and `fe grade build`, with the file
  named.
- File names in decomposed Unicode were not tried on Linux.
- No real model call has been made yet.

# Part four: hooks that refuse, a check at push time, and the cap

The owner asked for three things after reading the limits listed in part three. An independent
review of the first version then showed that the push check trusted this clone's record of the
remote's branches, which goes stale, and that it read less than a push sends. The check was
rebuilt to ask the remote, and rows 17.16 to 17.29 were added. Each finding was first
reproduced with a failing test.

## Plan

- [x] F16. The hooks refuse when `FUZZY_EVAL_DATA` is not set where git runs, instead of
  checking paths only. `fe privacy-check --require-data` is how they ask for that. The plain
  command, which CI runs without private data, is unchanged.
- [x] F17. A `pre-push` hook and `fe privacy-check --push REMOTE` check every commit a push
  would send that the remote does not have: its message, and the names and contents of the
  files it adds or changes. The name of the branch or tag is checked, and so is the message of
  an annotated tag. This covers commits that no commit-time hook saw.
- [x] F18. `max_run_usd` goes from 25 to 35, in the config and in `PHASE1.md`.
- [x] F19. Fix what the review found: ask the remote what it has, read everything a push
  sends, and close the ways a hook could pass without checking.

## Rubric, graded

Each line says what must be true, then how it was shown. Tests are in `tests/test_privacy.py`
unless another file is named. "Real git" is the end-to-end run described under Z.3.

**F16. Refusing without the data path**

- [x] 16.1 With `--require-data` and no `FUZZY_EVAL_DATA`, the command exits 2, says the
  variable is not set and what to do, and never prints "passed". This holds for the file
  check, the staged check, the message check and the push check. PASS:
  `test_cli_require_data_refuses_to_check_without_a_data_directory` (4 cases).
- [x] 16.2 With `--require-data` and a data directory, the result is the same as without it.
  PASS: `test_cli_require_data_changes_nothing_when_there_is_a_data_directory`.
- [x] 16.3 Without the flag, a missing variable still gives a pass with a note (the CI case).
  PASS: `test_cli_passes_on_this_repo_without_a_data_directory`,
  `test_cli_message_check_without_a_data_directory_says_nothing_private_was_checked`.
- [x] 16.4 Each hook passes `--require-data` in a checkout whose harness knows the flag, and
  not in one whose harness predates it. The hooks directory is shared between working trees.
  PASS: `test_hooks_tell_a_harness_that_can_to_refuse_without_the_data_path`,
  `test_commit_msg_hook_hands_over_the_message_and_blocks_when_the_check_fails`,
  `test_pre_push_hook_hands_over_what_is_pushed_and_blocks_when_the_check_fails`.
- [x] 16.5 A real `git commit`, through the real hooks and command, is refused when the
  variable is unset and goes through when it is set. PASS: real git, for a commit and a push.

**F17. The check at push time**

- [x] 17.1 A term in a commit that a later commit removes is still found, with the commit
  named. The last commit being clean is not enough. PASS:
  `test_push_reads_every_commit_the_remote_lacks`; real git.
- [x] 17.2 A term in a commit message is found, with the commit and the line named. PASS:
  `test_push_reads_commit_messages`; real git.
- [x] 17.3 A term in the name of a file a commit adds is found. A results path or a `.env`
  file is found with no private data at all. PASS:
  `test_push_reads_file_names_and_the_rules_that_need_no_private_data`.
- [x] 17.4 Commits the remote already has are not read again. PASS:
  `test_push_does_not_read_again_what_the_remote_has`.
- [x] 17.5 A term in the name of the branch or tag being pushed is found. PASS:
  `test_push_reads_the_name_of_the_branch_or_tag` (2 cases); real git.
- [x] 17.6 A term in an annotated tag's message is found. PASS:
  `test_push_reads_the_message_of_an_annotated_tag`; real git.
- [x] 17.7 Deleting a branch or tag on the remote checks nothing and passes. PASS:
  `test_push_that_deletes_a_branch_reads_nothing`; real git.
- [x] 17.8 What a merge commit itself adds is found. What it only carries from a parent the
  remote already has is not reported again. PASS: `test_push_reads_what_a_merge_itself_adds`,
  `test_push_does_not_report_what_a_merge_only_carries`.
- [x] 17.9 Changed by the review. A push to a remote given by its address is checked like one
  given by name, and the first commit of a repository is read. PASS:
  `test_push_to_an_address_is_checked_like_a_push_to_a_name`,
  `test_push_reads_the_first_commit_of_a_repository`; real git. The case of a remote that is
  ahead of this clone moved to 17.18.
- [x] 17.10 A commit that deletes a file, and one that holds a file that is not text, are read
  without error. PASS:
  `test_push_reads_a_commit_that_deletes_a_file_and_a_file_that_is_not_text`.
- [x] 17.11 A line from git that cannot be understood stops the check with an error. PASS:
  `test_push_stops_on_a_line_it_cannot_read` (5 cases).
- [x] 17.12 The command prints each finding, says how to fix a commit, a tag or a name that is
  already made, and exits 1. A clean push exits 0 and says how many commits were read. PASS:
  `test_cli_checks_a_push`.
- [x] 17.13 Changed by the review: the hook hands the command the address the push goes to,
  not the remote's name. It hands over git's lines, blocks the push when the check fails, and
  does nothing in a working tree whose harness cannot check a push. PASS:
  `test_pre_push_hook_hands_over_what_is_pushed_and_blocks_when_the_check_fails`,
  `test_pre_push_hook_does_nothing_where_no_harness_can_check_a_push` (the main working tree
  and a second one).
- [x] 17.14 `--install-hook` writes all three hooks and leaves alone one it did not write.
  PASS: `test_hooks_install_and_one_that_is_not_ours_is_left_alone`,
  `test_cli_installs_the_hooks`.
- [x] 17.15 With real git, the real hooks and the real command: a commit made with
  `--no-verify`, one made by `git cherry-pick`, and one made by `git rebase` are each stopped
  at push, and a clean push goes through. PASS: real git, which also covers a fast-forward
  merge, a merge commit and a clean `git revert`.

Rows added by the review:

- [x] 17.16 The remote is asked what it has on every push. This clone's record of the remote's
  branches is not used: a commit taken off the remote from somewhere else, and everything when
  the remote's address now leads to an empty repository, is read again. PASS:
  `test_push_asks_the_remote_what_it_has`; real git, both cases.
- [x] 17.17 A push is refused when the remote cannot be asked. A push that only deletes asks
  nothing. What is said about the failure does not repeat a password from the address. PASS:
  `test_push_stops_when_the_remote_cannot_be_asked`,
  `test_an_address_is_shown_without_its_password`.
- [x] 17.18 Where the remote holds commits that were never fetched here, nothing they might
  hold is ruled out, and a refused push says to fetch. After a fetch they are left out. PASS:
  `test_push_reads_all_of_the_history_when_the_remote_holds_commits_not_fetched_here`,
  `test_cli_checks_a_push`; real git.
- [x] 17.19 Every branch and tag in one push is read, not only the last. PASS:
  `test_push_reads_every_branch_and_tag_sent_at_once`.
- [x] 17.20 A commit is read as it is stored, whatever `git replace` shows in its place. PASS:
  `test_push_reads_a_commit_that_git_was_told_to_replace`; real git.
- [x] 17.21 A source written with spaces, such as `HEAD^{/Fix the loader}`, is read. PASS:
  `test_push_reads_a_source_written_with_spaces`; real git.
- [x] 17.22 Who wrote and who committed a commit are read. PASS:
  `test_push_reads_who_wrote_a_commit`; real git.
- [x] 17.23 The name stored inside an annotated tag is read, so renaming the tag does not
  hide it. A tag inside a tag is read and says which one it is. PASS:
  `test_push_reads_the_name_inside_a_tag_and_a_tag_inside_a_tag`; real git.
- [x] 17.24 A signed tag that a merge carries is read, and the letters of a signature are not
  taken for words. PASS: `test_push_reads_a_signed_tag_that_a_merge_carries`.
- [x] 17.25 A submodule is listed even where git is set to ignore it, and only its name is
  read. PASS: `test_push_reads_only_the_name_of_a_submodule`.
- [x] 17.26 A tag that points at a file or a folder is refused, because git would send it and
  the check reads commits only. PASS:
  `test_push_refuses_a_tag_that_points_at_a_file_or_a_folder`; real git.
- [x] 17.27 The hooks block when `uv` or `grep` is not found, and when git was started with
  only `--git-dir` from a directory that is not a working tree of this repository. PASS:
  `test_hooks_block_when_a_tool_they_need_is_missing` (2 cases),
  `test_hooks_block_a_commit_when_git_was_started_outside_the_working_tree` and the same
  test for a push; real git.
- [x] 17.28 The line to add to someone else's hook asks for `--require-data` too, and the one
  for `pre-push` says to put it before anything that reads standard input. PASS:
  `test_hooks_install_and_one_that_is_not_ours_is_left_alone`.
- [x] 17.29 The command reads what git hands it, and prints a finding, where a name is not
  text in any encoding. `--message` with `--push` is refused like the other pairs. Run at a
  terminal, `--push` says the hook runs it instead of waiting. PASS:
  `test_cli_push_check_run_by_hand_says_the_hook_runs_it`,
  `test_cli_prints_a_finding_in_a_file_whose_name_is_not_text`,
  `test_cli_message_check_fails_clearly_on_a_missing_file_or_mixed_options`.

**F18. The cap**

- [x] 18.1 `load_defaults()` gives 35, and `PHASE1.md` says 35. PASS:
  `test_defaults_carry_the_phase_1_values` in `tests/test_config.py`; `PHASE1.md` step 2.
- [x] 18.2 No test depends on the old figure except the one that pins the default. PASS: the
  three assertions in `tests/test_runner.py` that named 25 now read the default.

**Across the change**

- [x] Z.1 Each new behaviour fails a test when it is broken. PASS: 71 changes were made to the
  finished code, one at a time, and `tests/test_privacy.py` was run after each. 70 failed a
  test. The one that did not swaps `!= 4` for `< 4` where a line is split into at most four
  parts, so it changes nothing the code can do.
- [x] Z.2 `ruff check`, `ruff format --check` and the whole suite pass offline. PASS: 369
  tests, 325 before this change; `tests/test_privacy.py` holds 136 of them.
- [x] Z.3 `fe privacy-check` passes on this repository with the real private data and without
  it, and the real hooks pass this branch's own commits and its push. PASS for the file check
  (64 files, no findings; without the data path, a pass with the note) and for the commits,
  each of which went through the installed hooks. The push of this branch is the first run of
  the `pre-push` hook against the hosting site, and comes after this file is committed: its
  result is in the pull request. Real git: a script clones this repository, commits the work
  under test, installs the hooks, and makes 37 commits and pushes against a second repository
  with invented terms, three of them from a second working tree. All 37 ended as expected.
  Two of them are limits shown on purpose: `git push --no-verify`, and a working tree whose
  harness is older than the push check.
- [x] Z.4 `SPEC.md` section 3 and the README say what the hooks now do and what still gets
  past them. PASS: both rewritten in this change.

## Review

An independent reviewer read the first version of this change and tried to break it. It was
given the code and the request, not the author's conclusions. It confirmed the refusal without
the data path, the reading of merges, renames and deletions, and the hook scripts under `sh`
and `dash`. It found the faults below.

1. **A stale record of the remote let commits through unread.** The first version left out
   what the last fetch said the remote had. After the remote's address changed, or a branch
   was moved back or deleted there, that record named commits the remote no longer held, and
   git sent them while the check read nothing. Fixed in 17.16 to 17.18: the remote is asked.
2. **The line to add to someone else's hook did not refuse without the data path.** Fixed in
   17.28.
3. **`git replace` hid a commit.** The check read the replacement and git sent the original.
   Fixed in 17.20.
4. **A push started with `--git-dir` from another directory was not checked.** The hook took
   that directory for a working tree with no harness and stepped aside. Fixed in 17.27.
5. **A source with a space in it stopped the check with an error.** Fixed in 17.21.
6. **Sent and never read:** the name inside a tag, a tag inside a tag, who wrote a commit, and
   a signed tag carried by a merge. Fixed in 17.22 to 17.24.
7. **Four behaviours no test held:** only the last branch of a push being read, only the
   outer tag's message being read, the remote's own commit being ignored, and `--message`
   with `--push` being accepted. The first, second and fourth now have tests (17.19, 17.23,
   17.29). The third went away with the code it was in.
8. **The advice was wrong for a finding in a name or a tag.** It now says what to do for each
   (17.12).
9. Smaller: a submodule set to be ignored was skipped (17.25), the hooks passed when `grep`
   was missing (17.27), and a name that is not text could stop the output (17.29).

**Decisions made where the request was silent.**

1. The push check asks the remote once on every push. That is one more connection, and a push
   is refused when the remote cannot be reached for it. Reading less on the word of a local
   record was the fault in finding 1.
2. Where the remote has something this clone never fetched, the check reads more, not less,
   and says to fetch.
3. A whole file a commit touches is read, not only the lines it adds, as the staged check does.
4. Text in a signature is not read. Its letters are not words, and a match there could not be
   fixed.
5. The plain `fe privacy-check`, which CI runs, still passes with a note when the variable is
   not set. Only the hooks ask for the refusal.

**Not covered.**

- `git push --no-verify`, a git client that does not run hooks, and anything written on the
  hosting site. A pull request's title and description are still read by hand.
- A working tree whose harness is older than a check, or that has none: the hooks step aside
  there, because they are shared by every working tree.
- `--install-hook` run from an older checkout puts that checkout's older hooks back.
- A `FUZZY_EVAL_DATA` that points at some other directory.
- Text that is not UTF-8.
- A tag that points at a file or a folder is refused, not read.
- A bare repository gets git's own error from the hook and nothing clearer.
- Not tried: a partial clone, Windows, and a remote that hides some of its branches from
  `git ls-remote`.

**Closed from the list in part three.** Commits made by commands that run no commit hook are
now read at push time. The hooks refuse where `FUZZY_EVAL_DATA` is not set. One real model
call has since been made, by the owner's decision; nothing else in that list has changed.

# Part five: the second review of the push check

A second independent reviewer was given the rebuilt check of part four and tried to break it.
It reported after the pull request was opened, so this part is more commits on the same
branch. Each fault below was first reproduced with a failing test. Where this part and part
four say different things, this part is the current one.

## Plan

- [x] F20. The hooks block wherever git's idea of the working tree is not the real one,
  whether or not a harness is found there.
- [x] F21. The remote is asked at the address git gives the hook, used as it is.
- [x] F22. What the remote lists is read by the separators git writes.
- [x] F23. Of a tag, only the signature git itself would find is left unread.
- [x] F24. Tests for the behaviours the review found that no test held.

## Rubric, graded

Tests are in `tests/test_privacy.py`. "Real git" is the end-to-end run under Z.3.

**F20. Where the hooks run**

- [x] 20.1 Started in a folder of the checkout with `--git-dir`, by a full or a relative
  path, or with `GIT_WORK_TREE` naming such a folder, each of the three hooks blocks and says
  why. No check is reached, nothing is committed and nothing is pushed. PASS:
  `test_hooks_block_when_git_was_told_where_the_repository_or_the_working_tree_is` (five
  ways, each hook); real git (three cases).
- [x] 20.2 Started from outside with relative `--git-dir` and `--work-tree`, a push is blocked
  with the same reason. Before, it failed inside the check with an error from git. A commit
  started that way is checked as usual, because git moves into the working tree first. PASS:
  the same test; real git (three cases).
- [x] 20.3 The usual ways still pass: from the top, from a folder, through a linked path, from
  a second working tree, and inside `git rebase --exec`. A working tree with no harness, or
  with an older one, is still stepped aside for. PASS:
  `test_hooks_do_nothing_in_a_checkout_without_the_harness` and
  `test_pre_push_hook_does_nothing_where_no_harness_can_check_a_push`, unchanged; real git
  (nine cases).

**F21. Which repository is asked**

- [x] 21.1 With fetching set to go to a mirror (`insteadOf`) and pushing to the remote itself
  (`pushInsteadOf`), the remote is asked and not the mirror, so a commit the mirror already
  has is still read. PASS: `test_push_asks_the_address_it_was_given_and_no_other`; real git.
- [x] 21.2 `--push` takes the address. A remote's name is not looked up, because a name is
  where git fetches from. PASS: the same test.
- [x] 21.3 Settings handed to git in the environment stay in force when the remote is asked.
  PASS: the same test.
- [x] 21.4 A remote that cannot be reached still stops the push, and no password is shown.
  PASS: `test_push_stops_when_the_remote_cannot_be_asked`, unchanged.

**F22. Reading what the remote lists**

- [x] 22.1 A branch on the remote whose name holds U+2028, followed by `HEAD` or by the ID of
  a commit, rules nothing out. PASS:
  `test_push_reads_what_the_remote_lists_one_line_at_a_time`; real git.
- [x] 22.2 A commit the remote holds only under an annotated tag is left out. A tag on a file
  there rules nothing out and stops nothing. PASS:
  `test_push_leaves_out_what_the_remote_holds_under_a_tag_only`; real git.

**F23. Signatures and header fields**

- [x] 23.1 In a tag's message: a line that only looks like the start of a signature hides
  nothing; text signed inside the message is read; text after the signature is read and its
  line number is right; a signature quoted before the real one is read as text; a signature
  that is cut short runs to the end. Each of the four ways git knows a signature to begin is
  left unread. PASS: `test_push_leaves_out_of_a_tag_only_the_signature_git_would_find` (ten
  tags); real git.
- [x] 23.2 A commit's message is read whole, whatever it looks like. Its signature, which is a
  header field, is not read, and its `encoding` field is. PASS:
  `test_push_reads_all_of_a_commit_message_and_where_a_link_points`,
  `test_push_reads_every_header_field_but_a_hash_or_a_signature`.
- [x] 23.3 Where a link points is read. PASS: the first of those two tests.

**Across the change**

- [x] Z.1 Each new behaviour fails a test when it is broken. PASS: 29 changes were made to the
  code this part touched, one at a time. 26 failed a test. Three change nothing git can do:
  splitting an ID from a name at any space, since an ID has none; taking any first field for
  an ID, since git writes nothing else there; and leaving out a tag the remote lists as if it
  were a commit, since `git rev-list` follows a tag to its commit and ignores one on a file.
  The 71 changes of part four were made to that part's code and were not run again.
- [x] Z.2 `ruff check`, `ruff format --check` and the whole suite pass offline. PASS: 375
  tests, 369 before this part; `tests/test_privacy.py` holds 142 of them.
- [x] Z.3 Real git: the script of part four now makes 53 commits and pushes, 16 of them new.
  All 53 ended as expected. With the real private data, `fe privacy-check` passes on this
  repository (64 files, no findings). The hooks were installed again from this code, and this
  part's commits and its push go through them. The installed `pre-push` hook was also run by
  hand against the hosting site with the lines git would give it, and passed.
- [x] Z.4 `SPEC.md` section 3 and the README say what changed and what is still not seen.
  PASS: both updated in this part.

## Review

What the second reviewer found, most severe first.

1. **Started in a folder of the checkout with `--git-dir`, every hook stepped aside.** git
   took the folder for the whole working tree, no harness was found there, and the hook's own
   test for "is this a working tree of this repository" still passed. A commit and a push
   went through unchecked. Fixed in 20.1: the top git reports is compared too, in every case.
2. **The remote that was asked was not always the one pushed to.** The address git gives the
   hook was handed back to git, which rewrote it a second time. With a mirror set for
   fetching, the mirror was asked. Fixed in 21.1.
3. **In a tag's message, everything from the first `-----BEGIN` line of any kind was left
   unread.** Fixed in 23.1.
4. **A branch name on the remote could add a commit to leave out.** It needs someone who can
   push to the remote. Fixed in 22.1.
5. **A clean push with relative `--git-dir` and `--work-tree` failed with an error from
   git.** It is now blocked with a reason (20.2).
6. **Seven changes left every test passing.** Four now fail a test (22.2, 23.2, 23.3). Three
   were to code that is gone: `--no-renames`, which no setting makes necessary for
   `git diff-tree`; `GIT_COMMON_DIR` in the hook; and the `--` before the address.

**Decisions made where the request was silent.**

1. Where git's idea of the working tree is wrong, the hooks block. They do not look for the
   real top and carry on: the index and the paths git handed over belong to the other idea.
2. `--push` takes only the address. Looking a name up would ask where git fetches from.
3. The `encoding` field is read like any other. Only hashes and signatures are not.

**Not covered, added to the list in part four.**

- A push option (`git push -o`). git does not give it to the hook.
- `core.hooksPath` set after the hooks were installed: git then runs none of the three.
- A remote that needs a setting made for it by name (`remote.<name>.uploadpack`,
  `remote.<name>.proxy`) cannot be asked, and the push is refused.
- git older than 2.31 cannot be told which address to ask, and every push is refused.
- A relative `FUZZY_EVAL_DATA` is read from the top of the working tree, where the hooks run.
- A header line that git does not write, in a commit made by hand, is read after its first
  word only.
- A binary file is read as text. This is as it was before this change, for the staged check
  too. Measured with invented IDs: 20 two-character IDs gave 11 findings in 100,000 random
  bytes and none in 10,000; 20 three-character IDs gave one in 1,000,000. So a large binary
  file is likely to be refused though it holds nothing private. What to look for in such a
  file is the owner's decision and is not changed here.

**What the reviewer reports held up.** These are its findings, not checks made here: a linked
working tree; a detached HEAD; a push to `.`; a remote with 5,000 branches; a shallow clone;
`--follow-tags`, `--tags`, `--mirror`, notes, a tag pushed to a branch name and two push
addresses; a merge that adds text of its own, a merge of three, a file replaced by a folder,
and names with a line break, a quote or a byte that is not text; commits and tags made by
hand with extra header fields, no blank line, or CRLF.

# Part six: the plan for the checkability module

The owner supplied `CHECKABILITY.md`, a plan for the module that measures the explanation
capability, and asked for the changes it lists for `SPEC.md` to be written there now, each
marked "planned, not built". Nothing is built in this part: no code, test, example or config
file changes.

## Plan

- [x] G1. `CHECKABILITY.md` is at the top of the repository, unchanged.
- [x] G2. `SPEC.md` section 4.1 names the module value, the grading method, the task fields
  and the planned validation.
- [x] G3. `SPEC.md` section 7 has one row for the module's scores.
- [x] G4. `SPEC.md` section 9 lists the module's commands.

## Rubric, graded

- [x] G1.1 The file is the owner's, byte for byte. PASS: `cmp` against the file supplied
  (SHA-256 begins `8a3dc9c4710b`).
- [x] G2.1 Section 4.1 has the `module` value, the grading method, the six fields and the
  three validation faults of the plan's section 3. PASS: each name was read out of the plan
  and found in the added lines.
- [x] G3.1 Section 7's new row names the seven scores of the plan's section 6, with the
  interval, the floor of 12 items and the rule that preference is never used. PASS: the same
  check.
- [x] G4.1 Section 9 lists the six commands of the plan's section 7 as the plan writes them.
  PASS: the same check.
- [x] G5.1 Each addition says "planned, not built", and so does each of the six command
  lines. PASS: nine marks in 23 added lines.
- [x] G5.2 No existing line of `SPEC.md` changed. PASS: 23 lines added in three places, none
  removed. The task block of 4.1 still shows the schema as built.
- [x] G5.3 Nothing was built. PASS: only `CHECKABILITY.md`, `SPEC.md` and this file differ
  from `main`. `Module("checkability")` and `GradingMethod("answer_key")` are still refused,
  and `fe validate` fails a copy of the example task given either.
- [x] G5.4 `ruff check`, `ruff format --check` and the whole suite pass offline. PASS: 375
  tests, as before.
- [x] G5.5 With the real private data, `fe privacy-check` passes on this repository. PASS: 66
  files, no findings. This part's commits and its push go through the hooks, and the pull
  request's title and description were checked with `--message`.

## Review

**Decisions made where the request was silent.**

1. The task block of section 4.1 is left as the schema the code accepts. The planned values
   sit in a marked paragraph under it and move into the block when the module is built.
2. `SPEC.md` gives the fields and scores in short form. Generation, classification, judging,
   the gate and the owner's decisions stay in the plan.
3. Section 10's list of later phases is not changed.

**Open points for the owner.** None of these is settled here.

- The plan's grading method is `answer_key`; `SPEC.md` already has `answer_key_judge`. The
  plan does not say whether these are one method or two.
- The plan writes `answer_key.final` and `answer_key.steps`; the schema as built has
  `grading.answer_key`. The plan does not say where the new fields sit.
- The plan's commands take `--module`. `fe run` takes `--suite` today, and `fe judge run` is
  itself not built.
- `SPEC.md` still describes the explanation round: the `explanation_round` module, section
  6.3, its scoring row and phase 2. The plan does not say whether the new module replaces it.
- The plan points at `DASHBOARD.md` section 3. That file is not in this repository.
