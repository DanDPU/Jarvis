"""Provider-agnostic types shared by all LLM backends (Claude, Ollama, ...)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass
class ToolCall:
    id: str
    name: str
    input: dict[str, Any]


@dataclass
class Msg:
    """One turn of conversation, in a provider-neutral shape.

    role is "user", "assistant", or "tool". Assistant messages may carry
    tool_calls (the model requesting tool use); tool messages carry the
    result of exactly one prior tool call (tool_call_id/tool_name).
    """

    role: str
    content: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    tool_call_id: str | None = None
    tool_name: str | None = None


@dataclass
class LLMResponse:
    text: str
    tool_calls: list[ToolCall]


class LLMBackend(Protocol):
    def chat(self, system: str, messages: list[Msg], tools: list[dict]) -> LLMResponse: ...
