"""One connection to the scale: consent per configured user, collect that user's readings.

Works against anything that looks like a connected `bleak.BleakClient` (start_notify,
stop_notify, write_gatt_char, read_gatt_char, services). No Home Assistant imports, so the
whole sequence can be tested with a fake client.

Rules that keep people's data apart:
  * A reading is only kept while consent for exactly one slot is active.
  * If a reading names a user, that user has to be the slot consent was given for; a reading
    for another slot or for the scale's guest/unknown user is dropped, never re-assigned.
  * A failed consent (wrong PIN, empty slot) keeps nothing for that slot.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime
import logging
import struct
from typing import Any

from . import protocol as p

_LOGGER = logging.getLogger(__name__)

UCP_TIMEOUT = 10.0
IDLE_AFTER_CONSENT = 4.0  # seconds without a new indication = the slot has sent everything
MAX_PER_SLOT = 45.0


@dataclass(frozen=True)
class SlotCredentials:
    slot: int
    pin: int


@dataclass
class SlotResult:
    slot: int
    ok: bool
    error: str | None = None
    measurements: list[p.Measurement] = field(default_factory=list)


@dataclass
class SessionResult:
    slots: dict[int, SlotResult] = field(default_factory=dict)
    battery: int | None = None
    dropped: int = 0


def merge_readings(
    slot: int,
    weights: list[p.WeightReading],
    bodies: list[p.BodyCompositionReading],
) -> list[p.Measurement]:
    """Pair weight and body-composition readings of one slot into measurements.

    Same timestamp pairs them; without timestamps they pair in the order they arrived. A body
    reading that found no weight but carries a weight itself becomes its own measurement.
    """
    out: list[p.Measurement] = []
    free = list(bodies)
    for w in weights:
        match = None
        if w.timestamp is not None:
            match = next((b for b in free if b.timestamp == w.timestamp), None)
        else:
            match = next((b for b in free if b.timestamp is None), None)
        if match is not None:
            free.remove(match)
        out.append(
            p.Measurement(
                slot=slot,
                weight_kg=w.weight_kg,
                timestamp=w.timestamp,
                bmi=w.bmi,
                height_m=w.height_m or (match.height_m if match else None),
                body=match,
            )
        )
    for b in free:
        if b.weight_kg:
            out.append(
                p.Measurement(
                    slot=slot,
                    weight_kg=b.weight_kg,
                    timestamp=b.timestamp,
                    height_m=b.height_m,
                    body=b,
                )
            )
    return out


class ScaleSession:
    """Drives one connected client. Create one per connection."""

    def __init__(self, client: Any, now: Callable[[], datetime] = datetime.now) -> None:
        self._client = client
        self._now = now
        self._ucp: asyncio.Queue[p.UcpResponse] = asyncio.Queue()
        self._activity = asyncio.Event()
        self._active_slot: int | None = None
        self._weights: list[p.WeightReading] = []
        self._bodies: list[p.BodyCompositionReading] = []
        self._dropped = 0
        self._has_body = False

    # -- notification handlers ----------------------------------------------------------------

    def _accepts(self, user_id: int | None) -> bool:
        if self._active_slot is None:
            return False
        if user_id is None:
            return True
        return user_id == self._active_slot

    def _on_ucp(self, _sender: Any, data: bytearray) -> None:
        try:
            self._ucp.put_nowait(p.parse_ucp_response(bytes(data)))
        except p.ProtocolError as err:
            _LOGGER.debug("Ignoring control point data: %s", err)

    def _on_weight(self, _sender: Any, data: bytearray) -> None:
        self._activity.set()
        try:
            reading = p.parse_weight_measurement(bytes(data))
        except p.ProtocolError as err:
            _LOGGER.warning("Unreadable weight measurement: %s", err)
            return
        if reading is None:
            return
        if not self._accepts(reading.user_id):
            self._dropped += 1
            _LOGGER.debug(
                "Dropped weight for user %s (consent for %s)", reading.user_id, self._active_slot
            )
            return
        self._weights.append(reading)

    def _on_body(self, _sender: Any, data: bytearray) -> None:
        self._activity.set()
        try:
            reading = p.parse_body_composition(bytes(data))
        except p.ProtocolError as err:
            _LOGGER.warning("Unreadable body composition measurement: %s", err)
            return
        if reading is None:
            return
        if not self._accepts(reading.user_id):
            self._dropped += 1
            return
        self._bodies.append(reading)

    # -- helpers ------------------------------------------------------------------------------

    def _has_char(self, uuid: str) -> bool:
        services = getattr(self._client, "services", None)
        if services is None:
            return True
        try:
            return services.get_characteristic(uuid) is not None
        except Exception:  # noqa: BLE001 - bleak raises different things per backend
            return False

    async def _ucp_call(self, payload: bytes, op: int) -> p.UcpResponse:
        while not self._ucp.empty():
            self._ucp.get_nowait()
        await self._client.write_gatt_char(p.CHAR_USER_CONTROL_POINT, payload, response=True)
        while True:
            resp = await asyncio.wait_for(self._ucp.get(), UCP_TIMEOUT)
            if resp.request_op == op:
                return resp

    async def _drain(self, idle: float, limit: float) -> None:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + limit
        while True:
            self._activity.clear()
            remaining = deadline - loop.time()
            if remaining <= 0:
                return
            try:
                await asyncio.wait_for(self._activity.wait(), min(idle, remaining))
            except TimeoutError:
                return

    async def _subscribe(self) -> None:
        await self._client.start_notify(p.CHAR_USER_CONTROL_POINT, self._on_ucp)
        await self._client.start_notify(p.CHAR_WEIGHT_MEASUREMENT, self._on_weight)
        if self._has_char(p.CHAR_BODY_COMPOSITION_MEASUREMENT):
            await self._client.start_notify(p.CHAR_BODY_COMPOSITION_MEASUREMENT, self._on_body)
            self._has_body = True

    async def _unsubscribe(self) -> None:
        chars = [p.CHAR_USER_CONTROL_POINT, p.CHAR_WEIGHT_MEASUREMENT]
        if self._has_body:
            chars.append(p.CHAR_BODY_COMPOSITION_MEASUREMENT)
        for uuid in chars:
            try:
                await self._client.stop_notify(uuid)
            except Exception:  # noqa: BLE001 - the scale may already have gone to sleep
                pass

    async def _set_time(self) -> None:
        if not self._has_char(p.CHAR_CURRENT_TIME):
            return
        try:
            await self._client.write_gatt_char(
                p.CHAR_CURRENT_TIME, p.current_time_payload(self._now()), response=True
            )
        except Exception as err:  # noqa: BLE001 - nice to have, never worth failing over
            _LOGGER.debug("Could not set the scale's clock: %s", err)

    async def _read_battery(self) -> int | None:
        if not self._has_char(p.CHAR_BATTERY_LEVEL):
            return None
        try:
            data = await self._client.read_gatt_char(p.CHAR_BATTERY_LEVEL)
            return int(data[0]) if data else None
        except Exception:  # noqa: BLE001
            return None

    async def _consent(self, cred: SlotCredentials) -> p.UcpResponse:
        return await self._ucp_call(p.consent_command(cred.slot, cred.pin), p.UCP_CONSENT)

    # -- public -------------------------------------------------------------------------------

    async def fetch(
        self,
        users: Iterable[SlotCredentials],
        idle: float = IDLE_AFTER_CONSENT,
        limit: float = MAX_PER_SLOT,
    ) -> SessionResult:
        """Consent as each user in turn and collect what the scale sends for that user."""
        result = SessionResult()
        await self._subscribe()
        try:
            await self._set_time()
            result.battery = await self._read_battery()
            for cred in users:
                self._weights, self._bodies = [], []
                # Armed before asking: the scale starts sending right behind its "success", often
                # before this coroutine sees that answer. Anything collected is thrown away
                # unless the answer is success for exactly this slot.
                self._active_slot = cred.slot
                try:
                    try:
                        resp = await self._consent(cred)
                    except TimeoutError:
                        result.slots[cred.slot] = SlotResult(
                            cred.slot, False, "no answer from scale"
                        )
                        continue
                    if not resp.success:
                        result.slots[cred.slot] = SlotResult(cred.slot, False, resp.result_text)
                        continue
                    await self._drain(idle, limit)
                finally:
                    self._active_slot = None
                result.slots[cred.slot] = SlotResult(
                    cred.slot, True, None, merge_readings(cred.slot, self._weights, self._bodies)
                )
        finally:
            await self._unsubscribe()
        result.dropped = self._dropped
        return result

    async def register_user(
        self,
        pin: int,
        birth: tuple[int, int, int],
        female: bool,
        height_cm: int,
    ) -> int:
        """Create a new user slot on the scale and store the data body composition needs.

        Returns the slot number the scale assigned. Raises RuntimeError with the scale's answer
        when it refuses (for example when all slots are taken).
        """
        await self._subscribe()
        try:
            await self._set_time()
            resp = await self._ucp_call(p.register_user_command(pin), p.UCP_REGISTER_NEW_USER)
            if not resp.success or not resp.parameter:
                raise RuntimeError(resp.result_text)
            slot = resp.parameter[0]
            consent = await self._consent(SlotCredentials(slot, pin))
            if not consent.success:
                raise RuntimeError(consent.result_text)
            await self._client.write_gatt_char(
                p.CHAR_DATE_OF_BIRTH, p.date_of_birth_payload(*birth), response=True
            )
            await self._client.write_gatt_char(
                p.CHAR_GENDER, p.gender_payload(female), response=True
            )
            await self._client.write_gatt_char(
                p.CHAR_HEIGHT, p.height_payload(height_cm), response=True
            )
            await self._bump_database_increment()
            return slot
        finally:
            await self._unsubscribe()

    async def _bump_database_increment(self) -> None:
        if not self._has_char(p.CHAR_DATABASE_CHANGE_INCREMENT):
            return
        try:
            raw = await self._client.read_gatt_char(p.CHAR_DATABASE_CHANGE_INCREMENT)
            value = struct.unpack("<I", bytes(raw[:4]).ljust(4, b"\0"))[0]
            await self._client.write_gatt_char(
                p.CHAR_DATABASE_CHANGE_INCREMENT,
                struct.pack("<I", (value + 1) & 0xFFFFFFFF),
                response=True,
            )
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("Could not bump the database change increment: %s", err)
