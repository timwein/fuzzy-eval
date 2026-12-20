"""The privacy guard, exercised on throwaway git repos with a synthetic data directory."""

from __future__ import annotations

import io
import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest
import typer
from typer.testing import CliRunner

from conftest import git
from fuzzy_eval import cli, privacy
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
    pre_commit, commit_msg, pre_push = hooks
    assert [hook.relative_to(git_repo / ".git" / "hooks").name for hook in hooks] == [
        "pre-commit",
        "commit-msg",
        "pre-push",
    ]
    for hook in hooks:
        assert privacy.HOOK_MARKER in hook.read_text()
        assert hook.stat().st_mode & stat.S_IXUSR
    assert privacy.install_hooks(git_repo) == hooks  # reinstalling is fine

    pre_commit.write_text("#!/bin/sh\necho someone else's hook\n")
    pre_push.write_text("#!/bin/sh\necho someone else's hook too\n")
    commit_msg.unlink()
    with pytest.raises(
        privacy.PrivacyError,
        match=(
            r"pre-commit already exists.*`uv run fe privacy-check --require-data --staged`"
            r".*by hand; .*pre-push already exists.*--require-data --push \"\$2\"`.*by hand, "
            r"before anything that reads its standard input \(installed: commit-msg\)"
        ),
    ):
        privacy.install_hooks(git_repo)
    assert "someone else" in pre_commit.read_text() and "someone else" in pre_push.read_text()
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
    What a push check was given on standard input is kept at `env["UV_PUSHED"]`.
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
        "*--push*)\n"
        '    cat > "$UV_PUSHED"\n'
        '    exit "$UV_PUSH_EXIT" ;;\n'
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
        "UV_PUSHED": str(tmp_path / "uv-pushed"),
        "UV_STAGED_EXIT": "0",
        "UV_MESSAGE_EXIT": "0",
        "UV_PUSH_EXIT": "0",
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
    f"# {marker}\n"
    for marker in (
        privacy.MESSAGE_CHECK_MARKER,
        privacy.REQUIRE_DATA_MARKER,
        privacy.PUSH_CHECK_MARKER,
    )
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
        blocked = "Push blocked." if hook.name == "pre-push" else "Commit blocked."
        assert f"{missing} was not found, so the check could not run. {blocked}" in result.stderr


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


def with_remote(repo: Path, tmp_path: Path) -> Path:
    """Give the repo a remote named origin, and return where it is."""
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "--quiet", "--bare", str(remote))
    git(repo, "remote", "add", "origin", str(remote))
    return remote


@pytest.fixture
def pushing(git_repo: Path, tmp_path: Path) -> Path:
    """The repo with a remote named origin that already has its first commit."""
    with_remote(git_repo, tmp_path)
    save(git_repo, "Start", {"notes.md": "Nothing private here.\n"})
    git(git_repo, "push", "--quiet", "origin", "HEAD:refs/heads/main")
    return git_repo


def save(repo: Path, message: str, files: dict[str, str | None]) -> str:
    """Commit these files (None deletes one) and return the commit's short name."""
    for name, text in files.items():
        if text is None:
            (repo / name).unlink()
        else:
            (repo / name).parent.mkdir(parents=True, exist_ok=True)
            (repo / name).write_text(text)
    git(repo, "add", "-A")
    git(repo, "commit", "--quiet", "--allow-empty", "-m", message)
    return git(repo, "rev-parse", "--short=7", "HEAD").strip()


def save_index(repo: Path, message: str) -> str:
    """Commit what is staged, as it is, and return the commit's short name."""
    git(repo, "commit", "--quiet", "-m", message)
    return git(repo, "rev-parse", "--short=7", "HEAD").strip()


def push_from_elsewhere(tmp_path: Path) -> None:
    """Add a commit to the remote's main branch from another clone of it."""
    other = tmp_path / "other"
    git(tmp_path, "clone", "--quiet", "--branch", "main", str(tmp_path / "remote.git"), str(other))
    save(other, "Work from elsewhere", {"elsewhere.md": "e\n"})
    git(other, "push", "--quiet", "origin", "HEAD:refs/heads/main")


ZERO = "0" * 40


def sending(repo: Path, to: str = "refs/heads/topic", what: str = "HEAD", has: str = ZERO) -> str:
    """The line git gives a pre-push hook for one branch or tag."""
    return f"{what} {git(repo, 'rev-parse', what).strip()} {to} {has}\n"


def address(repo: Path) -> str:
    """Where a push to origin goes. git gives a pre-push hook this, not the remote's name."""
    return git(repo, "remote", "get-url", "--push", "origin").strip()


def pushed(
    repo: Path, terms: privacy.PrivateTerms, lines: str, remote: str | None = None
) -> tuple[list[tuple[str, int | None, str]], int]:
    sent = privacy.check_push(repo, terms, remote or address(repo), lines)
    return [(f.path, f.line, f.rule) for f in sent.findings], sent.commits


