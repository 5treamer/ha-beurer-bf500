"""Home Assistant side: config flow, people as subentries, a sync end to end."""

from datetime import datetime
import json
from pathlib import Path
import time
from unittest.mock import patch

from bleak.backends.device import BLEDevice
from habluetooth import BluetoothServiceInfoBleak
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.config_entries import SOURCE_BLUETOOTH, SOURCE_USER, ConfigSubentryData
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er, issue_registry as ir

from custom_components.beurer_bf500 import protocol as p
from custom_components.beurer_bf500.const import CONF_DATA_DIR, DOMAIN, SUBENTRY_PERSON

from .fake_client import FakeScale
from .helpers import body, weight

ADDRESS = "AA:BB:CC:DD:EE:FF"
W, B = p.CHAR_WEIGHT_MEASUREMENT, p.CHAR_BODY_COMPOSITION_MEASUREMENT


def service_info(name="BF500", uuids=None) -> BluetoothServiceInfoBleak:
    return BluetoothServiceInfoBleak(
        name=name, address=ADDRESS, rssi=-60, manufacturer_data={}, service_data={},
        service_uuids=uuids or [], source="local",
        device=BLEDevice(ADDRESS, name, None), advertisement=None, connectable=True,
        time=time.monotonic(), tx_power=None,
    )


@pytest.fixture(autouse=True)
def _bt(enable_bluetooth):
    yield


async def test_bluetooth_discovery_creates_entry(hass: HomeAssistant):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=service_info()
    )
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "bluetooth_confirm"
    with patch("custom_components.beurer_bf500.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {"address": ADDRESS}
    assert result["result"].unique_id == ADDRESS


async def test_discovery_of_other_device_is_ignored(hass: HomeAssistant):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=service_info(name="Toothbrush")
    )
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "not_supported"


async def test_user_flow_without_scale_aborts(hass: HomeAssistant):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "no_devices_found"


def _person(slot, name, pin, sid):
    return ConfigSubentryData(
        data={"slot": slot, "pin": pin}, subentry_type=SUBENTRY_PERSON, title=name,
        unique_id=f"slot_{slot}", subentry_id=sid,
    )


def _entry(tmp_path, persons=()):
    return MockConfigEntry(
        domain=DOMAIN, unique_id=ADDRESS, title="Beurer BF 500", data={"address": ADDRESS},
        options={CONF_DATA_DIR: str(tmp_path)}, subentries_data=list(persons),
    )


async def test_add_person_subentry(hass: HomeAssistant, tmp_path):
    entry = _entry(tmp_path, [_person(1, "Max", "1234", "MAX01")])
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, SUBENTRY_PERSON), context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.MENU
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"next_step_id": "existing"}
    )
    assert result["step_id"] == "existing"
    # slot 1 is taken by Max, so it is not even offered; the name is taken too
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"name": "max", "slot": "2", "pin": "12a4"}
    )
    assert result["errors"] == {"name": "name_taken", "pin": "invalid_pin"}
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"name": "Anna", "slot": "2", "pin": "0042"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    subs = {s.title: s for s in entry.subentries.values()}
    assert subs["Anna"].data == {"slot": 2, "pin": "0042"}
    # reload picked Anna up
    assert [x.name for x in entry.runtime_data.persons] == ["Max", "Anna"]


