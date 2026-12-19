"""The privacy guard, exercised on throwaway git repos with a synthetic data directory."""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from conftest import git
from fuzzy_eval import privacy
from fuzzy_eval.cli import app
from fuzzy_eval.config import REPO_ROOT

TERM = "Zorblatt Industries"


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    """A stand-in for the private data repo, holding only invented names."""
    root = tmp_path / "private-data"
    (root / "tasks").mkdir(parents=True)
    (root / "inputs").mkdir()
    (root / "privacy").mkdir()
    (root / "tasks" / "battery.yaml").write_text("- id: ZQ7\n  version: 1\n")
    # A draft shape: IDs nested inside a mapping rather than a top-level list.
    (root / "tasks" / "replay.yaml").write_text("cases:\n  - {id: RX9, label: draft}\n")
    (root / "inputs" / "MANIFEST.yaml").write_text("- id: zeta_memo_v3\n  kind: document\n")
    (root / "privacy" / "denylist.txt").write_text(f"{TERM}\nQuuxley\n")
    return root


@pytest.fixture
def terms(data_dir: Path) -> privacy.PrivateTerms:
    return privacy.PrivateTerms.load(data_dir)


def rules(repo: Path, terms: privacy.PrivateTerms, **kwargs: bool) -> list[tuple[str, str]]:
    findings, _ = privacy.check_repo(repo, terms, **kwargs)
    return [(finding.path, finding.rule) for finding in findings]


def test_clean_repo_passes(git_repo, terms):
    (git_repo / "notes.md").write_text("Nothing private here.\n")
    git(git_repo, "add", "-A")
    findings, checked = privacy.check_repo(git_repo, terms)
    assert findings == []
    assert checked == 2  # notes.md and .gitignore


def test_denylisted_term_fails(git_repo, terms):
    (git_repo / "notes.md").write_text(f"line one\nWe met {TERM} last week.\n")
    git(git_repo, "add", "-A")
    findings, _ = privacy.check_repo(git_repo, terms)
    assert [(f.path, f.line, f.rule, f.detail) for f in findings] == [
        ("notes.md", 2, "denylist", TERM)
    ]


@pytest.mark.parametrize(
    "text",
    ["zorblatt industries", "ZORBLATT  INDUSTRIES", "Zorblatt\nIndustries", "(quuxley)"],
)
def test_denylist_ignores_case_and_spacing(git_repo, terms, text):
    (git_repo / "a.txt").write_text(text)
    assert rules(git_repo, terms) == [("a.txt", "denylist")]


@pytest.mark.parametrize("text", ["Quuxleys", "preQuuxley", "Zorblatt", "Quuxley2"])
def test_denylist_matches_whole_words_only(git_repo, terms, text):
    (git_repo / "a.txt").write_text(text)
    assert rules(git_repo, terms) == []


@pytest.mark.parametrize(
    "text",
    [
        "open('quuxley_notes.md')",
        "QUUXLEY_API_URL = None",
        "zorblatt_industries = 1",
        "See zorblatt-industries.md.",
        "import zorblatt.industries",
        "Quuxley_2",
    ],
)
def test_denylisted_term_inside_an_identifier_or_a_slug_fails(git_repo, terms, text):
    """A name is the same name when its words are joined by underscores, hyphens or dots."""
    (git_repo / "a.py").write_text(f"first line\n{text}\n")
    findings, _ = privacy.check_repo(git_repo, terms)
    assert [(f.path, f.line, f.rule) for f in findings] == [("a.py", 2, "denylist")]


def test_a_finding_is_reported_on_one_line_as_the_text_wrote_it(terms):
    text = "See zorblatt-industries.md\nand Zorblatt\n  Industries, and ZQ7_old.\n"
    assert sorted((f.line, f.rule, f.detail) for f in terms.scan("notes.md", text)) == [
        (1, "denylist", "zorblatt-industries"),
        (2, "denylist", "Zorblatt Industries"),
        (3, "private-id", "ZQ7"),
    ]


def test_a_term_with_punctuation_is_found_by_its_words():
    terms = privacy.PrivateTerms(denylist=["Smith-Jones Partners", "Yahoo!", "!!"])
    for text in ("Smith-Jones Partners", "smith jones partners", "SMITH_JONES_PARTNERS", "yahoo"):
        assert [f.rule for f in terms.scan("a.txt", text)] == ["denylist"], text
    assert [f.rule for f in terms.scan_name("smith-jones-partners.md")] == ["denylist"]
    assert terms.scan("a.txt", "Smith and Jones, partners") == []
    # A term with no letter or digit in it is still looked for as written.
    assert [f.detail for f in terms.scan("a.txt", "Really !! now")] == ["!!"]