def test_push_reads_every_commit_the_remote_lacks(pushing, terms):
    """A later commit that removes the text does not take it out of what is sent."""
    save(pushing, "Add a draft", {"draft.md": "line one\n"})
    leak = save(pushing, "Fill in the draft", {"draft.md": f"line one\nWe met {TERM}.\n"})
    save(pushing, "Trim the draft", {"draft.md": "line one\n"})
    assert pushed(pushing, terms, sending(pushing)) == ([(f"{leak}:draft.md", 2, "denylist")], 3)


def test_push_does_not_read_again_what_the_remote_has(git_repo, tmp_path, terms):
    with_remote(git_repo, tmp_path)
    save(git_repo, "Start", {"old.md": f"About {TERM}.\n"})
    git(git_repo, "push", "--quiet", "origin", "HEAD:refs/heads/main")
    save(git_repo, "Add notes", {"notes.md": "Nothing private here.\n"})
    assert pushed(git_repo, terms, sending(git_repo)) == ([], 1)


def test_push_reads_the_first_commit_of_a_repository(git_repo, tmp_path, terms):
    with_remote(git_repo, tmp_path)
    made = save(git_repo, "Start", {"a.md": f"About {TERM}.\n"})
    assert pushed(git_repo, terms, sending(git_repo)) == ([(f"{made}:a.md", 1, "denylist")], 1)


def test_push_reads_only_the_name_of_a_submodule(pushing, terms):
    head = git(pushing, "rev-parse", "HEAD").strip()
    for name in ("vendored", "quuxley"):
        git(pushing, "update-index", "--add", "--cacheinfo", f"160000,{head},{name}")
    # One of them is marked to be left out when git compares commits. It is sent all the same.
    (pushing / ".gitmodules").write_text(
        '[submodule "one"]\n\tpath = quuxley\n\turl = ./one\n\tignore = all\n'
    )
    git(pushing, "add", ".gitmodules")
    made = save_index(pushing, "Add two submodules")
    found = [(f"{made}:.gitmodules", 2, "denylist"), (f"{made}:quuxley", None, "denylist")]
    assert pushed(pushing, terms, sending(pushing)) == (found, 1)


def test_push_refuses_a_tag_that_points_at_a_file_or_a_folder(pushing, terms):
    """git sends such a tag, and it holds no commit to read. Unread is not the same as clean."""
    file, folder = (
        git(pushing, "rev-parse", name).strip() for name in ("HEAD:notes.md", "HEAD^{tree}")
    )
    git(pushing, "tag", "a-file", file)
    git(pushing, "tag", "-a", "a-folder", "-m", "A folder", folder)
    for tag, kind in (("a-file", "blob"), ("a-folder", "tree")):
        line = sending(pushing, to=f"refs/tags/{tag}", what=f"refs/tags/{tag}")
        with pytest.raises(privacy.PrivacyError, match=f"refs/tags/{tag} points at a {kind}"):
            privacy.check_push(pushing, terms, address(pushing), line)


def test_push_reads_commit_messages(pushing, terms):
    made = save(pushing, f"Tidy the loader\n\nFor {TERM}.", {"a.md": "a\n"})
    found = [(f"{made} commit message", 3, "denylist")]
    assert pushed(pushing, terms, sending(pushing)) == (found, 1)


def test_push_reads_file_names_and_the_rules_that_need_no_private_data(pushing, terms):
    made = save(pushing, "Add a note", {"zorblatt-industries.md": "a\n"})
    found, _ = pushed(pushing, terms, sending(pushing))
    assert found == [(f"{made}:zorblatt-industries.md", None, "denylist")]

    (pushing / "results").mkdir()
    (pushing / "results" / "out.json").write_text("{}\n")
    (pushing / ".env").write_text("KEY=value\n")
    git(pushing, "add", "-f", "results/out.json", ".env")
    kept = save_index(pushing, "Keep an output")
    found, commits = pushed(pushing, privacy.PrivateTerms(), sending(pushing))
    assert commits == 2 and found == [
        (f"{kept}:.env", None, "env-file"),
        (f"{kept}:results/out.json", None, "results-path"),
    ]


@pytest.mark.parametrize("ref", ["refs/heads/quuxley-work", "refs/tags/ZQ7-old"])
def test_push_reads_the_name_of_the_branch_or_tag(pushing, terms, ref):
    save(pushing, "Add notes", {"a.md": "a\n"})
    findings = privacy.check_push(
        pushing, terms, address(pushing), sending(pushing, to=ref)
    ).findings
    assert [(f.path, f.line) for f in findings] == [(ref, None)]
    assert findings[0].detail.endswith("(in the name of the branch or tag)")


