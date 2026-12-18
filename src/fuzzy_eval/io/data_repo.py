"""Locating the data repository: the private one named by FUZZY_EVAL_DATA, or the examples."""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

from fuzzy_eval.config import DATA_ENV, EXAMPLES_DIR, REPO_ROOT, ConfigError


class DataPathError(ConfigError):
    """The data path is missing, unusable, or inside this repository."""


def harness_roots() -> list[Path]:
    """This checkout and, where git knows of them, the repository's other working trees."""
    roots = [REPO_ROOT]
    try:
        listing = subprocess.run(
            ["git", "-C", str(REPO_ROOT), "worktree", "list", "--porcelain"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError):
        return roots
    for line in listing.splitlines():
        if line.startswith("worktree "):
            root = Path(line.removeprefix("worktree ")).resolve()
            if root not in roots:
                roots.append(root)
    return roots


def inside_harness(path: Path) -> bool:
    resolved = path.resolve()
    return any(resolved == root or root in resolved.parents for root in harness_roots())


def data_dir_from_env() -> Path | None:
    """The private data directory, or None when FUZZY_EVAL_DATA is not set."""
    raw = os.environ.get(DATA_ENV, "").strip()
    if not raw:
        return None
    path = Path(raw).expanduser()
    if not path.is_dir():
        raise DataPathError(f"{DATA_ENV} points at {path}, which is not a directory")
    path = path.resolve()
    if inside_harness(path):
        raise DataPathError(
            f"{DATA_ENV} points at {path}, which is inside this repository. "
            "Private data must live outside it; point the variable at the private data repo."
        )
    return path


@dataclass(frozen=True)
class DataRepo:
    """A directory laid out as SPEC section 2: tasks/, inputs/MANIFEST.yaml, results/."""

    root: Path

    @property
    def tasks_dir(self) -> Path:
        return self.root / "tasks"

    @property
    def framework_dir(self) -> Path:
        return self.root / "framework"

    @property
    def inputs_dir(self) -> Path:
        return self.root / "inputs"

    @property
    def manifest_path(self) -> Path:
        return self.inputs_dir / "MANIFEST.yaml"

    @property
    def results_dir(self) -> Path:
        """Where results are written. Results never live in this repository."""
        if inside_harness(self.root):
            raise DataPathError(
                f"Results never live in this repository. Set {DATA_ENV} to a data directory "
                "outside it. To try the examples, copy examples/ somewhere else and point "
                f"{DATA_ENV} at the copy."
            )
        return self.root / "results"


def open_data_repo() -> DataRepo:
    """The data repo named by FUZZY_EVAL_DATA; with the variable unset, the examples."""
    return DataRepo(data_dir_from_env() or EXAMPLES_DIR)
