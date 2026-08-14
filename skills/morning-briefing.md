---
name: morning-briefing
description: Summarize overnight incidents, due reminders, and current system health
---

When the user asks for a morning briefing, a status update, or "what did I miss":

1. Call `list_incidents` to see anything the monitor opened.
2. Call `list_reminders` for what's outstanding.
3. Call `get_system_health` for the current picture.

Then give a short briefing in this shape:

- **Overnight:** anything that broke, and whether it recovered on its own. If an
  incident is still open with a proposed fix, say so and give its number so the
  user can approve it.
- **Today:** reminders that are due or overdue.
- **Systems:** one line. If everything is normal, say "all normal" rather than
  reciting numbers nobody asked for.

Keep it under 150 words. Lead with whatever actually needs a decision — if
nothing does, say that first and keep the rest brief.
