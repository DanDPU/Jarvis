"""Personal context and reusable skills -- what turns a generic model into *your* agent.

Context is a free-form markdown file describing who you are, what you do, and how
you want things done. It's injected into the system prompt on every turn.

Skills are markdown files under a skills directory, each teaching one repeatable
job. Only their names and one-line descriptions go into the prompt; the full text
is pulled in on demand via the load_skill tool. That keeps the prompt small no
matter how many skills accumulate.
"""
from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger("jarvis.context")

MAX_CONTEXT_CHARS = 20_000
MAX_SKILL_CHARS = 20_000


class PersonalContext:
    """User-provided context, reloaded when the file changes on disk.

    Jarvis runs for days at a time, so re-reading on change means editing your
    context takes effect on the next message instead of needing a restart.
    """

    def __init__(self, path: str | None):
        self.path = path
        self._cached_text = ""
        self._cached_mtime: float | None = None

    def text(self) -> str:
        if not self.path:
            return ""
        try:
            mtime = os.path.getmtime(self.path)
        except OSError:
            if self._cached_mtime is not None:
                logger.warning("Context file %s disappeared; using last known copy.", self.path)
            return self._cached_text

        if mtime != self._cached_mtime:
            try:
                content = Path(self.path).read_text(encoding="utf-8")
            except OSError as exc:
                logger.warning("Could not read context file %s: %s", self.path, exc)
                return self._cached_text
            if len(content) > MAX_CONTEXT_CHARS:
                logger.warning(
                    "Context file is %s chars; truncating to %s.", len(content), MAX_CONTEXT_CHARS
                )
                content = content[:MAX_CONTEXT_CHARS]
            self._cached_text = content.strip()
            self._cached_mtime = mtime
            logger.info("Loaded personal context from %s (%s chars).", self.path, len(self._cached_text))

        return self._cached_text


@dataclass
class Skill:
    name: str
    description: str
    body: str


FRONTMATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.DOTALL)


def parse_skill(path: Path) -> Skill:
    """Parse a skill file. Frontmatter is optional; sensible fallbacks otherwise."""
    raw = path.read_text(encoding="utf-8")

    name = path.stem
    description = ""

    match = FRONTMATTER.match(raw)
    if match:
        for line in match.group(1).splitlines():
            key, sep, value = line.partition(":")
            if not sep:
                continue
            key = key.strip().lower()
            value = value.strip()
            if key == "name" and value:
                name = value
            elif key == "description" and value:
                description = value
        body = raw[match.end():]
    else:
        body = raw

    if not description:
        # Fall back to the first meaningful line so a bare markdown file still works.
        for line in body.splitlines():
            stripped = line.strip().lstrip("#").strip()
            if stripped:
                description = stripped
                break

    return Skill(name=name, description=description or "(no description)", body=body.strip()[:MAX_SKILL_CHARS])


class SkillLibrary:
    """Skills on disk, rescanned when the directory changes."""

    def __init__(self, directory: str | None):
        self.directory = directory
        self._skills: dict[str, Skill] = {}
        self._cached_mtime: float | None = None

    def _refresh(self) -> None:
        if not self.directory or not os.path.isdir(self.directory):
            self._skills = {}
            return
        try:
            mtime = os.path.getmtime(self.directory)
        except OSError:
            return
        if mtime == self._cached_mtime and self._skills:
            return

        skills: dict[str, Skill] = {}
        for path in sorted(Path(self.directory).glob("*.md")):
            try:
                skill = parse_skill(path)
            except OSError as exc:
                logger.warning("Could not read skill %s: %s", path, exc)
                continue
            skills[skill.name.lower()] = skill

        self._skills = skills
        self._cached_mtime = mtime
        if skills:
            logger.info("Loaded %s skill(s): %s", len(skills), ", ".join(sorted(skills)))

    def all(self) -> list[Skill]:
        self._refresh()
        return list(self._skills.values())

    def get(self, name: str) -> Skill | None:
        self._refresh()
        return self._skills.get((name or "").strip().lower())

    def catalog(self) -> str:
        """One line per skill, for advertising availability in the system prompt."""
        skills = self.all()
        if not skills:
            return ""
        return "\n".join(f"- {s.name}: {s.description}" for s in sorted(skills, key=lambda s: s.name))


def build_system_prompt(base: str, context: PersonalContext, skills: SkillLibrary) -> str:
    """Assemble the full system prompt from the base persona, user context, and skills."""
    prompt = base

    user_context = context.text()
    if user_context:
        prompt += (
            "\n\n## About the user you work for\n"
            "This is who you're assisting. Use it to make your answers specific to them, "
            "their setup, and how they like things done.\n\n"
            f"{user_context}\n"
        )

    catalog = skills.catalog()
    if catalog:
        prompt += (
            "\n\n## Skills available\n"
            "These are step-by-step playbooks the user has written for specific jobs. "
            "When a request matches one, call load_skill to read it first and then follow "
            "it, rather than improvising.\n\n"
            f"{catalog}\n"
        )

    return prompt
