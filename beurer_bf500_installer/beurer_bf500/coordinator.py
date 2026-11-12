"""Connects to the scale when it wakes up and hands the readings to sensors and files."""

from __future__ import annotations

import asyncio
from contextlib import AsyncExitStack
from dataclasses import dataclass
from datetime import datetime
import logging
from pathlib import Path
import time
from typing import Any

from bleak_retry_connector import BleakClientWithServiceCache, establish_connection

from homeassistant.components import bluetooth, persistent_notification
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.util import dt as dt_util

from .const import (
    CONF_DATA_DIR,
    CONF_PIN,
    CONF_SLOT,
    DATA_SUBDIR,
    DOMAIN,
    EVENT_MEASUREMENT,
    PAIRING_WAIT,
    REGISTER_WAIT,
    SHARE_DIR,
    SUBENTRY_PERSON,
    SYNC_COOLDOWN,
    signal_update,
)
from .pairing import PairingAgent, PairingUnavailable
from .session import NotPairedError, ScaleSession, SessionResult, SlotCredentials
from .store import MeasurementStore, PersonInfo, record_for

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class Person:
    key: str  # config subentry id: stable, never reused
    slot: int
    name: str
    pin: int


def default_data_dir(hass: HomeAssistant) -> str:
    if Path(SHARE_DIR).is_dir():
        return str(Path(SHARE_DIR) / DATA_SUBDIR)
    return hass.config.path(DATA_SUBDIR)


ISSUE_PAIRING = "pairing_failed"


def bluez_says_paired(device: Any) -> bool:
    """True when the local Bluetooth stack already holds a bond for this device."""
    details = getattr(device, "details", None)
    props = details.get("props") if isinstance(details, dict) else None
    return bool(props.get("Paired")) if isinstance(props, dict) else False


def scale_id_for(address: str) -> str:
    return address.replace(":", "").replace("-", "").lower()