def test_push_reads_the_message_of_an_annotated_tag(pushing, terms):
    save(pushing, "Add notes", {"a.md": "a\n"})
    git(pushing, "tag", "-a", "v1", "-m", f"First cut\n\nFor {TERM}.")
    line = sending(pushing, to="refs/tags/v1", what="refs/tags/v1")
    assert pushed(pushing, terms, line) == ([("tag v1 message", 3, "denylist")], 1)


def test_push_that_deletes_a_branch_reads_nothing(pushing, terms):
    head = git(pushing, "rev-parse", "HEAD").strip()
    line = f"(delete) {ZERO} refs/heads/quuxley-work {head}\n"
    assert pushed(pushing, terms, line) == ([], 0)


def test_push_reads_what_a_merge_itself_adds(pushing, terms):
    start = git(pushing, "rev-parse", "HEAD").strip()
    save(pushing, "One side", {"notes.md": "one side\n"})
    git(pushing, "checkout", "--quiet", "-b", "other", start)
    save(pushing, "Other side", {"notes.md": "other side\n"})
    merge = subprocess.run(["git", "-C", str(pushing), "merge", "-"], capture_output=True)
    assert merge.returncode != 0  # the two sides conflict
    merged = save(pushing, "Merge the two sides", {"notes.md": f"both sides, and {TERM}\n"})
    assert len(git(pushing, "log", "-1", "--format=%P").split()) == 2
    assert pushed(pushing, terms, sending(pushing)) == ([(f"{merged}:notes.md", 1, "denylist")], 3)


def test_push_does_not_report_what_a_merge_only_carries(git_repo, tmp_path, terms):
    with_remote(git_repo, tmp_path)
    save(git_repo, "Start", {"a.md": "a\n"})
    start = git(git_repo, "rev-parse", "HEAD").strip()
    save(git_repo, "Already sent", {"old.md": f"About {TERM}.\n"})
    git(git_repo, "push", "--quiet", "origin", "HEAD:refs/heads/main")
    git(git_repo, "checkout", "--quiet", "-b", "side", start)
    save(git_repo, "Side work", {"side.md": "side\n"})
    git(git_repo, "merge", "--quiet", "--no-ff", "-m", "Merge what was sent", "-")
    assert (git_repo / "old.md").is_file()
    assert pushed(git_repo, terms, sending(git_repo)) == ([], 2)


def test_push_asks_the_remote_what_it_has(pushing, tmp_path, terms):
    """What was fetched before is a copy that goes stale, so the remote itself is asked."""
    leak = save(pushing, "Add notes", {"a.md": f"About {TERM}.\n"})
    git(pushing, "push", "--quiet", "origin", "HEAD:refs/heads/main")
    save(pushing, "More work", {"b.md": "b\n"})
    line = sending(pushing, to="refs/heads/main")
    assert pushed(pushing, terms, line) == ([], 1)

    # The branch is moved back on the remote, from somewhere else, and nothing is fetched here:
    # `origin/main` still names the commit, and a push would put it back.
    remote = tmp_path / "remote.git"
    git(remote, "update-ref", "refs/heads/main", git(pushing, "rev-parse", "HEAD~2").strip())
    found = [(f"{leak}:a.md", 1, "denylist")]
    assert pushed(pushing, terms, line) == (found, 2)

    # The remote's name is pointed at a new, empty repository.
    empty = tmp_path / "empty.git"
    git(tmp_path, "init", "--quiet", "--bare", str(empty))
    git(pushing, "remote", "set-url", "origin", str(empty))
    assert pushed(pushing, terms, line) == (found, 3)


def test_push_asks_the_address_it_was_given_and_no_other(pushing, tmp_path, terms, monkeypatch):
    """git gives the hook the address with its rewriting rules already applied. Applied a
    second time, a rule for fetching would send the question to another repository."""
    made = save(pushing, "Add notes", {"a.md": f"About {TERM}.\n"})
    found = ([(f"{made}:a.md", 1, "denylist")], 1)
    remote, mirror = tmp_path / "remote.git", tmp_path / "mirror.git"
    git(tmp_path, "init", "--quiet", "--bare", str(mirror))
    git(pushing, "push", "--quiet", str(mirror), "HEAD:refs/heads/main")
    # Fetch from the mirror, which has the commit. Push to the remote itself, which does not.
    git(pushing, "config", f"url.{mirror}.insteadOf", str(remote))
    git(pushing, "config", f"url.{remote}.pushInsteadOf", str(remote))
    assert address(pushing) == str(remote)
    assert pushed(pushing, terms, sending(pushing)) == found

    # The remote's name is not an address: it is where git fetches from.
    with pytest.raises(privacy.PrivacyError, match="could not ask the remote what it has"):
        privacy.check_push(pushing, terms, "origin", sending(pushing))

    # Settings handed to git in the environment stay in force when the remote is asked.
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "protocol.file.allow")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "never")
    with pytest.raises(privacy.PrivacyError, match="could not ask the remote.*not allowed"):
        privacy.check_push(pushing, terms, str(remote), sending(pushing))


