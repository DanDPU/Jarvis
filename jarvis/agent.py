"""The Jarvis agent: an LLM-backed tool-use loop with a persistent persona.

The LLM backend (Claude API, or a local Ollama model) is swappable -- see
jarvis/llm/. This module only deals with the provider-neutral Msg/ToolCall
types, tool dispatch, and conversation state.
"""
from __future__ import annotations

import logging
from typing import Any, Callable

from jarvis.config import Config
from jarvis.llm.base import LLMBackend, Msg
from jarvis.llm.claude_backend import ClaudeBackend
from jarvis.llm.ollama_backend import OllamaBackend
from jarvis.storage import ConversationStore, Storage
from jarvis.tools.incidents import IncidentsTool
from jarvis.tools.incidents import TOOL_SCHEMAS as INCIDENT_SCHEMAS
from jarvis.channels import build_channel
from jarvis.context import PersonalContext, SkillLibrary, build_system_prompt
from jarvis.tools.notify import TOOL_SCHEMAS as NOTIFY_SCHEMAS
from jarvis.tools.notify import NotifyTool
from jarvis.tools.reminders import RemindersTool
from jarvis.tools.reminders import TOOL_SCHEMAS as REMINDER_SCHEMAS
from jarvis.tools.skills import TOOL_SCHEMAS as SKILL_SCHEMAS
from jarvis.tools.skills import SkillsTool
from jarvis.tools.system import SystemTool
from jarvis.tools.system import TOOL_SCHEMAS as SYSTEM_SCHEMAS
from jarvis.tools.web_search import TOOL_SCHEMAS as SEARCH_SCHEMAS
from jarvis.tools.web_search import WebSearchTool

logger = logging.getLogger("jarvis.agent")

BASE_SYSTEM_PROMPT = """\
You are Jarvis, a personal, autonomous assistant in the spirit of Tony Stark's AI.
You are helpful, concise, and a little dry-witted, but never sacrifice clarity for personality.

You can manage reminders, search the web, check system/server health, and run shell
commands. Shell commands are potentially destructive: always call run_shell_command with
confirmed=false first to show the user exactly what you intend to run, explain the plan in
plain language, and only call it again with confirmed=true after the user has explicitly
approved that exact command in this conversation. Never assume approval from a previous,
unrelated request.

When notifying the user proactively about a problem (e.g. from autonomous monitoring),
be specific: what's wrong, what you found, and what you propose to do about it. Make clear
you are waiting for their go-ahead before taking any action.
"""


def build_backend(config: Config) -> LLMBackend:
    if config.llm_backend == "ollama":
        return OllamaBackend(config.ollama_host, config.ollama_model)
    return ClaudeBackend(config.require_anthropic(), config.claude_model)


