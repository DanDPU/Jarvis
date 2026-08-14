import pytest

from jarvis.agent import JarvisAgent
from jarvis.config import Config
from jarvis.llm.base import LLMResponse, ToolCall
from jarvis.storage import Storage


class FakeBackend:
    """Stand-in LLM backend: returns a scripted sequence of responses."""

    def __init__(self, responses: list[LLMResponse]):
        self._responses = list(responses)
        self.calls: list[dict] = []

    def chat(self, system, messages, tools):
        self.calls.append({"system": system, "messages": list(messages), "tools": tools})
        return self._responses.pop(0)


@pytest.fixture
def config(tmp_path):
    return Config(anthropic_api_key="fake-key", db_path=str(tmp_path / "test.db"))


@pytest.fixture
def storage(tmp_path):
    return Storage(str(tmp_path / "test.db"))


def make_agent(config, storage, responses, monkeypatch):
    backend = FakeBackend(responses)
    monkeypatch.setattr("jarvis.agent.build_backend", lambda cfg: backend)
    return JarvisAgent(config, storage), backend


def test_send_returns_text_reply(config, storage, monkeypatch):
    responses = [LLMResponse(text="Hi there.", tool_calls=[])]
    agent, _ = make_agent(config, storage, responses, monkeypatch)

    reply = agent.send("hello")
    assert reply == "Hi there."


def test_send_runs_tool_and_continues(config, storage, monkeypatch):
    tool_call = ToolCall(id="t1", name="list_reminders", input={})
    responses = [
        LLMResponse(text="", tool_calls=[tool_call]),
        LLMResponse(text="You have no reminders.", tool_calls=[]),
    ]
    agent, _ = make_agent(config, storage, responses, monkeypatch)

    reply = agent.send("what are my reminders?")
    assert reply == "You have no reminders."

    tool_result_msg = agent.messages[2]
    assert tool_result_msg.role == "tool"
    assert tool_result_msg.tool_call_id == "t1"
    assert "No open reminders" in tool_result_msg.content


def test_unknown_tool_reports_error_without_raising(config, storage, monkeypatch):
    tool_call = ToolCall(id="t1", name="does_not_exist", input={})
    responses = [
        LLMResponse(text="", tool_calls=[tool_call]),
        LLMResponse(text="ok", tool_calls=[]),
    ]
    agent, _ = make_agent(config, storage, responses, monkeypatch)

    reply = agent.send("do the unknown thing")
    assert reply == "ok"
    tool_result_msg = agent.messages[2]
    assert "Unknown tool" in tool_result_msg.content


def test_tool_loop_stops_at_the_iteration_cap(storage, tmp_path, monkeypatch):
    """A model that keeps calling tools must not spin forever."""
    config = Config(
        anthropic_api_key="fake-key",
        db_path=str(tmp_path / "test.db"),
        max_tool_iterations=3,
    )
    # Always asks for another tool call, never finishes.
    endless = [
        LLMResponse(text="", tool_calls=[ToolCall(id=f"t{i}", name="list_reminders", input={})])
        for i in range(20)
    ]
    backend = FakeBackend(endless)
    monkeypatch.setattr("jarvis.agent.build_backend", lambda cfg: backend)

    agent = JarvisAgent(config, storage)
    reply = agent.send("go forever")

    assert len(backend.calls) == 3
    assert "got stuck" in reply.lower()


def test_iteration_cap_does_not_truncate_a_normal_turn(storage, tmp_path, monkeypatch):
    config = Config(
        anthropic_api_key="fake-key",
        db_path=str(tmp_path / "test.db"),
        max_tool_iterations=3,
    )
    responses = [
        LLMResponse(text="", tool_calls=[ToolCall(id="t1", name="list_reminders", input={})]),
        LLMResponse(text="all done", tool_calls=[]),
    ]
    backend = FakeBackend(responses)
    monkeypatch.setattr("jarvis.agent.build_backend", lambda cfg: backend)

    agent = JarvisAgent(config, storage)
    assert agent.send("check reminders") == "all done"
