"""Builders for scale payloads, the way the BF 500 sends them."""

import struct
from datetime import datetime


def dt(d: datetime) -> bytes:
    return struct.pack("<HBBBBB", d.year, d.month, d.day, d.hour, d.minute, d.second)


def weight(kg: float, when: datetime | None = None, user: int | None = None,
           bmi: float | None = None, height_m: float | None = None) -> bytes:
    flags = 0
    tail = b""
    if when is not None:
        flags |= 0x02
        tail += dt(when)
    if user is not None:
        flags |= 0x04
        tail += bytes([user])
    if bmi is not None:
        flags |= 0x08
        tail += struct.pack("<HH", round(bmi * 10), round(height_m * 1000))
    return bytes([flags]) + struct.pack("<H", round(kg / 0.005)) + tail


def body(fat: float, when: datetime | None = None, user: int | None = None,
         bmr_kj: int | None = None, muscle_pct: float | None = None,
         water_kg: float | None = None, impedance: float | None = None,
         weight_kg: float | None = None) -> bytes:
    flags = 0
    tail = b""
    if when is not None:
        flags |= 0x0002
        tail += dt(when)
    if user is not None:
        flags |= 0x0004
        tail += bytes([user])
    if bmr_kj is not None:
        flags |= 0x0008
        tail += struct.pack("<H", bmr_kj)
    if muscle_pct is not None:
        flags |= 0x0010
        tail += struct.pack("<H", round(muscle_pct * 10))
    if water_kg is not None:
        flags |= 0x0100
        tail += struct.pack("<H", round(water_kg / 0.005))
    if impedance is not None:
        flags |= 0x0200
        tail += struct.pack("<H", round(impedance * 10))
    if weight_kg is not None:
        flags |= 0x0400
        tail += struct.pack("<H", round(weight_kg / 0.005))
    return struct.pack("<HH", flags, round(fat * 10)) + tail


def ucp(op: int, result: int, *param: int) -> bytes:
    return bytes([0x20, op, result, *param])
