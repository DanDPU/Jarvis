from jarvis.tools.system import get_system_health, run_shell_command


def test_get_system_health_shape():
    health = get_system_health(monitored_services=[])
    assert "disk" in health
    assert "used_pct" in health["disk"]
    assert health["services"] == {}


def test_run_shell_command_dry_run_does_not_execute():
    result = run_shell_command("touch /tmp/should-not-exist-jarvis-test", confirmed=False)
    assert "DRY RUN" in result
    import os

    assert not os.path.exists("/tmp/should-not-exist-jarvis-test")


def test_run_shell_command_executes_when_confirmed():
    result = run_shell_command("echo hello-jarvis", confirmed=True)
    assert "hello-jarvis" in result
    assert "exit code: 0" in result
