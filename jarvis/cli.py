"""Command-line entrypoint for Jarvis."""
from __future__ import annotations

import argparse
import logging
import signal
import sys
import threading

from jarvis.agent import JarvisAgent
from jarvis.approvals import ApprovalHandler
from jarvis.channels import build_channel, iter_channels
from jarvis.channels.telegram_channel import TelegramChannel, extract_message
from jarvis.channels.twilio_channel import TwilioChannel
from jarvis.config import CONFIG
from jarvis.monitor import HealthMonitor
from jarvis.storage import Storage
from jarvis.telegram_listener import TelegramListener


# Chat and voice share one conversation, so what you type is remembered when you
# later speak, and both survive a restart.
USER_CONVERSATION_ID = "user"


def _build_agent() -> tuple[JarvisAgent, Storage]:
    storage = Storage(CONFIG.db_path)
    agent = JarvisAgent(CONFIG, storage, conversation_id=USER_CONVERSATION_ID)
    return agent, storage


def cmd_chat(args: argparse.Namespace) -> None:
    agent, storage = _build_agent()
    # The monitor builds its own agent so its background thread never mutates the
    # conversation this loop is in the middle of sending.
    monitor = HealthMonitor(CONFIG, storage)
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
    monitor = HealthMonitor(CONFIG, storage)
    monitor.start()
    try:
        run_voice_loop(CONFIG, agent)
    finally:
        monitor.stop()


def cmd_forget(args: argparse.Namespace) -> None:  # noqa: ARG001
    agent, _ = _build_agent()
    removed = agent.forget()
    print(f"Cleared {removed} stored message(s). Jarvis has no memory of prior conversations.")


def cmd_web(args: argparse.Namespace) -> None:  # noqa: ARG001
    """Serve the dashboard in the foreground."""
    from jarvis.web.server import run_web_server

    storage = Storage(CONFIG.db_path)
    run_web_server(CONFIG, storage)


def cmd_telegram_id(args: argparse.Namespace) -> None:  # noqa: ARG001
    """Print the chat id of whoever has messaged the bot, for TELEGRAM_CHAT_ID."""
    if not CONFIG.telegram_bot_token:
        print("Set TELEGRAM_BOT_TOKEN in .env first (get one from @BotFather).")
        return

    channel = TelegramChannel(CONFIG.telegram_bot_token, chat_id=None)
    print("Send your bot a message, then press Enter...")
    input()

    updates = channel.fetch_updates(offset=None, long_poll_seconds=0)
    seen = {}
    for update in updates:
        message = extract_message(update)
        if message:
            chat_id, text = message
            seen[chat_id] = text

    if not seen:
        print("No messages found. Message the bot directly, then run this again.")
        return

    print("\nFound these chats:")
    for chat_id, text in seen.items():
        print(f"  TELEGRAM_CHAT_ID={chat_id}   (last message: {text[:40]!r})")
    print("\nPut the right one in your .env file.")


def cmd_daemon(args: argparse.Namespace) -> None:  # noqa: ARG001
    """Headless monitor loop -- no stdin, for running under systemd."""
    storage = Storage(CONFIG.db_path)
    monitor = HealthMonitor(CONFIG, storage)
    monitor.start()

    # Reply-to-approve. With a combined channel we listen on every member, so a
    # reply works from whichever one actually reached you.
    log = logging.getLogger("jarvis")
    channel = build_channel(CONFIG)
    listeners = []
    started_any = False

    for member in iter_channels(channel):
        if isinstance(member, TelegramChannel) and member.configured:
            # Long polling: no public endpoint, no reverse proxy, no open port.
            # Replies are handled against the full channel so approvals can be
            # reported back the same way alerts go out.
            listener = TelegramListener(storage, member, ApprovalHandler(storage, channel))
            listener.start()
            listeners.append(listener)
            started_any = True
        elif isinstance(member, TwilioChannel) and member.configured:
            if CONFIG.sms_webhook_public_url or CONFIG.sms_allow_unsigned:
                from jarvis.sms_server import run_sms_server

                threading.Thread(
                    target=run_sms_server, args=(CONFIG, storage, channel), daemon=True
                ).start()
                started_any = True
            else:
                log.info(
                    "SMS webhook not started (set SMS_WEBHOOK_PUBLIC_URL to enable "
                    "reply-to-approve over SMS). Outbound texts and calls still work."
                )

    if not started_any:
        log.info("No inbound reply channel configured; alerts are outbound only.")

    if CONFIG.web_enabled:
        from jarvis.web.server import check_bind_safety, run_web_server

        try:
            check_bind_safety(CONFIG)
        except RuntimeError as exc:
            # Refuse the dashboard, but let the monitor keep running.
            log.error("Dashboard not started: %s", exc)
        else:
            threading.Thread(
                target=run_web_server, args=(CONFIG, storage), daemon=True
            ).start()

    stop = threading.Event()

    def handle_signal(signum, frame):  # noqa: ANN001, ARG001
        logging.getLogger("jarvis").info("Received signal %s, shutting down.", signum)
        stop.set()

    signal.signal(signal.SIGTERM, handle_signal)
    signal.signal(signal.SIGINT, handle_signal)

    try:
        stop.wait()
    finally:
        monitor.stop()
        for listener in listeners:
            listener.stop()


def cmd_monitor(args: argparse.Namespace) -> None:  # noqa: ARG001
    storage = Storage(CONFIG.db_path)
    monitor = HealthMonitor(CONFIG, storage)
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

    daemon_parser = subparsers.add_parser(
        "daemon", help="Run the monitor continuously with no interactive input (for systemd)."
    )
    daemon_parser.set_defaults(func=cmd_daemon)

    forget_parser = subparsers.add_parser(
        "forget", help="Erase stored conversation history."
    )
    forget_parser.set_defaults(func=cmd_forget)

    telegram_parser = subparsers.add_parser(
        "telegram-id", help="Find your Telegram chat id for TELEGRAM_CHAT_ID."
    )
    telegram_parser.set_defaults(func=cmd_telegram_id)

    web_parser = subparsers.add_parser("web", help="Serve the dashboard (also runs under `daemon`).")
    web_parser.set_defaults(func=cmd_web)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    sys.exit(main())
