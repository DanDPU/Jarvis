"""Central configuration, loaded from environment variables / .env."""
from __future__ import annotations

import os
from dataclasses import dataclass, field

from dotenv import load_dotenv

load_dotenv()


def _env(name: str, default: str | None = None) -> str | None:
    value = os.environ.get(name, default)
    return value if value != "" else default


@dataclass
class Config:
    # "claude" (default, pay-per-use API) or "ollama" (free, local, offline)
    llm_backend: str = field(default_factory=lambda: (_env("LLM_BACKEND", "claude") or "claude").lower())

    anthropic_api_key: str | None = field(default_factory=lambda: _env("ANTHROPIC_API_KEY"))
    claude_model: str = field(default_factory=lambda: _env("CLAUDE_MODEL", "claude-sonnet-4-5") or "claude-sonnet-4-5")

    ollama_host: str = field(default_factory=lambda: _env("OLLAMA_HOST", "http://localhost:11434") or "http://localhost:11434")
    ollama_model: str = field(default_factory=lambda: _env("OLLAMA_MODEL", "llama3.1") or "llama3.1")

    # How Jarvis reaches you: "telegram", "twilio", "none", or "auto" (use
    # whichever is configured, preferring Telegram since it needs no public URL).
    notify_channel: str = field(default_factory=lambda: (_env("NOTIFY_CHANNEL", "auto") or "auto").lower())

    telegram_bot_token: str | None = field(default_factory=lambda: _env("TELEGRAM_BOT_TOKEN"))
    telegram_chat_id: str | None = field(default_factory=lambda: _env("TELEGRAM_CHAT_ID"))

    twilio_account_sid: str | None = field(default_factory=lambda: _env("TWILIO_ACCOUNT_SID"))
    twilio_auth_token: str | None = field(default_factory=lambda: _env("TWILIO_AUTH_TOKEN"))
    twilio_from_number: str | None = field(default_factory=lambda: _env("TWILIO_FROM_NUMBER"))
    user_phone_number: str | None = field(default_factory=lambda: _env("USER_PHONE_NUMBER"))

    brave_search_api_key: str | None = field(default_factory=lambda: _env("BRAVE_SEARCH_API_KEY"))

    # Web dashboard. Bound to localhost by default: its Approve button executes
    # shell commands, so binding it anywhere else requires a token (enforced at
    # startup, not merely recommended).
    web_enabled: bool = field(
        default_factory=lambda: (_env("WEB_ENABLED", "true") or "true").lower() in ("1", "true", "yes")
    )
    web_host: str = field(default_factory=lambda: _env("WEB_HOST", "127.0.0.1") or "127.0.0.1")
    web_port: int = field(default_factory=lambda: int(_env("WEB_PORT", "8080") or "8080"))
    web_token: str | None = field(default_factory=lambda: _env("WEB_TOKEN"))

    # Inbound SMS webhook (reply-to-approve). The public URL is the exact URL
    # configured in the Twilio console (ending in /sms); it's what request
    # signatures are validated against. Without it the webhook rejects all
    # requests -- it fails closed rather than accepting unverified input.
    sms_webhook_host: str = field(default_factory=lambda: _env("SMS_WEBHOOK_HOST", "127.0.0.1") or "127.0.0.1")
    sms_webhook_port: int = field(default_factory=lambda: int(_env("SMS_WEBHOOK_PORT", "5005") or "5005"))
    sms_webhook_public_url: str | None = field(default_factory=lambda: _env("SMS_WEBHOOK_PUBLIC_URL"))
    # Dev-only escape hatch: accept requests without a valid Twilio signature.
    sms_allow_unsigned: bool = field(
        default_factory=lambda: (_env("SMS_ALLOW_UNSIGNED", "false") or "false").lower() in ("1", "true", "yes")
    )

    wake_word: str = field(default_factory=lambda: (_env("WAKE_WORD", "jarvis") or "jarvis").lower())
    vosk_model_path: str | None = field(default_factory=lambda: _env("VOSK_MODEL_PATH"))

    # "pyttsx3" (offline, free, robotic) or "elevenlabs" (paid, cinematic).
    tts_engine: str = field(default_factory=lambda: (_env("TTS_ENGINE", "pyttsx3") or "pyttsx3").lower())
    elevenlabs_api_key: str | None = field(default_factory=lambda: _env("ELEVENLABS_API_KEY"))
    elevenlabs_voice_id: str = field(default_factory=lambda: _env("ELEVENLABS_VOICE_ID", "") or "")

    db_path: str = field(default_factory=lambda: _env("JARVIS_DB_PATH", "jarvis.db") or "jarvis.db")

    # Who you are, what you do, how you want things done -- injected into every
    # prompt. Edits take effect on the next message, no restart needed.
    context_file: str = field(default_factory=lambda: _env("JARVIS_CONTEXT_FILE", "context.md") or "context.md")
    # Directory of markdown playbooks for specific repeatable jobs.
    skills_dir: str = field(default_factory=lambda: _env("JARVIS_SKILLS_DIR", "skills") or "skills")

    # Jarvis is meant to run for days at a time, so conversation history is capped
    # to keep context size (and API cost) bounded.
    max_history_messages: int = field(
        default_factory=lambda: int(_env("MAX_HISTORY_MESSAGES", "40") or "40")
    )
    # Hard stop on tool-use rounds within a single turn. Weaker local models can
    # get stuck calling tools forever; this bounds cost and CPU per request.
    max_tool_iterations: int = field(
        default_factory=lambda: int(_env("MAX_TOOL_ITERATIONS", "10") or "10")
    )

    monitor_interval_seconds: int = field(
        default_factory=lambda: int(_env("MONITOR_INTERVAL_SECONDS", "60") or "60")
    )
    monitor_disk_threshold_pct: int = field(
        default_factory=lambda: int(_env("MONITOR_DISK_THRESHOLD_PCT", "90") or "90")
    )
    monitor_memory_threshold_pct: int = field(
        default_factory=lambda: int(_env("MONITOR_MEMORY_THRESHOLD_PCT", "90") or "90")
    )
    monitor_services: list[str] = field(
        default_factory=lambda: [
            s.strip() for s in (_env("MONITOR_SERVICES", "") or "").split(",") if s.strip()
        ]
    )
    monitor_http_urls: list[str] = field(
        default_factory=lambda: [
            u.strip() for u in (_env("MONITOR_HTTP_URLS", "") or "").split(",") if u.strip()
        ]
    )
    monitor_log_files: list[str] = field(
        default_factory=lambda: [
            p.strip() for p in (_env("MONITOR_LOG_FILES", "") or "").split(",") if p.strip()
        ]
    )
    # Regexes marking a log line as an error. Empty -> logscan.DEFAULT_PATTERNS.
    monitor_log_patterns: list[str] = field(
        default_factory=lambda: [
            p.strip() for p in (_env("MONITOR_LOG_PATTERNS", "") or "").split("|||") if p.strip()
        ]
    )
    # New matching lines in one scan before it's worth an incident.
    monitor_log_threshold: int = field(
        default_factory=lambda: int(_env("MONITOR_LOG_THRESHOLD", "3") or "3")
    )

    def __post_init__(self) -> None:
        if self.llm_backend not in ("claude", "ollama"):
            raise RuntimeError(
                f"Invalid LLM_BACKEND '{self.llm_backend}'; expected 'claude' or 'ollama'."
            )

    def require_anthropic(self) -> str:
        if not self.anthropic_api_key:
            raise RuntimeError(
                "ANTHROPIC_API_KEY is not set. Add it to your .env file (see .env.example)."
            )
        return self.anthropic_api_key


CONFIG = Config()
