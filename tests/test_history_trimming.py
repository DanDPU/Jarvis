import pytest

from jarvis.agent import JarvisAgent
from jarvis.config import Config
from jarvis.llm.base import LLMResponse, Msg, ToolCall
from jarvis.llm.claude_backend import _to_anthropic_messages
from jarvis.storage import Storage


class RecordingBackend:
    """Captures the history it was handed, so we can assert on what got sent."""

    def __init__(self):
        self.seen_histories: list[list[Msg]] = []

    def chat(self, system, messages, tools):
        self.seen_histories.append(list(messages))
        return LLMResponse(text="ok", tool_calls=[])


def make_agent(tmp_path, limit, monkeypatch):
    config = Config(
        anthropic_api_key="fake-key",
        db_path=str(tmp_path / "test.db"),
        max_history_messages=limit,
    )
    storage = Storage(str(tmp_path / "test.db"))
    backend = RecordingBackend()
    monkeypatch.setattr("jarvis.agent.build_backend", lambda cfg: backend)
    return JarvisAgent(config, storage), backend


def test_history_is_capped(tmp_path, monkeypatch):
    agent, backend = make_agent(tmp_path, limit=4, monkeypatch=monkeypatch)

    for i in range(10):
        agent.send(f"message {i}")

    assert len(agent.messages) <= 4
    assert all(len(h) <= 4 for h in backend.seen_histories)


def test_trimming_never_orphans_a_tool_result(tmp_path, monkeypatch):
    """A tool result whose requesting assistant turn was trimmed would be invalid."""
    agent, _ = make_agent(tmp_path, limit=3, monkeypatch=monkeypatch)

    agent.messages = [
        Msg(role="user", content="old question"),
        Msg(role="assistant", content="", tool_calls=[ToolCall(id="t1", name="tool", input={})]),
        Msg(role="tool", content="tool output", tool_call_id="t1", tool_name="tool"),
        Msg(role="user", content="new question"),
    ]
    agent._trim_history()

    assert agent.messages[0].role == "user"
    # Any surviving tool result must still have its assistant tool_call ahead of it.
    live_tool_call_ids = {tc.id for m in agent.messages for tc in m.tool_calls}
    for msg in agent.messages:
        if msg.role == "tool":
            assert msg.tool_call_id in live_tool_call_ids


def test_trimmed_history_still_converts_for_anthropic(tmp_path, monkeypatch):
    agent, _ = make_agent(tmp_path, limit=3, monkeypatch=monkeypatch)
    agent.messages = [
        Msg(role="assistant", content="", tool_calls=[ToolCall(id="t1", name="tool", input={})]),
        Msg(role="tool", content="out", tool_call_id="t1", tool_name="tool"),
        Msg(role="user", content="hello"),
    ]
    agent._trim_history()

    converted = _to_anthropic_messages(agent.messages)
    assert converted[0]["role"] == "user"


def test_limit_of_zero_disables_trimming(tmp_path, monkeypatch):
    agent, _ = make_agent(tmp_path, limit=0, monkeypatch=monkeypatch)
    for i in range(6):
        agent.send(f"message {i}")
    assert len(agent.messages) == 12  # 6 user + 6 assistant, nothing dropped


def test_reset_clears_history(tmp_path, monkeypatch):
    agent, _ = make_agent(tmp_path, limit=40, monkeypatch=monkeypatch)
    agent.send("hello")
    assert agent.messages
    agent.reset()
    assert agent.messages == []
