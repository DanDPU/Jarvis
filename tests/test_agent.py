from dataclasses import dataclass, field
from typing import Any

import pytest

from jarvis.agent import JarvisAgent
from jarvis.config import Config
from jarvis.storage import Storage


@dataclass
class FakeBlock:
    type: str
    text: str = ""
    name: str = ""
    input: dict = field(default_factory=dict)
    id: str = "tool_1"


@dataclass
class FakeResponse:
    content: list
    stop_reason: str


class FakeMessages:
    def __init__(self, responses: list[FakeResponse]):
        self._responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return self._responses.pop(0)


class FakeClient:
    def __init__(self, responses: list[FakeResponse]):
        self.messages = FakeMessages(responses)


@pytest.fixture
def config(tmp_path):
    return Config(anthropic_api_key="fake-key", db_path=str(tmp_path / "test.db"))


@pytest.fixture
def storage(tmp_path):
    return Storage(str(tmp_path / "test.db"))


def test_send_returns_text_reply(config, storage, monkeypatch):
    responses = [FakeResponse(content=[FakeBlock(type="text", text="Hi there.")], stop_reason="end_turn")]
    monkeypatch.setattr("jarvis.agent.anthropic.Anthropic", lambda api_key: FakeClient(responses))

    agent = JarvisAgent(config, storage)
    reply = agent.send("hello")
    assert reply == "Hi there."


def test_send_runs_tool_and_continues(config, storage, monkeypatch):
    tool_call = FakeBlock(type="tool_use", name="list_reminders", input={}, id="t1")
    responses = [
        FakeResponse(content=[tool_call], stop_reason="tool_use"),
        FakeResponse(content=[FakeBlock(type="text", text="You have no reminders.")], stop_reason="end_turn"),
    ]
    monkeypatch.setattr("jarvis.agent.anthropic.Anthropic", lambda api_key: FakeClient(responses))

    agent = JarvisAgent(config, storage)
    reply = agent.send("what are my reminders?")
    assert reply == "You have no reminders."

    tool_result_message = agent.messages[2]
    assert tool_result_message["role"] == "user"
    assert tool_result_message["content"][0]["tool_use_id"] == "t1"
    assert "No open reminders" in tool_result_message["content"][0]["content"]


def test_unknown_tool_reports_error_without_raising(config, storage, monkeypatch):
    tool_call = FakeBlock(type="tool_use", name="does_not_exist", input={}, id="t1")
    responses = [
        FakeResponse(content=[tool_call], stop_reason="tool_use"),
        FakeResponse(content=[FakeBlock(type="text", text="ok")], stop_reason="end_turn"),
    ]
    monkeypatch.setattr("jarvis.agent.anthropic.Anthropic", lambda api_key: FakeClient(responses))

    agent = JarvisAgent(config, storage)
    reply = agent.send("do the unknown thing")
    assert reply == "ok"
    tool_result_message = agent.messages[2]
    assert "Unknown tool" in tool_result_message["content"][0]["content"]
