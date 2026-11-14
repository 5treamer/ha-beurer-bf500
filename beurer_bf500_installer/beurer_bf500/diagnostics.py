"""Settings → Devices & services → Beurer BF 500 → ⋮ → Download diagnostics.

Everything that helps to find a Bluetooth or pairing problem in one file: the integration's state,
what Bluetooth knows about the scale (adapter, signal, pairing stored or not) and the recent
connection record (diag.py). The scale's address and people's names are redacted; PINs, pairing
codes and body values are never part of it.
"""

from __future__ import annotations

from typing import Any

from homeassistant.components import bluetooth
from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant
from homeassistant.loader import async_get_integration

from .const import DOMAIN
from .coordinator import _bond_fields
from .pairing import bond_state

# "source" is the address of the Bluetooth adapter or proxy that heard the scale; the local adapter
# still shows by name ("adapter": "hci0") under "pairing" and in the events.
TO_REDACT = {"address", "name", "title", "pin", "unique_id", "source"}


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry) -> dict[str, Any]:
    coordinator = entry.runtime_data
    integration = await async_get_integration(hass, DOMAIN)
    info = bluetooth.async_last_service_info(hass, coordinator.address, connectable=True)
    return async_redact_data({
        "integration_version": str(integration.version),
        "entry": {"data": dict(entry.data), "options": dict(entry.options)},
        "persons": [
            {"slot": x.slot, "has_file": x.key in coordinator.latest,
             "last_measurement_ms": (coordinator.latest.get(x.key) or {}).get("at")}
            for x in coordinator.persons
        ],
        "state": {
            "last_sync": coordinator.last_sync.isoformat() if coordinator.last_sync else None,
            "last_error": coordinator.last_error,
            "battery": coordinator.battery,
            "data_dir": str(coordinator.store.dir.parent),
            "diagnostics_file": str(coordinator.diag.path),
        },
        "bluetooth": {
            "scanners": bluetooth.async_scanner_count(hass, connectable=False),
            "connectable_scanners": bluetooth.async_scanner_count(hass, connectable=True),
            "last_advertisement": None if info is None else {
                "rssi": info.rssi, "source": info.source, "connectable": info.connectable,
                "time": info.time,
            },
            "last_advertisement_seen_by_coordinator": coordinator.last_adv,
            "pairing": _bond_fields(await bond_state(coordinator.address)),
        },
        "recent_events": coordinator.diag.recent(),
    }, TO_REDACT)
