from jarvis.storage import Storage
from jarvis.tools.reminders import RemindersTool


def make_tool(tmp_path):
    return RemindersTool(Storage(str(tmp_path / "test.db")))


def test_add_reminder_dispatch(tmp_path):
    tool = make_tool(tmp_path)
    result = tool.dispatch("add_reminder", {"text": "renew domain"})
    assert "renew domain" in result
    assert "#1" in result


def test_list_reminders_dispatch_empty(tmp_path):
    tool = make_tool(tmp_path)
    assert tool.dispatch("list_reminders", {}) == "No open reminders."


def test_complete_reminder_dispatch(tmp_path):
    tool = make_tool(tmp_path)
    tool.dispatch("add_reminder", {"text": "renew domain"})
    result = tool.dispatch("complete_reminder", {"reminder_id": 1})
    assert result == "Done."
    assert tool.dispatch("list_reminders", {}) == "No open reminders."
