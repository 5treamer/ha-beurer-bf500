"""The troubleshooting record: bounded, survives restarts, never holds personal data."""

import json

from custom_components.beurer_bf500 import diag
from custom_components.beurer_bf500.diag import DiagLog


def test_events_leave_out_personal_fields_and_shorten_errors(tmp_path):
    log = DiagLog(tmp_path / "d.jsonl")
    log.start_run()
    rec = log.add("pairing", ok=False, pin=1234, code="123456", name="Alex", weight_kg=80.0,
                  seconds=1.23456, error=RuntimeError("x" * 1000), skipped=None)
    assert rec["ev"] == "pairing" and rec["run"] == 1 and rec["seconds"] == 1.23
    assert not {"pin", "code", "name", "weight_kg", "skipped"} & rec.keys()
    assert rec["error"].startswith("RuntimeError: x") and len(rec["error"]) == 300


def test_file_is_written_trimmed_and_read_back_after_a_restart(tmp_path, monkeypatch):
    monkeypatch.setattr(diag, "MAX_BYTES", 4000)
    monkeypatch.setattr(diag, "MAX_EVENTS", 50)
    path = tmp_path / "sub" / "d.jsonl"
    log = DiagLog(path)
    for i in range(200):
        log.start_run()
        log.add("sync_start", i=i)
        log.write(log.take_pending())
    assert path.stat().st_size <= 4000
    lines = [json.loads(x) for x in path.read_text().splitlines()]
    assert lines[-1]["i"] == 199 and len(lines) <= 50

    again = DiagLog(path)
    again.load()
    assert again.recent()[-1]["i"] == 199 and again.run == 200
    again.start_run()
    assert again.add("x")["run"] == 201


def test_no_file_without_a_path_and_a_broken_line_is_skipped(tmp_path):
    log = DiagLog(None)
    log.add("x")
    log.write(log.take_pending())
    path = tmp_path / "d.jsonl"
    path.write_text('{"ev":"a","run":3}\n{"ev":"b"\n')
    loaded = DiagLog(path)
    loaded.load()
    assert [e["ev"] for e in loaded.recent()] == ["a"] and loaded.run == 3