def test_path_under_the_data_directory_fails(git_repo, terms, data_dir):
    (git_repo / "a.py").write_text(f'TASKS = "{data_dir}/tasks/battery.yaml"\n')
    (git_repo / "b.py").write_text(f'ROOT = "{data_dir}"\n')
    assert rules(git_repo, terms) == [("a.py", "data-path"), ("b.py", "data-path")]


def test_sibling_directory_with_a_longer_name_passes(git_repo, terms, data_dir):
    (git_repo / "a.py").write_text(f'OTHER = "{data_dir}-archive/file"\n')
    assert rules(git_repo, terms) == []


@pytest.mark.parametrize(
    "spelling",
    ["~/code/eval-data", "$HOME/code/eval-data", "${HOME}/code/eval-data/tasks/battery.yaml"],
)
def test_home_relative_spelling_of_the_data_path_fails(git_repo, tmp_path, monkeypatch, spelling):
    home = tmp_path / "home"
    data = home / "code" / "eval-data"
    data.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    (git_repo / "README.md").write_text(f"export FUZZY_EVAL_DATA={spelling}\n")
    assert rules(git_repo, privacy.PrivateTerms.load(data)) == [("README.md", "data-path")]


def test_relative_spelling_of_the_data_path_fails(git_repo, terms, data_dir):
    parent = data_dir.parent.name
    (git_repo / "a.py").write_text('TASKS = "../private-data/tasks/battery.yaml"\n')
    (git_repo / "b.sh").write_text(f"cd ../../{parent}/private-data\n")
    assert rules(git_repo, terms) == [("a.py", "data-path"), ("b.sh", "data-path")]


@pytest.mark.parametrize(
    "text",
    [
        "../private-data-archive/file",  # a sibling with a longer name
        "../private-data.bak",
        "../elsewhere/private-data/file",  # another directory that happens to share the name
        "private-data/tasks/battery.yaml",  # no `../`: a folder of that name inside this repo
    ],
)
def test_relative_paths_to_other_places_pass(git_repo, terms, text):
    (git_repo / "a.txt").write_text(text)
    assert rules(git_repo, terms) == []


def test_data_path_that_ends_a_sentence_fails_and_a_longer_name_does_not(git_repo, terms, data_dir):
    (git_repo / "a.md").write_text(f"The tasks are kept in {data_dir}.\n")
    (git_repo / "b.md").write_text(f"Old copies: {data_dir}.bak and {data_dir}-old\n")
    assert rules(git_repo, terms) == [("a.md", "data-path")]


@pytest.mark.parametrize("private_id", ["ZQ7", "RX9", "zeta_memo_v3"])
def test_private_task_and_input_ids_fail(git_repo, terms, private_id):
    (git_repo / "test_x.py").write_text(f'run("{private_id}")\n')
    assert rules(git_repo, terms) == [("test_x.py", "private-id")]


@pytest.mark.parametrize("text", ["zq7", "ZQ70", "AZQ7", "ZQ7old", "zeta_memo_v30"])
def test_private_ids_match_exact_tokens_only(git_repo, terms, text):
    (git_repo / "a.txt").write_text(text)
    assert rules(git_repo, terms) == []


@pytest.mark.parametrize(
    "text", ["ZQ7_output", "test_ZQ7", "ZQ7_old", "zeta-memo-v3.md", "zeta.memo.v3", "RX9-RX9"]
)
def test_private_id_inside_an_identifier_or_a_slug_fails(git_repo, terms, text):
    (git_repo / "a.txt").write_text(text)
    assert rules(git_repo, terms) == [("a.txt", "private-id")]


def test_ids_too_short_to_be_a_signal_are_not_used():
    terms = privacy.PrivateTerms(ids=["A", "7", "42", "ZQ"])
    assert terms.ids == {"ZQ"}


def named(repo: Path, name: str) -> None:
    """A file with that name and nothing private in its text."""
    target = repo / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("Nothing private in the text.\n")


