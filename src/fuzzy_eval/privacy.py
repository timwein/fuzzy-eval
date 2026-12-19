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

#: Said when a finding sits on a line of the message file that git may have written itself.
GIT_WROTE_ADVICE = (
    "Some of these are on comment lines or below a scissors line. Where git wrote those "
    "lines itself (its comments in the editor, the diff from `git commit -v`), it may drop "
    "them from the commit, but the check cannot tell, so it reads them all. To commit "
    "without lines git wrote, give the message with `git commit -m` or "
    "`git commit -F <file>`, and leave out `-v`."
)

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

#: Marks that stand for an apostrophe. A possessive must not hide the name it is added to.
APOSTROPHES = "'\u2019\u2018\u02bc"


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


def _loose(term: str) -> str:
    """A pattern for the term's words in order, whatever joins them. Empty if it has no words.

    A word is a run of letters and digits. `Acme Corp` is then found in `acme-corp_notes.md`
    and `ACME_CORP_URL`, and `zeta_memo_v3` in `zeta-memo-v3.md`. An apostrophe in the term
    may be left out or written as any punctuation: `Barlow's` covers `barlows` and `barlow-s`.
    """
    pieces = re.split(r"([\W_]+)", term)  # words at the even places, what joins them between
    pattern = ""
    for word, joint in zip(pieces[::2], ["", *pieces[1::2]], strict=True):
        if not word:
            continue  # punctuation at either end of the term is not looked for
        if pattern:
            pattern += r"[\W_]*" if joint.strip(APOSTROPHES) == "" else r"[\W_]+"
        pattern += re.escape(word)
    return pattern


def _loose_alternation(terms: Iterable[str]) -> str:
    # Longest first, so a term that contains another is reported whole.
    patterns = {pattern for pattern in map(_loose, terms) if pattern}
    body = "|".join(sorted(patterns, key=lambda pattern: (-len(pattern), pattern)))
    # Whole words: a letter or digit on either side means a different word.
    return rf"(?<![^\W_])(?:{body})(?![^\W_])" if body else ""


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
        #: Terms as written. Applied to text: a file's contents or a commit message.
        self._patterns: list[tuple[str, re.Pattern[str]]] = []
        #: Terms by their words, whatever joins them. Applied to text and to file names.
        self._loose_patterns: list[tuple[str, re.Pattern[str]]] = []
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
            # `zeta_memo_v3` may also be spelled `zeta-memo-v3`, or sit inside `zeta_memo_v3_old`.
            # An ID with no letter in it, such as a date, is only looked for as written:
            # by its words it would match far too much.
            loose = _loose_alternation(i for i in self.ids if re.search(r"[^\W\d_]", i))
            if loose:
                self._loose_patterns.append(("private-id", re.compile(loose)))
        if self.denylist:
            body = _alternation(self.denylist)
            self._patterns.append(("denylist", re.compile(rf"(?<!\w)(?:{body})(?!\w)", re.I)))
            loose = _loose_alternation(self.denylist)
            if loose:
                self._loose_patterns.append(("denylist", re.compile(loose, re.I)))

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
        """Private data in text.

        A term is found as written and by its words, so also inside a longer name such as
        `acme_corp_notes` or `ACME-CORP.md`.
        """
        found: dict[Finding, None] = {}
        for rule, pattern in (*self._patterns, *self._loose_patterns):
            for match in pattern.finditer(text):
                line = text.count("\n", 0, match.start()) + 1
                # On one line, however the words were joined: a match may span a line break.
                found[Finding(path, line, rule, " ".join(match.group(0).split()))] = None
        return list(found)

    def scan_name(self, path: str) -> list[Finding]:
        """Private IDs and denylisted terms in a file's own path, which is as public as its text."""
        found: dict[tuple[str, str], Finding] = {}
        # The path as written, then with its apostrophes dropped: `O'Brien.md` names "OBrien".
        for written in (path, _drop_apostrophes(path)):
            for rule, pattern in self._loose_patterns:
                for match in pattern.finditer(written):
                    detail = f"{match.group(0)} (in the file name)"
                    found.setdefault(
                        (rule, _drop_apostrophes(match.group(0))), Finding(path, None, rule, detail)
                    )
        return list(found.values())


def _drop_apostrophes(text: str) -> str:
    return text.translate({ord(mark): None for mark in APOSTROPHES})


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

    Every line of the message file is checked. git drops comment lines, and the diff that
    `git commit -v` adds below its scissors line, only with some settings, and a hook cannot
    see which are in force. Skipping them would let text through whenever git keeps them.
    """
    return terms.scan("commit message", text)


def lines_git_wrote(text: str) -> set[int]:
    """The lines of a message file that git may have written, numbered from 1.

    Those are comment lines, which name the branch and the changed files, and everything from
    a scissors line down. They are checked like any other line; this only lets a finding there
    be explained.
    """
    written: set[int] = set()
    below_scissors = False
    # Split as `scan` counts lines: on the line feed only.
    for number, line in enumerate(text.removesuffix("\n").split("\n"), start=1):
        below_scissors = below_scissors or line.rstrip().endswith(SCISSORS)
        if below_scissors or line.startswith("#"):
            written.add(number)
    return written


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
