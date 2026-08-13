"""The Jarvis agent: a Claude-powered tool-use loop with a persistent persona."""
from __future__ import annotations

from typing import Any, Callable

import anthropic

from jarvis.config import Config
from jarvis.storage import Storage
from jarvis.tools.incidents import IncidentsTool
from jarvis.tools.incidents import TOOL_SCHEMAS as INCIDENT_SCHEMAS
from jarvis.tools.notify import Notifier
from jarvis.tools.notify import TOOL_SCHEMAS as NOTIFY_SCHEMAS
from jarvis.tools.reminders import RemindersTool
from jarvis.tools.reminders import TOOL_SCHEMAS as REMINDER_SCHEMAS
from jarvis.tools.system import SystemTool
from jarvis.tools.system import TOOL_SCHEMAS as SYSTEM_SCHEMAS
from jarvis.tools.web_search import TOOL_SCHEMAS as SEARCH_SCHEMAS
from jarvis.tools.web_search import WebSearchTool

SYSTEM_PROMPT = """\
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


class JarvisAgent:
    def __init__(self, config: Config, storage: Storage, on_tool_call: Callable[[str, dict], None] | None = None):
        self.config = config
        self.client = anthropic.Anthropic(api_key=config.require_anthropic())
        self.model = config.claude_model
        self.messages: list[dict[str, Any]] = []
        self.on_tool_call = on_tool_call

        self.reminders_tool = RemindersTool(storage)
        self.system_tool = SystemTool(config.monitor_services)
        self.search_tool = WebSearchTool(config.brave_search_api_key)
        self.incidents_tool = IncidentsTool(storage)
        self.notifier = Notifier(
            config.twilio_account_sid,
            config.twilio_auth_token,
            config.twilio_from_number,
            config.user_phone_number,
        )

        self.tool_schemas = [
            *REMINDER_SCHEMAS,
            *SYSTEM_SCHEMAS,
            *SEARCH_SCHEMAS,
            *NOTIFY_SCHEMAS,
            *INCIDENT_SCHEMAS,
        ]
        self._dispatch_table: dict[str, Callable[[str, dict], str]] = {}
        for schema in REMINDER_SCHEMAS:
            self._dispatch_table[schema["name"]] = self.reminders_tool.dispatch
        for schema in SYSTEM_SCHEMAS:
            self._dispatch_table[schema["name"]] = self.system_tool.dispatch
        for schema in SEARCH_SCHEMAS:
            self._dispatch_table[schema["name"]] = self.search_tool.dispatch
        for schema in NOTIFY_SCHEMAS:
            self._dispatch_table[schema["name"]] = self.notifier.dispatch
        for schema in INCIDENT_SCHEMAS:
            self._dispatch_table[schema["name"]] = self.incidents_tool.dispatch

    def send(self, user_text: str) -> str:
        """Send a user message and run the tool-use loop to completion, returning Jarvis's reply."""
        self.messages.append({"role": "user", "content": user_text})
        return self._run_loop()

    def _run_loop(self) -> str:
        while True:
            response = self.client.messages.create(
                model=self.model,
                max_tokens=1024,
                system=SYSTEM_PROMPT,
                tools=self.tool_schemas,
                messages=self.messages,
            )
            self.messages.append({"role": "assistant", "content": response.content})

            if response.stop_reason != "tool_use":
                return "".join(block.text for block in response.content if block.type == "text")

            tool_results = []
            for block in response.content:
                if block.type != "tool_use":
                    continue
                if self.on_tool_call:
                    self.on_tool_call(block.name, block.input)
                result = self._dispatch(block.name, block.input)
                tool_results.append(
                    {"type": "tool_result", "tool_use_id": block.id, "content": result}
                )
            self.messages.append({"role": "user", "content": tool_results})

    def _dispatch(self, name: str, tool_input: dict[str, Any]) -> str:
        handler = self._dispatch_table.get(name)
        if handler is None:
            return f"Unknown tool: {name}"
        try:
            return handler(name, tool_input)
        except Exception as exc:  # noqa: BLE001
            return f"Tool {name} failed: {exc}"
