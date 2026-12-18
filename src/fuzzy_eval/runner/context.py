"""Context assembly: the exact request for one task on one model (SPEC section 5).

A request is built from the versioned system prompt, the task's frozen inputs and the task
prompt. Nothing else goes in: no history, no profile, no grading notes, no other task.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
from dataclasses import dataclass
from html import escape
from pathlib import Path
from typing import Any

from fuzzy_eval.config import CONFIG_DIR, ConfigError
from fuzzy_eval.io.snapshots import snapshot_path
from fuzzy_eval.schemas.tasks import Task
from fuzzy_eval.validation import Loaded


class ContextError(ConfigError):
    """A request could not be assembled."""


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def canonical_json(payload: dict[str, Any]) -> str:
    """The one serialization a request is hashed in."""
    return json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def request_sha256(payload: dict[str, Any]) -> str:
    return sha256_text(canonical_json(payload))


def system_prompt(prompt_id: str, as_of: dt.date) -> str:
    """config/system_prompts/<id>.txt with {as_of} filled from the task."""
    path = CONFIG_DIR / "system_prompts" / f"{prompt_id}.txt"
    try:
        template = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ContextError(f"system prompt {prompt_id!r} not found at {path}") from exc
    return template.strip().replace("{as_of}", as_of.isoformat())


@dataclass(frozen=True)
class Documents:
    #: Every input wrapped in a <document> tag, in manifest order. Empty when there are none.
    text: str
    #: SHA-256 over the ordered (input ID, snapshot hash) pairs.
    sha256: str


def documents(loaded: Loaded, task: Task) -> Documents:
    """Read the task's snapshots, check each against its recorded hash, and wrap them."""
    wanted = set(task.inputs)
    found: set[str] = set()
    parts: list[str] = []
    pairs: list[str] = []
    for input_id, check in loaded.inputs.items():  # manifest order, not the task's order
        if input_id not in wanted:
            continue
        entry = check.entry
        path = snapshot_path(loaded.repo, entry)
        if path is None or entry.sha256 is None:
            raise ContextError(f"input {input_id} has no usable snapshot")
        content = path.read_bytes()
        # Hash the very bytes that are about to be sent, not an earlier read of the file.
        if hashlib.sha256(content).hexdigest() != entry.sha256:
            raise ContextError(f"input {input_id}: hash mismatch")
        try:
            body = content.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ContextError(f"input {input_id} is not UTF-8 text") from exc
        if not body.endswith("\n"):
            body += "\n"  # so the closing tag always starts a line
        found.add(input_id)
        title = Path(entry.path).name
        parts.append(
            f'<document id="{escape(entry.id)}" title="{escape(title)}">\n{body}</document>'
        )
        pairs.append(f"{entry.id}:{entry.sha256}")
    missing = wanted - found
    if missing:
        raise ContextError(f"inputs not in the manifest: {', '.join(sorted(missing))}")
    text = "\n\n".join(parts) + "\n\n" if parts else ""
    return Documents(text=text, sha256=sha256_text("\n".join(pairs)))


def build_request(
    *,
    model_id: str,
    system: str,
    documents_text: str,
    prompt: str,
    tools: list[dict[str, Any]],
    max_tokens: int,
    effort: str,
    cache: bool,
) -> dict[str, Any]:
    """The Messages API request: system prompt, then the documents, then the task prompt."""
    content: list[dict[str, Any]] = []
    if documents_text:
        block: dict[str, Any] = {"type": "text", "text": documents_text}
        if cache:
            block["cache_control"] = {"type": "ephemeral"}
        content.append(block)
    content.append({"type": "text", "text": prompt})
    request: dict[str, Any] = {
        "model": model_id,
        "max_tokens": max_tokens,
        "system": system,
        "messages": [{"role": "user", "content": content}],
        "thinking": {"type": "adaptive"},
        "output_config": {"effort": effort},
    }
    if tools:
        request["tools"] = tools
    return request


def cacheable_prefix(request: dict[str, Any]) -> dict[str, Any] | None:
    """The request cut off after its cached block, or None if nothing is marked for caching."""
    content = request["messages"][0]["content"]
    for index, block in enumerate(content):
        if "cache_control" in block:
            message = {"role": "user", "content": content[: index + 1]}
            return {**request, "messages": [message]}
    return None
