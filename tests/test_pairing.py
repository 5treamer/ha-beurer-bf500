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

ADDRESS = "D8:0B:CB:5C:94:DA"


def test_agent_only_answers_for_our_scale():
    assert device_path_suffix(ADDRESS) == "dev_D8_0B_CB_5C_94_DA"
    assert is_our_device("/org/bluez/hci0/dev_D8_0B_CB_5C_94_DA", ADDRESS)
    assert is_our_device("/org/bluez/hci1/dev_D8_0B_CB_5C_94_DA", ADDRESS.lower())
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


async def _open(coordinator, scale):
    with (
        patch("custom_components.beurer_bf500.coordinator.bluetooth.async_ble_device_from_address",
              return_value=object()),
        patch("custom_components.beurer_bf500.coordinator.establish_connection",
              return_value=scale),
    ):
        async with AsyncExitStack() as stack:
            return await coordinator._open(stack)


async def test_bonded_scale_needs_no_pairing(hass, coordinator):
    scale = PairableScale(refused_reads=0)
    await _open(coordinator, scale)
    assert scale.pair_calls == 0 and scale.disconnected


async def test_unpaired_scale_is_paired_once_set_is_pressed(hass, coordinator, monkeypatch):
    monkeypatch.setattr(session_mod, "ACCESS_RETRY", 0.01)
    scale = PairableScale(refused_reads=3)  # refused until SET was pressed
    await _open(coordinator, scale)
    assert scale.pair_calls == 1
    assert ir.async_get(hass).async_get_issue(DOMAIN, "pairing_failed") is None


async def test_pairing_that_never_completes_raises_and_tells_the_user(hass, coordinator, monkeypatch):
    monkeypatch.setattr(session_mod, "ACCESS_RETRY", 0.01)
    monkeypatch.setattr("custom_components.beurer_bf500.coordinator.PAIRING_WAIT", 0.05)
    scale = PairableScale(refused_reads=10_000)
    with pytest.raises(NotPairedError):
        await _open(coordinator, scale)
    assert scale.disconnected
    assert ir.async_get(hass).async_get_issue(DOMAIN, "pairing_failed") is not None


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
        agent.RequestConfirmation("/org/bluez/hci0/dev_D8_0B_CB_5C_94_DA", 25566)
        with pytest.raises(dbus_fast.DBusError):
            agent.RequestConfirmation("/org/bluez/hci0/dev_11_22_33_44_55_66", 1)
    assert codes == ["025566"]  # shown with leading zeros, like on the scale
    assert calls == [("register", "KeyboardDisplay"), ("default",), ("unregister",), ("disconnect",)]
