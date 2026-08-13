# Jarvis

A personal, autonomous assistant in the spirit of Tony Stark's AI, powered by
either the Claude API or a free local model via Ollama. Jarvis can:

- **Chat and take action** — reminders/tasks, web search, running commands on your machine.
- **Watch your systems** in the background, and when something looks wrong (disk filling
  up, a service down), it diagnoses the problem, proposes a fix, and **calls or texts you**
  about it (via Twilio) instead of silently fixing things on its own.
- **Take the fix, once you approve it** — go to your computer, say the wake word, and tell
  it to go ahead. It never runs a proposed fix without your explicit approval.
- **Listen for a wake word** ("Ok Jarvis") and talk to it, fully offline (Vosk + pyttsx3).

## How it fits together

```
jarvis/
  agent.py       # tool-use loop — the "brain", talks to whichever LLM backend is configured
  llm/           # swappable LLM backends: Claude API, or a local Ollama model
  channels/      # swappable notification channels: Telegram, Twilio
  approvals.py   # channel-neutral "YES 3" / "NO 3" / "STATUS" handling
  monitor.py     # background health checks -> diagnosis -> notify -> wait for approval
  logscan.py     # incremental log tailing for error patterns
  storage.py     # SQLite: reminders, incidents, conversation memory
  cli.py         # chat / listen / monitor / daemon / forget / telegram-id
  tools/         # reminders, system health + guarded shell exec, web search, notify, incidents
  voice/         # wake word, speech-to-text, text-to-speech (all offline)
```

**Notification channel:** `NOTIFY_CHANNEL=telegram` (free, two-way, and needs **no public
endpoint** — it long-polls outward, so no reverse proxy or open ports) or `twilio` (real SMS
and real phone calls, costs money, needs a public webhook).

You can also combine them — `NOTIFY_CHANNEL=telegram+twilio` — which is the setup worth
having if you want to be woken up: routine alerts arrive free over Telegram, and only an
outage rings your actual phone. Messages go out over the first channel listed, urgent
escalations route to whichever member can dial, and replies are accepted from either. If a
call fails, the alert escalates on the primary instead of being lost. `auto` combines them
automatically when both are configured.

Every channel shares one approval implementation, so they all enforce identical rules.

