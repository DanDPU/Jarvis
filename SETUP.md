# Jarvis setup runbook

Work through these in order. Each stage ends with something you can verify, so
if a later stage misbehaves you know the earlier ones were fine.

Stages 1-2 need nothing but a machine. Stage 3 needs either a Telegram bot
(free, two minutes) or a Twilio account. Stage 5 needs a desktop with a
microphone.

---

## Stage 1 — Get it talking

```bash
git clone https://github.com/DanDPU/Jarvis.git
cd Jarvis
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Then pick a brain and put it in `.env`:

**Claude (better, paid):**
```
LLM_BACKEND=claude
ANTHROPIC_API_KEY=sk-ant-...
```

**Local (free, needs a decent machine):**
```
LLM_BACKEND=ollama
```
plus, in another terminal:
```bash
# install from https://ollama.com/download
ollama pull llama3.1
pip install -r requirements-local.txt
```

**Verify:**
```bash
python -m jarvis.cli chat
```
Type `hello`. You should get a reply. Try `remind me to test jarvis in 5 minutes`,
then `what are my reminders?` — that confirms tool calling works, which is the
part most likely to be shaky on a local model.

> If tool calls fail on Ollama, the model doesn't support them well. Try
> `OLLAMA_MODEL=qwen2.5` or switch to the Claude backend.

---

## Stage 1b — Tell it who you are (2 minutes, big payoff)

```bash
cp context.example.md context.md
```

Edit it: your name, timezone, what your server runs, what's fragile, what it should
never touch without asking. This goes into every prompt, so its diagnoses stop being
generic advice and start being about *your* machine.

**Verify:** run `python -m jarvis.cli chat` and ask "what do you know about my setup?"

> Edits apply on the next message — no restart, even on the running daemon.

---

## Stage 2 — Get it watching

Tell it what to care about in `.env`:

```
MONITOR_SERVICES=nginx,postgresql          # systemd units you actually run
MONITOR_HTTP_URLS=https://yoursite.com     # endpoints that should be up
MONITOR_LOG_FILES=/var/log/syslog          # logs to tail for errors
MONITOR_INTERVAL_SECONDS=60
```

**Verify:**
```bash
python -m jarvis.cli monitor
```
This runs one check and prints what it found. On a healthy box: "No issues found."

**Now force a real incident** so you can see the whole flow. Temporarily set:
```
MONITOR_DISK_THRESHOLD_PCT=1
```
and run `python -m jarvis.cli monitor` again. It should diagnose the "problem"
and print a proposed fix. **Set the threshold back to 90 when you're done.**

---

## Stage 3 — Get it reaching you (and taking orders)

Pick **one** of these. Telegram is free and much less setup; Twilio gives you
real phone calls at 3am.

### Option A — Telegram (recommended)

No public endpoint, no reverse proxy, no open ports — Jarvis polls outward.

1. In Telegram, message **@BotFather**, send `/newbot`, follow the prompts.
   Copy the token it gives you.
2. Put it in `.env`:
   ```
   NOTIFY_CHANNEL=telegram
   TELEGRAM_BOT_TOKEN=123456:ABC-your-token-here
   ```
3. **Send your new bot any message** (say "hi") — Telegram won't let a bot
   message you until you've talked to it first.
4. Find your chat id:
   ```bash
   python -m jarvis.cli telegram-id
   ```
   Paste the `TELEGRAM_CHAT_ID=...` it prints into `.env`.

**Verify:**
```bash
python -m jarvis.cli daemon
```
Message your bot `STATUS`. You should get a reply listing open incidents (or
"No open incidents. All quiet."). Then force an incident (threshold trick from
stage 2) and reply `YES 1` to watch it run the fix and report back.

### Option B — Twilio (real SMS and phone calls)

Do this **after** Option A is working, not instead of it. Telegram gets the whole loop
running for free in five minutes; Twilio's only real advantage is ringing your phone at
3am, and you can add it later without changing anything else.

Sign up at twilio.com and buy a phone number (a few dollars a month):

```
NOTIFY_CHANNEL=twilio
TWILIO_ACCOUNT_SID=AC...
TWILIO_AUTH_TOKEN=...
TWILIO_FROM_NUMBER=+1...     # the number you bought
USER_PHONE_NUMBER=+1...      # your cell
```

> On a Twilio trial account you must verify your own number first, and messages
> get a trial-account prefix.

For replies to work, the webhook must be reachable from the internet:

```bash
ngrok http 5005          # quick test
# or put nginx/Caddy in front of 127.0.0.1:5005 with HTTPS, permanently
```

Then set `SMS_WEBHOOK_PUBLIC_URL=https://your-url/sms` in `.env`, and in the
Twilio console: Phone Numbers → your number → Messaging → "A message comes in"
→ **Webhook**, **POST**, the same URL.

