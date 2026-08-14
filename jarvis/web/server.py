"""Web dashboard: live vitals, incidents you can approve, and a chat panel.

Updates are pushed over Server-Sent Events so the page reflects reality within a
second or two without polling; the browser falls back to polling /api/state if
the stream can't be established.

Security: approving an incident here executes a shell command, so this is
treated like the SMS webhook rather than like a status page.

- Binds to 127.0.0.1 by default.
- Binding to any other interface REQUIRES WEB_TOKEN; the server refuses to
  start otherwise rather than quietly exposing an approve button to the network.
- When a token is set, every request needs it (via `?token=` once, which sets a
  cookie, or an X-Jarvis-Token header).
"""
from __future__ import annotations

import hashlib
import json
import logging
import secrets
import threading
import time
from pathlib import Path

from jarvis.agent import JarvisAgent
from jarvis.config import Config
from jarvis.storage import Storage
from jarvis.tools.incidents import execute_incident_fix
from jarvis.web.state import HealthCache, MetricHistory, build_state

logger = logging.getLogger("jarvis.web")

DASHBOARD = Path(__file__).with_name("dashboard.html")
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
COOKIE_NAME = "jarvis_token"

STREAM_POLL_SECONDS = 2.0
SAMPLE_INTERVAL_SECONDS = 10.0
# Long-lived SSE connections each hold a server thread, so allow headroom.
SERVER_THREADS = 12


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


def _digest(payload: dict) -> str:
    """Fingerprint of the parts worth pushing an update for.

    History and health fluctuate constantly; including them would push on every
    tick and defeat the point. Those ride along whenever something else changes,
    plus on the periodic refresh.
    """
    subset = {
        "incidents": payload["incidents"],
        "reminders": payload["reminders"],
        "activity": payload["activity"],
    }
    return hashlib.sha256(json.dumps(subset, sort_keys=True).encode()).hexdigest()


def create_app(config: Config, storage: Storage, agent: JarvisAgent | None = None):
    from flask import Flask, Response, jsonify, make_response, request

    check_bind_safety(config)

    app = Flask("jarvis-web")
    health_cache = HealthCache(config)
    history = MetricHistory()

    # The agent is built lazily: the dashboard is useful for watching a machine
    # even with no LLM configured, and failing to start over a missing API key
    # would be a poor trade. Chat degrades with an explanation instead.
    agent_state = {"agent": agent, "error": None, "tried": agent is not None}
    # JarvisAgent mutates conversation state, so serialize browser requests.
    agent_lock = threading.Lock()

    def get_agent():
        """Returns (agent, error_message)."""
        if not agent_state["tried"]:
            agent_state["tried"] = True
            try:
                # Shares the conversation with CLI and voice, so the dashboard
                # isn't a separate personality with its own memory.
                agent_state["agent"] = JarvisAgent(config, storage, conversation_id="user")
            except Exception as exc:  # noqa: BLE001
                logger.warning("Chat unavailable: %s", exc)
                agent_state["error"] = str(exc)
        return agent_state["agent"], agent_state["error"]

    def sample_metrics() -> None:
        while True:
            try:
                history.record(health_cache.get())
            except Exception:  # noqa: BLE001
                logger.exception("Metric sampling failed")
            time.sleep(SAMPLE_INTERVAL_SECONDS)

    history.record(health_cache.get())  # seed one point so the chart isn't empty
    threading.Thread(target=sample_metrics, daemon=True).start()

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
        # Remember the token so the page can stream without it in every URL.
        if config.web_token and request.args.get("token"):
            response.set_cookie(COOKIE_NAME, config.web_token, httponly=True, samesite="Strict")
        return response

    @app.get("/api/state")
    def state():
        return jsonify(build_state(config, storage, health_cache, history))

    @app.get("/api/events")
    def events():
        """Server-sent events: pushes when something changes, refreshes periodically."""

        def stream():
            last_digest = None
            last_push = 0.0
            while True:
                try:
                    payload = build_state(config, storage, health_cache, history)
                    digest = _digest(payload)
                    stale = (time.time() - last_push) > 10
                    if digest != last_digest or stale:
                        yield f"event: state\ndata: {json.dumps(payload)}\n\n"
                        last_digest = digest
                        last_push = time.time()
                    else:
                        yield ": keepalive\n\n"
                except GeneratorExit:
                    return
                except Exception:  # noqa: BLE001
                    logger.exception("Event stream error")
                    return
                time.sleep(STREAM_POLL_SECONDS)

        return Response(
            stream(),
            mimetype="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",  # tell any proxy not to buffer
                "Connection": "keep-alive",
            },
        )

    @app.post("/api/incidents/<int:incident_id>/approve")
    def approve(incident_id: int):
        # Same helper the chat, voice, and messaging paths use: only an open
        # incident, and only the command already stored on it.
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
        chat_agent, error = get_agent()
        if chat_agent is None:
            return jsonify({"error": f"Chat is unavailable. {error}"}), 503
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
    serve(app, host=config.web_host, port=config.web_port, threads=SERVER_THREADS)
