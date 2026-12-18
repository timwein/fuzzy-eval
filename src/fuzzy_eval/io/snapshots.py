"""Frozen input snapshots: hashing them and checking them against the manifest."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

from fuzzy_eval.io.data_repo import DataRepo
from fuzzy_eval.schemas.inputs import InputEntry, InputStatus


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def snapshot_path(repo: DataRepo, entry: InputEntry) -> Path | None:
    """Where the entry's snapshot lives, or None if its path escapes the inputs directory."""
    if Path(entry.path).is_absolute():
        return None
    candidate = repo.root / entry.path
    if repo.inputs_dir.resolve() not in candidate.resolve().parents:
        return None
    return candidate


@dataclass(frozen=True)
class InputCheck:
    entry: InputEntry
    #: Why the input cannot be used in a run. None when it is ready and its hash matches.
    problem: str | None = None
    #: True when the manifest's own claim does not hold (an error, not just "not yet").
    broken: bool = False

    @property
    def usable(self) -> bool:
        return self.problem is None


def check_input(repo: DataRepo, entry: InputEntry) -> InputCheck:
    """Compare a manifest entry with what is on disk."""
    path = snapshot_path(repo, entry)
    if path is None:
        return InputCheck(entry, "path must be relative and inside inputs/", broken=True)
    if entry.status is InputStatus.TO_EXPORT:
        return InputCheck(entry, "not exported yet (status: to_export)")
    if not path.is_file():
        return InputCheck(entry, f"snapshot file {entry.path} is missing", broken=True)
    if entry.status is InputStatus.EXPORTED:
        return InputCheck(entry, "exported but not hashed yet; run `fe snapshot add`")
    if entry.sha256 is None:
        return InputCheck(entry, "status is ready but no sha256 is recorded", broken=True)
    if sha256_file(path) != entry.sha256:
        return InputCheck(
            entry, "hash mismatch: the snapshot file no longer matches its sha256", broken=True
        )
    return InputCheck(entry)
