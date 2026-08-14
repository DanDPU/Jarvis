"""Provider-agnostic types shared by all LLM backends (Claude, Ollama, ...)."""
from __future__ import annotations

import json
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

    def to_row(self) -> dict[str, Any]:
        """Flatten to primitives for storage. Kept here so persistence doesn't
        need to know the shape of an LLM message."""
        return {
            "role": self.role,
            "content": self.content,
            "tool_calls": json.dumps(
                [{"id": tc.id, "name": tc.name, "input": tc.input} for tc in self.tool_calls]
            )
            if self.tool_calls
            else None,
            "tool_call_id": self.tool_call_id,
            "tool_name": self.tool_name,
        }

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> "Msg":
        raw = row.get("tool_calls")
        tool_calls = [
            ToolCall(id=tc["id"], name=tc["name"], input=tc["input"]) for tc in json.loads(raw)
        ] if raw else []
        return cls(
            role=row["role"],
            content=row["content"] or "",
            tool_calls=tool_calls,
            tool_call_id=row.get("tool_call_id"),
            tool_name=row.get("tool_name"),
        )


@dataclass
class LLMResponse:
    text: str
    tool_calls: list[ToolCall]


class LLMBackend(Protocol):
    def chat(self, system: str, messages: list[Msg], tools: list[dict]) -> LLMResponse: ...
