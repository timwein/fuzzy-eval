"""Privacy guard: keep private data out of this repository (SPEC section 3)."""

from __future__ import annotations

import contextlib
import os
import re
import subprocess
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from fuzzy_eval.config import ConfigError, load_yaml

HOOK_MARKER = "fuzzy-eval privacy guard"
#: The commit-msg hook looks for this text in a checkout's copy of this file. Hooks are shared
#: by every working tree, and one whose harness predates the message check cannot run it.
MESSAGE_CHECK_MARKER = "privacy guard: commit messages are checked"

PRE_COMMIT_HOOK = f"""#!/bin/sh
# {HOOK_MARKER}. Installed by `fe privacy-check --install-hook`.
# It blocks a commit whose staged changes contain private data (SPEC section 3).
top=$(git rev-parse --show-toplevel) || exit 1
if [ ! -f "$top/src/fuzzy_eval/privacy.py" ]; then
    # Hooks are shared by every working tree; one without the harness has nothing to run.
    exit 0
fi
if ! command -v uv >/dev/null 2>&1; then
    echo "privacy guard: uv was not found, so the check could not run. Commit blocked." >&2
    exit 1
fi
cd "$top" || exit 1
exec uv run --quiet fe privacy-check --staged
"""

COMMIT_MSG_HOOK = f"""#!/bin/sh
# {HOOK_MARKER}. Installed by `fe privacy-check --install-hook`.
# It blocks a commit whose message contains private data (SPEC section 3).
top=$(git rev-parse --show-toplevel) || exit 1
if ! grep -qs "{MESSAGE_CHECK_MARKER}" "$top/src/fuzzy_eval/privacy.py"; then
    # Hooks are shared by every working tree; one without the harness, or with a harness
    # that cannot check a message yet, has nothing to run.
    exit 0
fi
if ! command -v uv >/dev/null 2>&1; then
    echo "privacy guard: uv was not found, so the check could not run. Commit blocked." >&2
    exit 1
fi
case "$1" in
    /*) message=$1 ;;
    *) message=$PWD/$1 ;;
esac
cd "$top" || exit 1
exec uv run --quiet fe privacy-check --message "$message"
"""

#: Hook name to its script and the line to add by hand when someone else's hook is in the way.
#: `pre-commit` sees the staged files; only `commit-msg` is given the message.
HOOKS = {
    "pre-commit": (PRE_COMMIT_HOOK, "uv run fe privacy-check --staged"),
    "commit-msg": (COMMIT_MSG_HOOK, 'uv run fe privacy-check --message "$1"'),
}

#: git puts a copy of the diff below this line when asked to show it in the message editor.
SCISSORS = "------------------------ >8 ------------------------"


class PrivacyError(ConfigError):
    """The privacy check itself could not run."""


@dataclass(frozen=True)
class Finding:
    path: str
    line: int | None
    rule: str
    detail: str

    def __str__(self) -> str:
        where = self.path if self.line is None else f"{self.path}:{self.line}"
        return f"{where}: {self.rule}: {self.detail}"


def _alternation(terms: Iterable[str]) -> str:
    # Longest first, so a term that contains another is reported whole.
    ordered = sorted(set(terms), key=lambda term: (-len(term), term))
    return "|".join(r"\s+".join(re.escape(word) for word in term.split()) for term in ordered)


def _words(text: str) -> str:
    """Text as plain words: apostrophes dropped, every other run of punctuation made a space.

    A file name joins its words with hyphens, underscores and dots, so `acme-corp_notes.md`
    and "Acme Corp" only meet once both are written this way.
    """
    return re.sub(r"[\W_]+", " ", re.sub(r"['’]", "", text)).strip()


