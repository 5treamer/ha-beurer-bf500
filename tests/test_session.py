from datetime import datetime

import pytest

from custom_components.beurer_bf500 import protocol as p
from custom_components.beurer_bf500 import session as session_mod
from custom_components.beurer_bf500.session import (
    NotPairedError,
    ScaleSession,
    SlotCredentials,
    merge_readings,
)

from .fake_client import FakeScale
from .helpers import body, weight

W, B = p.CHAR_WEIGHT_MEASUREMENT, p.CHAR_BODY_COMPOSITION_MEASUREMENT
T1 = datetime(2026, 11, 9, 7, 0, 0)
T2 = datetime(2026, 11, 10, 7, 5, 0)

FAST = {"idle": 0.05, "limit": 1.0, "live_wait": 0}
LIVE = {"idle": 0.05, "limit": 1.0, "live_wait": 1.0}


async def test_each_slot_gets_only_its_own_readings():
    scale = FakeScale({
        1: (1234, [(W, weight(82.0, T1, 1)), (B, body(18.0, T1, 1)),
                   (W, weight(81.5, T2, 1)), (B, body(17.8, T2, 1))]),
        2: (4321, [(W, weight(61.0, T2, 2)), (B, body(25.0, T2, 2))]),
    })
    res = await ScaleSession(scale).fetch(
        [SlotCredentials(1, 1234), SlotCredentials(2, 4321)], **FAST
    )
    assert res.battery == 87
    a, b = res.slots[1], res.slots[2]
    assert a.ok and b.ok
    assert [(m.weight_kg, m.body_fat_pct) for m in a.measurements] == [(82.0, 18.0), (81.5, 17.8)]
    assert [(m.weight_kg, m.body_fat_pct) for m in b.measurements] == [(61.0, 25.0)]
    assert all(m.slot == 1 for m in a.measurements)
    assert all(m.slot == 2 for m in b.measurements)


async def test_wrong_pin_keeps_nothing_and_does_not_block_others():
    scale = FakeScale({
        1: (1234, [(W, weight(82.0, T1, 1))]),
        2: (4321, [(W, weight(61.0, T1, 2))]),
    })
    res = await ScaleSession(scale).fetch(
        [SlotCredentials(1, 1111), SlotCredentials(2, 4321)], **FAST
    )
    assert not res.slots[1].ok and "PIN" in res.slots[1].error
    assert res.slots[1].measurements == []
    assert [m.weight_kg for m in res.slots[2].measurements] == [61.0]


async def test_readings_for_another_user_or_guest_are_dropped():
    # Under consent for slot 1 the scale (misbehaving) also sends slot 3's and a guest reading.
    scale = FakeScale(
        {1: (1234, [(W, weight(82.0, T1, 1))])},
        extra_after_consent={1: [(W, weight(55.0, T1, 3)), (W, weight(90.0, T1, 0xFF)),
                                 (B, body(30.0, T1, 3))]},
    )
    res = await ScaleSession(scale).fetch([SlotCredentials(1, 1234)], **FAST)
    assert [m.weight_kg for m in res.slots[1].measurements] == [82.0]
    assert res.slots[1].measurements[0].body is None
    assert res.dropped == 3


async def test_reading_before_any_consent_is_dropped():
    scale = FakeScale({1: (1234, [])})
    session = ScaleSession(scale)
    await session._subscribe()
    session._on_weight(None, bytearray(weight(70.0)))  # no user field, no consent yet
    assert session._weights == [] and session._dropped == 1


async def test_reading_without_user_field_goes_to_consented_slot():
    scale = FakeScale({4: (42, [(W, weight(70.0)), (B, body(20.0))])})
    res = await ScaleSession(scale).fetch([SlotCredentials(4, 42)], **FAST)
    (m,) = res.slots[4].measurements
    assert m.slot == 4 and m.weight_kg == 70.0 and m.body_fat_pct == 20.0


async def test_sets_clock_and_subscribes_without_body_service():
    scale = FakeScale({1: (1, [(W, weight(70.0, T1, 1))])}, has_body=False)
    now = datetime(2026, 11, 10, 8, 0, 0)
    res = await ScaleSession(scale, now=lambda: now).fetch([SlotCredentials(1, 1)], **FAST)
    assert (p.CHAR_CURRENT_TIME, p.current_time_payload(now)) in scale.writes
    assert len(res.slots[1].measurements) == 1
    assert scale.handlers == {}  # unsubscribed afterwards


def test_merge_by_timestamp_and_orphans():
    w = [p.WeightReading(80.0, T1), p.WeightReading(79.0, T2)]
    b = [p.BodyCompositionReading(15.0, timestamp=T2),
         p.BodyCompositionReading(16.0, timestamp=datetime(2026, 1, 1), weight_kg=81.0),
         p.BodyCompositionReading(17.0, timestamp=datetime(2026, 1, 2))]
    out = merge_readings(1, w, b)
    assert [(m.weight_kg, m.body_fat_pct) for m in out] == [(80.0, None), (79.0, 15.0), (81.0, 16.0)]


async def test_register_user():
    scale = FakeScale({1: (1234, [])})
    scale.free_slot = 2
    slot = await ScaleSession(scale).register_user(5678, (1990, 5, 17), False, 182)
    assert slot == 2
    assert scale.users[2][0] == 5678
    writes = dict(scale.writes)
    assert writes[p.CHAR_DATE_OF_BIRTH] == bytes([0xC6, 0x07, 5, 17])
    assert writes[p.CHAR_GENDER] == b"\x00"
    assert writes[p.CHAR_HEIGHT] == (182).to_bytes(2, "little")
    assert writes[p.CHAR_DATABASE_CHANGE_INCREMENT] == (6).to_bytes(4, "little")


