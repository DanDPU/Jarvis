"""LLM backend using a local Ollama server -- free, offline, no API key.

Requires Ollama running locally (https://ollama.com) with a tool-calling
capable model pulled, e.g. `ollama pull llama3.1`. Not every Ollama model
supports tool use; if you pick one that doesn't, Jarvis will still chat but
won't be able to use reminders/search/system tools.
"""
from __future__ import annotations

from jarvis.llm.base import LLMResponse, Msg, ToolCall


class OllamaBackend:
    def __init__(self, host: str, model: str):
        self.host = host
        self.model = model

    def _client(self):
        import ollama

        return ollama.Client(host=self.host)

    def chat(self, system: str, messages: list[Msg], tools: list[dict]) -> LLMResponse:
        client = self._client()
        response = client.chat(
            model=self.model,
            messages=_to_ollama_messages(system, messages),
            tools=_to_ollama_tools(tools),
        )
        message = response["message"]
        text = message.get("content") or ""
        raw_tool_calls = message.get("tool_calls") or []
        tool_calls = [
            ToolCall(id=f"call_{i}", name=tc["function"]["name"], input=dict(tc["function"]["arguments"]))
            for i, tc in enumerate(raw_tool_calls)
        ]
        return LLMResponse(text=text, tool_calls=tool_calls)


def _to_ollama_messages(system: str, messages: list[Msg]) -> list[dict]:
    result: list[dict] = [{"role": "system", "content": system}]
    for msg in messages:
        if msg.role == "user":
            result.append({"role": "user", "content": msg.content})
        elif msg.role == "assistant":
            entry: dict = {"role": "assistant", "content": msg.content}
            if msg.tool_calls:
                entry["tool_calls"] = [
                    {"function": {"name": tc.name, "arguments": tc.input}} for tc in msg.tool_calls
                ]
            result.append(entry)
        elif msg.role == "tool":
            result.append({"role": "tool", "content": msg.content})
    return result


def _to_ollama_tools(tools: list[dict]) -> list[dict]:
    return [
        {
            "type": "function",
            "function": {
                "name": tool["name"],
                "description": tool["description"],
                "parameters": tool["input_schema"],
            },
        }
        for tool in tools
    ]
