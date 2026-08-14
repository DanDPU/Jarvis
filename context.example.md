# Who I am

Name: (your name)
Location / timezone: (so "tomorrow morning" and reminder times mean something)
Role: (what you do for work)

# My setup

Describe the machines Jarvis looks after, so its diagnoses aren't generic:

- Server: (hostname, OS, what it runs, where it's hosted)
- Services that matter: (nginx, postgres, a game server, whatever)
- Anything fragile: ("the backup disk fills up every few weeks", "postgres OOMs
  under load") — known quirks make its guesses far better

# How I want things done

- Tone: (brief and factual? more conversational?)
- Wake me for: (which problems are worth an urgent alert at 3am, and which can wait)
- Never do: (things it should always ask about, or never touch at all —
  e.g. "never restart the database without asking", "never touch /srv/media")
- Preferences: (metric vs imperial, 24h clock, how you like summaries formatted)

# Projects and context

Anything you'd otherwise re-explain every conversation: current projects,
recurring tasks, people it should know about, running jokes.

---

Delete these headings and write it however you like — it's free-form text that
gets handed to Jarvis with every message. Copy this to `context.md` (the default
`JARVIS_CONTEXT_FILE`) and make it yours.

Keep it under a few thousand words. It's sent on every request, so length costs
tokens on every message; be specific rather than exhaustive.
