"""Pairing: the scale refuses everything until the link is bonded (SET button on the scale)."""

from contextlib import AsyncExitStack
from unittest.mock import patch

import pytest
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.beurer_bf500 import session as session_mod
from custom_components.beurer_bf500.const import DOMAIN
from custom_components.beurer_bf500.coordinator import BF500Coordinator, bluez_says_paired
from custom_components.beurer_bf500.pairing import device_path_suffix, is_our_device
from custom_components.beurer_bf500.session import NotPairedError

from .fake_client import FakeScale

ADDRESS = "AA:BB:CC:DD:EE:FF"


def test_agent_only_answers_for_our_scale():
    assert device_path_suffix(ADDRESS) == "dev_AA_BB_CC_DD_EE_FF"
    assert is_our_device("/org/bluez/hci0/dev_AA_BB_CC_DD_EE_FF", ADDRESS)
    assert is_our_device("/org/bluez/hci1/dev_AA_BB_CC_DD_EE_FF", ADDRESS.lower())
    assert not is_our_device("/org/bluez/hci0/dev_11_22_33_44_55_66", ADDRESS)


def test_bluez_paired_flag():
    class Dev:
        def __init__(self, details):
            self.details = details

    assert bluez_says_paired(Dev({"path": "/x", "props": {"Paired": True}}))
    assert not bluez_says_paired(Dev({"path": "/x", "props": {"Paired": False}}))
    assert not bluez_says_paired(Dev({"props": {}}))
    assert not bluez_says_paired(Dev("esphome"))
    assert not bluez_says_paired(object())


class PairableScale(FakeScale):
    def __init__(self, refused_reads):
        super().__init__({})
        self.paired_after_reads = refused_reads
        self.pair_calls = 0
        self.disconnected = False

    async def pair(self):
        self.pair_calls += 1

    async def disconnect(self):
        self.disconnected = True


@pytest.fixture
async def coordinator(hass, tmp_path):
    await async_setup_component(hass, "persistent_notification", {})
    entry = MockConfigEntry(domain=DOMAIN, title="BF 500", data={"address": ADDRESS},
                            options={"data_dir": str(tmp_path)})
    entry.add_to_hass(hass)
    return BF500Coordinator(hass, entry)


async def _open(coordinator, scale, state=None, calls=None):
    """Open with BlueZ reporting `state` for the scale; records trust/forget in `calls`."""
    calls = [] if calls is None else calls

    async def bond_state(address):
        calls.append("state")
        return state

    async def trust(address):
        calls.append("trust")
        return True

    async def forget(address):
        calls.append("forget")
        return True

    C = "custom_components.beurer_bf500.coordinator."
    with (
        patch(C + "bluetooth.async_ble_device_from_address", return_value=object()),
        patch(C + "establish_connection", return_value=scale) as connect,
        patch(C + "bond_state", bond_state),
        patch(C + "trust", trust),
        patch(C + "forget", forget),
    ):
        async with AsyncExitStack() as stack:
            result = await coordinator._open(stack)
        # never BleakClientWithServiceCache: its cache clearing removes the device from
        # BlueZ, stored pairing included
        import bleak
        assert connect.call_args.args[0] is bleak.BleakClient
        return result


async def test_bonded_scale_needs_no_pairing(hass, coordinator):
    scale = PairableScale(refused_reads=0)
    await _open(coordinator, scale)
    assert scale.pair_calls == 0 and scale.disconnected


async def test_unpaired_scale_is_paired_once_set_is_pressed(hass, coordinator, monkeypatch):
    monkeypatch.setattr(session_mod, "ACCESS_RETRY", 0.01)
    scale = PairableScale(refused_reads=3)  # refused until SET was pressed
    calls = []
    await _open(coordinator, scale, state=None, calls=calls)
    assert scale.pair_calls == 1
    assert "trust" in calls and "forget" not in calls  # kept as a trusted, stored pairing
    evs = {e["ev"]: e for e in coordinator.diag.recent()}
    assert evs["access"]["result"] == "not_paired" and evs["pairing"]["ok"] is True
    assert evs["bond_after_pairing"]["known"] is False
    assert ir.async_get(hass).async_get_issue(DOMAIN, "pairing_failed") is None


async def test_pairing_that_never_completes_raises_and_tells_the_user(hass, coordinator, monkeypatch):
    monkeypatch.setattr(session_mod, "ACCESS_RETRY", 0.01)
    monkeypatch.setattr("custom_components.beurer_bf500.coordinator.PAIRING_WAIT", 0.05)
    scale = PairableScale(refused_reads=10_000)
    with pytest.raises(NotPairedError):
        await _open(coordinator, scale)
    assert scale.disconnected
    assert ir.async_get(hass).async_get_issue(DOMAIN, "pairing_failed") is not None


PAIRED = {"path": "/org/bluez/hci0/dev_AA_BB_CC_DD_EE_FF", "paired": True, "bonded": True,
          "trusted": True}


async def test_stored_pairing_needs_no_code_even_if_encryption_takes_a_moment(hass, coordinator,
                                                                           monkeypatch):
    monkeypatch.setattr(session_mod, "ACCESS_RETRY", 0.01)
    scale = PairableScale(refused_reads=3)  # the first reads come before encryption is up
    calls = []
    await _open(coordinator, scale, state=PAIRED, calls=calls)
    assert scale.pair_calls == 0 and "forget" not in calls