async def test_register_user_refused():
    scale = FakeScale({})
    with pytest.raises(RuntimeError):
        await ScaleSession(scale).register_user(5678, (1990, 5, 17), True, 165)


# ---------------------------------------------------------------------------------------------
# Behaviour seen on a real BF 500 (byte layout real, values made up)
# ---------------------------------------------------------------------------------------------

REAL_WEIGHT = bytes.fromhex("0e803eea07010f071e00030501d606")
REAL_BODY = bytes.fromhex("9803c8006b1d9001e02e60228813")


async def test_real_weighing_pairs_weight_with_untimed_body():
    scale = FakeScale({3: (1234, [(W, REAL_WEIGHT), (B, REAL_BODY)])})
    res = await ScaleSession(scale).fetch([SlotCredentials(3, 1234)], **FAST)
    (m,) = res.slots[3].measurements
    assert m.weight_kg == 80.0 and m.timestamp == datetime(2026, 1, 15, 7, 30, 0)
    assert m.body_fat_pct == 20.0 and m.water_pct == 55.0 and m.muscle_pct == 40.0
    assert m.body.bmr_kcal == 1800 and m.body.impedance_ohm == 500.0


def test_merge_untimed_bodies_in_arrival_order():
    w = [p.WeightReading(80.0, T1), p.WeightReading(79.0, T2)]
    b = [p.BodyCompositionReading(15.0), p.BodyCompositionReading(16.0)]
    out = merge_readings(1, w, b)
    assert [(m.weight_kg, m.body_fat_pct) for m in out] == [(80.0, 15.0), (79.0, 16.0)]


async def test_reads_user_list():
    scale = FakeScale({3: (1234, [(W, REAL_WEIGHT)])})
    scale.user_list = [bytes.fromhex("0001ffffffc607040faf0003")]
    res = await ScaleSession(scale).fetch([SlotCredentials(3, 1234)], **FAST)
    assert [u.slot for u in res.users] == [1]


async def test_stored_weighing_needs_no_measurement_request():
    # Seen on the scale: a weighing taken offline arrives right behind the consent.
    scale = FakeScale({3: (1234, [(W, REAL_WEIGHT), (B, REAL_BODY)])})
    res = await ScaleSession(scale).fetch([SlotCredentials(3, 1234)], **LIVE)
    assert len(res.slots[3].measurements) == 1
    assert all(uuid != p.CHAR_BEURER_TAKE_MEASUREMENT for uuid, _ in scale.writes)


async def test_weighing_in_progress_is_waited_for():
    scale = FakeScale({3: (1234, [])})
    scale.live = [(W, REAL_WEIGHT), (B, REAL_BODY)]
    res = await ScaleSession(scale).fetch([SlotCredentials(3, 1234)], **LIVE)
    (m,) = res.slots[3].measurements
    assert m.weight_kg == 80.0 and m.body_fat_pct == 20.0
    assert (p.CHAR_BEURER_TAKE_MEASUREMENT, b"\x00") in scale.writes


async def test_live_weighing_of_someone_else_is_not_given_to_the_standing_consent():
    # Slots 1 and 3 configured; consent for 3 stands when slot 1's weighing finishes.
    scale = FakeScale({1: (1111, []), 3: (1234, [])})
    scale.live = [(W, weight(82.0, T1, 1))]
    res = await ScaleSession(scale).fetch(
        [SlotCredentials(1, 1111), SlotCredentials(3, 1234)], **LIVE
    )
    assert res.slots[3].measurements == []
    assert res.dropped == 1


async def test_wrong_pin_never_requests_a_measurement():
    scale = FakeScale({3: (1234, [])})
    await ScaleSession(scale).fetch([SlotCredentials(3, 1)], **LIVE)
    assert all(uuid != p.CHAR_BEURER_TAKE_MEASUREMENT for uuid, _ in scale.writes)


async def test_access_check_and_wait_for_pairing(monkeypatch):
    monkeypatch.setattr(session_mod, "ACCESS_RETRY", 0.01)
    scale = FakeScale({})
    scale.paired_after_reads = 3
    session = ScaleSession(scale)
    assert not await session.has_access()
    await session.wait_for_access(1.0)  # two more refusals, then the SET button was pressed
    assert await session.has_access()


async def test_wait_for_pairing_gives_up(monkeypatch):
    monkeypatch.setattr(session_mod, "ACCESS_RETRY", 0.01)
    scale = FakeScale({})
    scale.paired_after_reads = 10_000
    with pytest.raises(NotPairedError):
        await ScaleSession(scale).wait_for_access(0.05)


async def test_the_pin_is_never_logged(caplog):
    caplog.set_level("DEBUG")
    scale = FakeScale({3: (7391, [(W, REAL_WEIGHT)])})
    await ScaleSession(scale).fetch([SlotCredentials(3, 7391)], **FAST)
    assert "7391" not in caplog.text and "df1c" not in caplog.text.lower()
    assert "RX weight 0e803e" in caplog.text


async def test_register_user_writes_activity():
    scale = FakeScale({})
    scale.free_slot = 3
    await ScaleSession(scale).register_user(5678, (1990, 4, 15), False, 175, activity=3)
    assert dict(scale.writes)[p.CHAR_BEURER_ACTIVITY] == b"\x03"
