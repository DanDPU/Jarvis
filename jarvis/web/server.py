"""Web dashboard: live vitals, incidents you can approve, and a chat panel.

Security: approving an incident here executes a shell command, so this is
treated like the SMS webhook rather than like a status page.

- Binds to 127.0.0.1 by default.
- Binding to any other interface REQUIRES WEB_TOKEN; the server refuses to
  start otherwise rather than quietly exposing an approve button to the network.
- When a token is set, every request needs it (via `?token=` once, which sets a
  cookie, or an X-Jarvis-Token header).
"""
from __future__ import annotations

import logging
import secrets
import threading
from pathlib import Path

from jarvis.agent import JarvisAgent
from jarvis.config import Config
from jarvis.storage import Storage
from jarvis.tools.incidents import execute_incident_fix
from jarvis.tools.system import get_system_health

logger = logging.getLogger("jarvis.web")

DASHBOARD = Path(__file__).with_name("dashboard.html")
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
COOKIE_NAME = "jarvis_token"


def is_local_bind(host: str) -> bool:
    return host in LOCAL_HOSTS


def check_bind_safety(config: Config) -> None:
    """Refuse a network-exposed dashboard with no token."""
    if not is_local_bind(config.web_host) and not config.web_token:
        raise RuntimeError(
            f"WEB_HOST is {config.web_host} (not localhost) but WEB_TOKEN is unset. "
            "The dashboard can approve fixes, which runs shell commands, so it will "
            "not start unprotected. Set WEB_TOKEN, or bind to 127.0.0.1 and reach it "
            "through an SSH tunnel."
        )


def create_app(config: Config, storage: Storage, agent: JarvisAgent | None = None):
    from flask import Flask, jsonify, make_response, request

    check_bind_safety(config)

    app = Flask("jarvis-web")
    # One agent for the browser, sharing the conversation with chat and voice so
    # the dashboard isn't a separate personality with its own memory.
    chat_agent = agent if agent is not None else JarvisAgent(config, storage, conversation_id="user")
    # JarvisAgent mutates conversation state, so serialize browser requests.
    agent_lock = threading.Lock()

    def token_ok() -> bool:
        if not config.web_token:
            return True
        supplied = (
            request.headers.get("X-Jarvis-Token")
            or request.args.get("token")
            or request.cookies.get(COOKIE_NAME)
            or ""
        )
        return secrets.compare_digest(supplied, config.web_token)

    @app.before_request
    def guard():
        if not token_ok():
            return jsonify({"error": "unauthorized"}), 401
        return None

    @app.get("/")
    def dashboard():
        response = make_response(DASHBOARD.read_text(encoding="utf-8"))
        response.headers["Content-Type"] = "text/html; charset=utf-8"
        # Remember the token so the page can poll without it in every URL.
        if config.web_token and request.args.get("token"):
            response.set_cookie(
                COOKIE_NAME, config.web_token, httponly=True, samesite="Strict"
            )
        return response

    @app.get("/api/state")
    def state():
        health = get_system_health(config.monitor_services)
        incidents = [
            {
                "id": i.id,
                "description": i.description,
                "diagnosis": i.diagnosis,
                "proposed_fix": i.proposed_fix,
                "created_at": i.created_at,
                "problem_key": i.problem_key,
            }
            for i in storage.list_incidents(status="open")
        ]
        reminders = [
            {"id": r.id, "text": r.text, "due_at": r.due_at}
            for r in storage.list_reminders()
        ]
        return jsonify(
            {
                "health": health,
                "incidents": incidents,
                "reminders": reminders,
                "thresholds": {
                    "disk": config.monitor_disk_threshold_pct,
                    "memory": config.monitor_memory_threshold_pct,
                },
            }
        )

    @app.post("/api/incidents/<int:incident_id>/approve")
    def approve(incident_id: int):
        # Same helper the chat, voice, and SMS paths use: only an open incident,
        # and only the command already stored on it.
        output = execute_incident_fix(storage, incident_id)
        return jsonify({"output": output})

    @app.post("/api/incidents/<int:incident_id>/dismiss")
    def dismiss(incident_id: int):
        ok = storage.resolve_incident(incident_id, status="dismissed")
        return jsonify({"dismissed": ok})

    @app.post("/api/chat")
    def chat():
        message = (request.json or {}).get("message", "").strip()
        if not message:
            return jsonify({"error": "empty message"}), 400
        with agent_lock:
            reply = chat_agent.send(message)
        return jsonify({"reply": reply})

    @app.get("/api/health")
    def health_check():
        return jsonify({"status": "ok"})

    return app


def run_web_server(config: Config, storage: Storage, agent: JarvisAgent | None = None) -> None:
    from waitress import serve

    app = create_app(config, storage, agent)
    logger.info(
        "Dashboard on http://%s:%s%s",
        config.web_host,
        config.web_port,
        " (token required)" if config.web_token else "",
    )
    serve(app, host=config.web_host, port=config.web_port)