class BF500Coordinator:
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.address: str = entry.data[CONF_ADDRESS]
        self.scale_id = scale_id_for(self.address)
        data_dir = entry.options.get(CONF_DATA_DIR) or default_data_dir(hass)
        self.store = MeasurementStore(Path(data_dir), self.scale_id)
        self._lock = asyncio.Lock()
        self._last_attempt = 0.0
        self.last_sync: datetime | None = None
        self.last_error: str | None = None
        self.battery: int | None = None
        self.latest: dict[str, dict[str, Any]] = {}

    # -- people -------------------------------------------------------------------------------

    @property
    def persons(self) -> list[Person]:
        out = []
        for key, sub in self.entry.subentries.items():
            if sub.subentry_type != SUBENTRY_PERSON:
                continue
            out.append(
                Person(key=key, slot=int(sub.data[CONF_SLOT]), name=sub.title, pin=int(sub.data[CONF_PIN]))
            )
        return sorted(out, key=lambda x: x.slot)

    def person_for_slot(self, slot: int) -> Person | None:
        return next((x for x in self.persons if x.slot == slot), None)

    # -- lifecycle ----------------------------------------------------------------------------

    async def async_setup(self) -> None:
        persons = self.persons

        def _prepare() -> dict[str, dict[str, Any]]:
            self.store.write_persons(
                self.entry.title, [PersonInfo(x.key, x.slot, x.name) for x in persons]
            )
            latest = {}
            for x in persons:
                rec = self.store.latest(x.key)
                if rec:
                    latest[x.key] = rec
            return latest

        self.latest = await self.hass.async_add_executor_job(_prepare)
        self.entry.async_on_unload(
            bluetooth.async_register_callback(
                self.hass,
                self._on_advertisement,
                bluetooth.BluetoothCallbackMatcher(address=self.address, connectable=True),
                bluetooth.BluetoothScanningMode.ACTIVE,
            )
        )

    @callback
    def _on_advertisement(
        self, service_info: bluetooth.BluetoothServiceInfoBleak, change: bluetooth.BluetoothChange
    ) -> None:
        if not self.persons or self._lock.locked():
            return
        now = time.monotonic()
        if now - self._last_attempt < SYNC_COOLDOWN:
            return
        self._last_attempt = now
        self.entry.async_create_background_task(
            self.hass, self.async_sync(), f"{DOMAIN} sync {self.address}"
        )

    # -- syncing ------------------------------------------------------------------------------

    async def _connect(self) -> Any:
        device = bluetooth.async_ble_device_from_address(self.hass, self.address, connectable=True)
        if device is None:
            raise ConnectionError("scale not in range of a connectable Bluetooth adapter")
        return await establish_connection(
            BleakClientWithServiceCache, device, self.entry.title, max_attempts=3
        )

    # -- pairing ------------------------------------------------------------------------------

    @property
    def _pairing_notification_id(self) -> str:
        return f"{DOMAIN}_pairing_{self.scale_id}"

    @callback
    def _show_pairing_code(self, code: str) -> None:
        persistent_notification.async_create(
            self.hass,
            f"Die Waage zeigt einen sechsstelligen Code. Ist es **{code}**, drücke jetzt die "
            "**SET-Taste an der Waage** (innerhalb von 30 Sekunden). Das ist nur einmal nötig.",
            title="Beurer BF 500 koppeln",
            notification_id=self._pairing_notification_id,
        )

    async def _open(self, stack: AsyncExitStack) -> tuple[Any, ScaleSession]:
        """Connect and make sure the scale lets us in; pair once if it does not.

        The scale refuses everything on a link that is not bonded. It asks for pairing itself
        right after connecting, so the pairing agent has to be in place before the connection.
        """
        device = bluetooth.async_ble_device_from_address(self.hass, self.address, connectable=True)
        if device is not None and not bluez_says_paired(device):
            try:
                await stack.enter_async_context(
                    PairingAgent(self.address, self._show_pairing_code)
                )
            except PairingUnavailable as err:
                # Not BlueZ (a Bluetooth proxy, a test): carry on, pair() below may still work.
                _LOGGER.debug("No pairing agent: %s", err)
        client = await self._connect()
        stack.push_async_callback(self._disconnect, client)
        session = ScaleSession(client, now=self._scale_clock)
        if await session.has_access():
            ir.async_delete_issue(self.hass, DOMAIN, ISSUE_PAIRING)
            return client, session
        _LOGGER.info(
            "%s is not paired yet. Pairing: press SET on the scale when it shows a code",
            self.address,
        )
        try:
            try:
                await asyncio.wait_for(client.pair(), PAIRING_WAIT)
            except Exception as err:  # noqa: BLE001 - "in progress" when the scale started it
                _LOGGER.debug("pair() did not finish: %r", err)
            await session.wait_for_access(PAIRING_WAIT)
        except NotPairedError:
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                ISSUE_PAIRING,
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key=ISSUE_PAIRING,
            )
            raise
        finally:
            persistent_notification.async_dismiss(self.hass, self._pairing_notification_id)
        ir.async_delete_issue(self.hass, DOMAIN, ISSUE_PAIRING)
        _LOGGER.info("%s is paired", self.address)
        return client, session

    @staticmethod
    async def _disconnect(client: Any) -> None:
        try:
            await client.disconnect()
        except Exception:  # noqa: BLE001
            pass

    @staticmethod
    def _scale_clock() -> datetime:
        # The scale keeps local time without a zone.
        return dt_util.now().replace(tzinfo=None)

    async def async_sync(self) -> None:
        async with self._lock:
            persons = self.persons
            if not persons:
                return
            async with AsyncExitStack() as stack:
                try:
                    _client, session = await self._open(stack)
                except NotPairedError as err:
                    self.last_error = f"pairing: {err}"
                    _LOGGER.warning("Pairing with the scale failed: %s", err)
                    self._notify()
                    return
                except Exception as err:  # noqa: BLE001
                    self.last_error = f"connect: {err}"
                    _LOGGER.debug("Could not connect to %s: %r", self.address, err)
                    self._notify()
                    return
                try:
                    result = await session.fetch(
                        [SlotCredentials(x.slot, x.pin) for x in persons]
                    )
                except Exception as err:  # noqa: BLE001
                    self.last_error = f"sync: {err}"
                    _LOGGER.warning("Reading the scale failed: %r", err)
                    self._notify()
                    return
            await self._handle(result, persons)

    async def _handle(self, result: SessionResult, persons: list[Person]) -> None:
        received = dt_util.now()
        tz = dt_util.get_default_time_zone()
        errors = []
        if result.battery is not None:
            self.battery = result.battery
        for person in persons:
            slot_result = result.slots.get(person.slot)
            if slot_result is None:
                continue
            issue_id = f"consent_{person.key}"
            if not slot_result.ok:
                errors.append(f"{person.name} (Platz {person.slot}): {slot_result.error}")
                ir.async_create_issue(
                    self.hass,
                    DOMAIN,
                    issue_id,
                    is_fixable=False,
                    severity=ir.IssueSeverity.WARNING,
                    translation_key="consent_failed",
                    translation_placeholders={
                        "name": person.name,
                        "slot": str(person.slot),
                        "error": slot_result.error or "",
                    },
                )
                continue
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)
            records = [
                record_for(self.scale_id, person.key, m, tz, received)
                for m in slot_result.measurements
            ]
            if not records:
                continue
            new = await self.hass.async_add_executor_job(self.store.append, person.key, records)
            for rec in new:
                current = self.latest.get(person.key)
                if current is None or rec["at"] >= current.get("at", 0):
                    self.latest[person.key] = rec
                self.hass.bus.async_fire(
                    EVENT_MEASUREMENT,
                    {
                        "person": person.name,
                        "person_key": person.key,
                        "slot": person.slot,
                        "weight_kg": rec["weightKg"],
                        "body_fat": rec.get("bodyFat"),
                        "measured_at": dt_util.utc_from_timestamp(rec["at"] / 1000).isoformat(),
                    },
                )
            if new:
                _LOGGER.info("%s: %d new weighing(s) from the scale", person.name, len(new))
        if result.dropped:
            _LOGGER.debug("%d reading(s) dropped: not for the slot consent was given for", result.dropped)
        self.last_sync = received
        self.last_error = "; ".join(errors) or None
        self._notify()

    @callback
    def _notify(self) -> None:
        async_dispatcher_send(self.hass, signal_update(self.entry.entry_id))

    # -- registering a new person on the scale ------------------------------------------------

    async def async_register_user(
        self, pin: int, birth: tuple[int, int, int], female: bool, height_cm: int
    ) -> int:
        """Wait for the scale to wake up, create a new slot on it, return the slot number."""
        async with self._lock:
            await bluetooth.async_process_advertisements(
                self.hass,
                lambda _info: True,
                {"address": self.address, "connectable": True},
                bluetooth.BluetoothScanningMode.ACTIVE,
                REGISTER_WAIT,
            )
            async with AsyncExitStack() as stack:
                _client, session = await self._open(stack)
                return await session.register_user(pin, birth, female, height_cm)
