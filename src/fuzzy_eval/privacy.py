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
#: The same, for refusing to check without the data directory, and for the check at push time.
REQUIRE_DATA_MARKER = "privacy guard: a hook refuses to check without the data directory"
PUSH_CHECK_MARKER = "privacy guard: pushes are checked"

#: Said when a finding sits on a line of the message file that git may have written itself.
GIT_WROTE_ADVICE = (
    "Some of these are on comment lines or below a scissors line. Where git wrote those "
    "lines itself (its comments in the editor, the diff from `git commit -v`), it may drop "
    "them from the commit, but the check cannot tell, so it reads them all. To commit "
    "without lines git wrote, give the message with `git commit -m` or "
    "`git commit -F <file>`, and leave out `-v`."
)

#: Said when a push is refused. What is already made is fixed by making it again.
PUSH_ADVICE = (
    "A finding that starts with a commit's short name is in that commit. A later commit that "
    "removes the text does not take it out of what is sent: rewrite the commit itself, with "
    "`git commit --amend` for the last one or `git rebase -i` for an earlier one. A finding in "
    "a tag is fixed by making the tag again, and one in the name of a branch or tag by pushing "
    "under another name."
)


#: Said with it when the remote has branches or tags that were never fetched here.
NOT_FETCHED_ADVICE = (
    "The remote holds commits this repository has not fetched, so commits it already has may "
    "have been read here as new. Run `git fetch` and push again: what the remote has is then "
    "left out."
)


def _hook(blocks: str, stops: str, cannot_run: str, command: str) -> str:
    """A hook script. `cannot_run` is the shell test for a checkout that has no such check."""
    return f"""#!/bin/sh
# {HOOK_MARKER}. Installed by `fe privacy-check --install-hook`.
# It blocks {blocks} (SPEC section 3).
blocked() {{
    echo "privacy guard: $1, so the check could not run. {stops} blocked." >&2
    exit 1
}}
command -v grep >/dev/null 2>&1 || blocked "grep was not found"
top=$(git rev-parse --show-toplevel) || exit 1
here=$(git rev-parse --absolute-git-dir) || exit 1
# Told where the repository or the working tree is (`--git-dir`, `--work-tree`, or the
# variables they set), git can take another directory for the working tree: the one it was
# started in, or a folder inside the real one. The harness is not found from there, and
# stepping aside would let anything through. So git is asked again without being told, from
# where this hook runs, and must find the same repository with the same top.
found() (
    unset GIT_DIR GIT_WORK_TREE
    git rev-parse "$1" 2>/dev/null
)
[ "$(found --absolute-git-dir)" = "$here" ] && [ "$(found --show-toplevel)" = "$top" ] ||
    blocked "git was not started from a working tree of this repository"
harness="$top/src/fuzzy_eval/privacy.py"
if {cannot_run}; then
    # Hooks are shared by every working tree; one without the harness, or with a harness
    # that cannot make this check yet, has nothing to run.
    exit 0
fi
command -v uv >/dev/null 2>&1 || blocked "uv was not found"
# A harness that can refuse to check without the data directory is asked to.
strict=
if grep -qs "{REQUIRE_DATA_MARKER}" "$harness"; then
    strict=--require-data
fi
{command}
"""


PRE_COMMIT_HOOK = _hook(
    "a commit whose staged changes contain private data",
    "Commit",
    '[ ! -f "$harness" ]',
    'cd "$top" || exit 1\nexec uv run --quiet fe privacy-check $strict --staged',
)

COMMIT_MSG_HOOK = _hook(
    "a commit whose message contains private data",
    "Commit",
    f'! grep -qs "{MESSAGE_CHECK_MARKER}" "$harness"',
    'case "$1" in\n'
    "    /*) message=$1 ;;\n"
    "    *) message=$PWD/$1 ;;\n"
    "esac\n"
    'cd "$top" || exit 1\n'
    'exec uv run --quiet fe privacy-check $strict --message "$message"',
)

# git gives this hook the remote's name, then the address the push goes to, and one line on
# standard input for each branch or tag. The address is what says where the commits will be.
PRE_PUSH_HOOK = _hook(
    "a push that would send a commit holding private data",
    "Push",
    f'! grep -qs "{PUSH_CHECK_MARKER}" "$harness"',
    'cd "$top" || exit 1\nexec uv run --quiet fe privacy-check $strict --push "$2"',
)