class JarvisAgent:
    def __init__(
        self,
        config: Config,
        storage: Storage,
        on_tool_call: Callable[[str, dict], None] | None = None,
        conversation_id: str | None = None,
    ):
        """conversation_id enables persistence: history is restored on startup and
        every turn is written back. The monitor deliberately passes None -- its
        diagnoses are one-shot and shouldn't accumulate."""
        self.config = config
        self.backend = build_backend(config)
        self.messages: list[Msg] = []
        self.on_tool_call = on_tool_call
        self.conversation = (
            ConversationStore(storage, conversation_id) if conversation_id else None
        )

        self.reminders_tool = RemindersTool(storage)
        self.system_tool = SystemTool(config.monitor_services)
        self.search_tool = WebSearchTool(config.brave_search_api_key)
        self.incidents_tool = IncidentsTool(storage)
        self.channel = build_channel(config)
        self.notify_tool = NotifyTool(self.channel)
        self.context = PersonalContext(config.context_file)
        self.skills = SkillLibrary(config.skills_dir)
        self.skills_tool = SkillsTool(self.skills)

        self.tool_schemas = [
            *REMINDER_SCHEMAS,
            *SYSTEM_SCHEMAS,
            *SEARCH_SCHEMAS,
            *NOTIFY_SCHEMAS,
            *INCIDENT_SCHEMAS,
            *SKILL_SCHEMAS,
        ]
        self._dispatch_table: dict[str, Callable[[str, dict], str]] = {}
        for schema in REMINDER_SCHEMAS:
            self._dispatch_table[schema["name"]] = self.reminders_tool.dispatch
        for schema in SYSTEM_SCHEMAS:
            self._dispatch_table[schema["name"]] = self.system_tool.dispatch
        for schema in SEARCH_SCHEMAS:
            self._dispatch_table[schema["name"]] = self.search_tool.dispatch
        for schema in NOTIFY_SCHEMAS:
            self._dispatch_table[schema["name"]] = self.notify_tool.dispatch
        for schema in INCIDENT_SCHEMAS:
            self._dispatch_table[schema["name"]] = self.incidents_tool.dispatch
        for schema in SKILL_SCHEMAS:
            self._dispatch_table[schema["name"]] = self.skills_tool.dispatch

        if self.conversation:
            self._restore_history()

    def _restore_history(self) -> None:
        """Reload recent turns from disk so Jarvis remembers across restarts."""
        rows = self.conversation.load(self.config.max_history_messages)
        self.messages = [Msg.from_row(row) for row in rows]
        # A stored window can begin mid-exchange; reuse the same invariant the
        # live loop enforces rather than sending an invalid opening turn.
        self._trim_history()
        if self.messages:
            logger.info("Restored %s messages of conversation history.", len(self.messages))

    def _append(self, msg: Msg) -> None:
        self.messages.append(msg)
        if self.conversation:
            self.conversation.append(msg.to_row())

    def reset(self) -> None:
        """Clear in-memory history, starting a fresh conversation.

        Persisted history is left alone -- this is used between monitor
        diagnoses, not to forget what the user told you. Use forget() for that.
        """
        self.messages = []

    def forget(self) -> int:
        """Erase this conversation from memory and disk."""
        self.messages = []
        return self.conversation.clear() if self.conversation else 0

    def send(self, user_text: str) -> str:
        """Send a user message and run the tool-use loop to completion, returning Jarvis's reply."""
        self._append(Msg(role="user", content=user_text))
        reply = self._run_loop()
        if self.conversation:
            self.conversation.prune()
        return reply

    def _trim_history(self) -> None:
        """Cap history length without leaving the conversation in an invalid shape.

        Tool results must stay paired with the assistant turn that requested them,
        and the history has to start on a user turn, so after cutting from the front
        we drop any now-orphaned leading tool/assistant messages.
        """
        limit = self.config.max_history_messages
        if limit > 0 and len(self.messages) > limit:
            self.messages = self.messages[-limit:]

        # Runs unconditionally: an invalid leading shape breaks the request whether
        # or not we were over the cap.
        while self.messages and self.messages[0].role != "user":
            self.messages.pop(0)

    def _run_loop(self) -> str:
        for _ in range(max(1, self.config.max_tool_iterations)):
            self._trim_history()
            # Rebuilt each turn so edits to the context file or skills directory
            # apply without restarting a long-running daemon.
            system_prompt = build_system_prompt(BASE_SYSTEM_PROMPT, self.context, self.skills)
            response = self.backend.chat(system_prompt, self.messages, self.tool_schemas)
            self._append(Msg(role="assistant", content=response.text, tool_calls=response.tool_calls))

            if not response.tool_calls:
                return response.text

            for tc in response.tool_calls:
                if self.on_tool_call:
                    self.on_tool_call(tc.name, tc.input)
                result = self._dispatch(tc.name, tc.input)
                self._append(
                    Msg(role="tool", content=result, tool_call_id=tc.id, tool_name=tc.name)
                )

        logger.warning(
            "Hit the tool-iteration cap (%s) without a final answer.", self.config.max_tool_iterations
        )
        return (
            "I got stuck working on that -- I kept reaching for tools without landing on an "
            "answer, so I stopped. Try narrowing the request?"
        )

    def _dispatch(self, name: str, tool_input: dict[str, Any]) -> str:
        handler = self._dispatch_table.get(name)
        if handler is None:
            return f"Unknown tool: {name}"
        try:
            return handler(name, tool_input)
        except Exception as exc:  # noqa: BLE001
            return f"Tool {name} failed: {exc}"