**Verify:** run `python -m jarvis.cli daemon` and text the number `STATUS`.
A 403 in the logs means the URL in `.env` doesn't exactly match what Twilio calls.

### Option C — both (recommended once you have both)

```
NOTIFY_CHANNEL=telegram+twilio
```

Routine alerts arrive free over Telegram; only urgent ones (a service down, an endpoint
failing) ring your phone. You can reply from either. This is the setup that actually
wakes you up without paying per message for everything else.

> Skipping `SMS_WEBHOOK_PUBLIC_URL` is fine here — outbound calls still work, you just
> reply over Telegram instead of by text.

---

## Stage 4 — Keep it running

```bash
sudo useradd --system --home /opt/jarvis jarvis
sudo cp -r . /opt/jarvis && sudo chown -R jarvis:jarvis /opt/jarvis
sudo cp deploy/jarvis.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now jarvis
journalctl -u jarvis -f
```

**Verify:** `systemctl status jarvis` shows active, and the log shows
"Health monitor started".

The dashboard comes up with it, on port 8080. From the server itself just open
<http://localhost:8080>. From your laptop, tunnel rather than exposing the port:

```bash
ssh -L 8080:localhost:8080 you@your-server
```

> It binds to localhost on purpose — its Approve button runs shell commands. If you
> genuinely need it on the network, set `WEB_TOKEN` (the server won't start bound
> elsewhere without one) and put HTTPS in front of it.

> The unit runs as an unprivileged `jarvis` user with a read-only view of the
> system. If a fix Jarvis proposes fails with a permissions error, widen
> `ReadWritePaths` in the unit — don't switch it to root.

---

## Stage 5 — Voice, on your desktop

Not on the server — this needs a mic and speakers, so run it where you sit.

```bash
pip install -r requirements-voice.txt
sudo apt install portaudio19-dev espeak     # Linux only
```

Download a model from https://alphacephei.com/vosk/models
(`vosk-model-small-en-us-0.15` is a good start), unzip it, and set:

```
VOSK_MODEL_PATH=/path/to/vosk-model-small-en-us-0.15
WAKE_WORD=jarvis
```

**For the movie voice** (optional, paid — ElevenLabs has a free tier): grab an API key
and pick a British voice from https://elevenlabs.io/app/voice-library, then:

```
TTS_ENGINE=elevenlabs
ELEVENLABS_API_KEY=...
ELEVENLABS_VOICE_ID=...
```

If the API is down or you run out of quota it falls back to the offline voice rather
than going silent.

**Verify:**
```bash
python -m jarvis.cli listen
```
Say "jarvis", wait for "Yes?", then ask it something.

---

## Where things live

- `.env` — all configuration and secrets. Never commit it.
- `jarvis.db` — reminders, incidents, conversation memory. Back this up if you
  care about it; `chmod 600` it, since conversation history is stored in plain text.
- `journalctl -u jarvis` — what the daemon is doing.

## Common problems

| Symptom | Likely cause |
|---|---|
| `ANTHROPIC_API_KEY is not set` | `.env` missing, or you're running from a different directory |
| Telegram messages never arrive | You haven't messaged the bot first — Telegram blocks bots from opening a conversation |
| `telegram-id` finds nothing | Message the bot directly (not in a group), then re-run |
| Telegram replies do nothing | `TELEGRAM_CHAT_ID` doesn't match the chat you're writing from |
| Texts never arrive (Twilio) | Trial account without your number verified, or `USER_PHONE_NUMBER` missing the `+1` |
| Webhook returns 403 | `SMS_WEBHOOK_PUBLIC_URL` doesn't exactly match the URL Twilio calls |
| Replies to texts do nothing | Texting from a number other than `USER_PHONE_NUMBER` |
| Tool calls ignored on Ollama | Model doesn't support tool calling — try `qwen2.5` or Claude |
| Alerted about ancient log errors | Shouldn't happen (it starts at end of file) — file it as a bug |
