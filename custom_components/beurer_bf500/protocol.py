"""Bluetooth protocol of the Beurer BF 500 (Bluetooth SIG standard profiles + one Beurer service).

The BF 500 does not broadcast its readings. A client connects over a bonded, encrypted link
(the scale refuses every read, write and subscription otherwise), proves which scale user it
speaks for (User Data Service: user index + 4-digit consent code) and then receives that
user's measurements as indications of the Weight Measurement and Body Composition
Measurement characteristics. Verified against a real BF 500 (firmware 1.13) on 2026-11-12,
see docs/PROTOCOL.md for the captured bytes.

Everything here is pure: byte layouts in, dataclasses out. No Home Assistant, no bleak.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import struct


def _uuid16(short: int) -> str:
    return f"0000{short:04x}-0000-1000-8000-00805f9b34fb"


# Services
SERVICE_WEIGHT_SCALE = _uuid16(0x181D)
SERVICE_BODY_COMPOSITION = _uuid16(0x181B)
SERVICE_USER_DATA = _uuid16(0x181C)
SERVICE_CURRENT_TIME = _uuid16(0x1805)
SERVICE_BATTERY = _uuid16(0x180F)

# Characteristics
CHAR_WEIGHT_MEASUREMENT = _uuid16(0x2A9D)
CHAR_BODY_COMPOSITION_MEASUREMENT = _uuid16(0x2A9C)
CHAR_USER_CONTROL_POINT = _uuid16(0x2A9F)
CHAR_DATABASE_CHANGE_INCREMENT = _uuid16(0x2A99)
CHAR_USER_INDEX = _uuid16(0x2A9A)
CHAR_DATE_OF_BIRTH = _uuid16(0x2A85)
CHAR_GENDER = _uuid16(0x2A8C)
CHAR_HEIGHT = _uuid16(0x2A8E)
CHAR_CURRENT_TIME = _uuid16(0x2A2B)
CHAR_BATTERY_LEVEL = _uuid16(0x2A19)

# Beurer's own service 0xFFFF on the BF 500 (layout as in openScale's BF500 driver).
SERVICE_BEURER = _uuid16(0xFFFF)
CHAR_BEURER_USER_LIST = _uuid16(0xFFF1)  # write 00 -> one notification per user, then 01
CHAR_BEURER_ACTIVITY = _uuid16(0xFFF2)  # activity level 1-5 of the consented user
CHAR_BEURER_TAKE_MEASUREMENT = _uuid16(0xFFF4)  # write 00 after consent; notifies 01 when done

USER_LIST_REQUEST = b"\x00"
TAKE_MEASUREMENT_REQUEST = b"\x00"
USER_LIST_COMPLETE = 0x01
USER_LIST_EMPTY = 0x02

# User Control Point op codes / result codes
UCP_REGISTER_NEW_USER = 0x01
UCP_CONSENT = 0x02
UCP_DELETE_USER_DATA = 0x03
UCP_RESPONSE = 0x20

UCP_RESULT_SUCCESS = 0x01
UCP_RESULT_NOT_SUPPORTED = 0x02
UCP_RESULT_INVALID_PARAMETER = 0x03
UCP_RESULT_FAILED = 0x04
UCP_RESULT_NOT_AUTHORIZED = 0x05

UCP_RESULT_TEXT = {
    UCP_RESULT_SUCCESS: "success",
    UCP_RESULT_NOT_SUPPORTED: "op code not supported",
    UCP_RESULT_INVALID_PARAMETER: "invalid parameter",
    # The BF 500 answers a consent with a wrong PIN with "failed", not with "not authorized".
    UCP_RESULT_FAILED: "operation failed (wrong PIN, empty slot or no free slot)",
    UCP_RESULT_NOT_AUTHORIZED: "user not authorized (wrong PIN or empty slot)",
}

UNKNOWN_USER = 0xFF
MAX_USERS = 8
LB_TO_KG = 0.45359237
KJ_PER_KCAL = 4.184


class ProtocolError(ValueError):
    """A payload that does not have the layout the standard describes."""


# ---------------------------------------------------------------------------------------------
# Commands (client -> scale)
# ---------------------------------------------------------------------------------------------


def _check_pin(pin: int) -> None:
    if not 0 <= pin <= 9999:
        raise ValueError("consent code must be 0000-9999")


def consent_command(user_index: int, pin: int) -> bytes:
    """User Control Point: give consent for `user_index` with its 4-digit code."""
    if not 1 <= user_index <= 0xFE:
        raise ValueError("user index out of range")
    _check_pin(pin)
    return struct.pack("<BBH", UCP_CONSENT, user_index, pin)


def register_user_command(pin: int) -> bytes:
    """User Control Point: create a new user slot protected by `pin`."""
    _check_pin(pin)
    return struct.pack("<BH", UCP_REGISTER_NEW_USER, pin)


def current_time_payload(now: datetime) -> bytes:
    """Current Time characteristic (local time, the scale has no notion of time zones)."""
    return struct.pack(
        "<HBBBBBBBB",
        now.year,
        now.month,
        now.day,
        now.hour,
        now.minute,
        now.second,
        now.isoweekday(),  # 1 = Monday ... 7 = Sunday
        0,  # fractions256
        1,  # adjust reason: manual time update
    )


def date_of_birth_payload(year: int, month: int, day: int) -> bytes:
    return struct.pack("<HBB", year, month, day)


def gender_payload(female: bool) -> bytes:
    return bytes([1 if female else 0])


def height_payload(height_cm: int) -> bytes:
    if not 50 <= height_cm <= 250:
        raise ValueError("height must be 50-250 cm")
    return struct.pack("<H", height_cm)


def activity_payload(level: int) -> bytes:
    if not 1 <= level <= 5:
        raise ValueError("activity level must be 1-5")
    return bytes([level])


# ---------------------------------------------------------------------------------------------
# Indications (scale -> client)
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class ScaleUser:
    """One entry of the scale's own user list (Beurer characteristic 0xFFF1)."""

    slot: int
    initials: str | None
    birth: tuple[int, int, int] | None
    height_cm: int
    female: bool
    activity: int


