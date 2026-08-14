import time

import pytest

from jarvis.agent import BASE_SYSTEM_PROMPT
from jarvis.context import (
    MAX_CONTEXT_CHARS,
    PersonalContext,
    SkillLibrary,
    build_system_prompt,
    parse_skill,
)
from jarvis.tools.skills import SkillsTool


# -- personal context -----------------------------------------------------


def test_context_is_loaded(tmp_path):
    path = tmp_path / "context.md"
    path.write_text("My server is named blackbox.")
    assert "blackbox" in PersonalContext(str(path)).text()


def test_missing_context_file_is_not_fatal(tmp_path):
    assert PersonalContext(str(tmp_path / "nope.md")).text() == ""
    assert PersonalContext(None).text() == ""


def test_context_reloads_when_the_file_changes(tmp_path):
    """A long-running daemon should pick up edits without a restart."""
    path = tmp_path / "context.md"
    path.write_text("first version")
    context = PersonalContext(str(path))
    assert "first version" in context.text()

    time.sleep(0.01)
    path.write_text("second version")
    assert "second version" in context.text()


def test_deleted_context_falls_back_to_last_known(tmp_path):
    path = tmp_path / "context.md"
    path.write_text("important context")
    context = PersonalContext(str(path))
    context.text()

    path.unlink()
    assert "important context" in context.text()


def test_oversized_context_is_truncated(tmp_path):
    path = tmp_path / "context.md"
    path.write_text("x" * (MAX_CONTEXT_CHARS + 5000))
    assert len(PersonalContext(str(path)).text()) <= MAX_CONTEXT_CHARS


# -- skills ---------------------------------------------------------------


def write_skill(directory, filename, content):
    directory.mkdir(exist_ok=True)
    path = directory / filename
    path.write_text(content)
    return path


def test_parse_skill_with_frontmatter(tmp_path):
    path = write_skill(
        tmp_path / "skills",
        "deploy.md",
        "---\nname: deploy-site\ndescription: Ship the website\n---\nStep one.\nStep two.",
    )
    skill = parse_skill(path)
    assert skill.name == "deploy-site"
    assert skill.description == "Ship the website"
    assert "Step one." in skill.body
    assert "---" not in skill.body


def test_parse_skill_without_frontmatter_uses_filename_and_first_line(tmp_path):
    path = write_skill(tmp_path / "skills", "backup.md", "# Back up the database\n\nRun pg_dump.")
    skill = parse_skill(path)
    assert skill.name == "backup"
    assert skill.description == "Back up the database"


def test_library_lists_and_looks_up_skills(tmp_path):
    skills_dir = tmp_path / "skills"
    write_skill(skills_dir, "a.md", "---\nname: alpha\ndescription: does alpha\n---\nbody a")
    write_skill(skills_dir, "b.md", "---\nname: beta\ndescription: does beta\n---\nbody b")

    library = SkillLibrary(str(skills_dir))
    assert sorted(s.name for s in library.all()) == ["alpha", "beta"]
    assert library.get("alpha").body == "body a"
    assert library.get("ALPHA") is not None  # lookup is case-insensitive
    assert library.get("missing") is None


def test_missing_skills_directory_is_not_fatal(tmp_path):
    library = SkillLibrary(str(tmp_path / "nope"))
    assert library.all() == []
    assert library.catalog() == ""


def test_library_picks_up_a_newly_added_skill(tmp_path):
    skills_dir = tmp_path / "skills"
    write_skill(skills_dir, "a.md", "---\nname: alpha\ndescription: does alpha\n---\nbody")
    library = SkillLibrary(str(skills_dir))
    assert len(library.all()) == 1

    time.sleep(0.01)
    write_skill(skills_dir, "b.md", "---\nname: beta\ndescription: does beta\n---\nbody")
    assert len(library.all()) == 2


# -- prompt assembly ------------------------------------------------------


def test_prompt_includes_context_and_skill_catalog(tmp_path):
    context_path = tmp_path / "context.md"
    context_path.write_text("I run a server named blackbox.")
    skills_dir = tmp_path / "skills"
    write_skill(skills_dir, "a.md", "---\nname: alpha\ndescription: does alpha\n---\nfull body here")

    prompt = build_system_prompt(
        BASE_SYSTEM_PROMPT, PersonalContext(str(context_path)), SkillLibrary(str(skills_dir))
    )

    assert "blackbox" in prompt
    assert "alpha: does alpha" in prompt
    # Only the catalog goes in the prompt; bodies load on demand.
    assert "full body here" not in prompt


def test_prompt_is_unchanged_when_nothing_is_configured():
    prompt = build_system_prompt(BASE_SYSTEM_PROMPT, PersonalContext(None), SkillLibrary(None))
    assert prompt == BASE_SYSTEM_PROMPT


# -- load_skill tool ------------------------------------------------------


def test_load_skill_returns_the_body(tmp_path):
    skills_dir = tmp_path / "skills"
    write_skill(skills_dir, "a.md", "---\nname: alpha\ndescription: d\n---\nthe real instructions")
    tool = SkillsTool(SkillLibrary(str(skills_dir)))

    result = tool.dispatch("load_skill", {"name": "alpha"})
    assert "the real instructions" in result


def test_load_unknown_skill_lists_what_exists(tmp_path):
    skills_dir = tmp_path / "skills"
    write_skill(skills_dir, "a.md", "---\nname: alpha\ndescription: d\n---\nbody")
    tool = SkillsTool(SkillLibrary(str(skills_dir)))

    result = tool.dispatch("load_skill", {"name": "nonexistent"})
    assert "No skill named 'nonexistent'" in result
    assert "alpha" in result


def test_shipped_skills_parse():
    """The example skills in the repo must actually load."""
    library = SkillLibrary("skills")
    names = {s.name for s in library.all()}
    assert {"morning-briefing", "disk-cleanup"} <= names
    for skill in library.all():
        assert skill.description and skill.body