**LLM backend:** set `LLM_BACKEND=claude` (default, pay-per-use, most capable) or
`LLM_BACKEND=ollama` (free, fully local, no API key -- runs against a model served by
[Ollama](https://ollama.com) on your machine). Everything else — tools, the monitor, voice —
works the same either way. Not every Ollama model supports tool calling; models like
`llama3.1` and `qwen2.5` do.

**What it watches:** disk usage, memory usage, systemd services, HTTP endpoints, and log
files. Each problem has a stable key (`disk`, `service:nginx`, `http:<url>`, `log:<path>`)
that identifies it across checks — alerts fire once per problem, not once per check, even
though the description ("Disk usage is at 91.3%") changes every time. When a problem clears
on its own the incident auto-resolves, so a recurrence next month alerts you again instead
of being silently swallowed by a stale open incident.

**Memory:** chat and voice share one conversation that persists across restarts, so Jarvis
still knows what you told it last week. History is capped in context and pruned on disk.
`python -m jarvis.cli forget` erases it.

**Making it yours:** `context.md` (copy `context.example.md`) describes who you are, what
your machines run, and how you want things done — it goes into every prompt, and edits take
effect on the next message without a restart. That context is what turns generic advice
into advice about *your* server.

**Skills** are markdown playbooks in `skills/` for repeatable jobs. Only their names and
descriptions go into the prompt; Jarvis pulls the full text in with `load_skill` when a
request matches, so the prompt stays small no matter how many you write. Two ship as
examples — `morning-briefing` and `disk-cleanup`. Add one by dropping in a file:

```markdown
---
name: deploy-site
description: Ship the website
---
1. Run the tests.
2. ...
```

**Voice:** `TTS_ENGINE=pyttsx3` is offline, free, and robotic. `TTS_ENGINE=elevenlabs`
(with an API key and a voice id) is the cinematic one — pick a British voice and it sounds
like the films. If the API fails or a quota runs out it falls back to the offline engine
rather than going mute.

**Log watching:** set `MONITOR_LOG_FILES` and Jarvis tails them for error patterns, reading
only what's new since the last check (positions survive restarts, and rotation is detected).
It starts watching from the end of each file, so it won't alert you about last month's
errors on first run.

**Safety model:** the agent's shell tool always previews a command
(`confirmed=false`, dry run) before it can run it for real. During autonomous
monitoring, Jarvis only ever proposes a fix and stores it as an "incident" —
it texts/calls you with the diagnosis and plan, and only executes once you
approve that specific incident in conversation (e.g. "Ok Jarvis, go ahead
with the disk fix").

## Setup

> Deploying for the first time? **[SETUP.md](SETUP.md)** is a staged runbook with a
> verification step at each stage. The section below is the reference version.

1. **Install dependencies**

   ```bash
   python3 -m venv .venv && source .venv/bin/activate
   pip install -r requirements.txt
   # Only if you want the free local backend instead of the Claude API:
   pip install -r requirements-local.txt
   # Only if you want voice mode (wake word / speech):
   pip install -r requirements-voice.txt
   ```

   For the local backend, also [install Ollama](https://ollama.com/download) and pull a
   tool-calling capable model:

   ```bash
   ollama pull llama3.1
   ```

2. **Configure**

   ```bash
   cp .env.example .env
   ```

   Fill in `.env`:
   - `LLM_BACKEND` — `claude` (default) or `ollama`.
   - `ANTHROPIC_API_KEY` — required if `LLM_BACKEND=claude`. Get one at
     https://console.anthropic.com/. This is a paid, pay-as-you-go API (separate from a
     claude.ai subscription); typical light assistant use runs a few dollars a month.
   - `OLLAMA_HOST` / `OLLAMA_MODEL` — used if `LLM_BACKEND=ollama`. Defaults assume
     `ollama serve` running locally with `llama3.1` pulled.
   - `TWILIO_ACCOUNT_SID` / `TWILIO_AUTH_TOKEN` / `TWILIO_FROM_NUMBER` / `USER_PHONE_NUMBER` —
     optional, but needed for Jarvis to actually call/text you. Without these, notifications
     are just logged locally. Get a Twilio account + phone number at https://www.twilio.com/.
   - `BRAVE_SEARCH_API_KEY` — optional, enables the `web_search` tool. Get one at
     https://brave.com/search/api/.
   - `MONITOR_SERVICES` — comma-separated systemd services to watch (e.g. `nginx,postgresql`).
   - `MONITOR_HTTP_URLS` — comma-separated URLs to ping (e.g. `https://example.com/health`).
   - `MONITOR_LOG_FILES` / `MONITOR_LOG_PATTERNS` / `MONITOR_LOG_THRESHOLD` — log watching.
   - `MONITOR_DISK_THRESHOLD_PCT` / `MONITOR_MEMORY_THRESHOLD_PCT` /
     `MONITOR_INTERVAL_SECONDS` — tune the health checks.
   - For voice mode: `VOSK_MODEL_PATH` pointing at a downloaded model from
     https://alphacephei.com/vosk/models (e.g. `vosk-model-small-en-us-0.15`), and `WAKE_WORD`
     (defaults to `jarvis`).

3. **Run**

   ```bash
   # Text chat + background monitoring
   python -m jarvis.cli chat

   # Voice mode: say "jarvis" (or your configured wake word), then your request
   python -m jarvis.cli listen

   # One-off health check pass (useful for testing/cron)
   python -m jarvis.cli monitor

   # Headless monitor loop, no interactive input (what the systemd service runs)
   python -m jarvis.cli daemon
   ```

## The dashboard

`jarvis daemon` also serves a web UI at <http://localhost:8080> (or run it alone with
`python -m jarvis.cli web`). Four views:

- **Overview** — disk/memory with rolling trend sparklines, load, service chips, and what
  Jarvis is currently watching.
- **Incidents** — each one shows the exact command that would run, with **Run this fix** /
  **Dismiss**.
- **Console** — chat sharing the same conversation memory as the CLI and voice.
- **Activity** — recent incidents and how each one ended.

Updates are **pushed** over Server-Sent Events, so a problem the monitor finds appears
within a couple of seconds without a reload, announced by a toast — no polling lag, and no
full-page repaint, so cards animate in and out instead of snapping. If the stream can't be
established the page falls back to polling automatically. Keyboard: <kbd>1</kbd>–<kbd>4</kbd>
switch views, <kbd>/</kbd> jumps to the console.

**Security:** approving from the dashboard executes a shell command, so it binds to
`127.0.0.1` by default and **refuses to start** on any other interface unless `WEB_TOKEN`
is set — an exposed approve button is not something to leave to a configuration mistake.
To reach it from your laptop, an SSH tunnel is safer than opening a port:

```bash
ssh -L 8080:localhost:8080 you@your-server
```

## Approving fixes from your phone

When the monitor finds a problem, the message it sends includes an incident number and a
proposed fix:

> Jarvis: Service 'nginx' is not active (status: failed). (incident #3)
> Proposed fix: systemctl restart nginx
> Reply YES 3 to run it, NO 3 to dismiss, STATUS for all open incidents.

Reply **`YES 3`** and Jarvis runs that stored command and texts you the output — no need
to walk to a computer. **`NO 3`** dismisses it; **`STATUS`** lists everything open. The
reply can only ever trigger the exact command already stored on an open incident: there is
no way to run a new command by texting it.

**Telegram setup** (easiest — no public endpoint):

1. Message @BotFather, `/newbot`, copy the token into `TELEGRAM_BOT_TOKEN`.
2. Message your new bot once (Telegram blocks bots from opening a conversation).
3. `python -m jarvis.cli telegram-id` → paste the result into `TELEGRAM_CHAT_ID`.
4. `python -m jarvis.cli daemon` starts the listener automatically.

**Twilio setup** (real SMS/calls):

1. Make the webhook reachable from the internet — a reverse proxy (nginx/Caddy) in front
   of `127.0.0.1:5005` with HTTPS, or a tunnel like ngrok while testing.
2. Set `SMS_WEBHOOK_PUBLIC_URL` to the exact public URL ending in `/sms`.
3. In the Twilio console: Phone Numbers → your number → Messaging → "A message comes in"
   → Webhook, POST, that same URL.

Security posture, since a reply can trigger a shell command: Twilio requests must carry a
valid signature for that exact URL (no `SMS_WEBHOOK_PUBLIC_URL` set → all requests
rejected, failing closed), Telegram messages must come from the configured chat id, and in
both cases an unrecognized sender gets no response at all. `SMS_ALLOW_UNSIGNED=true`
disables signature checks for local testing only; never leave it on.

## Running it always-on (server)

For Jarvis to catch a 3am problem it has to be running at 3am. `deploy/jarvis.service`
is a systemd unit for the headless monitor:

```bash
sudo useradd --system --home /opt/jarvis jarvis     # unprivileged account to run as
sudo cp -r . /opt/jarvis && sudo chown -R jarvis:jarvis /opt/jarvis
sudo cp deploy/jarvis.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now jarvis
journalctl -u jarvis -f                              # watch it
```

The unit runs as a dedicated `jarvis` user with `NoNewPrivileges` and a read-only view of
the rest of the system. That's deliberate: Jarvis can execute shell commands you approve,
so it should hold the least privilege that still lets it do its job. If a fix genuinely
needs broader access, widen the unit's `ReadWritePaths` rather than running it as root.

Voice mode (`listen`) is a separate, interactive thing — run it on your desktop, not as
this service.

## Example: the autonomous flow you described

1. `jarvis chat` (or `listen`) is running in the background on your server/machine.
2. The monitor notices disk usage crossed the configured threshold.
3. Jarvis diagnoses it, drafts a minimal fix command, and texts (or calls, if urgent) you:
   *"Disk is at 94% on your server. Looks like log rotation isn't running — I'd like to
   run `journalctl --vacuum-size=500M` to clear old logs. Say the word and I'll do it."*
4. You go to your computer, say **"Ok Jarvis"**, then **"go ahead with the disk fix"**.
5. Jarvis looks up the open incident, runs the approved command, and reports back.

## Development

```bash
pip install -r requirements-dev.txt
pytest
```

Tests cover storage, tools, and the agent's tool-use loop (via a fake LLM backend — no API
key, Ollama install, or network access needed). Voice components aren't unit tested since
they need real audio hardware; test them by running `jarvis listen` locally.

## Notes / limitations

- Voice mode needs a microphone and speakers — it won't do anything in a headless/cloud
  environment. Run it on the machine you're actually sitting at.
- The shell-command tool runs with whatever permissions the Jarvis process has. Run it as a
  low-privilege user, and review what it proposes before approving — the confirm-before-run
  design is a safety net, not a substitute for reading what it's about to do.
- `MONITOR_SERVICES` checks use `systemctl is-active`, so it currently targets Linux hosts
  running systemd.
- **Log content is untrusted input.** Anyone who can cause a logged error (including via a
  public web request) can write text into a watched log, and that text reaches the model
  when it diagnoses the problem. Samples are stripped of control characters and fenced as
  explicitly untrusted data in the prompt, and the real backstop is unchanged: a proposed
  fix only ever runs after you approve it. Still — read fixes proposed from log-derived
  incidents before replying YES, and prefer watching logs only you can write to.
- Conversation history is stored unencrypted in the SQLite database, so anything you tell
  Jarvis lives on disk until you run `jarvis forget`. Keep the database file readable only
  by the account Jarvis runs as.
