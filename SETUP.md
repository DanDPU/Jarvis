# Jarvis setup runbook

Work through these in order. Each stage ends with something you can verify, so
if a later stage misbehaves you know the earlier ones were fine.

Stages 1–2 need nothing but a machine. Stage 3 needs a Twilio account, stage 4
needs the server reachable from the internet, stage 6 needs a desktop with a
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

## Stage 3 — Get it reaching you

Sign up at twilio.com and buy a phone number (a few dollars a month). From the
console, add to `.env`:

```
TWILIO_ACCOUNT_SID=AC...
TWILIO_AUTH_TOKEN=...
TWILIO_FROM_NUMBER=+1...     # the number you bought
USER_PHONE_NUMBER=+1...      # your cell
```

> On a Twilio trial account you must verify your own number before it will let
> Jarvis text you, and messages get a trial-account prefix.

**Verify:** force an incident again (threshold trick from stage 2). You should
get a text with an incident number and a proposed fix. Put the threshold back.

---

## Stage 4 — Let it take orders by text

This is what lets you reply `YES 3` instead of walking to a computer. The webhook
has to be reachable from the internet.

**Testing quickly (ngrok):**
```bash
ngrok http 5005
```
Copy the `https://` URL it prints.

**Permanently:** put nginx/Caddy in front of `127.0.0.1:5005` with HTTPS.

Either way, in `.env`:
```
SMS_WEBHOOK_PUBLIC_URL=https://your-url-here/sms
```

Then in the Twilio console: Phone Numbers → your number → Messaging →
"A message comes in" → **Webhook**, **POST**, paste the same URL ending in `/sms`.

**Verify:**
```bash
python -m jarvis.cli daemon
```
Text your Jarvis number: `STATUS`. You should get a reply listing open incidents
(or "No open incidents. All quiet."). If you get nothing, check the daemon's log
output — a 403 means the URL in `.env` doesn't exactly match the one Twilio is
calling.

---

## Stage 5 — Keep it running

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

> The unit runs as an unprivileged `jarvis` user with a read-only view of the
> system. If a fix Jarvis proposes fails with a permissions error, widen
> `ReadWritePaths` in the unit — don't switch it to root.

---

## Stage 6 — Voice, on your desktop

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
| Texts never arrive | Trial account without your number verified, or `USER_PHONE_NUMBER` missing the `+1` |
| Webhook returns 403 | `SMS_WEBHOOK_PUBLIC_URL` doesn't exactly match the URL Twilio calls |
| Replies to texts do nothing | Texting from a number other than `USER_PHONE_NUMBER` |
| Tool calls ignored on Ollama | Model doesn't support tool calling — try `qwen2.5` or Claude |
| Alerted about ancient log errors | Shouldn't happen (it starts at end of file) — file it as a bug |