@pytest.mark.parametrize(
    "name",
    [
        "zorblatt-industries.md",
        "notes/Zorblatt_Industries_call.txt",
        "ZORBLATT.INDUSTRIES.md",
        "Zorblatt Industries.md",
        "2026-01-05-quuxley.md",
        "quuxley_notes.py",
    ],
)
def test_denylisted_term_in_a_file_name_fails(git_repo, terms, name):
    named(git_repo, name)
    findings, _ = privacy.check_repo(git_repo, terms)
    assert [(f.path, f.line, f.rule) for f in findings] == [(name, None, "denylist")]
    assert str(findings[0]).endswith("(in the file name)")


@pytest.mark.parametrize(
    "name",
    [
        "ZQ7.yaml",
        "ZQ7_notes.md",
        "fixtures/RX9-output.json",
        "zeta_memo_v3.md",
        "zeta-memo-v3.md",
        "inputs/zeta.memo.v3.txt",
    ],
)
def test_private_id_in_a_file_name_fails(git_repo, terms, name):
    named(git_repo, name)
    assert rules(git_repo, terms) == [(name, "private-id")]


@pytest.mark.parametrize(
    "name",
    [
        "zorblatt.md",  # one word of a two-word term
        "quuxleys.md",
        "prequuxley.txt",
        "zq7.yaml",  # IDs keep their case
        "ZQ70.yaml",
        "AZQ7.md",
        "zeta_memo_v30.md",
        "zeta_memo.md",
    ],
)
def test_part_of_a_word_in_a_file_name_is_not_a_match(git_repo, terms, name):
    named(git_repo, name)
    assert rules(git_repo, terms) == []


def test_staged_mode_checks_file_names_too(git_repo, terms):
    named(git_repo, "quuxley-plan.md")
    git(git_repo, "add", "-A")
    assert rules(git_repo, terms, staged=True) == [("quuxley-plan.md", "denylist")]


@pytest.mark.parametrize(
    ("name", "rule"),
    [
        ("Quuxley's proposal.pdf", "denylist"),
        ("quuxley's-plan.md", "denylist"),
        ("docs/Quuxley\u2019s notes.md", "denylist"),
        ("Zorblatt Industries' terms.md", "denylist"),
        ("ZQ7's output.pdf", "private-id"),
    ],
)
def test_a_possessive_in_a_file_name_does_not_hide_the_term(git_repo, terms, name, rule):
    named(git_repo, name)
    assert rules(git_repo, terms) == [(name, rule)]
    git(git_repo, "add", "-A")
    assert rules(git_repo, terms, staged=True) == [(name, rule)]


def test_file_names_drop_apostrophes_and_ignore_ids_without_a_letter():
    terms = privacy.PrivateTerms(ids=["2026_10"], denylist=["Barlow's Yard"])
    assert [f.rule for f in terms.scan_name("docs/barlows-yard.md")] == ["denylist"]
    assert [f.rule for f in terms.scan_name("docs/Barlow's Yard.md")] == ["denylist"]
    # The apostrophe may also have been written as a hyphen or an underscore.
    assert [f.rule for f in terms.scan_name("docs/barlow-s-yard.md")] == ["denylist"]
    assert [f.rule for f in terms.scan_name("docs/Barlow's Yard's lease.md")] == ["denylist"]
    assert terms.scan_name("docs/barlow-yard.md") == []
    # A name may carry an apostrophe the term was listed without.
    listed_plain = privacy.PrivateTerms(denylist=["OBrien"])
    assert [f.rule for f in listed_plain.scan_name("notes/O'Brien.md")] == ["denylist"]
    assert [f.rule for f in listed_plain.scan_name("notes/O\u2019Brien call.md")] == ["denylist"]
    # A date-like ID would match every dated file name, so names are not checked against it.
    assert terms.scan_name("notes/2026-10-19-standup.md") == []
    assert [f.rule for f in terms.scan("a.txt", "see 2026_10")] == ["private-id"]


def test_no_data_directory_checks_structure_only(git_repo):
    terms = privacy.PrivateTerms.load(None)
    assert terms.empty
    (git_repo / "notes.md").write_text(f"{TERM} and ZQ7\n")
    assert rules(git_repo, terms) == []


def test_untracked_files_are_checked_and_ignored_files_are_not(git_repo, terms):
    (git_repo / "new.md").write_text(TERM)
    (git_repo / "results").mkdir()
    (git_repo / "results" / "out.json").write_text(TERM)
    assert rules(git_repo, terms) == [("new.md", "denylist")]


