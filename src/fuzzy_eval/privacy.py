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

HOOK_SCRIPT = f"""#!/bin/sh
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
        self._patterns: list[tuple[str, re.Pattern[str]]] = []
        if self.data_paths:
            # The directory itself or anything below it, but not a sibling with a longer name.
            body = "|".join(re.escape(path) for path in sorted(self.data_paths, key=len)[::-1])
            self._patterns.append(("data-path", re.compile(rf"(?:{body})(?![\w.-])", re.I)))
        if self.ids:
            # IDs are exact identifiers, so they are matched exactly: whole token, same case.
            body = _alternation(self.ids)
            self._patterns.append(
                ("private-id", re.compile(rf"(?<![A-Za-z0-9_])(?:{body})(?![A-Za-z0-9_])"))
            )
        if self.denylist:
            body = _alternation(self.denylist)
            self._patterns.append(("denylist", re.compile(rf"(?<!\w)(?:{body})(?!\w)", re.I)))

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


def _path_spellings(data_dir: Path) -> list[str]:
    spellings = [str(data_dir.absolute()), str(data_dir.resolve())]
    for spelling in list(spellings):
        with contextlib.suppress(ValueError):  # not under the home directory
            spellings.append("~/" + str(Path(spelling).relative_to(Path.home())))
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
    With `staged`, it covers the staged version of each file about to be committed.
    """
    if staged:
        names = _names(_git(repo, "diff", "--cached", "--name-only", "-z", "--diff-filter=ACMR"))
    else:
        names = _names(_git(repo, "ls-files", "-z", "--cached", "--others", "--exclude-standard"))
    findings: list[Finding] = []
    for name in names:
        findings += scan_path(name)
        if staged:
            content = _git(repo, "show", f":{name}")
        elif (repo / name).is_file():
            content = (repo / name).read_bytes()
        else:
            continue  # deleted in the working tree, or a submodule
        findings += terms.scan(name, content.decode("utf-8", errors="replace"))
    return findings, len(names)


def install_hook(repo: Path) -> Path:
    """Write the pre-commit hook. An existing hook that is not ours is left alone."""
    raw = os.fsdecode(_git(repo, "rev-parse", "--git-path", "hooks/pre-commit")).strip()
    hook = Path(raw) if Path(raw).is_absolute() else repo / raw
    if hook.exists() and HOOK_MARKER not in hook.read_text(encoding="utf-8", errors="replace"):
        raise PrivacyError(
            f"{hook} already exists and was not written by fuzzy-eval; "
            "add `uv run fe privacy-check --staged` to it by hand"
        )
    hook.parent.mkdir(parents=True, exist_ok=True)
    hook.write_text(HOOK_SCRIPT, encoding="utf-8")
    hook.chmod(0o755)
    return hook