async def test_pairing_the_scale_forgot_is_removed_so_the_next_weighing_pairs(hass, coordinator,
                                                                            monkeypatch):
    monkeypatch.setattr(session_mod, "ACCESS_RETRY", 0.01)
    monkeypatch.setattr("custom_components.beurer_bf500.coordinator.STORED_PAIRING_WAIT", 0.05)
    scale = PairableScale(refused_reads=10_000)
    calls = []
    with pytest.raises(NotPairedError):
        await _open(coordinator, scale, state=PAIRED, calls=calls)
    assert "forget" in calls and scale.pair_calls == 0
    assert ir.async_get(hass).async_get_issue(DOMAIN, "pairing_failed") is not None


async def test_warns_when_bluetooth_did_not_store_the_pairing(hass, coordinator, monkeypatch,
                                                              caplog):
    monkeypatch.setattr(session_mod, "ACCESS_RETRY", 0.01)
    states = iter([None, {**PAIRED, "bonded": False}])

    async def bond_state(address):
        return next(states)

    async def noop(address):
        return True

    C = "custom_components.beurer_bf500.coordinator."
    with (
        patch(C + "bluetooth.async_ble_device_from_address", return_value=object()),
        patch(C + "establish_connection", return_value=PairableScale(refused_reads=2)),
        patch(C + "bond_state", bond_state), patch(C + "trust", noop), patch(C + "forget", noop),
    ):
        async with AsyncExitStack() as stack:
            await coordinator._open(stack)
    assert "did not store the keys" in caplog.text


async def test_agent_registers_as_default_and_only_confirms_our_scale(monkeypatch):
    dbus_fast = pytest.importorskip("dbus_fast")
    import dbus_fast.aio

    from custom_components.beurer_bf500 import pairing

    exported, calls, codes = {}, [], []

    class Manager:
        async def call_register_agent(self, path, capability):
            calls.append(("register", capability))

        async def call_request_default_agent(self, path):
            calls.append(("default",))

        async def call_unregister_agent(self, path):
            calls.append(("unregister",))

    class Proxy:
        def get_interface(self, name):
            return Manager()

    class Bus:
        def __init__(self, **kwargs):
            pass

        async def connect(self):
            return self

        def export(self, path, interface):
            exported[path] = interface

        def get_proxy_object(self, name, path, node):
            return Proxy()

        def disconnect(self):
            calls.append(("disconnect",))

    monkeypatch.setattr(dbus_fast.aio, "MessageBus", Bus)
    async with pairing.PairingAgent(ADDRESS, codes.append):
        agent = exported[pairing.AGENT_PATH]
        signatures = {m.name: (m.in_signature, m.out_signature) for m in agent.introspect().methods}
        assert signatures["RequestConfirmation"] == ("ou", "")
        assert signatures["RequestPasskey"] == ("o", "u")
        agent.RequestConfirmation("/org/bluez/hci0/dev_AA_BB_CC_DD_EE_FF", 25566)
        with pytest.raises(dbus_fast.DBusError):
            agent.RequestConfirmation("/org/bluez/hci0/dev_11_22_33_44_55_66", 1)
    assert codes == ["025566"]  # shown with leading zeros, like on the scale
    assert calls == [("register", "KeyboardDisplay"), ("default",), ("unregister",), ("disconnect",)]


async def test_bond_helpers_read_trust_and_forget_only_our_scale(monkeypatch):
    dbus_fast = pytest.importorskip("dbus_fast")
    from dbus_fast import MessageType, Variant

    from custom_components.beurer_bf500 import pairing

    ours = "/org/bluez/hci0/dev_AA_BB_CC_DD_EE_FF"
    objects = {
        ours: {"org.bluez.Device1": {"Paired": Variant("b", True), "Bonded": Variant("b", True),
                                     "Trusted": Variant("b", False)}},
        "/org/bluez/hci0/dev_11_22_33_44_55_66": {"org.bluez.Device1": {"Paired": Variant("b", True)}},
        "/org/bluez/hci0": {"org.bluez.Adapter1": {}},
    }
    sent = []

    class Reply:
        message_type = MessageType.METHOD_RETURN

        def __init__(self, body):
            self.body = body

    class Bus:
        async def call(self, msg):
            sent.append((msg.path, msg.member, list(msg.body)))
            return Reply([objects] if msg.member == "GetManagedObjects" else [])

        def disconnect(self):
            pass

    async def bus():
        return Bus()

    monkeypatch.setattr(pairing, "_system_bus", bus)
    assert await pairing.bond_state("aa:bb:cc:dd:ee:ff") == {
        "path": ours, "paired": True, "bonded": True, "trusted": False}
    assert await pairing.trust("AA:BB:CC:DD:EE:FF")
    assert await pairing.forget("AA:BB:CC:DD:EE:FF")
    acts = [(path, member) for path, member, _ in sent if member != "GetManagedObjects"]
    assert acts == [(ours, "Set"), ("/org/bluez/hci0", "RemoveDevice")]
    assert sent[-1][2] == [ours]
    assert await pairing.bond_state("01:02:03:04:05:06") is None
