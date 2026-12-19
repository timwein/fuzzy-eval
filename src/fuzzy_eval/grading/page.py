"""Building the blind grading page: one self-contained HTML file that makes no network calls."""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import secrets
from dataclasses import dataclass
from importlib import resources
from pathlib import Path

from markdown_it import MarkdownIt

from fuzzy_eval.config import ModelSpec
from fuzzy_eval.grading.pairs import GradingError, Pair, Selection, check_grader, select_pairs
from fuzzy_eval.io.results import write_json
from fuzzy_eval.schemas.grades import GradingKey
from fuzzy_eval.schemas.runs import ModelRef, RunRecord
from fuzzy_eval.validation import Loaded

# Model output is untrusted text. Raw HTML in it is escaped, and images are left as text so
# that nothing in an output can make the page fetch anything.
_MARKDOWN = MarkdownIt("commonmark", {"html": False}).enable("table").disable("image")


def _link_open(self, tokens, idx, options, env) -> str:
    """Links open in a new tab and tell the destination nothing about this page."""
    tokens[idx].attrSet("target", "_blank")
    tokens[idx].attrSet("rel", "noreferrer noopener")
    return self.renderToken(tokens, idx, options, env)


_MARKDOWN.add_render_rule("link_open", _link_open)


def render_markdown(text: str) -> str:
    return _MARKDOWN.render(text)


def _json_for_html(value: object) -> str:
    """JSON that is safe inside a <script> element: no tag can open or close within it."""
    encoded = json.dumps(value, ensure_ascii=False)
    for char in "<>&\u2028\u2029":
        encoded = encoded.replace(char, f"\\u{ord(char):04x}")
    return encoded


def page_data(grading_id: str, grader: str, pairs: list[Pair]) -> dict:
    """Everything the page holds. Nothing in it says which model wrote which output."""
    return {
        "grading_id": grading_id,
        "grader": grader,
        "items": [
            {
                "pair_id": pair.pair_id,
                "task_id": pair.task.id,
                "prompt": pair.task.prompt,
                "a_html": render_markdown(pair.a.response_text or ""),
                "b_html": render_markdown(pair.b.response_text or ""),
                "notes": pair.task.grading.notes,
            }
            for pair in pairs
        ],
    }


def render_page(data: dict) -> str:
    package = resources.files("fuzzy_eval.grading")
    template = package.joinpath("page_template.html").read_text(encoding="utf-8")
    script = package.joinpath("page.js").read_text(encoding="utf-8")
    # Only this exact script may run, and nothing may be loaded from anywhere.
    digest = base64.b64encode(hashlib.sha256(script.encode("utf-8")).digest()).decode("ascii")
    policy = (
        f"default-src 'none'; script-src 'sha256-{digest}'; style-src 'unsafe-inline'; "
        "base-uri 'none'; form-action 'none'"
    )
    page = template
    for marker, value in (
        ("__CSP__", policy),
        ("__SCRIPT__", script),
        ("__GRADING_DATA__", _json_for_html(data)),  # last: its text is never searched again
    ):
        if page.count(marker) != 1:
            raise GradingError(f"page template is broken: expected one {marker}")
        page = page.replace(marker, value)
    return page


@dataclass(frozen=True)
class Built:
    grading_id: str
    page_path: Path
    key_path: Path
    selection: Selection


def new_grading_id(now: dt.datetime) -> str:
    return f"g-{now:%Y%m%d}-{secrets.token_hex(3)}"


def build_grading(
    loaded: Loaded,
    results_dir: Path,
    run_id: str,
    records: list[RunRecord],
    baseline: ModelSpec,
    candidate: ModelSpec,
    grader: str,
    only: set[str] | None = None,
    seed: int | None = None,
) -> Built:
    """Write grade.html and, apart from it, key.json with the A/B mapping."""
    check_grader(grader, baseline, candidate)
    seed = secrets.randbits(32) if seed is None else seed
    selection = select_pairs(loaded, records, baseline, candidate, seed, only)
    if not selection.pairs:
        raise GradingError("there is nothing to grade: no task has an output from both models")
    now = dt.datetime.now(dt.UTC)
    while True:  # an ID that is already taken is drawn again
        grading_id = new_grading_id(now)
        directory = results_dir / "grading" / grading_id
        try:
            directory.mkdir(parents=True)
            break
        except FileExistsError:
            continue

    key = GradingKey(
        grading_id=grading_id,
        created_at=now,
        run_id=run_id,
        baseline=ModelRef(name=baseline.name, id=baseline.id),
        candidate=ModelRef(name=candidate.name, id=candidate.id),
        seed=seed,
        items=[pair.key_item() for pair in selection.pairs],
    )
    key_path = directory / "key.json"
    write_json(key_path, key)
    page_path = directory / "grade.html"
    page_path.write_text(
        render_page(page_data(grading_id, grader, selection.pairs)), encoding="utf-8"
    )
    return Built(grading_id, page_path, key_path, selection)