def test_tracked_results_and_env_files_fail_without_any_private_data(git_repo):
    (git_repo / "results").mkdir()
    (git_repo / "results" / "out.json").write_text("{}")
    (git_repo / ".env").write_text("KEY=value\n")
    (git_repo / "fuzzy-eval-private.txt").write_text("x")
    git(git_repo, "add", "-f", "results/out.json", ".env", "fuzzy-eval-private.txt")
    assert rules(git_repo, privacy.PrivateTerms()) == [
        (".env", "env-file"),
        ("fuzzy-eval-private.txt", "private-path"),
        ("results/out.json", "results-path"),
    ]


def test_staged_mode_reads_the_index_not_the_working_copy(git_repo, terms):
    target = git_repo / "notes.md"
    target.write_text(TERM)
    git(git_repo, "add", "notes.md")
    target.write_text("cleaned up afterwards\n")
    assert rules(git_repo, terms, staged=True) == [("notes.md", "denylist")]

    git(git_repo, "add", "notes.md")
    target.write_text(TERM)  # dirty again, but not staged
    assert rules(git_repo, terms, staged=True) == []


def test_staged_mode_checks_only_what_is_about_to_be_committed(git_repo, terms):
    (git_repo / "old.md").write_text(TERM)
    git(git_repo, "add", "-A")
    git(git_repo, "commit", "--quiet", "-m", "seed")
    (git_repo / "new.md").write_text("fine\n")
    git(git_repo, "add", "new.md")
    assert rules(git_repo, terms, staged=True) == []
    assert rules(git_repo, terms) == [("old.md", "denylist")]


def test_hooks_install_and_one_that_is_not_ours_is_left_alone(git_repo):
    hooks = privacy.install_hooks(git_repo)
    pre_commit, commit_msg = hooks
    assert [hook.relative_to(git_repo / ".git" / "hooks").name for hook in hooks] == [
        "pre-commit",
        "commit-msg",
    ]
    for hook in hooks:
        assert privacy.HOOK_MARKER in hook.read_text()
        assert hook.stat().st_mode & stat.S_IXUSR
    assert privacy.install_hooks(git_repo) == hooks  # reinstalling is fine

    pre_commit.write_text("#!/bin/sh\necho someone else's hook\n")
    commit_msg.unlink()
    with pytest.raises(
        privacy.PrivacyError,
        match=(
            r"pre-commit already exists.*`uv run fe privacy-check --require-data --staged`"
            r".*by hand \(installed: commit-msg\)"
        ),
    ):
        privacy.install_hooks(git_repo)
    assert "someone else" in pre_commit.read_text()
    assert privacy.HOOK_MARKER in commit_msg.read_text()  # the hook that could go in, did


def test_hooks_do_nothing_in_a_checkout_without_the_harness(git_repo, tmp_path):
    privacy.install_hooks(git_repo)
    env, calls, _ = fake_uv(tmp_path)
    (git_repo / "notes.md").write_text(TERM)
    git(git_repo, "add", "-A")
    # The check would fail if either hook ran it. Neither may: there is no harness to run.
    assert commit(git_repo, env, UV_STAGED_EXIT="1", UV_MESSAGE_EXIT="1") == 0
    assert not calls.exists()
    assert git(git_repo, "log", "--oneline").count("\n") == 1


def fake_uv(tmp_path: Path) -> tuple[dict[str, str], Path, Path]:
    """A stand-in `uv` that logs each call, keeps what it was handed, and exits as told.

    Returns the environment to commit with, the log of calls and the copy of the message.
    """
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    script = fake_bin / "uv"
    script.write_text(
        "#!/bin/sh\n"
        'echo "$@" >> "$UV_CALLS"\n'
        'case "$*" in\n'
        "*--message*)\n"
        "    for last; do :; done\n"
        '    cat "$last" > "$UV_MESSAGE"\n'
        '    exit "$UV_MESSAGE_EXIT" ;;\n'
        "esac\n"
        'exit "$UV_STAGED_EXIT"\n'
    )
    script.chmod(0o755)
    calls, message = tmp_path / "uv-calls", tmp_path / "uv-message"
    env = {
        **os.environ,
        "PATH": f"{fake_bin}{os.pathsep}{os.environ['PATH']}",
        "UV_CALLS": str(calls),
        "UV_MESSAGE": str(message),
        "UV_STAGED_EXIT": "0",
        "UV_MESSAGE_EXIT": "0",
    }
    return env, calls, message


