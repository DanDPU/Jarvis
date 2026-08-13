from dataclasses import dataclass, field

import pytest

from jarvis.agent import build_backend
from jarvis.config import Config
from jarvis.llm.base import Msg, ToolCall
from jarvis.llm.claude_backend import ClaudeBackend, _to_anthropic_messages
from jarvis.llm.ollama_backend import OllamaBackend, _to_ollama_messages, _to_ollama_tools


# -- message format conversion -----------------------------------------------


def test_to_anthropic_messages_batches_consecutive_tool_results():
    messages = [
        Msg(role="user", content="what's up?"),
        Msg(
            role="assistant",
            content="checking",
            tool_calls=[ToolCall(id="a", name="tool_a", input={}), ToolCall(id="b", name="tool_b", input={})],
        ),
        Msg(role="tool", content="result a", tool_call_id="a", tool_name="tool_a"),
        Msg(role="tool", content="result b", tool_call_id="b", tool_name="tool_b"),
        Msg(role="assistant", content="all good"),
    ]

    converted = _to_anthropic_messages(messages)

    roles = [m["role"] for m in converted]
    assert roles == ["user", "assistant", "user", "assistant"]

    tool_result_msg = converted[2]
    assert [c["tool_use_id"] for c in tool_result_msg["content"]] == ["a", "b"]


def test_to_ollama_messages_and_tools():
    messages = [
        Msg(role="user", content="hi"),
        Msg(role="assistant", content="", tool_calls=[ToolCall(id="a", name="list_reminders", input={"x": 1})]),
        Msg(role="tool", content="no reminders", tool_call_id="a", tool_name="list_reminders"),
    ]
    converted = _to_ollama_messages("system prompt", messages)
    assert converted[0] == {"role": "system", "content": "system prompt"}
    assert converted[2]["tool_calls"] == [{"function": {"name": "list_reminders", "arguments": {"x": 1}}}]
    assert converted[3] == {"role": "tool", "content": "no reminders"}

    tools = _to_ollama_tools([{"name": "foo", "description": "does foo", "input_schema": {"type": "object"}}])
    assert tools == [
        {"type": "function", "function": {"name": "foo", "description": "does foo", "parameters": {"type": "object"}}}
    ]


# -- backend selection ---------------------------------------------------


def test_build_backend_defaults_to_claude(monkeypatch):
    config = Config(anthropic_api_key="fake-key")
    monkeypatch.setattr("jarvis.agent.ClaudeBackend", lambda api_key, model: "claude-backend")
    backend = build_backend(config)
    assert backend == "claude-backend"


def test_build_backend_uses_ollama_when_configured(monkeypatch):
    config = Config(llm_backend="ollama", ollama_host="http://localhost:11434", ollama_model="llama3.1")
    monkeypatch.setattr("jarvis.agent.OllamaBackend", lambda host, model: f"ollama-backend:{host}:{model}")
    backend = build_backend(config)
    assert backend == "ollama-backend:http://localhost:11434:llama3.1"


def test_build_backend_ollama_does_not_require_anthropic_key():
    config = Config(llm_backend="ollama", anthropic_api_key=None)
    # Should not raise even though no Anthropic key is set.
    backend = build_backend(config)
    assert isinstance(backend, OllamaBackend)


def test_config_rejects_unknown_backend():
    with pytest.raises(RuntimeError):
        Config(llm_backend="not-a-real-backend")


# -- ClaudeBackend.chat with a fake anthropic client -----------------------


@dataclass
class FakeContentBlock:
    type: str
    text: str = ""
    id: str = ""
    name: str = ""
    input: dict = field(default_factory=dict)


@dataclass
class FakeAnthropicResponse:
    content: list


class FakeAnthropicMessages:
    def __init__(self, response):
        self._response = response
        self.create_kwargs = None

    def create(self, **kwargs):
        self.create_kwargs = kwargs
        return self._response


class FakeAnthropicClient:
    def __init__(self, response):
        self.messages = FakeAnthropicMessages(response)


def test_claude_backend_chat_parses_text_and_tool_calls(monkeypatch):
    response = FakeAnthropicResponse(
        content=[
            FakeContentBlock(type="text", text="here you go"),
            FakeContentBlock(type="tool_use", id="t1", name="list_reminders", input={}),
        ]
    )
    fake_client = FakeAnthropicClient(response)

    backend = ClaudeBackend.__new__(ClaudeBackend)
    backend.client = fake_client
    backend.model = "claude-sonnet-4-5"

    result = backend.chat("system", [Msg(role="user", content="hi")], tools=[])
    assert result.text == "here you go"
    assert result.tool_calls == [ToolCall(id="t1", name="list_reminders", input={})]


# -- OllamaBackend.chat with a fake ollama client ---------------------------


class FakeOllamaClient:
    def __init__(self, response):
        self._response = response
        self.chat_kwargs = None

    def chat(self, **kwargs):
        self.chat_kwargs = kwargs
        return self._response


def test_ollama_backend_chat_parses_text_and_tool_calls(monkeypatch):
    fake_response = {
        "message": {
            "content": "here you go",
            "tool_calls": [{"function": {"name": "list_reminders", "arguments": {}}}],
        }
    }
    fake_client = FakeOllamaClient(fake_response)

    backend = OllamaBackend("http://localhost:11434", "llama3.1")
    monkeypatch.setattr(backend, "_client", lambda: fake_client)

    result = backend.chat("system", [Msg(role="user", content="hi")], tools=[])
    assert result.text == "here you go"
    assert result.tool_calls == [ToolCall(id="call_0", name="list_reminders", input={})]
