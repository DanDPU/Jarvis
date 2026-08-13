---
name: disk-cleanup
description: Investigate a full disk and propose the safest thing to delete first
---

When disk usage is high, resist proposing a fix before you know what's actually
using the space.

1. Find the biggest consumers, largest first:
   - `du -xh --max-depth=2 / | sort -rh | head -20`
   - Check the usual offenders directly: `/var/log`, `/tmp`, `/var/cache`,
     Docker (`docker system df`), old kernels, package caches.

2. Propose **one** command, preferring in this order:
   - Rotate or vacuum logs (`journalctl --vacuum-size=500M`) — reversible in
     effect, loses only old history.
   - Clear package/build caches (`apt-get clean`, `docker system prune`) —
     costs only re-download time.
   - Delete specific large files you have actually identified, by full path.

3. Never propose a recursive delete of a directory the user hasn't seen you
   name, and never use a wildcard where an explicit path would do. Show the
   command with `confirmed=false` and let the user decide.

If the biggest consumer is application data rather than logs or cache, say so
and recommend the user look at it themselves — that's not a safe automatic fix.