def parse_user_list_entry(data: bytes) -> ScaleUser | int:
    """One 0xFFF1 notification: a user, or the closing status (USER_LIST_COMPLETE / _EMPTY)."""
    data = bytes(data)
    if len(data) == 1:
        return data[0]
    if len(data) < 12:
        raise ProtocolError(f"user list entry too short: {data.hex()}")
    raw = data[2:5]
    initials = None
    if raw != b"\xff\xff\xff":
        initials = "".join(chr(c) for c in raw if 32 < c < 127) or None
    year = struct.unpack_from("<H", data, 5)[0]
    month, day = data[7], data[8]
    birth = (year, month, day) if year and month and day else None
    return ScaleUser(
        slot=data[1],
        initials=initials,
        birth=birth,
        height_cm=data[9],
        female=data[10] != 0,
        activity=data[11],
    )


@dataclass(frozen=True)
class UcpResponse:
    request_op: int
    result: int
    parameter: bytes = b""

    @property
    def success(self) -> bool:
        return self.result == UCP_RESULT_SUCCESS

    @property
    def result_text(self) -> str:
        return UCP_RESULT_TEXT.get(self.result, f"result 0x{self.result:02x}")


def parse_ucp_response(data: bytes) -> UcpResponse:
    if len(data) < 3 or data[0] != UCP_RESPONSE:
        raise ProtocolError(f"not a user control point response: {data.hex()}")
    return UcpResponse(request_op=data[1], result=data[2], parameter=bytes(data[3:]))


# user_id: None = the payload carries no user field; UNKNOWN_USER (0xFF) = a guest / unknown user.
@dataclass
class WeightReading:
    weight_kg: float
    timestamp: datetime | None = None
    user_id: int | None = None
    bmi: float | None = None
    height_m: float | None = None


@dataclass
class BodyCompositionReading:
    body_fat_pct: float
    timestamp: datetime | None = None
    user_id: int | None = None
    bmr_kcal: float | None = None
    muscle_pct: float | None = None
    muscle_kg: float | None = None
    fat_free_kg: float | None = None
    soft_lean_kg: float | None = None
    water_kg: float | None = None
    impedance_ohm: float | None = None
    weight_kg: float | None = None
    height_m: float | None = None


