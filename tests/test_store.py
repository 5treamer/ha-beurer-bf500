from datetime import datetime, timezone
import json
from zoneinfo import ZoneInfo

import pytest

from custom_components.beurer_bf500 import protocol as p
from custom_components.beurer_bf500.store import MeasurementStore, PersonInfo, record_for

TZ = ZoneInfo("Europe/Berlin")
RECV = datetime(2026, 11, 10, 7, 30, tzinfo=timezone.utc)


def m(slot, kg, ts=datetime(2026, 11, 10, 7, 12), fat=None):
    b = p.BodyCompositionReading(fat) if fat is not None else None
    return p.Measurement(slot=slot, weight_kg=kg, timestamp=ts, body=b)


def test_record_fields_and_local_time():
    rec = record_for("aabbcc", "PERSONA", m(1, 82.345, fat=18.2), TZ, RECV)
    assert rec["person"] == "PERSONA" and rec["slot"] == 1
    assert rec["weightKg"] == 82.34 or rec["weightKg"] == 82.35
    assert rec["bodyFat"] == 18.2
    # 07:12 Berlin (CET, UTC+1) = 06:12 UTC
    assert rec["at"] == int(datetime(2026, 11, 10, 6, 12, tzinfo=timezone.utc).timestamp() * 1000)
    assert rec["timeSource"] == "scale"
    assert "waterPct" not in rec  # absent rather than null


def test_record_without_scale_time_uses_received():
    rec = record_for("aabbcc", "P", m(1, 70.0, ts=None), TZ, RECV)
    assert rec["at"] == int(RECV.timestamp() * 1000) and rec["timeSource"] == "received"


def test_append_dedupes_and_separates_people(tmp_path):
    store = MeasurementStore(tmp_path, "aabbcc")
    a = record_for("aabbcc", "ALICE", m(1, 60.0), TZ, RECV)
    b = record_for("aabbcc", "BOB", m(2, 90.0), TZ, RECV)
    assert store.append("ALICE", [a]) == [a]
    assert store.append("ALICE", [a]) == []          # the scale re-sent a stored weighing
    assert MeasurementStore(tmp_path, "aabbcc").append("ALICE", [a]) == []  # also after restart
    store.append("BOB", [b])
    alice = (tmp_path / "aabbcc" / "ALICE.jsonl").read_text().splitlines()
    bob = (tmp_path / "aabbcc" / "BOB.jsonl").read_text().splitlines()
    assert len(alice) == 1 and json.loads(alice[0])["weightKg"] == 60.0
    assert len(bob) == 1 and json.loads(bob[0])["weightKg"] == 90.0
    assert store.latest("BOB")["weightKg"] == 90.0


def test_refuses_record_of_another_person(tmp_path):
    store = MeasurementStore(tmp_path, "aabbcc")
    b = record_for("aabbcc", "BOB", m(2, 90.0), TZ, RECV)
    with pytest.raises(ValueError):
        store.append("ALICE", [b])


def test_rejects_path_tricks(tmp_path):
    with pytest.raises(ValueError):
        MeasurementStore(tmp_path, "../etc")
    with pytest.raises(ValueError):
        MeasurementStore(tmp_path, "aabbcc").latest("../../x")


def test_truncated_line_is_skipped(tmp_path):
    store = MeasurementStore(tmp_path, "aabbcc")
    a = record_for("aabbcc", "ALICE", m(1, 60.0), TZ, RECV)
    store.append("ALICE", [a])
    with open(tmp_path / "aabbcc" / "ALICE.jsonl", "a") as fh:
        fh.write('{"v":1,"id":"x","per')
    assert store.latest("ALICE")["id"] == a["id"]


def test_persons_file(tmp_path):
    store = MeasurementStore(tmp_path, "aabbcc")
    store.write_persons("Beurer BF 500", [PersonInfo("K2", 2, "Bob"), PersonInfo("K1", 1, "Alice")])
    doc = json.loads((tmp_path / "aabbcc" / "persons.json").read_text())
    assert doc["format"] == 1 and doc["scale"] == "aabbcc"
    assert [(x["slot"], x["name"], x["file"]) for x in doc["persons"]] == [
        (1, "Alice", "K1.jsonl"), (2, "Bob", "K2.jsonl")]
