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
USER_LIST_TIMEOUT = 5.0
ACCESS_RETRY = 3.0  # seconds between two attempts to read while the link is being paired
IDLE_AFTER_CONSENT = 4.0  # seconds without a new indication = the slot has sent everything
MAX_PER_SLOT = 45.0
# Nothing stored for anyone usually means: someone is standing on the scale right now. Stay
# connected this long for the weighing to finish.
LIVE_WAIT = 75.0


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
    users: list[p.ScaleUser] = field(default_factory=list)


class NotPairedError(Exception):
    """The scale refuses access: the link is not bonded and encrypted."""


def merge_readings(
    slot: int,
    weights: list[p.WeightReading],
    bodies: list[p.BodyCompositionReading],
) -> list[p.Measurement]:
    """Pair weight and body-composition readings of one slot into measurements.

    Same timestamp pairs them. A body reading without a timestamp (the BF 500 sends them that
    way, right behind the weight they belong to) pairs with the weights in the order they
    arrived. A body reading that found no weight but carries a weight itself becomes its own
    measurement.
    """
    out: list[p.Measurement] = []
    free = list(bodies)
    for w in weights:
        match = None
        if w.timestamp is not None:
            match = next((b for b in free if b.timestamp == w.timestamp), None)
        if match is None:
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
        self._users: list[p.ScaleUser] = []
        self._user_list_done = asyncio.Event()

    # -- notification handlers ----------------------------------------------------------------

    def _accepts(self, user_id: int | None) -> bool:
        if self._active_slot is None:
            return False
        if user_id is None:
            return True
        return user_id == self._active_slot

    def _on_ucp(self, _sender: Any, data: bytearray) -> None:
        # Answers carry op code, result and at most a slot number, never a PIN.
        _LOGGER.debug("RX control point %s", bytes(data).hex())
        try:
            self._ucp.put_nowait(p.parse_ucp_response(bytes(data)))
        except p.ProtocolError as err:
            _LOGGER.debug("Ignoring control point data: %s", err)

    def _on_user_list(self, _sender: Any, data: bytearray) -> None:
        _LOGGER.debug("RX user list %s", bytes(data).hex())
        try:
            entry = p.parse_user_list_entry(bytes(data))
        except p.ProtocolError as err:
            _LOGGER.debug("Ignoring user list data: %s", err)
            return
        if isinstance(entry, p.ScaleUser):
            self._users.append(entry)
        else:
            self._user_list_done.set()

    def _on_weight(self, _sender: Any, data: bytearray) -> None:
        self._activity.set()
        _LOGGER.debug("RX weight %s (consent for %s)", bytes(data).hex(), self._active_slot)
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
        _LOGGER.debug("RX body composition %s (consent for %s)", bytes(data).hex(), self._active_slot)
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
        _LOGGER.debug("TX consent for slot %s", cred.slot)  # never the PIN
        return await self._ucp_call(p.consent_command(cred.slot, cred.pin), p.UCP_CONSENT)

    async def _request_measurement(self) -> None:
        """Ask for the weighing in progress (as openScale does after consent on a BF 500)."""
        if not self._has_char(p.CHAR_BEURER_TAKE_MEASUREMENT):
            return
        try:
            await self._client.write_gatt_char(
                p.CHAR_BEURER_TAKE_MEASUREMENT, p.TAKE_MEASUREMENT_REQUEST, response=True
            )
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("Could not request the measurement: %s", err)

    async def _read_user_list(self) -> list[p.ScaleUser]:
        """The scale's own list of users (slot, birth date, height, sex). Needs no consent."""
        if not self._has_char(p.CHAR_BEURER_USER_LIST):
            return []
        self._users = []
        self._user_list_done.clear()
        try:
            await self._client.start_notify(p.CHAR_BEURER_USER_LIST, self._on_user_list)
            try:
                await self._client.write_gatt_char(
                    p.CHAR_BEURER_USER_LIST, p.USER_LIST_REQUEST, response=True
                )
                await asyncio.wait_for(self._user_list_done.wait(), USER_LIST_TIMEOUT)
            finally:
                await self._client.stop_notify(p.CHAR_BEURER_USER_LIST)
        except Exception as err:  # noqa: BLE001 - diagnostics only
            _LOGGER.debug("Could not read the scale's user list: %s", err)
        _LOGGER.debug("Users on the scale: %s", self._users)
        return list(self._users)

    # -- access (pairing) ---------------------------------------------------------------------

    async def has_access(self) -> bool:
        """True when the scale lets this link read. It refuses everything on an unpaired link."""
        try:
            await self._client.read_gatt_char(p.CHAR_BATTERY_LEVEL)
        except Exception as err:  # noqa: BLE001 - "Insufficient Authentication", per backend
            _LOGGER.debug("Scale refuses access: %s", err)
            return False
        return True

    async def wait_for_access(self, limit: float) -> None:
        """Wait while the link is being paired (someone has to press SET on the scale)."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + limit
        while True:
            if await self.has_access():
                return
            if not getattr(self._client, "is_connected", True):
                raise NotPairedError("scale disconnected while pairing")
            if loop.time() + ACCESS_RETRY > deadline:
                raise NotPairedError("scale still refuses access")
            await asyncio.sleep(ACCESS_RETRY)

    # -- public -------------------------------------------------------------------------------

    async def fetch(
        self,
        users: Iterable[SlotCredentials],
        idle: float = IDLE_AFTER_CONSENT,
        limit: float = MAX_PER_SLOT,
        live_wait: float = LIVE_WAIT,
    ) -> SessionResult:
        """Consent as each user in turn and collect what the scale sends for that user.

        Seen on a real BF 500: weighings taken without a connection are stored per user and
        arrive right behind the consent (even before its "success"). A weighing in progress
        arrives when it is finished, while the consent is still standing.
        """
        result = SessionResult()
        result.users = await self._read_user_list()
        await self._subscribe()
        try:
            await self._set_time()
            result.battery = await self._read_battery()
            last_ok: SlotCredentials | None = None
            users_list = list(users)
            for cred in users_list:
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
                last_ok = cred
            if live_wait > 0 and last_ok is not None and not any(
                r.measurements for r in result.slots.values()
            ):
                await self._wait_for_live(result, last_ok, list(users_list), idle, limit, live_wait)
        finally:
            await self._unsubscribe()
        result.dropped = self._dropped
        return result

    async def _wait_for_live(
        self,
        result: SessionResult,
        standing: SlotCredentials,
        users: list[SlotCredentials],
        idle: float,
        limit: float,
        live_wait: float,
    ) -> None:
        """Nothing was stored: wait for the weighing that woke the scale up.

        The consent given last is still standing on the scale, so a reading is kept only when
        it names exactly that slot. A reading for someone else is dropped here and asked for
        again under that person's own consent.
        """
        _LOGGER.debug("Nothing stored; waiting up to %.0f s for a weighing in progress", live_wait)
        self._weights, self._bodies = [], []
        dropped_before = self._dropped
        self._active_slot = standing.slot
        try:
            self._activity.clear()
            await self._request_measurement()
            loop = asyncio.get_running_loop()
            deadline = loop.time() + live_wait
            while not self._activity.is_set():
                if loop.time() >= deadline or not getattr(self._client, "is_connected", True):
                    return
                try:
                    await asyncio.wait_for(self._activity.wait(), 0.5)
                except TimeoutError:
                    pass
            await self._drain(idle, limit)
        finally:
            self._active_slot = None
        result.slots[standing.slot].measurements = merge_readings(
            standing.slot, self._weights, self._bodies
        )
        if self._dropped == dropped_before:
            return
        for cred in users:
            if cred.slot == standing.slot or not result.slots[cred.slot].ok:
                continue
            self._weights, self._bodies = [], []
            self._active_slot = cred.slot
            try:
                try:
                    resp = await self._consent(cred)
                except TimeoutError:
                    continue
                if resp.success:
                    await self._drain(idle, limit)
                    result.slots[cred.slot].measurements = merge_readings(
                        cred.slot, self._weights, self._bodies
                    )
            finally:
                self._active_slot = None

    async def register_user(
        self,
        pin: int,
        birth: tuple[int, int, int],
        female: bool,
        height_cm: int,
        activity: int = 3,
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
            if self._has_char(p.CHAR_BEURER_ACTIVITY):
                await self._client.write_gatt_char(
                    p.CHAR_BEURER_ACTIVITY, p.activity_payload(activity), response=True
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
