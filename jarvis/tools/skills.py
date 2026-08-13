"""The load_skill tool: pull a skill's full instructions in on demand."""
from __future__ import annotations

from typing import Any

from jarvis.context import SkillLibrary

TOOL_SCHEMAS = [
    {
        "name": "load_skill",
        "description": (
            "Read the full instructions for one of the user's skills. Call this before "
            "doing a job that matches a skill listed in your system prompt, then follow "
            "the steps it gives you."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "The skill's name."},
            },
            "required": ["name"],
        },
    },
]


class SkillsTool:
    def __init__(self, library: SkillLibrary):
        self.library = library

    def dispatch(self, name: str, tool_input: dict[str, Any]) -> str:
        if name != "load_skill":
            raise ValueError(f"Unknown skills tool: {name}")

        requested = tool_input.get("name", "")
        skill = self.library.get(requested)
        if skill is None:
            available = ", ".join(sorted(s.name for s in self.library.all())) or "(none defined)"
            return f"No skill named '{requested}'. Available skills: {available}"
        return f"# Skill: {skill.name}\n\n{skill.body}"
