"""System health checks and a guarded shell-command tool.

Safety model: `run_shell_command` never executes unless `confirmed=True` is
passed. During autonomous monitoring, Jarvis proposes a fix but always calls
this with confirmed=False first (or not at all) and waits for the user to
approve it via voice/CLI before re-invoking with confirmed=True.
"""
from __future__ import annotations

import shlex
import shutil
import subprocess
from typing import Any

TOOL_SCHEMAS = [
    {
        "name": "get_system_health",
        "description": (
            "Check basic system health: disk usage, memory, CPU load, and the status of "
            "any configured services. Use this to diagnose issues."
        ),
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "run_shell_command",
        "description": (
            "Run a shell command on the host. This is potentially destructive/irreversible. "
            "You MUST set confirmed=false to only preview what would run (dry-run), and only "
            "set confirmed=true after the user has explicitly approved this exact command."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "command": {"type": "string", "description": "The shell command to run."},
                "confirmed": {
                    "type": "boolean",
                    "description": "Must be true, and only after explicit user approval, to actually execute.",
                },
            },
            "required": ["command", "confirmed"],
        },
    },
]


def get_system_health(monitored_services: list[str] | None = None) -> dict[str, Any]:
    health: dict[str, Any] = {}

    disk = shutil.disk_usage("/")
    health["disk"] = {
        "used_pct": round(disk.used / disk.total * 100, 1),
        "free_gb": round(disk.free / (1024**3), 2),
    }

    try:
        with open("/proc/loadavg") as f:
            load1, load5, load15, *_ = f.read().split()
        health["load_avg"] = {"1m": float(load1), "5m": float(load5), "15m": float(load15)}
    except FileNotFoundError:
        health["load_avg"] = None

    try:
        meminfo: dict[str, int] = {}
        with open("/proc/meminfo") as f:
            for line in f:
                key, _, rest = line.partition(":")
                meminfo[key] = int(rest.strip().split()[0])
        total = meminfo.get("MemTotal", 0)
        available = meminfo.get("MemAvailable", 0)
        health["memory"] = {
            "used_pct": round((total - available) / total * 100, 1) if total else None,
        }
    except FileNotFoundError:
        health["memory"] = None

    services: dict[str, str] = {}
    for service in monitored_services or []:
        services[service] = _service_status(service)
    health["services"] = services

    return health


def _service_status(service: str) -> str:
    if not shutil.which("systemctl"):
        return "unknown (systemctl not available)"
    try:
        result = subprocess.run(
            ["systemctl", "is-active", service],
            capture_output=True,
            text=True,
            timeout=5,
        )
        return result.stdout.strip() or result.stderr.strip() or "unknown"
    except Exception as exc:  # noqa: BLE001
        return f"error: {exc}"


def run_shell_command(command: str, confirmed: bool) -> str:
    if not confirmed:
        return f"[DRY RUN, not executed] Would run: {command}\nSet confirmed=true after user approval to execute."
    try:
        result = subprocess.run(
            shlex.split(command),
            capture_output=True,
            text=True,
            timeout=120,
        )
        output = result.stdout.strip()
        if result.stderr.strip():
            output += f"\n[stderr]\n{result.stderr.strip()}"
        output += f"\n[exit code: {result.returncode}]"
        return output.strip()
    except Exception as exc:  # noqa: BLE001
        return f"Failed to run command: {exc}"


class SystemTool:
    def __init__(self, monitored_services: list[str] | None = None):
        self.monitored_services = monitored_services or []

    def dispatch(self, name: str, tool_input: dict[str, Any]) -> str:
        if name == "get_system_health":
            import json

            return json.dumps(get_system_health(self.monitored_services), indent=2)

        if name == "run_shell_command":
            return run_shell_command(tool_input["command"], bool(tool_input.get("confirmed", False)))

        raise ValueError(f"Unknown system tool: {name}")