class PrivateTerms:
    """What must never appear in this repository. Empty when there is no data directory."""

    def __init__(
        self,
        data_paths: Iterable[str] = (),
        ids: Iterable[str] = (),
        denylist: Iterable[str] = (),
    ) -> None:
        self.data_paths = tuple(dict.fromkeys(path for path in data_paths if path))
        # A one-character or all-digit ID would match far too much to be a useful signal.
        self.ids = frozenset(i for i in ids if len(i) >= 2 and not i.isdigit())
        self.denylist = tuple(dict.fromkeys(term.strip() for term in denylist if term.strip()))
        #: Applied to text: a file's contents or a commit message.
        self._patterns: list[tuple[str, re.Pattern[str]]] = []
        #: Applied to a file's path once it is written as plain words.
        self._name_patterns: list[tuple[str, re.Pattern[str]]] = []
        if self.data_paths:
            # The directory itself or anything below it, but not a sibling with a longer name
            # (`<dir>-old`, `<dir>.bak`). A full stop that ends a sentence is not part of a name.
            end = r"(?![\w-])(?!\.\w)"
            body = "|".join(re.escape(path) for path in sorted(self.data_paths, key=len)[::-1])
            self._patterns.append(("data-path", re.compile(rf"(?:{body}){end}", re.I)))
            # Written relatively, the path is some `../` steps and then the tail of the full
            # path: `../<dir>`, `../../<parent>/<dir>` and so on.
            tails: set[str] = set()
            for path in self.data_paths:
                parts = [part for part in path.split("/") if part] if path.startswith("/") else []
                tails.update("/".join(parts[start:]) for start in range(len(parts)))
            if tails:
                body = "|".join(re.escape(tail) for tail in sorted(tails, key=len)[::-1])
                self._patterns.append(
                    ("data-path", re.compile(rf"(?:\.\./)+(?:{body}){end}", re.I))
                )
        if self.ids:
            # IDs are exact identifiers, so they are matched exactly: whole token, same case.
            body = _alternation(self.ids)
            self._patterns.append(
                ("private-id", re.compile(rf"(?<![A-Za-z0-9_])(?:{body})(?![A-Za-z0-9_])"))
            )
            # In a file name `zeta_memo_v3` may be spelled `zeta-memo-v3`. A name with no
            # letter in it, such as a date, is left out: it would match far too much.
            named = {words for words in map(_words, self.ids) if re.search(r"[^\W\d_]", words)}
            if named:
                body = _alternation(named)
                self._name_patterns.append(("private-id", re.compile(rf"(?<!\w)(?:{body})(?!\w)")))
        if self.denylist:
            body = _alternation(self.denylist)
            self._patterns.append(("denylist", re.compile(rf"(?<!\w)(?:{body})(?!\w)", re.I)))
            named = {words for words in map(_words, self.denylist) if words}
            if named:
                body = _alternation(named)
                self._name_patterns.append(
                    ("denylist", re.compile(rf"(?<!\w)(?:{body})(?!\w)", re.I))
                )

    @classmethod
    def load(cls, data_dir: Path | None) -> PrivateTerms:
        """Read the private IDs and the denylist from the data directory, if there is one."""
        if data_dir is None:
            return cls()
        denylist_path = data_dir / "privacy" / "denylist.txt"
        denylist = (
            denylist_path.read_text(encoding="utf-8").splitlines()
            if denylist_path.is_file()
            else []
        )
        return cls(_path_spellings(data_dir), private_ids(data_dir), denylist)

    @property
    def empty(self) -> bool:
        return not self._patterns

    def scan(self, path: str, text: str) -> list[Finding]:
        found: dict[Finding, None] = {}
        for rule, pattern in self._patterns:
            for match in pattern.finditer(text):
                line = text.count("\n", 0, match.start()) + 1
                found[Finding(path, line, rule, match.group(0))] = None
        return list(found)

    def scan_name(self, path: str) -> list[Finding]:
        """Private IDs and denylisted terms in a file's own path, which is as public as its text."""
        words = _words(path)
        found: dict[Finding, None] = {}
        for rule, pattern in self._name_patterns:
            for match in pattern.finditer(words):
                found[Finding(path, None, rule, f"{match.group(0)} (in the file name)")] = None
        return list(found)


def _path_spellings(data_dir: Path) -> list[str]:
    """The data directory written in full and from the home directory (`~`, `$HOME`, `${HOME}`)."""
    full = [str(data_dir.absolute()), str(data_dir.resolve())]
    spellings = list(full)
    for spelling in full:
        for home in dict.fromkeys((Path.home(), Path.home().resolve())):
            with contextlib.suppress(ValueError):  # not under the home directory
                below = Path(spelling).relative_to(home)
                spellings += [f"{prefix}/{below}" for prefix in ("~", "$HOME", "${HOME}")]
    return spellings


def _collect_ids(node: object, out: set[str]) -> None:
    if isinstance(node, dict):
        value = node.get("id")
        if isinstance(value, str):
            out.add(value)
        for child in node.values():
            _collect_ids(child, out)
    elif isinstance(node, list):
        for child in node:
            _collect_ids(child, out)


