"""A small, bounded record of what happened on each connection, for troubleshooting.

Bluetooth problems with the scale (pairing asked for again, connections dropped, weighings
missing) are hard to see after the fact: the HA log is rotated, and debug logging is usually off
when it happens. So every sync writes a few short events — when it started, what Bluetooth knew
about the pairing, how long connecting took, how access and pairing went, what each slot
returned — into:

  * memory: the last MAX_EVENTS events (shown in "Download diagnostics"), and
  * a file: <config>/beurer_bf500/diagnostics-<scale_id>.jsonl, one JSON object per line,
    kept below MAX_BYTES by dropping the oldest lines. It survives restarts and is in backups.

Never recorded: PINs, pairing codes, names, weights or other body values. Slots are recorded by
number; measurements only as counts and time stamps.
"""

from __future__ import annotations

from collections import deque
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import tempfile
from typing import Any

_LOGGER = logging.getLogger(__name__)

MAX_EVENTS = 300            # in memory and what is kept when the file is trimmed
MAX_BYTES = 256 * 1024      # the file never grows past this
_FORBIDDEN = {"pin", "code", "name", "weight_kg", "weightKg"}


def _clean(fields: dict[str, Any]) -> dict[str, Any]:
    out = {}
    for k, v in fields.items():
        if k in _FORBIDDEN or v is None:
            continue
        if isinstance(v, float):
            v = round(v, 2)
        elif isinstance(v, BaseException):
            v = f"{type(v).__name__}: {v}"[:300]
        elif isinstance(v, str):
            v = v[:300]
        out[k] = v
    return out


class DiagLog:
    def __init__(self, path: Path | None) -> None:
        self.path = path
        self.events: deque[dict[str, Any]] = deque(maxlen=MAX_EVENTS)
        self.run = 0
        self._pending: list[str] = []

    # -- in the event loop ----------------------------------------------------------------------

    def start_run(self) -> int:
        self.run += 1
        return self.run

    def add(self, event: str, **fields: Any) -> dict[str, Any]:
        """Record one event (cheap, no I/O). `flush` writes what was added to the file."""
        rec = {
            "t": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "run": self.run,
            "ev": event,
            **_clean(fields),
        }
        self.events.append(rec)
        self._pending.append(json.dumps(rec, separators=(",", ":"), ensure_ascii=False))
        _LOGGER.debug("diag %s", rec)
        return rec

    def take_pending(self) -> list[str]:
        lines, self._pending = self._pending, []
        return lines

    def recent(self, limit: int = MAX_EVENTS) -> list[dict[str, Any]]:
        return list(self.events)[-limit:]

    # -- blocking file I/O: call from an executor -------------------------------------------------

    def load(self) -> None:
        """Read the tail of the file back into memory (after a restart) and continue its run count."""
        if self.path is None or not self.path.exists():
            return
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines()[-MAX_EVENTS:]
        except OSError as err:
            _LOGGER.debug("Could not read %s: %s", self.path, err)
            return
        for line in lines:
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(rec, dict):
                self.events.append(rec)
                self.run = max(self.run, int(rec.get("run", 0) or 0))

    def write(self, lines: list[str]) -> None:
        if self.path is None or not lines:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write("".join(x + "\n" for x in lines))
            if self.path.stat().st_size > MAX_BYTES:
                self._trim()
        except OSError as err:
            _LOGGER.debug("Could not write %s: %s", self.path, err)

    def _trim(self) -> None:
        assert self.path is not None
        keep = self.path.read_text(encoding="utf-8").splitlines()[-MAX_EVENTS:]
        while keep and sum(len(x) + 1 for x in keep) > MAX_BYTES // 2:
            keep.pop(0)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".diag-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write("".join(x + "\n" for x in keep))
            os.replace(tmp, self.path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
