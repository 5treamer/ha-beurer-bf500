"""One-time Bluetooth pairing with the BF 500 on a Linux/BlueZ host (Home Assistant OS).

What the scale wants (seen from a Mac on 2026-11-12, see docs/PROTOCOL.md):

  * Right after connecting it sends a Security Request with MITM protection.
  * Pairing runs as LE Secure Connections "Numeric Comparison": both sides show the same
    six-digit code and both have to agree. On the scale that is the SET button; without it the
    pairing times out after 30 s and every read/write stays "Insufficient Authentication".
  * Once bonded, later connections are encrypted without anyone doing anything.

BlueZ only offers Numeric Comparison when a pairing agent with a display and yes/no is
registered. Home Assistant OS has none, so BlueZ falls back to "Just Works", which the scale
refuses. PairingAgent registers such an agent for the moment of pairing, agrees to the code
for exactly this scale and hands the code to a callback so it can be shown to the user.

No `from __future__ import annotations` here: the D-Bus signatures below are annotations.
"""

import logging
from collections.abc import Callable
from typing import Any

_LOGGER = logging.getLogger(__name__)

AGENT_PATH = "/org/homeassistant/beurer_bf500/agent"
AGENT_CAPABILITY = "KeyboardDisplay"
BLUEZ = "org.bluez"
AGENT_MANAGER_XML = """
<node>
  <interface name="org.bluez.AgentManager1">
    <method name="RegisterAgent">
      <arg name="agent" type="o" direction="in"/>
      <arg name="capability" type="s" direction="in"/>
    </method>
    <method name="UnregisterAgent">
      <arg name="agent" type="o" direction="in"/>
    </method>
    <method name="RequestDefaultAgent">
      <arg name="agent" type="o" direction="in"/>
    </method>
  </interface>
</node>
"""


def device_path_suffix(address: str) -> str:
    """BlueZ object paths end in dev_AA_BB_CC_DD_EE_FF."""
    return "dev_" + address.upper().replace(":", "_")


def is_our_device(device_path: str, address: str) -> bool:
    return device_path.rsplit("/", 1)[-1] == device_path_suffix(address)


class PairingUnavailable(Exception):
    """No BlueZ on this host (or no access to it): pairing has to happen some other way."""


class PairingAgent:
    """`async with PairingAgent(address, on_code):` - agrees to pairing with that one scale."""

    def __init__(self, address: str, on_code: Callable[[str], None]) -> None:
        self._address = address
        self._on_code = on_code
        self._bus: Any = None
        self._manager: Any = None

    async def __aenter__(self) -> "PairingAgent":
        try:
            from dbus_fast import BusType, DBusError
            from dbus_fast.aio import MessageBus
            from dbus_fast.introspection import Node
            from dbus_fast.service import ServiceInterface, method
        except ImportError as err:
            raise PairingUnavailable(f"dbus-fast is not available: {err}") from err

        address, on_code = self._address, self._on_code

        def check(device: str) -> None:
            if not is_our_device(device, address):
                _LOGGER.debug("Pairing request for another device refused: %s", device)
                raise DBusError("org.bluez.Error.Rejected", "not the BF 500")

        class Agent(ServiceInterface):
            def __init__(self) -> None:
                super().__init__("org.bluez.Agent1")

            @method()
            def Release(self) -> None:  # noqa: N802
                pass

            @method()
            def RequestConfirmation(self, device: "o", passkey: "u") -> None:  # noqa: N802, F821
                check(device)
                code = f"{passkey:06d}"
                _LOGGER.info(
                    "BF 500 pairing: code %s. Press SET on the scale now if it shows the same.",
                    code,
                )
                on_code(code)

            @method()
            def DisplayPasskey(self, device: "o", passkey: "u", entered: "q") -> None:  # noqa: N802, F821
                check(device)
                on_code(f"{passkey:06d}")

            @method()
            def RequestAuthorization(self, device: "o") -> None:  # noqa: N802, F821
                check(device)

            @method()
            def AuthorizeService(self, device: "o", uuid: "s") -> None:  # noqa: N802, F821
                check(device)

            @method()
            def RequestPinCode(self, device: "o") -> "s":  # noqa: N802, F821
                raise DBusError("org.bluez.Error.Rejected", "no PIN entry")

            @method()
            def RequestPasskey(self, device: "o") -> "u":  # noqa: N802, F821
                raise DBusError("org.bluez.Error.Rejected", "no passkey entry")

            @method()
            def DisplayPinCode(self, device: "o", pincode: "s") -> None:  # noqa: N802, F821
                check(device)

            @method()
            def Cancel(self) -> None:  # noqa: N802
                _LOGGER.debug("BlueZ cancelled the pairing request")

        try:
            self._bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
            self._bus.export(AGENT_PATH, Agent())
            proxy = self._bus.get_proxy_object(BLUEZ, "/org/bluez", Node.parse(AGENT_MANAGER_XML))
            self._manager = proxy.get_interface("org.bluez.AgentManager1")
            await self._manager.call_register_agent(AGENT_PATH, AGENT_CAPABILITY)
            # The scale asks for security itself right after connecting; BlueZ then takes the
            # default agent, not the agent of whoever calls Pair(). So be the default for now.
            await self._manager.call_request_default_agent(AGENT_PATH)
        except Exception as err:  # noqa: BLE001
            await self._close()
            raise PairingUnavailable(f"could not register a BlueZ pairing agent: {err}") from err
        _LOGGER.debug("BlueZ pairing agent registered for %s", address)
        return self

    async def __aexit__(self, *_exc: Any) -> None:
        if self._manager is not None:
            try:
                await self._manager.call_unregister_agent(AGENT_PATH)
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug("Could not unregister the pairing agent: %s", err)
        await self._close()

    async def _close(self) -> None:
        if self._bus is not None:
            try:
                self._bus.disconnect()
            except Exception:  # noqa: BLE001
                pass
        self._bus = None
        self._manager = None