def test_push_leaves_out_what_the_remote_holds_under_a_tag_only(pushing, terms):
    """A commit the remote has need not be on one of its branches."""
    save(pushing, "A release", {"old.md": f"About {TERM}.\n"})
    git(pushing, "tag", "-a", "v1", "-m", "First cut")
    # A tag can also be on a file. That is nothing to leave out, and nothing to stop for.
    git(pushing, "tag", "a-file", git(pushing, "rev-parse", "HEAD:notes.md").strip())
    git(pushing, "push", "--quiet", "origin", "refs/tags/v1", "refs/tags/a-file")
    save(pushing, "More work", {"b.md": "b\n"})
    assert pushed(pushing, terms, sending(pushing)) == ([], 1)


def test_push_reads_what_the_remote_lists_one_line_at_a_time(pushing, tmp_path, terms):
    """A branch name may hold a character that some readers take for the end of a line. What
    comes after it is still the name, and never a commit to leave out."""
    made = save(pushing, "Add notes", {"a.md": f"About {TERM}.\n"})
    start, head = (git(pushing, "rev-parse", name).strip() for name in ("HEAD~1", "HEAD"))
    for rest in ("HEAD", head):
        git(tmp_path / "remote.git", "update-ref", f"refs/heads/x\u2028{rest}", start)
    assert pushed(pushing, terms, sending(pushing)) == ([(f"{made}:a.md", 1, "denylist")], 1)


def test_push_reads_all_of_the_history_when_the_remote_holds_commits_not_fetched_here(
    pushing, tmp_path, terms
):
    """What an unknown commit holds cannot be ruled out, so nothing is: reading more is safe."""
    push_from_elsewhere(tmp_path)
    made = save(pushing, "Add notes", {"a.md": f"About {TERM}.\n"})
    found = [(f"{made}:a.md", 1, "denylist")]

    sent = privacy.check_push(pushing, terms, address(pushing), sending(pushing))
    assert (sent.commits, sent.not_fetched) == (2, 1)
    assert [(f.path, f.line, f.rule) for f in sent.findings] == found

    git(pushing, "fetch", "--quiet", "origin")
    sent = privacy.check_push(pushing, terms, address(pushing), sending(pushing))
    assert (sent.commits, sent.not_fetched) == (1, 0)
    assert [(f.path, f.line, f.rule) for f in sent.findings] == found


def test_push_stops_when_the_remote_cannot_be_asked(pushing, tmp_path, terms):
    save(pushing, "Add notes", {"a.md": "a\n"})
    nowhere = str(tmp_path / "nowhere.git")
    with pytest.raises(privacy.PrivacyError, match="could not ask the remote what it has"):
        privacy.check_push(pushing, terms, nowhere, sending(pushing))
    # An address can carry a password. What is said about the failure does not.
    with pytest.raises(privacy.PrivacyError) as stopped:
        privacy.check_push(pushing, terms, f"file://me:s3cret@{nowhere}", sending(pushing))
    assert "could not ask the remote" in str(stopped.value) and "nowhere.git" in str(stopped.value)
    assert "s3cret" not in str(stopped.value)
    # A push that sends nothing asks nothing.
    assert pushed(pushing, terms, f"(delete) {ZERO} refs/heads/x {ZERO}\n", remote=nowhere) == (
        [],
        0,
    )


def test_an_address_is_shown_without_its_password():
    said = "fatal: unable to access 'https://me:s3cret@example.invalid/x.git/': no"
    assert privacy.without_credentials(said) == (
        "fatal: unable to access 'https://example.invalid/x.git/': no"
    )


def test_push_reads_every_branch_and_tag_sent_at_once(pushing, terms):
    start = git(pushing, "rev-parse", "HEAD").strip()
    leak = save(pushing, "One branch", {"one.md": f"About {TERM}.\n"})
    first = sending(pushing, to="refs/heads/one")
    git(pushing, "checkout", "--quiet", "-b", "two", start)
    save(pushing, "Another branch", {"two.md": "two\n"})
    lines = first + sending(pushing, to="refs/heads/two")
    assert pushed(pushing, terms, lines) == ([(f"{leak}:one.md", 1, "denylist")], 2)


def test_push_reads_a_commit_that_git_was_told_to_replace(pushing, terms):
    """`git replace` changes what git shows here. The push still sends the commit itself."""
    start = git(pushing, "rev-parse", "HEAD").strip()
    leak = save(pushing, f"Notes for {TERM}", {"a.md": f"About {TERM}.\n"})
    sent = git(pushing, "rev-parse", "HEAD").strip()
    git(pushing, "checkout", "--quiet", "--detach", start)
    save(pushing, "Notes", {"a.md": "About nothing.\n"})
    git(pushing, "replace", sent, "HEAD")
    line = f"HEAD {sent} refs/heads/topic {ZERO}\n"
    found = [(f"{leak} commit message", 1, "denylist"), (f"{leak}:a.md", 1, "denylist")]
    assert pushed(pushing, terms, line) == (found, 1)