def commit(repo: Path, env: dict[str, str], **exits: str) -> int:
    return subprocess.run(
        ["git", "-C", str(repo), "commit", "--quiet", "--allow-empty", "-m", "a message to check"],
        env={**env, **exits},
        capture_output=True,
    ).returncode


def harness_stand_in(repo: Path, text: str) -> None:
    target = repo / "src" / "fuzzy_eval" / "privacy.py"
    target.parent.mkdir(parents=True)
    target.write_text(text)
    git(repo, "add", "-A")


CHECK = ["run", "--quiet", "fe", "privacy-check"]
STAGED_CALL = [*CHECK, "--staged"]
#: What a harness with every check says about itself, as the hooks look for it.
EVERY_MARKER = "".join(
    f"# {marker}\n" for marker in (privacy.MESSAGE_CHECK_MARKER, privacy.REQUIRE_DATA_MARKER)
)


@pytest.mark.parametrize("missing", ["uv", "grep"])
def test_hooks_block_when_a_tool_they_need_is_missing(git_repo, tmp_path, missing):
    """A check that cannot run must not pass for a hook that has a harness to run."""
    hooks = privacy.install_hooks(git_repo)
    harness_stand_in(git_repo, EVERY_MARKER)
    # A PATH that holds what the hooks need, less one tool, and nothing else.
    tools = tmp_path / "tools"
    tools.mkdir()
    for tool in {"git", "grep", "uv"} - {missing}:
        (tools / tool).symlink_to(shutil.which(tool))
    message = tmp_path / "message"
    message.write_text("a message to check\n")
    for hook in hooks:
        result = subprocess.run(
            ["/bin/sh", str(hook), str(message)],
            cwd=git_repo,
            env={**os.environ, "PATH": str(tools)},
            capture_output=True,
            text=True,
        )
        assert result.returncode == 1, (hook.name, result.stderr)
        assert f"{missing} was not found, so the check could not run. Commit blocked." in (
            result.stderr
        )


def test_pre_commit_hook_blocks_the_commit_when_the_check_fails(git_repo, tmp_path):
    """With the harness present, the hook's exit status is the check's exit status."""
    privacy.install_hooks(git_repo)
    harness_stand_in(git_repo, "# a harness from before commit messages were checked\n")
    env, calls, _ = fake_uv(tmp_path)

    assert commit(git_repo, env, UV_STAGED_EXIT="1") != 0
    assert commit(git_repo, env) == 0
    # The commit-msg hook stepped aside both times: this harness cannot check a message.
    assert [line.split() for line in calls.read_text().splitlines()] == [STAGED_CALL, STAGED_CALL]


def test_commit_msg_hook_hands_over_the_message_and_blocks_when_the_check_fails(git_repo, tmp_path):
    privacy.install_hooks(git_repo)
    harness_stand_in(git_repo, f'MARKER = "{privacy.MESSAGE_CHECK_MARKER}"\n')
    env, calls, message = fake_uv(tmp_path)

    assert commit(git_repo, env, UV_MESSAGE_EXIT="1") != 0
    staged_call, message_call = (line.split() for line in calls.read_text().splitlines())
    assert staged_call == STAGED_CALL
    # No `--require-data`: this harness is from before that flag.
    assert message_call[:-1] == [*CHECK, "--message"]
    assert Path(message_call[-1]).is_absolute()
    assert message.read_text().strip() == "a message to check"
    assert git(git_repo, "rev-list", "--all") == ""  # nothing was committed
    assert commit(git_repo, env) == 0


def test_hooks_tell_a_harness_that_can_to_refuse_without_the_data_path(git_repo, tmp_path):
    privacy.install_hooks(git_repo)
    harness_stand_in(git_repo, EVERY_MARKER)
    env, calls, _ = fake_uv(tmp_path)

    assert commit(git_repo, env) == 0
    staged_call, message_call = (line.split() for line in calls.read_text().splitlines())
    assert staged_call == [*CHECK, "--require-data", "--staged"]
    assert message_call[:-1] == [*CHECK, "--require-data", "--message"]


