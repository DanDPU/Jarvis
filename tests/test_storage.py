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


def test_migration_adds_notified_column_to_existing_db(tmp_path):
    """A database created before the `notified` column must still open."""
    import sqlite3

    db_path = str(tmp_path / "old.db")
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE reminders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            text TEXT NOT NULL,
            due_at REAL,
            created_at REAL NOT NULL,
            done INTEGER NOT NULL DEFAULT 0
        );
        """
    )
    conn.execute(
        "INSERT INTO reminders (text, due_at, created_at, done) VALUES ('old task', NULL, 1.0, 0)"
    )
    conn.commit()
    conn.close()

    storage = Storage(db_path)
    reminders = storage.list_reminders()
    assert [r.text for r in reminders] == ["old task"]
    assert reminders[0].notified is False


def test_due_reminders_ignores_undated_and_completed(tmp_path):
    storage = make_storage(tmp_path)
    storage.add_reminder("no due date")
    done = storage.add_reminder("already handled", due_at=1.0)
    storage.complete_reminder(done.id)
    due = storage.add_reminder("overdue", due_at=1.0)

    assert [r.id for r in storage.list_due_reminders(now=100.0)] == [due.id]

    storage.mark_reminder_notified(due.id)
    assert storage.list_due_reminders(now=100.0) == []


def test_migration_adds_problem_key_to_existing_incidents(tmp_path):
    """An incidents table predating problem_key must still open."""
    import sqlite3

    db_path = str(tmp_path / "old_incidents.db")
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE incidents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            description TEXT NOT NULL,
            diagnosis TEXT,
            proposed_fix TEXT,
            status TEXT NOT NULL DEFAULT 'open',
            created_at REAL NOT NULL,
            resolved_at REAL
        );
        """
    )
    conn.execute(
        "INSERT INTO incidents (description, status, created_at) VALUES ('old incident', 'open', 1.0)"
    )
    conn.commit()
    conn.close()

    storage = Storage(db_path)
    incidents = storage.list_incidents(status="open")
    assert [i.description for i in incidents] == ["old incident"]
    assert incidents[0].problem_key is None