def test_push_reads_a_source_written_with_spaces(pushing, terms):
    """git passes on the source as it was typed, and `HEAD^{/Add notes}` is a source."""
    made = save(pushing, "Add notes", {"a.md": f"About {TERM}.\n"})
    line = sending(pushing, what="HEAD^{/Add notes}")
    assert line.startswith("HEAD^{/Add notes} ")
    assert pushed(pushing, terms, line) == ([(f"{made}:a.md", 1, "denylist")], 1)


def test_push_reads_who_wrote_a_commit(monkeypatch, pushing, terms):
    monkeypatch.setenv("GIT_AUTHOR_NAME", "Quuxley")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "someone@zorblatt-industries.example")
    made = save(pushing, "Add notes", {"a.md": "a\n"})
    found = [
        (f"{made} commit author", None, "denylist"),
        (f"{made} commit committer", None, "denylist"),
    ]
    assert pushed(pushing, terms, sending(pushing)) == (found, 1)


def test_push_reads_the_name_inside_a_tag_and_a_tag_inside_a_tag(pushing, terms):
    save(pushing, "Add notes", {"a.md": "a\n"})
    git(pushing, "tag", "-a", "quuxley-v1", "-m", "First cut")
    # Renamed after its name was found. The tag itself still carries the old name.
    git(pushing, "tag", "release-v1", "quuxley-v1")
    git(pushing, "tag", "-d", "quuxley-v1")
    line = sending(pushing, to="refs/tags/release-v1", what="refs/tags/release-v1")
    found = [("tag release-v1 name inside the tag", None, "denylist")]
    assert pushed(pushing, terms, line) == (found, 1)

    git(pushing, "tag", "-a", "inner", "-m", f"For {TERM}.")
    git(pushing, "tag", "-a", "outer", "-m", "Points at a tag", "inner")
    line = sending(pushing, to="refs/tags/outer", what="refs/tags/outer")
    found = [("tag outer's inner tag message", 1, "denylist")]
    assert pushed(pushing, terms, line) == (found, 1)


WHO = "Test <test@example.invalid> 0 +0000"