def test_hooks_block_a_commit_when_git_was_started_outside_the_working_tree(git_repo, tmp_path):
    """Given only `--git-dir`, git takes the directory it was started in for the checkout."""
    privacy.install_hooks(git_repo)
    harness_stand_in(git_repo, EVERY_MARKER)
    env, calls, _ = fake_uv(tmp_path)
    assert commit(git_repo, env) == 0
    made = calls.read_text()
    empty = tmp_path / "empty"
    empty.mkdir()
    commit_from_there = ["git", f"--git-dir={git_repo / '.git'}", "commit", "--quiet"]
    blocked = subprocess.run(
        [*commit_from_there, "--allow-empty", "-m", "a message to check"],
        cwd=empty,
        env=env,
        capture_output=True,
        text=True,
    )
    assert blocked.returncode != 0
    assert "git was not started from a working tree of this repository" in blocked.stderr
    assert "Commit blocked." in blocked.stderr
    assert calls.read_text() == made  # the check itself was never reached


def test_commit_message_is_checked_and_the_line_is_named(terms, data_dir):
    text = f"Tidy the loader\n\nFound while working on ZQ7 for {TERM}.\nSee {data_dir}/tasks.\n"
    findings = privacy.scan_message(text, terms)
    assert [(f.path, f.line, f.rule, f.detail) for f in findings] == [
        ("commit message", 4, "data-path", str(data_dir)),
        ("commit message", 3, "private-id", "ZQ7"),
        ("commit message", 3, "denylist", TERM),
    ]
    assert privacy.scan_message("Tidy the loader\n\nNo behaviour change.\n", terms) == []


GIT_WROTE = (
    "Tidy the loader\n"
    "# On branch quuxley-work\n"
    f"# {privacy.SCISSORS}\n"
    "# Do not modify or remove the line above.\n"
    "diff --git a/notes.md b/notes.md\n"
    f"-We met {TERM} last week.\n"
)


def test_every_line_of_the_message_file_is_checked(terms):
    """Comment lines and the diff `git commit -v` adds are dropped only with some settings.

    The hook cannot see which settings are in force, so nothing is skipped. A removed line,
    like the one here, is in no staged file either: this is the only place it is seen.
    """
    findings = privacy.scan_message(GIT_WROTE, terms)
    assert sorted((f.line, f.rule) for f in findings) == [(2, "denylist"), (6, "denylist")]
    assert privacy.lines_git_wrote(GIT_WROTE) == {2, 3, 4, 5, 6}

    # A scissors line typed into the message hides nothing below it.
    for mark in ("#", ";", "x", ">", ""):
        typed = f"Tidy the loader\n{mark} {privacy.SCISSORS}".strip() + f"\nFor {TERM}.\n"
        assert [f.line for f in privacy.scan_message(typed, terms)] == [3], mark
    assert privacy.lines_git_wrote("Tidy the loader\n\nNo comments here.\n") == set()


def test_a_message_that_names_a_private_file_fails(terms):
    findings = privacy.scan_message("Remove zorblatt-industries.md and zeta-memo-v3.md\n", terms)
    assert sorted(f.rule for f in findings) == ["denylist", "private-id"]
    renamed = privacy.scan_message("Tidy\n\nRename quuxley_notes.md to notes.md\n", terms)
    assert [(f.line, f.rule) for f in renamed] == [(3, "denylist")]
    assert privacy.scan_message("Remove the notes file and the memo\n", terms) == []


def test_cli_says_when_a_finding_is_on_a_line_git_wrote(monkeypatch, tmp_path, data_dir):
    monkeypatch.setenv("FUZZY_EVAL_DATA", str(data_dir))
    message = tmp_path / "COMMIT_EDITMSG"
    message.write_text(GIT_WROTE)
    result = CliRunner().invoke(app, ["privacy-check", "--message", str(message)])
    assert result.exit_code == 1
    flat = " ".join(result.output.split())
    assert "commit message:2: denylist" in flat and "commit message:6: denylist" in flat
    assert "on comment lines or below a scissors line" in flat and "`git commit -m`" in flat

    # A finding in the author's own words needs no such advice.
    message.write_text(f"Tidy the loader\n\nFor {TERM}.\n# On branch main\n")
    result = CliRunner().invoke(app, ["privacy-check", "--message", str(message)])
    assert result.exit_code == 1
    assert "below a scissors line" not in " ".join(result.output.split())


