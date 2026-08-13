from jarvis.storage import Storage


def make_storage(tmp_path):
    return Storage(str(tmp_path / "test.db"))


def test_add_and_list_reminders(tmp_path):
    storage = make_storage(tmp_path)
    r = storage.add_reminder("water the plants")
    assert r.id == 1
    assert storage.list_reminders() == [r]


def test_complete_reminder_removes_from_open_list(tmp_path):
    storage = make_storage(tmp_path)
    r = storage.add_reminder("call the ISP")
    assert storage.complete_reminder(r.id) is True
    assert storage.list_reminders() == []
    assert storage.list_reminders(include_done=True)[0].done is True


def test_complete_unknown_reminder_returns_false(tmp_path):
    storage = make_storage(tmp_path)
    assert storage.complete_reminder(999) is False


def test_incident_lifecycle(tmp_path):
    storage = make_storage(tmp_path)
    inc = storage.create_incident("disk full", diagnosis="d", proposed_fix="rm -rf /tmp/x")
    assert inc.status == "open"
    assert [i.id for i in storage.list_incidents(status="open")] == [inc.id]

    assert storage.resolve_incident(inc.id) is True
    resolved = storage.get_incident(inc.id)
    assert resolved.status == "resolved"
    assert resolved.resolved_at is not None
    assert storage.list_incidents(status="open") == []