async def test_sync_end_to_end_keeps_people_apart(hass: HomeAssistant, tmp_path):
    entry = _entry(tmp_path, [_person(1, "Max", "1234", "MAX01"),
                              _person(2, "Anna", "0042", "ANNA0002"),
                              _person(3, "Guest", "9999", "GUEST0003")])
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    t1 = datetime(2026, 11, 10, 7, 0)
    scale = FakeScale({
        1: (1234, [(W, weight(82.0, t1, 1)), (B, body(18.0, t1, 1, water_kg=45.1))]),
        2: (42, [(W, weight(61.5, t1, 2))]),
        3: (1111, []),  # PIN in HA (9999) is wrong
    })

    async def _disconnect():
        return True
    scale.disconnect = _disconnect

    events = []
    hass.bus.async_listen("beurer_bf500_measurement", lambda e: events.append(e.data))
    coordinator = entry.runtime_data
    with (
        patch("custom_components.beurer_bf500.coordinator.bluetooth.async_ble_device_from_address",
              return_value=object()),
        patch("custom_components.beurer_bf500.coordinator.establish_connection",
              return_value=scale),
        patch("custom_components.beurer_bf500.session.IDLE_AFTER_CONSENT", 0.05),
    ):
        await coordinator.async_sync()
        await hass.async_block_till_done()

    reg = er.async_get(hass)
    def state(person_key, key):
        eid = reg.async_get_entity_id("sensor", DOMAIN, f"aabbccddeeff_{person_key}_{key}")
        return hass.states.get(eid).state

    assert float(state("MAX01", "weight")) == 82.0
    assert float(state("MAX01", "body_fat")) == 18.0
    assert float(state("ANNA0002", "weight")) == 61.5
    assert state("ANNA0002", "body_fat") == "unknown"
    assert state("GUEST0003", "weight") == "unknown"

    folder = tmp_path / "aabbccddeeff"
    max_rows = [json.loads(x) for x in (folder / "MAX01.jsonl").read_text().splitlines()]
    anna = [json.loads(x) for x in (folder / "ANNA0002.jsonl").read_text().splitlines()]
    assert [r["weightKg"] for r in max_rows] == [82.0] and max_rows[0]["waterPct"] == 55.0
    assert [r["weightKg"] for r in anna] == [61.5]
    assert not (folder / "GUEST0003.jsonl").exists()
    persons = json.loads((folder / "persons.json").read_text())
    assert [(x["slot"], x["name"]) for x in persons["persons"]] == [(1, "Max"), (2, "Anna"), (3, "Guest")]

    assert ir.async_get(hass).async_get_issue(DOMAIN, "consent_GUEST0003") is not None
    assert sorted(e["person"] for e in events) == ["Anna", "Max"]

    # A second sync where the scale re-sends the same weighing adds nothing.
    with (
        patch("custom_components.beurer_bf500.coordinator.bluetooth.async_ble_device_from_address",
              return_value=object()),
        patch("custom_components.beurer_bf500.coordinator.establish_connection",
              return_value=scale),
        patch("custom_components.beurer_bf500.session.IDLE_AFTER_CONSENT", 0.05),
    ):
        await coordinator.async_sync()
    assert len((folder / "MAX01.jsonl").read_text().splitlines()) == 1

    # The troubleshooting record: each sync from start to end, per slot, no names or PINs.
    events = coordinator.diag.recent()
    first = [e["ev"] for e in events if e["run"] == 1]
    assert first[0] == "sync_start" and first[-1] == "sync_end"
    assert {"bond_before", "agent", "connect", "access", "fetch", "slot", "stored"} <= set(first)
    slots = {e["slot"]: e for e in events if e["ev"] == "slot" and e["run"] == 1}
    assert slots[1]["ok"] and slots[1]["measurements"] == 1 and not slots[3]["ok"]
    diag_file = Path(hass.config.path("beurer_bf500")) / "diagnostics-aabbccddeeff.jsonl"
    text = diag_file.read_text()
    assert "sync_end" in text
    for secret in ("Max", "Anna", "1234", "0042", "9999", "82.0"):
        assert secret not in text

    from custom_components.beurer_bf500.diagnostics import async_get_config_entry_diagnostics
    dump = await async_get_config_entry_diagnostics(hass, entry)
    flat = json.dumps(dump, default=str)
    assert dump["entry"]["data"]["address"] == "**REDACTED**"
    assert dump["persons"][0]["slot"] == 1 and dump["recent_events"]
    for secret in ("AA:BB:CC:DD:EE:FF", "Max", "Anna", "1234", "0042"):
        assert secret not in flat

    # After a restart the sensors show the last stored values again.
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert float(state("MAX01", "weight")) == 82.0


async def test_register_new_slot_on_scale(hass: HomeAssistant, tmp_path):
    entry = _entry(tmp_path, [_person(1, "Max", "1234", "MAX01")])
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    calls = []
    async def fake_register(pin, birth, female, height):
        calls.append((pin, birth, female, height))
        return 4

    with patch.object(entry.runtime_data, "async_register_user", side_effect=fake_register):
        result = await hass.config_entries.subentries.async_init(
            (entry.entry_id, SUBENTRY_PERSON), context={"source": SOURCE_USER}
        )
        result = await hass.config_entries.subentries.async_configure(
            result["flow_id"], {"next_step_id": "register"}
        )
        result = await hass.config_entries.subentries.async_configure(
            result["flow_id"],
            {"name": "Lena", "pin": "5678", "birth_date": "1995-03-02", "gender": "female",
             "height": 168},
        )
        if result["type"] is FlowResultType.SHOW_PROGRESS:
            await hass.async_block_till_done()
            result = await hass.config_entries.subentries.async_configure(result["flow_id"])
    assert result["type"] is FlowResultType.CREATE_ENTRY, result
    assert calls == [(5678, (1995, 3, 2), True, 168)]
    lena = next(s for s in entry.subentries.values() if s.title == "Lena")
    assert lena.data == {"slot": 4, "pin": "5678"}


async def test_register_slot_conflict_is_refused(hass: HomeAssistant, tmp_path):
    entry = _entry(tmp_path, [_person(1, "Max", "1234", "MAX01")])
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    async def fake_register(*_):
        return 1  # the scale says "slot 1" although Max is on it in HA

    with patch.object(entry.runtime_data, "async_register_user", side_effect=fake_register):
        result = await hass.config_entries.subentries.async_init(
            (entry.entry_id, SUBENTRY_PERSON), context={"source": SOURCE_USER}
        )
        result = await hass.config_entries.subentries.async_configure(
            result["flow_id"], {"next_step_id": "register"}
        )
        result = await hass.config_entries.subentries.async_configure(
            result["flow_id"],
            {"name": "Lena", "pin": "5678", "birth_date": "1995-03-02", "gender": "female",
             "height": 168},
        )
        if result["type"] is FlowResultType.SHOW_PROGRESS:
            await hass.async_block_till_done()
            result = await hass.config_entries.subentries.async_configure(result["flow_id"])
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "slot_conflict"


async def test_reconfigure_keeps_slot(hass: HomeAssistant, tmp_path):
    entry = _entry(tmp_path, [_person(1, "Max", "1234", "MAX01")])
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    result = await entry.start_subentry_reconfigure_flow(hass, "MAX01")
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"name": "Lex", "pin": "4321"}
    )
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "reconfigure_successful"
    assert entry.subentries["MAX01"].data == {"slot": 1, "pin": "4321"}
    assert entry.subentries["MAX01"].title == "Lex"