def test_cli_checks_a_commit_message_file(monkeypatch, tmp_path, data_dir):
    monkeypatch.setenv("FUZZY_EVAL_DATA", str(data_dir))
    message = tmp_path / "COMMIT_EDITMSG"
    message.write_text(f"Fix the loader\n\nFor {TERM}.\n")
    result = CliRunner().invoke(app, ["privacy-check", "--message", str(message)])
    assert result.exit_code == 1
    assert "commit message:3: denylist" in result.output

    message.write_text("Fix the loader\n")
    result = CliRunner().invoke(app, ["privacy-check", "--message", str(message)])
    assert result.exit_code == 0, result.output
    assert "privacy-check passed: the commit message, no findings" in result.output


def test_cli_message_check_without_a_data_directory_says_nothing_private_was_checked(tmp_path):
    message = tmp_path / "COMMIT_EDITMSG"
    message.write_text(f"About {TERM} and ZQ7\n")
    result = CliRunner().invoke(app, ["privacy-check", "--message", str(message)])
    assert result.exit_code == 0, result.output
    assert "FUZZY_EVAL_DATA is not set" in result.output


def test_cli_message_check_fails_clearly_on_a_missing_file_or_mixed_options(tmp_path):
    missing = CliRunner().invoke(app, ["privacy-check", "--message", str(tmp_path / "nowhere")])
    assert missing.exit_code == 2
    assert "cannot read the commit message" in missing.output
    both = CliRunner().invoke(app, ["privacy-check", "--staged", "--message", str(tmp_path)])
    assert both.exit_code == 2
    assert "give one of them" in both.output


@pytest.mark.parametrize("mode", [[], ["--staged"], ["--message", "MESSAGE"]], ids=str)
def test_cli_require_data_refuses_to_check_without_a_data_directory(tmp_path, mode):
    """What the hooks ask for: a check that cannot look for private names must not pass."""
    message = tmp_path / "COMMIT_EDITMSG"
    message.write_text("Tidy the loader\n")
    args = [str(message) if arg == "MESSAGE" else arg for arg in mode]
    result = CliRunner().invoke(app, ["privacy-check", "--require-data", *args], input="")
    assert result.exit_code == 2
    flat = " ".join(result.output.split())
    assert "FUZZY_EVAL_DATA is not set" in flat and "Nothing was checked" in flat
    assert "passed" not in flat


def test_cli_require_data_changes_nothing_when_there_is_a_data_directory(
    monkeypatch, git_repo, data_dir
):
    monkeypatch.setenv("FUZZY_EVAL_DATA", str(data_dir))
    monkeypatch.setattr("fuzzy_eval.cli.REPO_ROOT", git_repo)
    (git_repo / "notes.md").write_text("Nothing private here.\n")
    clean = CliRunner().invoke(app, ["privacy-check", "--require-data"])
    assert clean.exit_code == 0, clean.output
    assert "privacy-check passed: 2 files, no findings" in clean.output
    (git_repo / "notes.md").write_text(TERM)
    found = CliRunner().invoke(app, ["privacy-check", "--require-data"])
    assert found.exit_code == 1 and "notes.md:1: denylist" in found.output


def test_cli_installs_the_hooks(monkeypatch, git_repo):
    monkeypatch.setattr("fuzzy_eval.cli.REPO_ROOT", git_repo)
    result = CliRunner().invoke(app, ["privacy-check", "--install-hook"])
    assert result.exit_code == 0, result.output
    for name in ("pre-commit", "commit-msg"):
        assert f"Installed {name} hook" in result.output
        assert (git_repo / ".git" / "hooks" / name).is_file()


def test_cli_passes_on_this_repo_without_a_data_directory():
    """The CI case: no private data, so only the structural rules apply."""
    result = CliRunner().invoke(app, ["privacy-check"])
    assert result.exit_code == 0, result.output
    assert "no findings" in result.output
    assert "FUZZY_EVAL_DATA is not set" in result.output


def test_cli_fails_and_names_the_file(monkeypatch, git_repo, data_dir):
    monkeypatch.setenv("FUZZY_EVAL_DATA", str(data_dir))
    monkeypatch.setattr("fuzzy_eval.cli.REPO_ROOT", git_repo)
    (git_repo / "notes.md").write_text(TERM)
    result = CliRunner().invoke(app, ["privacy-check"])
    assert result.exit_code == 1
    assert "notes.md:1: denylist" in result.output


def test_cli_refuses_a_data_directory_inside_this_repo(monkeypatch):
    monkeypatch.setenv("FUZZY_EVAL_DATA", str(REPO_ROOT / "examples"))
    result = CliRunner().invoke(app, ["privacy-check"])
    assert result.exit_code == 1
    assert "inside this repository" in result.output
