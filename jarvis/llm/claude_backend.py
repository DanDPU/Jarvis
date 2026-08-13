"""LLM backend using the Claude API (Anthropic)."""
from __future__ import annotations

from jarvis.llm.base import LLMResponse, Msg, ToolCall


class ClaudeBackend:
    def __init__(self, api_key: str, model: str):
        import anthropic

        self.client = anthropic.Anthropic(api_key=api_key)
        self.model = model

    def chat(self, system: str, messages: list[Msg], tools: list[dict]) -> LLMResponse:
        response = self.client.messages.create(
            model=self.model,
            max_tokens=1024,
            system=system,
            tools=tools,
            messages=_to_anthropic_messages(messages),
        )
        text = "".join(block.text for block in response.content if block.type == "text")
        tool_calls = [
            ToolCall(id=block.id, name=block.name, input=block.input)
            for block in response.content
            if block.type == "tool_use"
        ]
        return LLMResponse(text=text, tool_calls=tool_calls)


def _to_anthropic_messages(messages: list[Msg]) -> list[dict]:
    """Convert our internal Msg list to Anthropic's message format.

    Anthropic requires strictly alternating user/assistant roles, and expects
    all tool results following one assistant turn to be batched into a
    single user message with multiple tool_result blocks -- so consecutive
    "tool" role Msgs are merged here.
    """
    result: list[dict] = []
    i = 0
    while i < len(messages):
        msg = messages[i]

        if msg.role == "user":
            result.append({"role": "user", "content": msg.content})
            i += 1
            continue

        if msg.role == "assistant":
            content: list[dict] = []
            if msg.content:
                content.append({"type": "text", "text": msg.content})
            for tc in msg.tool_calls:
                content.append({"type": "tool_use", "id": tc.id, "name": tc.name, "input": tc.input})
            result.append({"role": "assistant", "content": content})
            i += 1
            continue

        # msg.role == "tool": batch consecutive tool results into one user message
        content = []
        while i < len(messages) and messages[i].role == "tool":
            tool_msg = messages[i]
            content.append(
                {"type": "tool_result", "tool_use_id": tool_msg.tool_call_id, "content": tool_msg.content}
            )
            i += 1
        result.append({"role": "user", "content": content})

    return result
