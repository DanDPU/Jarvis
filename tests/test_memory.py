import pytest

from jarvis.agent import JarvisAgent
from jarvis.config import Config
from jarvis.llm.base import LLMResponse, Msg, ToolCall
from jarvis.storage import Storage


class ScriptedBackend:
    def __init__(self, responses):
        self._responses = list(responses)
        self.seen_histories = []

    def chat(self, system, messages, tools):
        self.seen_histories.append(list(messages))
        return self._responses.pop(0)


def build(tmp_path, monkeypatch, responses, conversation_id="user", limit=40):
    config = Config(
        anthropic_api_key="fake-key",
        db_path=str(tmp_path / "test.db"),
        max_history_messages=limit,
    )
    storage = Storage(str(tmp_path / "test.db"))
    backend = ScriptedBackend(responses)
    monkeypatch.setattr("jarvis.agent.build_backend", lambda cfg: backend)
    agent = JarvisAgent(config, storage, conversation_id=conversation_id)
    return agent, backend


# -- round trip -----------------------------------------------------------


def test_msg_survives_a_storage_round_trip():
    original = Msg(
        role="assistant",
        content="thinking",
        tool_calls=[ToolCall(id="t1", name="run_shell_command", input={"command": "ls", "confirmed": False})],
    )
    restored = Msg.from_row(original.to_row())
    assert restored == original


def test_tool_result_message_round_trips():
    original = Msg(role="tool", content="output", tool_call_id="t1", tool_name="list_reminders")
    assert Msg.from_row(original.to_row()) == original


# -- persistence across "restarts" ---------------------------------------


def test_conversation_is_restored_in_a_new_agent(tmp_path, monkeypatch):
    agent, _ = build(tmp_path, monkeypatch, [LLMResponse(text="Noted.", tool_calls=[])])
    agent.send("my server is called blackbox")

    # Simulate a restart: brand new agent, same database.
    revived, backend = build(tmp_path, monkeypatch, [LLMResponse(text="blackbox", tool_calls=[])])

    assert [m.content for m in revived.messages] == ["my server is called blackbox", "Noted."]
    revived.send("what's my server called?")
    assert "my server is called blackbox" in [m.content for m in backend.seen_histories[0]]


def test_separate_conversations_do_not_mix(tmp_path, monkeypatch):
    agent_a, _ = build(tmp_path, monkeypatch, [LLMResponse(text="ok", tool_calls=[])], conversation_id="user")
    agent_a.send("secret from conversation A")

    agent_b, _ = build(tmp_path, monkeypatch, [LLMResponse(text="ok", tool_calls=[])], conversation_id="other")
    assert agent_b.messages == []


def test_agent_without_conversation_id_persists_nothing(tmp_path, monkeypatch):
    agent, _ = build(tmp_path, monkeypatch, [LLMResponse(text="ok", tool_calls=[])], conversation_id=None)
    agent.send("hello")

    revived, _ = build(tmp_path, monkeypatch, [LLMResponse(text="ok", tool_calls=[])], conversation_id="user")
    assert revived.messages == []


def test_tool_exchange_is_persisted_and_restored(tmp_path, monkeypatch):
    responses = [
        LLMResponse(text="", tool_calls=[ToolCall(id="t1", name="list_reminders", input={})]),
        LLMResponse(text="none pending", tool_calls=[]),
    ]
    agent, _ = build(tmp_path, monkeypatch, responses)
    agent.send("any reminders?")

    revived, _ = build(tmp_path, monkeypatch, [LLMResponse(text="ok", tool_calls=[])])
    roles = [m.role for m in revived.messages]
    assert roles == ["user", "assistant", "tool", "assistant"]
    assert revived.messages[1].tool_calls[0].name == "list_reminders"


def test_restored_history_never_starts_mid_exchange(tmp_path, monkeypatch):
    """Loading the last N rows can slice into the middle of a tool exchange."""
    responses = [
        LLMResponse(text="", tool_calls=[ToolCall(id="t1", name="list_reminders", input={})]),
        LLMResponse(text="done", tool_calls=[]),
    ]
    agent, _ = build(tmp_path, monkeypatch, responses)
    agent.send("any reminders?")  # writes user, assistant(tool_use), tool, assistant

    # Reload with a window that would begin at the orphaned tool result.
    revived, _ = build(tmp_path, monkeypatch, [LLMResponse(text="ok", tool_calls=[])], limit=2)
    assert revived.messages == [] or revived.messages[0].role == "user"


def test_forget_clears_memory_and_disk(tmp_path, monkeypatch):
    agent, _ = build(tmp_path, monkeypatch, [LLMResponse(text="ok", tool_calls=[])])
    agent.send("remember this")

    removed = agent.forget()
    assert removed > 0
    assert agent.messages == []

    revived, _ = build(tmp_path, monkeypatch, [LLMResponse(text="ok", tool_calls=[])])
    assert revived.messages == []


def test_reset_does_not_erase_stored_history(tmp_path, monkeypatch):
    """reset() is for the monitor between diagnoses; it must not wipe user memory."""
    agent, _ = build(tmp_path, monkeypatch, [LLMResponse(text="ok", tool_calls=[])])
    agent.send("remember this")
    agent.reset()

    revived, _ = build(tmp_path, monkeypatch, [LLMResponse(text="ok", tool_calls=[])])
    assert [m.content for m in revived.messages] == ["remember this", "ok"]


def test_stored_history_is_pruned(tmp_path, monkeypatch):
    responses = [LLMResponse(text="ok", tool_calls=[]) for _ in range(12)]
    agent, _ = build(tmp_path, monkeypatch, responses)
    agent.conversation.keep_last = 6

    for i in range(12):
        agent.send(f"message {i}")

    stored = agent.conversation.load(limit=1000)
    assert len(stored) == 6
