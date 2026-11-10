from datetime import datetime

import pytest

from custom_components.beurer_bf500 import protocol as p

from .helpers import body, weight

T = datetime(2026, 11, 9, 7, 12, 30)


def test_consent_command_layout():
    # op 0x02, user index, consent code little-endian
    assert p.consent_command(3, 1234) == bytes([0x02, 0x03, 0xD2, 0x04])
    assert p.consent_command(1, 42) == bytes([0x02, 0x01, 0x2A, 0x00])


@pytest.mark.parametrize("pin", [-1, 10000])
def test_consent_rejects_bad_pin(pin):
    with pytest.raises(ValueError):
        p.consent_command(1, pin)


def test_register_command():
    assert p.register_user_command(9999) == bytes([0x01, 0x0F, 0x27])


def test_parse_weight_full():
    r = p.parse_weight_measurement(weight(82.35, T, 2, bmi=24.1, height_m=1.85))
    assert r.weight_kg == pytest.approx(82.35)
    assert r.timestamp == T
    assert r.user_id == 2
    assert r.bmi == pytest.approx(24.1)
    assert r.height_m == pytest.approx(1.85)


def test_parse_weight_minimal_and_unknown_user():
    r = p.parse_weight_measurement(weight(70.0))
    assert r.weight_kg == 70.0 and r.timestamp is None and r.user_id is None
    assert p.parse_weight_measurement(weight(70.0, user=0xFF)).user_id == p.UNKNOWN_USER


def test_parse_weight_unsuccessful():
    assert p.parse_weight_measurement(bytes([0x00, 0xFF, 0xFF])) is None


def test_parse_weight_imperial():
    data = bytes([0x01]) + (18000).to_bytes(2, "little")  # 180.00 lb
    assert p.parse_weight_measurement(data).weight_kg == pytest.approx(81.647, abs=0.001)


def test_parse_weight_truncated():
    with pytest.raises(p.ProtocolError):
        p.parse_weight_measurement(bytes([0x02, 0x10, 0x40, 0xEA]))


def test_parse_body_composition():
    r = p.parse_body_composition(
        body(18.2, T, 1, bmr_kj=7531, muscle_pct=41.5, water_kg=45.0, impedance=512.3,
             weight_kg=80.0)
    )
    assert r.body_fat_pct == 18.2
    assert r.timestamp == T and r.user_id == 1
    assert r.bmr_kcal == 1800
    assert r.muscle_pct == 41.5
    assert r.water_kg == 45.0
    assert r.impedance_ohm == 512.3
    assert r.weight_kg == 80.0


def test_parse_body_unsuccessful():
    assert p.parse_body_composition(bytes([0, 0, 0xFF, 0xFF])) is None


def test_measurement_derived_values():
    b = p.parse_body_composition(body(20.0, water_kg=44.0, muscle_pct=None))
    m = p.Measurement(slot=1, weight_kg=80.0, timestamp=None, body=b)
    assert m.water_pct == 55.0
    assert m.body_fat_pct == 20.0
    assert m.muscle_pct is None


def test_ucp_response():
    r = p.parse_ucp_response(bytes([0x20, 0x02, 0x05]))
    assert not r.success and "PIN" in r.result_text
    with pytest.raises(p.ProtocolError):
        p.parse_ucp_response(bytes([0x02, 0x01]))


def test_current_time_payload():
    data = p.current_time_payload(datetime(2026, 11, 10, 21, 5, 9))
    assert data == bytes([0xEA, 0x07, 11, 10, 21, 5, 9, 2, 0, 1])
