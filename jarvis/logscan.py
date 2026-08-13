"""Incremental log scanning for error patterns.

Only lines written since the previous check are examined. Read positions live
in the database rather than memory, so a restart doesn't re-report errors the
user has already seen, and rotation (inode change, or the file shrinking) is
detected and restarts the read from the top of the new file.

Log content is untrusted: anyone able to trigger a logged error can put text
into these files. Samples are sanitized here and fenced as data in the
diagnosis prompt -- see monitor._handle_problem.
"""
from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass, field

from jarvis.storage import Storage

logger = logging.getLogger("jarvis.logscan")

DEFAULT_PATTERNS = [r"\bERROR\b", r"\bCRITICAL\b", r"\bFATAL\b", r"\bPANIC\b", r"Traceback"]

# Guards against a runaway log flooding memory or the LLM prompt.
MAX_BYTES_PER_SCAN = 2_000_000
MAX_SAMPLES = 5
MAX_SAMPLE_CHARS = 200


@dataclass
class LogFindings:
    path: str
    match_count: int
    samples: list[str] = field(default_factory=list)


def sanitize(line: str) -> str:
    """Strip control characters and clamp length before a log line is shown to
    the user or handed to the model."""
    cleaned = "".join(ch for ch in line if ch == "\t" or ch.isprintable())
    cleaned = cleaned.strip()
    if len(cleaned) > MAX_SAMPLE_CHARS:
        cleaned = cleaned[:MAX_SAMPLE_CHARS] + "..."
    return cleaned


class LogScanner:
    def __init__(self, storage: Storage, patterns: list[str] | None = None):
        self.storage = storage
        raw = patterns if patterns else DEFAULT_PATTERNS
        self.patterns = [re.compile(p, re.IGNORECASE) for p in raw]

    def scan(self, path: str) -> LogFindings | None:
        """Scan new content in `path`. Returns None if unreadable or nothing new."""
        try:
            stat = os.stat(path)
        except OSError as exc:
            logger.warning("Cannot stat log file %s: %s", path, exc)
            return None

        offset, known_inode = self.storage.get_log_state(path)
        inode = getattr(stat, "st_ino", None)

        # Rotated or truncated: the old offset points into a different file.
        if (known_inode is not None and inode != known_inode) or stat.st_size < offset:
            logger.info("Log %s appears rotated; reading from the start.", path)
            offset = 0

        if stat.st_size == offset:
            self.storage.set_log_state(path, offset, inode)
            return None

        # A first sight of a large existing log shouldn't dump its whole history.
        if stat.st_size - offset > MAX_BYTES_PER_SCAN:
            offset = stat.st_size - MAX_BYTES_PER_SCAN

        try:
            with open(path, "r", encoding="utf-8", errors="replace") as handle:
                handle.seek(offset)
                chunk = handle.read(MAX_BYTES_PER_SCAN)
                new_offset = handle.tell()
        except OSError as exc:
            logger.warning("Cannot read log file %s: %s", path, exc)
            return None

        self.storage.set_log_state(path, new_offset, inode)

        matches = [line for line in chunk.splitlines() if self._matches(line)]
        if not matches:
            return None

        return LogFindings(
            path=path,
            match_count=len(matches),
            samples=[sanitize(line) for line in matches[:MAX_SAMPLES]],
        )

    def prime(self, path: str) -> None:
        """Record the current end of the file without reporting anything.

        Called on first run so Jarvis doesn't alert on errors that predate it.
        """
        try:
            stat = os.stat(path)
        except OSError:
            return
        self.storage.set_log_state(path, stat.st_size, getattr(stat, "st_ino", None))

    def _matches(self, line: str) -> bool:
        return any(pattern.search(line) for pattern in self.patterns)