#: Hook name to its script and what to do when someone else's hook is in the way.
#: `pre-commit` sees the staged files and only `commit-msg` is given the message. `pre-push`
#: sees every commit about to be sent, however it was made.
HOOKS = {
    "pre-commit": (
        PRE_COMMIT_HOOK,
        "add `uv run fe privacy-check --require-data --staged` to it by hand",
    ),
    "commit-msg": (
        COMMIT_MSG_HOOK,
        'add `uv run fe privacy-check --require-data --message "$1"` to it by hand',
    ),
    "pre-push": (
        PRE_PUSH_HOOK,
        'add `uv run fe privacy-check --require-data --push "$2"` to it by hand, '
        "before anything that reads its standard input",
    ),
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

    def scan_name(self, path: str, what: str = "the file name") -> list[Finding]:
        """Private IDs and denylisted terms in a name, which is as public as any text.

        The name is a file's own path, or what a branch or tag is called.
        """
        found: dict[tuple[str, str], Finding] = {}
        # The path as written, then with its apostrophes dropped: `O'Brien.md` names "OBrien".
        for written in (path, _drop_apostrophes(path)):
            for rule, pattern in self._loose_patterns:
                for match in pattern.finditer(written):
                    detail = f"{match.group(0)} (in {what})"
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


def _git(
    repo: Path, *args: str, stdin: bytes | None = None, env: dict[str, str] | None = None
) -> bytes:
    """Run git in the repository and return what it prints.

    Objects are read as they are stored. `git replace` changes what git shows in their place,
    and a push sends the stored ones.
    """
    try:
        return subprocess.run(
            ["git", "--no-replace-objects", "-C", str(repo), *args],
            check=True,
            capture_output=True,
            input=stdin,
            env=env,
        ).stdout
    except (OSError, subprocess.CalledProcessError) as exc:
        detail = _text(getattr(exc, "stderr", b"") or str(exc).encode()).strip()
        raise PrivacyError(without_credentials(f"git {' '.join(args)} failed: {detail}")) from exc


def without_credentials(text: str) -> str:
    """Text with the user name and password taken out of any address in it."""
    return re.sub(r"://[^/@\s]+@", "://", text)


def _text(content: bytes) -> str:
    return content.decode("utf-8", errors="replace")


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


#: An object ID as git writes it in full: 40 hex digits, or 64 in a SHA-256 repository.
_OBJECT_ID = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
_SUBMODULE, _DELETED = "160000", "000000"
#: Header fields of a commit or a tag that hold hashes or a signature, not names.
_NO_NAMES = frozenset({"tree", "parent", "object", "type", "gpgsig", "gpgsig-sha256"})
#: How a line begins that starts a signature, as git knows them.
_SIGNATURE_STARTS = (
    "-----BEGIN PGP SIGNATURE-----",
    "-----BEGIN PGP MESSAGE-----",
    "-----BEGIN SIGNED MESSAGE-----",
    "-----BEGIN SSH SIGNATURE-----",
)
#: What the remote is asked under, so that git connects to the address of the push itself.
#: See `_remote_has`.
_PUSH_ADDRESS = "the-address-of-this-push"


@dataclass(frozen=True)
class PushedRef:
    """One line of what git gives a pre-push hook: a branch or tag, here and on the remote."""

    local_ref: str
    local_id: str
    remote_ref: str
    remote_id: str


@dataclass(frozen=True)
class PushCheck:
    """What a push would send, as read.

    `not_fetched` counts what the remote's branches and tags point at that this repository
    does not have. Nothing can be said about what those hold, so commits the remote has
    already may have been read as new.
    """

    findings: list[Finding]
    commits: int
    not_fetched: int = 0


def _absent(object_id: str) -> bool:
    """git writes all zeros for a branch or tag that one side does not have."""
    return set(object_id) == {"0"}


def pushed_refs(lines: str) -> list[PushedRef]:
    """Read what git gives a pre-push hook on standard input."""
    refs = []
    for line in lines.split("\n"):
        if not line:
            continue
        # The source comes first, as it was typed, and `HEAD^{/Fix the loader}` is a source.
        fields = line.rsplit(" ", 3)
        if len(fields) != 4 or not all(_OBJECT_ID.fullmatch(field) for field in fields[1::2]):
            raise PrivacyError(
                f"a line git gave the pre-push hook cannot be read: {line!r}. It should be "
                "`<local ref> <local id> <remote ref> <remote id>`"
            )
        refs.append(PushedRef(*fields))
    return refs


def check_push(repo: Path, terms: PrivateTerms, address: str, lines: str) -> PushCheck:
    """Scan what a push would send.

    `address` is where the push goes and `lines` names what it sends, both as git gives them
    to a pre-push hook. Every commit the remote does not have is read on its own: its
    message, who wrote it, and the name and contents of each file it adds or changes. A commit
    that puts private text in and a later one that takes it out are both sent, so the state of
    the last commit says nothing about the ones before it. The name of each branch or tag is
    read too, and an annotated tag itself.
    """
    refs = [ref for ref in pushed_refs(lines) if not _absent(ref.local_id)]
    if not refs:
        return PushCheck([], 0)  # taking a branch or tag off the remote sends nothing
    found: dict[Finding, None] = {}
    commits: dict[str, None] = {}
    has, not_fetched = _remote_has(repo, address)
    for ref in refs:
        found.update(
            dict.fromkeys(terms.scan_name(ref.remote_ref, what="the name of the branch or tag"))
        )
        in_tags, kind = _scan_tags(repo, terms, ref)
        if kind != "commit":
            # git sends it all the same, and `git rev-list` would list nothing to read.
            raise PrivacyError(
                f"{ref.remote_ref} points at a {kind}, not a commit, and this check reads "
                "commits only, so it cannot say that the push is clean"
            )
        found.update(dict.fromkeys(in_tags))
        commits.update(dict.fromkeys(_commits_to_send(repo, ref.local_id, has)))
    blobs: dict[str, list[Finding]] = {}
    for commit in commits:
        found.update(dict.fromkeys(_scan_commit(repo, terms, commit, blobs)))
    return PushCheck(list(found), len(commits), not_fetched)


def _remote_has(repo: Path, address: str) -> tuple[list[str], int]:
    """The commits the remote's branches and tags point at now, as far as this repository has
    them, and how many things they point at that it does not have.

    The remote is asked. The branches last fetched from it are a copy that goes stale: once
    its address changes, or a branch is moved back or deleted there, they name commits the
    remote does not hold, and a push would send those unread.
    """
    # git gave the hook the address with every `insteadOf` and `pushInsteadOf` rule applied.
    # Handed back as it is, git would apply `insteadOf` to it again and could ask a different
    # repository. git rewrites an address once, so a rule made for this one command writes
    # the address in place of a name that no other rule is for.
    rules = int(os.environ.get("GIT_CONFIG_COUNT") or 0)
    env = {
        **os.environ,
        "GIT_CONFIG_COUNT": str(rules + 1),
        f"GIT_CONFIG_KEY_{rules}": f"url.{address}.insteadOf",
        f"GIT_CONFIG_VALUE_{rules}": _PUSH_ADDRESS,
    }
    try:
        listed = _git(repo, "ls-remote", _PUSH_ADDRESS, env=env)
    except PrivacyError as exc:
        raise PrivacyError(
            f"could not ask the remote what it has, so the push was not checked. {exc}"
        ) from exc
    # Each line is `<ID>\t<name>`. A name can hold a character that `splitlines` or `split`
    # breaks at, and what follows it would be taken for an ID.
    first = {line.partition("\t")[0] for line in os.fsdecode(listed).split("\n")}
    ids = sorted(i for i in first if _OBJECT_ID.fullmatch(i))
    if not ids:
        return [], 0
    known = _git(repo, "cat-file", "--batch-check", stdin="\n".join(ids).encode() + b"\n")
    kinds = [line.split()[1] for line in os.fsdecode(known).splitlines()]
    here = [i for i, kind in zip(ids, kinds, strict=True) if kind == "commit"]
    return here, kinds.count("missing")


def _commits_to_send(repo: Path, tip: str, has: list[str]) -> list[str]:
    """The commits a push of this branch or tag would add to the remote, oldest first."""
    asked = "\n".join([tip, *(f"^{commit}" for commit in has)]).encode() + b"\n"
    return os.fsdecode(_git(repo, "rev-list", "--reverse", "--stdin", stdin=asked)).split()


def _scan_tags(repo: Path, terms: PrivateTerms, ref: PushedRef) -> tuple[list[Finding], str]:
    """Findings in the annotated tags a push sends, and the kind of object they lead to.

    An annotated tag is an object of its own, and may point at another such tag. What is
    pushed is a commit when there is no annotated tag at all.
    """
    found: list[Finding] = []
    label = f"tag {ref.remote_ref.removeprefix('refs/tags/')}"
    object_id = ref.local_id
    while (kind := os.fsdecode(_git(repo, "cat-file", "-t", object_id)).strip()) == "tag":
        raw = _text(_git(repo, "cat-file", "tag", object_id))
        found += _scan_object(terms, label, raw)
        object_id = re.search(r"^object ([0-9a-f]+)$", raw, re.MULTILINE).group(1)
        label += "'s inner tag"
    return found, kind


def _scan_object(terms: PrivateTerms, label: str, raw: str) -> list[Finding]:
    """Private data in a commit or an annotated tag, as git stores it.

    The message is read, and each header field that can hold a name: who wrote it, what a tag
    is called inside (which stays when the tag is renamed), and a signed tag that a merge
    carries along.
    """
    header, _, message = raw.partition("\n\n")
    fields = [field.partition(" ")[::2] for field in re.split(r"\n(?! )", header)]
    if any(key == "tag" for key, _ in fields):
        message = _without_signature(message)
    found = terms.scan(f"{label} message", message)
    for key, value in fields:
        value = value.replace("\n ", "\n")  # a field of several lines, as it was before folding
        if key == "mergetag":
            found += _scan_object(terms, f"{label} merged tag", value)
        elif key not in _NO_NAMES:
            what = "name inside the tag" if key == "tag" else key
            in_field = terms.scan("", value)
            found += [Finding(f"{label} {what}", None, f.rule, f.detail) for f in in_field]
    return found


def _without_signature(message: str) -> str:
    """A tag's message with the lines of its signature left empty. Their letters are not words.

    The signature is what git itself takes for one: the block that begins at the last line
    starting the way a signature does. Lines before it are text, whatever they look like, and
    so is anything after the block's last line.
    """
    lines = message.split("\n")
    starts = [n for n, line in enumerate(lines) if line.startswith(_SIGNATURE_STARTS)]
    if not starts:
        return message
    after = next(
        (n + 1 for n in range(starts[-1], len(lines)) if lines[n].startswith("-----END ")),
        len(lines),
    )
    lines[starts[-1] : after] = [""] * (after - starts[-1])
    return "\n".join(lines)


def _scan_commit(
    repo: Path, terms: PrivateTerms, commit: str, blobs: dict[str, list[Finding]]
) -> list[Finding]:
    """Private data in one commit. `blobs` remembers file contents already read."""
    short = commit[:7]
    found = _scan_object(terms, f"{short} commit", _text(_git(repo, "cat-file", "commit", commit)))
    for name, mode, blob in _changed_files(repo, commit):
        in_file = [*scan_path(name), *terms.scan_name(name)]
        if mode != _SUBMODULE:
            if blob not in blobs:
                blobs[blob] = terms.scan(name, _text(_git(repo, "cat-file", "blob", blob)))
            in_file += blobs[blob]
        found += [Finding(f"{short}:{name}", f.line, f.rule, f.detail) for f in in_file]
    return found


def _changed_files(repo: Path, commit: str) -> list[tuple[str, str, str]]:
    """The name, mode and content ID of each file a commit adds or changes.

    For a merge that is each file that differs from every parent: what the merge itself adds.
    What it only carries over belongs to a parent, which is read as a commit of its own unless
    the remote already has it.
    """
    # A setting the repository holds must not change the list: a submodule marked to be
    # ignored is still listed. (No setting makes `git diff-tree` join two names as a rename.)
    listed = _git(
        repo,
        "diff-tree",
        *("-r", "-z", "--root", "--ignore-submodules=none", "--no-commit-id"),
        *("-c", commit),
    ).split(b"\0")
    files = []
    for entry, name in zip(listed[::2], listed[1::2], strict=False):
        # `:<old mode> <new mode> <old ID> <new ID> <status>`, with one more colon, mode and
        # ID for each parent after the first. The last mode and ID are the commit's own.
        fields = os.fsdecode(entry).split()
        parents = len(fields[0]) - len(fields[0].lstrip(":"))
        mode, blob = fields[parents], fields[2 * parents + 1]
        if mode != _DELETED:
            files.append((os.fsdecode(name), mode, blob))
    return files


def install_hooks(repo: Path) -> list[Path]:
    """Write the pre-commit, commit-msg and pre-push hooks. One that is not ours is left alone."""
    written: list[Path] = []
    in_the_way: list[str] = []
    for name, (script, by_hand) in HOOKS.items():
        raw = os.fsdecode(_git(repo, "rev-parse", "--git-path", f"hooks/{name}")).strip()
        hook = Path(raw) if Path(raw).is_absolute() else repo / raw
        if hook.exists() and HOOK_MARKER not in hook.read_text(encoding="utf-8", errors="replace"):
            in_the_way.append(f"{hook} already exists and was not written by fuzzy-eval; {by_hand}")
            continue
        hook.parent.mkdir(parents=True, exist_ok=True)
        hook.write_text(script, encoding="utf-8")
        hook.chmod(0o755)
        written.append(hook)
    if in_the_way:
        installed = f" (installed: {', '.join(hook.name for hook in written)})" if written else ""
        raise PrivacyError("; ".join(in_the_way) + installed)
    return written