def made_by_hand(repo: Path, more: str) -> str:
    """Store a commit on top of HEAD with these header fields after the usual ones."""
    head = git(repo, "rev-parse", "HEAD").strip()
    tree = git(repo, "rev-parse", "HEAD^{tree}").strip()
    raw = f"tree {tree}\nparent {head}\nauthor {WHO}\ncommitter {WHO}\n{more}\nWork\n"
    return subprocess.run(
        ["git", "-C", str(repo), "hash-object", "-t", "commit", "-w", "--stdin"],
        input=raw,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


def test_push_reads_a_signed_tag_that_a_merge_carries(pushing, terms):
    """Merging a signed tag copies the tag, its name and its message, into the merge commit."""
    head = git(pushing, "rev-parse", "HEAD").strip()
    made = made_by_hand(
        pushing,
        f"mergetag object {head}\n type commit\n tag quuxley-done\n tagger {WHO}\n \n"
        f" Signed off for {TERM}\n"
        # The letters of a signature are not words. `ZQ7` and `RX9` here are no finding.
        " -----BEGIN SSH SIGNATURE-----\n ZQ7/RX9+\n -----END SSH SIGNATURE-----\n",
    )
    found = [
        (f"{made[:7]} commit merged tag message", 1, "denylist"),
        (f"{made[:7]} commit merged tag name inside the tag", None, "denylist"),
    ]
    assert pushed(pushing, terms, f"HEAD {made} refs/heads/topic {ZERO}\n") == (found, 1)


def test_push_reads_every_header_field_but_a_hash_or_a_signature(pushing, terms):
    signature = "-----BEGIN PGP SIGNATURE-----\n \n ZQ7/RX9+\n -----END PGP SIGNATURE-----\n"
    signed = f"gpgsig {signature}gpgsig-sha256 {signature}"
    made = made_by_hand(pushing, f"encoding quuxley-8\n{signed}")
    found = [(f"{made[:7]} commit encoding", None, "denylist")]
    assert pushed(pushing, terms, f"HEAD {made} refs/heads/topic {ZERO}\n") == (found, 1)


def test_push_leaves_out_of_a_tag_only_the_signature_git_would_find(pushing, terms):
    """That is the last block that starts the way a signature does. A line that only looks
    like the start of one hides nothing, and neither does text signed inside the message."""
    save(pushing, "Add notes", {"a.md": "a\n"})
    # The four ways git knows a signature to begin. `ZQ7` and `RX9` inside one are no finding.
    kinds = ("PGP SIGNATURE", "PGP MESSAGE", "SIGNED MESSAGE", "SSH SIGNATURE")
    signatures = [f"-----BEGIN {kind}-----\n\nZQ7/RX9+\n-----END {kind}-----\n" for kind in kinds]
    signature = signatures[0]
    messages = {
        "boxed": f"Cut\n\n-----BEGIN NOTES-----\nFor {TERM}.\n-----END NOTES-----\n",
        **{f"signed-{n}": f"Cut\n\nMore.\nFor {TERM}.\n{s}" for n, s in enumerate(signatures)},
        "signed-inside": (
            f"Cut\n\n-----BEGIN PGP SIGNED MESSAGE-----\nHash: SHA256\nFor {TERM}.\n{signature}"
        ),
        "signed-then-more": f"Cut\n\n{signature}More.\nFor {TERM}.\n",
        # A signature is quoted in the message, which is then signed.
        "signed-twice": (
            f"Cut\n\n-----BEGIN PGP SIGNATURE-----\nFor {TERM}.\n-----END PGP SIGNATURE-----\n"
            f"{signature}"
        ),
        "cut-short": f"Cut\n\nFor {TERM}.\n-----BEGIN PGP SIGNATURE-----\n\nZQ7/RX9+\n",
    }
    lines = {"boxed": 4, "signed-inside": 5, "signed-then-more": 8, "cut-short": 3}
    lines |= {name: 4 for name in messages if name not in lines}
    for name, message in messages.items():
        git(pushing, "tag", "-a", name, "--cleanup=verbatim", "-m", message)
        line = sending(pushing, to=f"refs/tags/{name}", what=f"refs/tags/{name}")
        found = [(f"tag {name} message", lines[name], "denylist")]
        assert pushed(pushing, terms, line) == (found, 1), name


def test_push_reads_all_of_a_commit_message_and_where_a_link_points(pushing, terms):
    """A commit's signature is a header field. Nothing in its message is one."""
    message = (
        f"Add a link\n\n-----BEGIN PGP SIGNATURE-----\nFor {TERM}.\n-----END PGP SIGNATURE-----"
    )
    (pushing / "latest").symlink_to("notes/zorblatt-industries/plan.md")
    made = save(pushing, message, {})
    found = [(f"{made} commit message", 4, "denylist"), (f"{made}:latest", 1, "denylist")]
    assert pushed(pushing, terms, sending(pushing)) == (found, 1)


def test_push_reads_a_commit_that_deletes_a_file_and_a_file_that_is_not_text(pushing, terms):
    save(pushing, "Drop the notes", {"notes.md": None})
    (pushing / "blob.bin").write_bytes(b"\xff\xfe\x00" + TERM.encode() + b"\x00\xff")
    made = save(pushing, "Add a binary file", {})
    assert pushed(pushing, terms, sending(pushing)) == ([(f"{made}:blob.bin", 1, "denylist")], 2)


@pytest.mark.parametrize(
    "line",
    [
        f"HEAD {ZERO} refs/heads/topic",
        f"HEAD {ZERO} refs/heads/topic {ZERO} more",
        f"HEAD --all refs/heads/topic {ZERO}",
        f"HEAD {ZERO[:-1]} refs/heads/topic {ZERO}",
        f"HEAD {ZERO} refs/heads/topic {ZERO[:-1]}",
    ],
)
def test_push_stops_on_a_line_it_cannot_read(pushing, terms, line):
    with pytest.raises(privacy.PrivacyError, match="cannot be read"):
        privacy.check_push(pushing, terms, address(pushing), line + "\n")


def test_pre_push_hook_hands_over_what_is_pushed_and_blocks_when_the_check_fails(pushing, tmp_path):
    privacy.install_hooks(pushing)
    harness_stand_in(pushing, EVERY_MARKER)
    env, calls, _ = fake_uv(tmp_path)
    assert commit(pushing, env) == 0
    head = git(pushing, "rev-parse", "HEAD").strip()
    push = ["git", "-C", str(pushing), "push", "--quiet", "origin", "HEAD:refs/heads/topic"]

    blocked = subprocess.run(push, env={**env, "UV_PUSH_EXIT": "1"}, capture_output=True)
    assert blocked.returncode != 0
    assert git(pushing, "ls-remote", "origin", "refs/heads/topic") == ""
    last_call = calls.read_text().splitlines()[-1].split()
    # The address the push goes to, which is not always where the remote's name fetches from.
    assert last_call == [*CHECK, "--require-data", "--push", str(tmp_path / "remote.git")]
    assert Path(env["UV_PUSHED"]).read_text() == f"HEAD {head} refs/heads/topic {ZERO}\n"

    assert subprocess.run(push, env=env, capture_output=True).returncode == 0
    assert head in git(pushing, "ls-remote", "origin", "refs/heads/topic")


def test_hooks_block_a_push_when_git_was_started_outside_the_working_tree(pushing, tmp_path):
    """Given only `--git-dir`, git takes the directory it was started in for the checkout."""
    privacy.install_hooks(pushing)
    harness_stand_in(pushing, EVERY_MARKER)
    env, calls, _ = fake_uv(tmp_path)
    assert commit(pushing, env) == 0
    made = calls.read_text()
    # An empty directory, and the top of another repository: neither has the harness, and
    # neither is where this repository's files are.
    empty, another = tmp_path / "empty", tmp_path / "another"
    empty.mkdir()
    git(tmp_path, "init", "--quiet", str(another))
    push = ["git", f"--git-dir={pushing / '.git'}", "push", "--quiet", "origin"]
    for elsewhere in (empty, another):
        blocked = subprocess.run(
            [*push, "HEAD:refs/heads/topic"], cwd=elsewhere, env=env, capture_output=True, text=True
        )
        assert blocked.returncode != 0, elsewhere.name
        assert "git was not started from a working tree of this repository" in blocked.stderr
        assert "Push blocked." in blocked.stderr
    assert calls.read_text() == made  # the check itself was never reached
    assert git(pushing, "ls-remote", "origin", "refs/heads/topic") == ""


def test_hooks_block_when_git_was_told_where_the_repository_or_the_working_tree_is(
    pushing, tmp_path
):
    """Started in a folder with `--git-dir`, git takes that folder for all of the working tree.
    The harness is not found there, and stepping aside would let anything through."""
    hooks = privacy.install_hooks(pushing)
    harness_stand_in(pushing, EVERY_MARKER)
    env, calls, _ = fake_uv(tmp_path)
    assert commit(pushing, env) == 0
    made, commits = calls.read_text(), git(pushing, "rev-list", "--all")
    inside, outside = pushing / "src", tmp_path / "a" / "b"
    outside.mkdir(parents=True)
    back = os.path.relpath(pushing, outside)
    told = {
        "the repository, from a folder": (inside, {"GIT_DIR": str(pushing / ".git")}),
        "the same, by a relative path": (inside, {"GIT_DIR": "../.git"}),
        "a folder as the working tree, from outside": (
            tmp_path,
            {"GIT_DIR": str(pushing / ".git"), "GIT_WORK_TREE": str(inside)},
        ),
        "the same, from the top of the real one": (
            pushing,
            {"GIT_DIR": str(pushing / ".git"), "GIT_WORK_TREE": str(inside)},
        ),
        "both, from outside": (outside, {"GIT_DIR": f"{back}/.git", "GIT_WORK_TREE": back}),
    }
    message = tmp_path / "message"
    message.write_text("a message to check\n")
    for how, (start_in, more) in told.items():
        for hook in hooks:
            result = subprocess.run(
                ["/bin/sh", str(hook), str(message)],
                cwd=start_in,
                env={**env, **more},
                capture_output=True,
                text=True,
            )
            assert result.returncode == 1, (how, hook.name, result.stderr)
            assert "git was not started from a working tree of this repository" in result.stderr
    # And as git runs them: a commit and a push, each started in a folder with `--git-dir`.
    start = ["git", f"--git-dir={pushing / '.git'}"]
    for command, stops in (
        (["commit", "--quiet", "--allow-empty", "-m", "a message to check"], "Commit blocked."),
        (["push", "--quiet", "origin", "HEAD:refs/heads/topic"], "Push blocked."),
    ):
        blocked = subprocess.run(
            [*start, *command], cwd=inside, env=env, capture_output=True, text=True
        )
        assert blocked.returncode != 0, command[0]
        assert stops in blocked.stderr
    assert calls.read_text() == made  # no check was ever reached
    assert git(pushing, "rev-list", "--all") == commits
    assert git(pushing, "ls-remote", "origin", "refs/heads/topic") == ""


def test_pre_push_hook_does_nothing_where_no_harness_can_check_a_push(pushing, tmp_path):
    privacy.install_hooks(pushing)
    env, calls, _ = fake_uv(tmp_path)
    refuse = {**env, "UV_PUSH_EXIT": "1"}
    push = ["git", "-C", str(pushing), "push", "--quiet", "origin"]

    # No harness at all: nothing to run.
    assert subprocess.run([*push, "HEAD:refs/heads/one"], env=refuse).returncode == 0
    assert not calls.exists()
    # A harness from before pushes were checked: the commit hooks run, the push hook does not.
    harness_stand_in(pushing, f"# {privacy.MESSAGE_CHECK_MARKER}\n")
    assert commit(pushing, env) == 0
    made = calls.read_text()
    assert subprocess.run([*push, "HEAD:refs/heads/two"], env=refuse).returncode == 0
    assert calls.read_text() == made
    # The same from a second working tree of the repository, which shares the hooks.
    second = pushing.parent / "second"
    git(pushing, "worktree", "add", "--quiet", "--detach", str(second))
    pushed_from = ["git", "-C", str(second), "push", "--quiet", "origin", "HEAD:refs/heads/three"]
    assert subprocess.run(pushed_from, env=refuse).returncode == 0
    assert calls.read_text() == made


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
    for pair in (
        ["--staged", "--message", str(tmp_path)],
        ["--staged", "--push", "origin"],
        ["--message", str(tmp_path), "--push", "origin"],
    ):
        both = CliRunner().invoke(app, ["privacy-check", *pair])
        assert both.exit_code == 2, pair
        assert "give one of them" in both.output


@pytest.mark.parametrize(
    "mode", [[], ["--staged"], ["--message", "MESSAGE"], ["--push", "origin"]], ids=str
)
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


def test_cli_checks_a_push(monkeypatch, pushing, data_dir, tmp_path):
    monkeypatch.setenv("FUZZY_EVAL_DATA", str(data_dir))
    monkeypatch.setattr("fuzzy_eval.cli.REPO_ROOT", pushing)
    check = ["privacy-check", "--push", address(pushing)]
    save(pushing, "Add notes", {"a.md": "a\n"})
    clean = CliRunner().invoke(app, check, input=sending(pushing))
    assert clean.exit_code == 0, clean.output
    assert "privacy-check passed: 1 commit to push, no findings" in clean.output

    leak = save(pushing, "Add more", {"b.md": f"For {TERM}.\n"})
    save(pushing, "Take it out again", {"b.md": "b\n"})
    found = CliRunner().invoke(app, check, input=sending(pushing))
    assert found.exit_code == 1
    flat = " ".join(found.output.split())
    assert f"{leak}:b.md:1: denylist: {TERM}" in flat
    assert "privacy-check FAILED: 1 finding in 3 commits to push" in flat
    # Taking the text out in a later commit, as here, is not a fix. The output says what is,
    # for a commit and for the other things a finding can be in.
    assert "A later commit that removes the text does not" in flat and "git rebase -i" in flat
    assert "by making the tag again" in flat and "by pushing under another name" in flat
    assert "has not fetched" not in flat

    # While the remote holds a commit that was never fetched here, the output says what to do.
    push_from_elsewhere(tmp_path)
    found = CliRunner().invoke(app, check, input=sending(pushing))
    flat = " ".join(found.output.split())
    assert "privacy-check FAILED: 1 finding in 4 commits to push" in flat
    assert "holds commits this repository has not fetched" in flat and "Run `git fetch`" in flat
    # No finding, no advice: the commit with the text is taken off the branch.
    git(pushing, "reset", "--quiet", "--hard", f"{leak}~1")
    clean = CliRunner().invoke(app, check, input=sending(pushing))
    assert clean.exit_code == 0 and "has not fetched" not in clean.output

    garbled = CliRunner().invoke(app, check, input="not what git sends\n")
    assert garbled.exit_code == 2 and "cannot be read" in garbled.output


def test_cli_push_check_run_by_hand_says_the_hook_runs_it(monkeypatch, capsys):
    """Typed at a terminal it would otherwise wait for input that never comes."""

    class Terminal(io.TextIOWrapper):
        def isatty(self) -> bool:
            return True

    monkeypatch.setattr("sys.stdin", Terminal(io.BytesIO()))
    with pytest.raises(typer.Exit) as stopped:
        cli.pre_push_input()
    assert stopped.value.exit_code == 2
    assert "it is run by that hook" in capsys.readouterr().err

    # A name git allows need not be text in any encoding. It is read all the same.
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(b"a line\ncaf\xe9\n")))
    assert cli.pre_push_input() == "a line\ncaf\ufffd\n"


def test_cli_prints_a_finding_in_a_file_whose_name_is_not_text(monkeypatch, pushing, data_dir):
    monkeypatch.setenv("FUZZY_EVAL_DATA", str(data_dir))
    monkeypatch.setattr("fuzzy_eval.cli.REPO_ROOT", pushing)
    blob = subprocess.run(
        ["git", "-C", str(pushing), "hash-object", "-w", "--stdin"],
        input=f"About {TERM}.\n",
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    name = os.fsdecode(b"caf\xe9.md")
    git(pushing, "update-index", "--add", "--cacheinfo", f"100644,{blob},{name}")
    made = save_index(pushing, "Add a note")
    check = ["privacy-check", "--push", address(pushing)]
    result = CliRunner().invoke(app, check, input=sending(pushing))
    assert result.exit_code == 1, result.output
    assert f"{made}:caf\\udce9.md:1: denylist: {TERM}" in result.output


def test_cli_installs_the_hooks(monkeypatch, git_repo):
    monkeypatch.setattr("fuzzy_eval.cli.REPO_ROOT", git_repo)
    result = CliRunner().invoke(app, ["privacy-check", "--install-hook"])
    assert result.exit_code == 0, result.output
    for name in ("pre-commit", "commit-msg", "pre-push"):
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
