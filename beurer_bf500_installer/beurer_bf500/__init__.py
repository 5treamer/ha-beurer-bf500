"""Beurer BF 500 body-composition scale over Bluetooth, without the Beurer app."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .coordinator import BF500Coordinator

PLATFORMS: list[Platform] = [Platform.SENSOR]

type BF500ConfigEntry = ConfigEntry[BF500Coordinator]


async def async_setup_entry(hass: HomeAssistant, entry: BF500ConfigEntry) -> bool:
    coordinator = BF500Coordinator(hass, entry)
    await coordinator.async_setup()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    # Adding, changing or removing a person (a subentry) or the options: start over with the
    # new list, so the next sync consents exactly for the people configured now.
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


async def _async_reload(hass: HomeAssistant, entry: BF500ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: BF500ConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
