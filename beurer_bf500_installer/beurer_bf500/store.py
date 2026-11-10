"""Measurement files, one per person — the hand-off point for OpenGymNutri and backups.

    <base>/<scale_id>/persons.json     who is who: person key, scale slot, display name
    <base>/<scale_id>/<person_key>.jsonl   one JSON object per weighing, append-only

A person key is the id Home Assistant gave the person when it was added (a config subentry
id). It never changes and is never reused: if a slot is handed to someone else, that someone
gets a new key and a new file, so two people's weighings can never end up in one file — even
when they used the same slot on the scale one after the other.

The format is documented in docs/DATA_FORMAT.md. Blocking file I/O: call from an executor.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, tzinfo
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import time
from typing import Any

from .protocol import Measurement

FORMAT_VERSION = 1
_KEY_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


@dataclass(frozen=True)
class PersonInfo:
    key: str
    slot: int
    name: str


def _ms(dt: datetime) -> int:
    return int(dt.timestamp() * 1000)


def record_for(
    scale_id: str,
    person_key: str,
    m: Measurement,
    tz: tzinfo,
    received: datetime,
) -> dict[str, Any]:
    """The stored form of one measurement. Field names match OpenGymNutri's `Weighing`."""
    if m.timestamp is not None:
        at = _ms(m.timestamp.replace(tzinfo=tz))
        source = "scale"
    else:
        at = _ms(received)
        source = "received"
    ident = hashlib.sha256(
        f"{scale_id}|{person_key}|{at}|{m.weight_kg:.3f}".encode()
    ).hexdigest()[:20]
    rec: dict[str, Any] = {
        "v": FORMAT_VERSION,
        "id": ident,
        "person": person_key,
        "slot": m.slot,
        "at": at,
        "timeSource": source,
        "receivedAt": _ms(received),
        "weightKg": round(m.weight_kg, 2),
    }
    body = m.body
    optional = {
        "bodyFat": m.body_fat_pct,
        "waterPct": m.water_pct,
        "musclePct": m.muscle_pct,
        "muscleKg": body.muscle_kg if body else None,
        "fatFreeKg": body.fat_free_kg if body else None,
        "softLeanKg": body.soft_lean_kg if body else None,
        "waterKg": body.water_kg if body else None,
        "bmrKcal": body.bmr_kcal if body else None,
        "impedanceOhm": body.impedance_ohm if body else None,
        "bmi": m.bmi,
        "heightM": m.height_m,
    }
    rec.update({k: v for k, v in optional.items() if v is not None})
    return rec


class MeasurementStore:
    def __init__(self, base: Path, scale_id: str) -> None:
        if not _KEY_RE.match(scale_id):
            raise ValueError("bad scale id")
        self.dir = Path(base) / scale_id
        self.scale_id = scale_id
        self._seen: dict[str, set[str]] = {}

    def _file(self, person_key: str) -> Path:
        if not _KEY_RE.match(person_key):
            raise ValueError("bad person key")
        return self.dir / f"{person_key}.jsonl"

    def _read(self, person_key: str) -> list[dict[str, Any]]:
        path = self._file(person_key)
        if not path.exists():
            return []
        out = []
        with path.open(encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue  # a line cut short by a power cut; the rest stays readable
                if isinstance(rec, dict) and rec.get("person") == person_key:
                    out.append(rec)
        return out

    def _seen_ids(self, person_key: str) -> set[str]:
        if person_key not in self._seen:
            self._seen[person_key] = {r["id"] for r in self._read(person_key) if "id" in r}
        return self._seen[person_key]

    def append(self, person_key: str, records: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Append the records this person's file does not have yet; returns those."""
        self.dir.mkdir(parents=True, exist_ok=True)
        seen = self._seen_ids(person_key)
        new = []
        for rec in records:
            if rec.get("person") != person_key:
                raise ValueError("record belongs to another person")
            if rec["id"] in seen:
                continue
            seen.add(rec["id"])
            new.append(rec)
        if new:
            path = self._file(person_key)
            with path.open("a", encoding="utf-8") as fh:
                for rec in sorted(new, key=lambda r: r["at"]):
                    fh.write(json.dumps(rec, separators=(",", ":"), ensure_ascii=False) + "\n")
                fh.flush()
                os.fsync(fh.fileno())
        return new

    def latest(self, person_key: str) -> dict[str, Any] | None:
        recs = self._read(person_key)
        return max(recs, key=lambda r: r.get("at", 0)) if recs else None

    def write_persons(self, scale_name: str, persons: list[PersonInfo]) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        doc = {
            "format": FORMAT_VERSION,
            "scale": self.scale_id,
            "scaleName": scale_name,
            "updated": int(time.time() * 1000),
            "persons": [
                {"key": x.key, "slot": x.slot, "name": x.name, "file": f"{x.key}.jsonl"}
                for x in sorted(persons, key=lambda x: x.slot)
            ],
        }
        fd, tmp = tempfile.mkstemp(dir=self.dir, prefix=".persons-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(doc, fh, ensure_ascii=False, indent=2)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.dir / "persons.json")
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
