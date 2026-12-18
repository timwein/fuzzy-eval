"""Frozen input snapshots: hashing them and checking them against the manifest."""

from __future__ import annotations

import datetime as dt
import hashlib
import os
import shutil
from dataclasses import dataclass
from pathlib import Path

from pydantic import ValidationError
from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap
from ruamel.yaml.error import YAMLError

from fuzzy_eval.config import ConfigError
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


class SnapshotError(ConfigError):
    """A snapshot could not be added."""


@dataclass(frozen=True)
class SnapshotResult:
    input_id: str
    path: str
    sha256: str
    #: False when the input was already ready with exactly this content.
    changed: bool


def _round_trip_yaml() -> YAML:
    # These settings rewrite a manifest without touching its comments, quoting or long lines.
    yaml = YAML()
    yaml.width = 4096
    yaml.preserve_quotes = True
    return yaml


def _set_before_status(entry: CommentedMap, key: str, value: object) -> None:
    if key in entry:
        entry[key] = value
    else:
        entry.insert(list(entry).index("status"), key, value)


def add_snapshot(
    repo: DataRepo, input_id: str, source: Path, today: dt.date | None = None
) -> SnapshotResult:
    """Copy `source` to the input's path, record its SHA-256 and mark the input ready.

    Inputs are frozen: an input that is already ready cannot be given different content.
    """
    yaml = _round_trip_yaml()
    try:
        manifest = yaml.load(repo.manifest_path.read_text(encoding="utf-8"))
    except (OSError, YAMLError) as exc:
        raise SnapshotError(f"cannot read {repo.manifest_path}: {exc}") from exc
    raw = next(
        (item for item in manifest or [] if isinstance(item, dict) and item.get("id") == input_id),
        None,
    )
    if raw is None:
        raise SnapshotError(f"input {input_id} is not in inputs/MANIFEST.yaml")
    try:
        entry = InputEntry.model_validate(dict(raw))
    except ValidationError as exc:
        raise SnapshotError(f"manifest entry {input_id} is not valid: {exc}") from exc
    destination = snapshot_path(repo, entry)
    if destination is None:
        raise SnapshotError(f"input {input_id}: path must be relative and inside inputs/")
    if not source.is_file():
        raise SnapshotError(f"{source} is not a file")

    digest = sha256_file(source)
    in_place = destination.exists() and destination.resolve() == source.resolve()
    if entry.status is InputStatus.READY:
        if entry.sha256 == digest and destination.is_file() and sha256_file(destination) == digest:
            return SnapshotResult(input_id, entry.path, digest, changed=False)
        raise SnapshotError(
            f"input {input_id} is already ready with different content. Inputs are frozen: "
            "add a new input ID (and a new version of any task that uses it) instead."
        )
    if destination.exists() and not in_place and sha256_file(destination) != digest:
        raise SnapshotError(
            f"{entry.path} already exists with different content. To snapshot the file that "
            f"is there, pass it as the source; otherwise move it away first."
        )
    if not destination.exists():
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)
    if sha256_file(destination) != digest:
        raise SnapshotError(f"copy of {source} to {entry.path} did not verify")

    if raw.get("snapshot_date") is None:
        _set_before_status(raw, "snapshot_date", today or dt.date.today())
    _set_before_status(raw, "sha256", digest)
    raw["status"] = InputStatus.READY.value
    temporary = repo.manifest_path.with_suffix(".yaml.tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        yaml.dump(manifest, handle)
    os.replace(temporary, repo.manifest_path)
    return SnapshotResult(input_id, entry.path, digest, changed=True)
