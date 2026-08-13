"""Command-line entrypoint for Jarvis."""
from __future__ import annotations

import argparse
import logging
import sys

from jarvis.agent import JarvisAgent
from jarvis.config import CONFIG
from jarvis.monitor import HealthMonitor
from jarvis.storage import Storage


def _build_agent() -> tuple[JarvisAgent, Storage]:
    storage = Storage(CONFIG.db_path)
    agent = JarvisAgent(CONFIG, storage)
    return agent, storage


def cmd_chat(args: argparse.Namespace) -> None:
    agent, storage = _build_agent()
    monitor = HealthMonitor(CONFIG, storage, agent)
    if not args.no_monitor:
        monitor.start()

    print("Jarvis is online. Type your request (Ctrl+C to exit).")
    try:
        while True:
            try:
                user_text = input("You: ").strip()
            except EOFError:
                break
            if not user_text:
                continue
            if user_text.lower() in {"exit", "quit"}:
                break
            reply = agent.send(user_text)
            print(f"Jarvis: {reply}")
    except KeyboardInterrupt:
        pass
    finally:
        monitor.stop()


def cmd_listen(args: argparse.Namespace) -> None:  # noqa: ARG001
    from jarvis.voice.loop import run_voice_loop

    agent, storage = _build_agent()
    monitor = HealthMonitor(CONFIG, storage, agent)
    monitor.start()
    try:
        run_voice_loop(CONFIG, agent)
    finally:
        monitor.stop()


def cmd_monitor(args: argparse.Namespace) -> None:  # noqa: ARG001
    agent, storage = _build_agent()
    monitor = HealthMonitor(CONFIG, storage, agent)
    print(f"Running one health check pass against services: {CONFIG.monitor_services or '(none configured)'}")
    monitor.check_once()
    incidents = storage.list_incidents(status="open")
    if not incidents:
        print("No issues found.")
    for inc in incidents:
        print(f"#{inc.id}: {inc.description}\n  proposed fix: {inc.proposed_fix}")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s: %(message)s")

    parser = argparse.ArgumentParser(prog="jarvis", description="Your personal, autonomous assistant.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    chat_parser = subparsers.add_parser("chat", help="Text chat with Jarvis (also runs the background monitor).")
    chat_parser.add_argument("--no-monitor", action="store_true", help="Disable the background health monitor.")
    chat_parser.set_defaults(func=cmd_chat)

    listen_parser = subparsers.add_parser("listen", help="Voice mode: say the wake word, then your request.")
    listen_parser.set_defaults(func=cmd_listen)

    monitor_parser = subparsers.add_parser("monitor", help="Run a single health-check pass and report findings.")
    monitor_parser.set_defaults(func=cmd_monitor)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    sys.exit(main())