def private_ids(data_dir: Path) -> set[str]:
    """Every task ID and input ID listed in the data directory, whatever shape its files have."""
    ids: set[str] = set()
    files = sorted((data_dir / "tasks").glob("*.y*ml")) + [data_dir / "inputs" / "MANIFEST.yaml"]
    for path in files:
        if path.is_file():
            _collect_ids(load_yaml(path), ids)
    return ids


def _git(repo: Path, *args: str) -> bytes:
    try:
        return subprocess.run(
            ["git", "-C", str(repo), *args], check=True, capture_output=True
        ).stdout
    except (OSError, subprocess.CalledProcessError) as exc:
        detail = getattr(exc, "stderr", b"") or str(exc).encode()
        raise PrivacyError(f"git {' '.join(args)} failed: {detail.decode().strip()}") from exc


def _names(output: bytes) -> list[str]:
    return sorted({os.fsdecode(name) for name in output.split(b"\0") if name})


def scan_path(path: str) -> list[Finding]:
    """Rules that need no private data: results, .env files and the private repo's name."""
    findings = []
    parts = PurePosixPath(path).parts
    if "results" in parts[:-1]:
        findings.append(Finding(path, None, "results-path", "results never live in this repo"))
    if parts and parts[-1] == ".env":
        findings.append(Finding(path, None, "env-file", "secrets files are not committed"))
    if "fuzzy-eval-private" in path:
        findings.append(Finding(path, None, "private-path", "path names the private repo"))
    return findings


def check_repo(repo: Path, terms: PrivateTerms, staged: bool = False) -> tuple[list[Finding], int]:
    """Scan the repo and return (findings, number of files checked).

    By default this covers every tracked file plus untracked files that are not ignored.
    With `staged`, it covers the staged version of each file about to be committed. A file's
    name is checked as well as its contents.
    """
    if staged:
        names = _names(_git(repo, "diff", "--cached", "--name-only", "-z", "--diff-filter=ACMR"))
    else:
        names = _names(_git(repo, "ls-files", "-z", "--cached", "--others", "--exclude-standard"))
    findings: list[Finding] = []
    for name in names:
        findings += scan_path(name)
        findings += terms.scan_name(name)
        if staged:
            content = _git(repo, "show", f":{name}")
        elif (repo / name).is_file():
            content = (repo / name).read_bytes()
        else:
            continue  # deleted in the working tree, or a submodule
        findings += terms.scan(name, content.decode("utf-8", errors="replace"))
    return findings, len(names)


def scan_message(text: str, terms: PrivateTerms) -> list[Finding]:
    """Private data in a commit message, which is as public as the files it describes.

    Comment lines are checked too: with some settings git keeps them, and they name the branch
    and the files. Text below git's scissors line (a comment mark, then the scissors) is the
    copy of the diff that `git commit -v` shows and then drops; the file check covers it.
    """
    lines = text.splitlines()
    for index, line in enumerate(lines):
        mark, _, rest = line.rstrip().partition(" ")
        if rest == SCISSORS and mark:
            lines = lines[:index]
            break
    return terms.scan("commit message", "\n".join(lines))


def install_hooks(repo: Path) -> list[Path]:
    """Write the pre-commit and commit-msg hooks. A hook that is not ours is left alone."""
    written: list[Path] = []
    in_the_way: list[str] = []
    for name, (script, by_hand) in HOOKS.items():
        raw = os.fsdecode(_git(repo, "rev-parse", "--git-path", f"hooks/{name}")).strip()
        hook = Path(raw) if Path(raw).is_absolute() else repo / raw
        if hook.exists() and HOOK_MARKER not in hook.read_text(encoding="utf-8", errors="replace"):
            in_the_way.append(
                f"{hook} already exists and was not written by fuzzy-eval; "
                f"add `{by_hand}` to it by hand"
            )
            continue
        hook.parent.mkdir(parents=True, exist_ok=True)
        hook.write_text(script, encoding="utf-8")
        hook.chmod(0o755)
        written.append(hook)
    if in_the_way:
        installed = f" (installed: {', '.join(hook.name for hook in written)})" if written else ""
        raise PrivacyError("; ".join(in_the_way) + installed)
    return written