class _Reader:
    def __init__(self, data: bytes) -> None:
        self._data = bytes(data)
        self._pos = 0

    def u8(self) -> int:
        return self._take("<B", 1)

    def u16(self) -> int:
        return self._take("<H", 2)

    def _take(self, fmt: str, size: int) -> int:
        if self._pos + size > len(self._data):
            raise ProtocolError(f"payload too short: {self._data.hex()}")
        (value,) = struct.unpack_from(fmt, self._data, self._pos)
        self._pos += size
        return value

    def date_time(self) -> datetime | None:
        year, month, day = self.u16(), self.u8(), self.u8()
        hour, minute, second = self.u8(), self.u8(), self.u8()
        # 0 means "not known" for year, month and day in the Date Time characteristic.
        if not (year and month and day):
            return None
        try:
            return datetime(year, month, day, hour, minute, second)
        except ValueError:
            return None


def parse_weight_measurement(data: bytes) -> WeightReading | None:
    """Weight Measurement (0x2A9D). None when the scale reports "measurement unsuccessful"."""
    r = _Reader(data)
    flags = r.u8()
    imperial = bool(flags & 0x01)
    raw = r.u16()
    timestamp = r.date_time() if flags & 0x02 else None
    user_id = r.u8() if flags & 0x04 else None
    bmi = height = None
    if flags & 0x08:
        bmi = r.u16() * 0.1
        raw_h = r.u16()
        height = raw_h * 0.0254 * 0.1 if imperial else raw_h * 0.001
    if raw == 0xFFFF:
        return None
    weight = raw * 0.01 * LB_TO_KG if imperial else raw * 0.005
    return WeightReading(
        weight_kg=round(weight, 3),
        timestamp=timestamp,
        user_id=user_id,
        bmi=round(bmi, 1) if bmi is not None else None,
        height_m=round(height, 3) if height is not None else None,
    )


def parse_body_composition(data: bytes) -> BodyCompositionReading | None:
    """Body Composition Measurement (0x2A9C). None when the measurement was unsuccessful."""
    r = _Reader(data)
    flags = r.u16()
    imperial = bool(flags & 0x0001)
    mass = (lambda v: v * 0.01 * LB_TO_KG) if imperial else (lambda v: v * 0.005)
    fat_raw = r.u16()
    out = BodyCompositionReading(body_fat_pct=round(fat_raw * 0.1, 1))
    if flags & 0x0002:
        out.timestamp = r.date_time()
    if flags & 0x0004:
        out.user_id = r.u8()
    if flags & 0x0008:
        out.bmr_kcal = round(r.u16() / KJ_PER_KCAL)
    if flags & 0x0010:
        out.muscle_pct = round(r.u16() * 0.1, 1)
    if flags & 0x0020:
        out.muscle_kg = round(mass(r.u16()), 2)
    if flags & 0x0040:
        out.fat_free_kg = round(mass(r.u16()), 2)
    if flags & 0x0080:
        out.soft_lean_kg = round(mass(r.u16()), 2)
    if flags & 0x0100:
        out.water_kg = round(mass(r.u16()), 2)
    if flags & 0x0200:
        out.impedance_ohm = round(r.u16() * 0.1, 1)
    if flags & 0x0400:
        out.weight_kg = round(mass(r.u16()), 3)
    if flags & 0x0800:
        raw_h = r.u16()
        out.height_m = round(raw_h * 0.0254 * 0.1 if imperial else raw_h * 0.001, 3)
    if fat_raw == 0xFFFF:
        return None
    return out


# ---------------------------------------------------------------------------------------------
# One measurement as it is stored: a weight reading plus, when the scale sent one, the body
# composition taken in the same weighing.
# ---------------------------------------------------------------------------------------------


@dataclass
class Measurement:
    slot: int
    weight_kg: float
    timestamp: datetime | None
    bmi: float | None = None
    height_m: float | None = None
    body: BodyCompositionReading | None = field(default=None)

    @property
    def body_fat_pct(self) -> float | None:
        return self.body.body_fat_pct if self.body else None

    @property
    def water_pct(self) -> float | None:
        if not self.body or self.body.water_kg is None or not self.weight_kg:
            return None
        return round(self.body.water_kg / self.weight_kg * 100, 1)

    @property
    def muscle_pct(self) -> float | None:
        if not self.body:
            return None
        if self.body.muscle_pct is not None:
            return self.body.muscle_pct
        if self.body.muscle_kg is not None and self.weight_kg:
            return round(self.body.muscle_kg / self.weight_kg * 100, 1)
        return None
