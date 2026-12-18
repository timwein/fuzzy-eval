"""Mock client: deterministic fake responses keyed on the request hash. Used by all tests."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fuzzy_eval.runner.client import ClientError, ModelResponse
from fuzzy_eval.runner.context import request_sha256
from fuzzy_eval.runner.cost import approximate_tokens
from fuzzy_eval.schemas.runs import Usage


def mock_text(digest: str) -> str:
    """A Markdown answer that depends only on the request hash and names no model."""
    probability = int(digest[:4], 16) % 99 + 1
    return (
        f"## Mock answer {digest[:12]}\n\n"
        "This text came from the mock client, not from a model. It is derived from the "
        "request hash, so the same request always gets the same answer.\n\n"
        f"- First point: `{digest[12:20]}`\n"
        f"- Second point: `{digest[20:28]}`\n\n"
        f"Probability: 0.{probability:02d}\n"
    )


class MockClient:
    """Stands in for the API. It never opens a connection."""

    def __init__(
        self,
        fail_when: Callable[[dict[str, Any]], bool] | None = None,
        output_tokens: int | None = None,
    ) -> None:
        self._fail_when = fail_when
        self._output_tokens = output_tokens
        self.requests: list[dict[str, Any]] = []

    def send(self, request: dict[str, Any]) -> ModelResponse:
        self.requests.append(request)
        if self._fail_when is not None and self._fail_when(request):
            raise ClientError("MockError: simulated failure")
        text = mock_text(request_sha256(request))
        output = self._output_tokens if self._output_tokens is not None else len(text) // 3
        usage = Usage(input=approximate_tokens(request), output=output)
        return ModelResponse(
            model=request["model"], text=text, stop_reason="end_turn", usage=[usage], tool_calls=[]
        )

    def count_tokens(self, request: dict[str, Any]) -> int:
        return approximate_tokens(request)
