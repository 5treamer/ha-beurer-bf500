"""A stand-in for a connected bleak client that answers like a BF 500."""

import asyncio

from custom_components.beurer_bf500 import protocol as p

from .helpers import ucp


class FakeScale:
    """users: {slot: (pin, [payloads as (char_uuid, bytes)])}"""

    def __init__(self, users, extra_after_consent=None, has_body=True):
        self.users = users
        self.extra = extra_after_consent or {}
        self.handlers = {}
        self.writes = []
        self.has_body = has_body
        self.services = self
        self.free_slot = None
        self.db_increment = 5
        self.user_list = []
        self.live = []  # sent when the weighing in progress finishes (after 0xFFF4 <- 00)
        self.paired_after_reads = 0  # battery reads refused before the link counts as paired
        self.is_connected = True

    # services.get_characteristic
    def get_characteristic(self, uuid):
        if uuid == p.CHAR_BODY_COMPOSITION_MEASUREMENT and not self.has_body:
            return None
        return object()

    async def start_notify(self, uuid, handler):
        self.handlers[uuid] = handler

    async def stop_notify(self, uuid):
        self.handlers.pop(uuid, None)

    async def read_gatt_char(self, uuid):
        if uuid == p.CHAR_BATTERY_LEVEL:
            if self.paired_after_reads > 0:
                self.paired_after_reads -= 1
                raise PermissionError("GATT Protocol Error: Insufficient Authentication")
            return bytearray([87])
        if uuid == p.CHAR_DATABASE_CHANGE_INCREMENT:
            return bytearray(self.db_increment.to_bytes(4, "little"))
        raise KeyError(uuid)

    def _send(self, uuid, data):
        asyncio.get_running_loop().call_soon(self.handlers[uuid], None, bytearray(data))

    async def write_gatt_char(self, uuid, data, response=True):
        data = bytes(data)
        self.writes.append((uuid, data))
        if uuid == p.CHAR_BEURER_USER_LIST:
            for entry in self.user_list:
                self._send(uuid, entry)
            self._send(uuid, b"\x01")
            return
        if uuid == p.CHAR_BEURER_TAKE_MEASUREMENT:
            live, self.live = self.live, []
            for char, payload in live:
                self._send(char, payload)
            return
        if uuid != p.CHAR_USER_CONTROL_POINT:
            return
        op = data[0]
        if op == p.UCP_CONSENT:
            slot, pin = data[1], int.from_bytes(data[2:4], "little")
            user = self.users.get(slot)
            if user is None or user[0] != pin:
                self._send(uuid, ucp(op, p.UCP_RESULT_NOT_AUTHORIZED))
                return
            self._send(uuid, ucp(op, p.UCP_RESULT_SUCCESS))
            for char, payload in list(user[1]) + list(self.extra.get(slot, [])):
                self._send(char, payload)
        elif op == p.UCP_REGISTER_NEW_USER:
            if self.free_slot is None:
                self._send(uuid, ucp(op, p.UCP_RESULT_FAILED))
                return
            pin = int.from_bytes(data[1:3], "little")
            self.users[self.free_slot] = (pin, [])
            self._send(uuid, ucp(op, p.UCP_RESULT_SUCCESS, self.free_slot))
