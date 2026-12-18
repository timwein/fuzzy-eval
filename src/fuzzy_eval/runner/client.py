"""Model clients. The runner talks to a Client; tests and dry runs never reach the real one."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

import anthropic

from fuzzy_eval.config import api_key
from fuzzy_eval.schemas.runs import ToolCall, Usage


class ClientError(Exception):
    """A model call failed after the client's own retries."""

    def __init__(self, message: str, usage: list[Usage] | None = None) -> None:
        super().__init__(message)
        #: Usage of any requests that completed before the failure (a resumed tool turn).
        self.usage = usage or []


@dataclass(frozen=True)
class ModelResponse:
    #: The model ID the API reports having used.
    model: str | None
    text: str
    stop_reason: str | None
    #: One entry per API request made for this call. More than one only after a paused turn.
    usage: list[Usage]
    tool_calls: list[ToolCall]


class Client(Protocol):
    def send(self, request: dict[str, Any]) -> ModelResponse: ...

    def count_tokens(self, request: dict[str, Any]) -> int: ...


#: The one place requests go. Set here, in reviewed code, so that a stray ANTHROPIC_BASE_URL
#: in the shell cannot send the key and private task content somewhere else.
API_BASE_URL = "https://api.anthropic.com"

#: Request fields the token-counting endpoint accepts.
_COUNTABLE = ("model", "system", "messages", "tools", "thinking", "output_config")


class AnthropicClient:
    """The Claude API, called by exact model ID with the key from FUZZY_EVAL_API_KEY.

    The key is passed explicitly, so the SDK reads no other credential from the environment
    or from disk. Retries with backoff on rate limits and server errors are done by the SDK.
    No fallback model is ever configured: a request names one model and only that model
    answers it.
    """

    def __init__(self, max_retries: int, max_pause_resumes: int) -> None:
        self._client = anthropic.Anthropic(
            api_key=api_key(),
            base_url=API_BASE_URL,
            max_retries=max_retries,
            open_telemetry=False,  # no tracing spans: request content goes to the API only
        )
        self._max_pause_resumes = max_pause_resumes

    def send(self, request: dict[str, Any]) -> ModelResponse:
        messages = list(request["messages"])
        extra: dict[str, Any] = {}
        usage: list[Usage] = []
        text: list[str] = []
        tool_calls: list[ToolCall] = []
        message = None
        try:
            for _ in range(self._max_pause_resumes + 1):
                params = {**request, "messages": messages, **extra}
                # Streamed, because a long answer would outlast a plain request's timeout.
                with self._client.messages.stream(**params) as stream:
                    message = stream.get_final_message()
                usage.append(_usage(message.usage))
                for block in message.content:
                    if block.type == "text":
                        text.append(block.text)
                    elif block.type == "server_tool_use":
                        arguments = block.input if isinstance(block.input, dict) else None
                        tool_calls.append(
                            ToolCall(type=block.type, name=block.name, input=arguments)
                        )
                if message.stop_reason != "pause_turn":
                    break
                # A server tool paused the turn: send it back unchanged so it continues.
                messages.append({"role": "assistant", "content": message.content})
                if message.container is not None:
                    extra["container"] = message.container.id
        except Exception as exc:
            # Anything that goes wrong becomes the call's recorded error, with the usage of
            # the requests that did complete. A dropped stream is not always an APIError.
            raise ClientError(f"{type(exc).__name__}: {exc}", usage) from exc
        return ModelResponse(
            model=message.model,
            text="".join(text),
            stop_reason=message.stop_reason,
            usage=usage,
            tool_calls=tool_calls,
        )

    def count_tokens(self, request: dict[str, Any]) -> int:
        params = {key: request[key] for key in _COUNTABLE if key in request}
        try:
            return self._client.messages.count_tokens(**params).input_tokens
        except Exception as exc:
            raise ClientError(f"{type(exc).__name__}: {exc}") from exc


def _usage(raw: Any) -> Usage:
    server_tools = getattr(raw, "server_tool_use", None)
    return Usage(
        input=raw.input_tokens or 0,
        output=raw.output_tokens or 0,
        cache_read=getattr(raw, "cache_read_input_tokens", None) or 0,
        cache_write=getattr(raw, "cache_creation_input_tokens", None) or 0,
        web_searches=getattr(server_tools, "web_search_requests", None) or 0,
    )
