"""Govee v1 AES-ECB/RC4 frame cipher (aes_rc4_psk).

Ported from govee-ble-local 1.10.0, crypto.py, transport/handshake.py and
transport/connection.py, by Brady Woods. This vendor-mandated legacy cipher is not authenticated;
checksums detect corruption, not tampering. Keys must never be logged.

MIT License

Copyright (c) 2026 Brady Woods

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
from collections.abc import Callable

from bleak import BleakClient
from bleak.exc import BleakError
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from .ble_packet import build_packet

# Fixed vendor protocol key, not a household credential.
_PSK = b"MakingLifeSmarte"


class FrameCipher:
    """Bind AES-ECB and a restarting RC4 tail keystream to one 16-byte key."""

    def __init__(self, key: bytes) -> None:
        """Initialize the vendor cipher, rejecting non-128-bit keys."""
        if len(key) != 16:
            raise ValueError("Govee v1 keys must be 16 bytes")
        self._aes = Cipher(algorithms.AES(key), modes.ECB())
        state = list(range(256))
        j = 0
        for i in range(256):
            j = (j + state[i] + key[i % len(key)]) & 0xFF
            state[i], state[j] = state[j], state[i]
        self._ksa = tuple(state)

    def _tail(self, data: bytes) -> bytes:
        """Restart RC4 for each frame, as the vendor's Safe.g does."""
        state = list(self._ksa)
        out = bytearray()
        i = j = 0
        for byte in data:
            i = (i + 1) & 0xFF
            j = (j + state[i]) & 0xFF
            state[i], state[j] = state[j], state[i]
            out.append(byte ^ state[(state[i] + state[j]) & 0xFF])
        return bytes(out)

    def wrap(self, frame: bytes) -> bytes:
        """Encrypt exactly one 20-byte frame, without padding."""
        if len(frame) != 20:
            raise ValueError("Govee v1 frames must be 20 bytes")
        context = self._aes.encryptor()
        return context.update(frame[:16]) + context.finalize() + self._tail(frame[16:])

    def unwrap(self, packet: bytes) -> bytes:
        """Decrypt exactly one 20-byte notification."""
        if len(packet) != 20:
            raise ValueError("Govee v1 frames must be 20 bytes")
        context = self._aes.decryptor()
        return context.update(packet[:16]) + context.finalize() + self._tail(packet[16:])


class GoveeBLEV1Session(FrameCipher):
    """One link's cipher and one outstanding ack (serialized by the caller)."""

    def __init__(self, key: bytes) -> None:
        """Hold session material only for the lifetime of the owning link."""
        super().__init__(key)
        self._pending: tuple[int, asyncio.Future[bytes]] | None = None
        self._pending_query: tuple[bytes, asyncio.Future[bytes], Callable[[bytes], bool] | None] | None = None
        # Receives read replies and unsolicited ``ee`` notifications in the
        # order they arrive, so an older reply can't overwrite a newer push.
        self.on_report: Callable[[bytes], None] | None = None

    def on_frame(self, frame: bytes) -> None:
        """Match a validated command ack or read reply; report replies and ``ee`` pushes."""
        pending = self._pending
        if pending is not None and not pending[1].done() and frame[:2] == bytes([0x33, pending[0]]):
            pending[1].set_result(frame)
            return
        query = self._pending_query
        if (
            query is not None
            and not query[1].done()
            and frame[: len(query[0])] == query[0]
            and (query[2] is None or query[2](frame))
        ):
            query[1].set_result(frame)
        elif frame[0] != 0xEE:
            return
        if self.on_report is not None:
            self.on_report(frame)

    async def async_query(
        self,
        client: BleakClient,
        write_uuid: str,
        prefix: bytes,
        *,
        timeout: float = 3.0,
        accept: Callable[[bytes], bool] | None = None,
    ) -> bytes:
        """Send a read request and return the reply that echoes ``prefix``.

        Args:
            client: Connected client that negotiated this session.
            write_uuid: Control characteristic.
            prefix: Request bytes the reply starts with (e.g. ``aa a9 03``).
            timeout: Reply deadline in seconds.
            accept: Optional check on the reply body, so an echo of the
                request or an unknown layout doesn't consume the read.

        Raises:
            TimeoutError: No matching reply; caller must disconnect before reuse.
        """
        reply: asyncio.Future[bytes] = asyncio.get_running_loop().create_future()
        self._pending_query = (prefix, reply, accept)
        try:
            async with asyncio.timeout(timeout):
                await client.write_gatt_char(write_uuid, self.wrap(build_packet(list(prefix))), response=False)
                return await reply
        finally:
            self._pending_query = None
            reply.cancel()

    def on_disconnected(self) -> None:
        """Fail the outstanding ack immediately when its owning GATT link drops."""
        if self._pending is not None and not self._pending[1].done():
            self._pending[1].set_exception(BleakError("Disconnected during Govee v1 command"))
        if self._pending_query is not None and not self._pending_query[1].done():
            self._pending_query[1].set_exception(BleakError("Disconnected during Govee v1 read"))

    async def async_write(self, client: BleakClient, write_uuid: str, frame: bytes, *, timeout: float = 6.0) -> None:
        """Send once and require a successful command ack, not just a GATT write.

        Args:
            client: Connected client that negotiated this session.
            write_uuid: Control characteristic.
            frame: Plaintext 20-byte command.
            timeout: Ack deadline in seconds.

        Raises:
            BleakError: Device refused the command.
            TimeoutError: No matching ack; caller must disconnect before reuse.
        """
        packet = self.wrap(frame)
        reply: asyncio.Future[bytes] = asyncio.get_running_loop().create_future()
        self._pending = (frame[1], reply)
        try:
            async with asyncio.timeout(timeout):
                await client.write_gatt_char(write_uuid, packet, response=False)
                ack = await reply
            if ack[2] != 0:
                raise BleakError("Govee v1 command rejected")
        finally:
            self._pending = None
            reply.cancel()
            if not reply.cancelled():
                reply.exception()  # Retrieve if the disconnect and GATT write both failed.


async def async_establish_v1_session(
    client: BleakClient,
    write_uuid: str,
    notify_uuid: str,
    *,
    timeout: float = 10.0,
    on_report: Callable[[bytes], None] | None = None,
) -> GoveeBLEV1Session:
    """Negotiate e7 01 / e7 02 with PSK, then keep session notifications active.

    The device chooses the key in reply bytes 2:18. Both steps, including the
    confirmation ack, use PSK, not that key. Each request fills all 17 available
    payload bytes randomly, matching Controller4Aes. A failed/cancelled setup
    removes its subscription; the owner must also drop the connection.

    Args:
        client: Connected Bleak client.
        write_uuid: Control characteristic.
        notify_uuid: Notification characteristic.
        timeout: Deadline per handshake step, including the write.
        on_report: Installed on the session the moment the device confirms
            it, so a status notification right behind the final ack is kept.

    Returns:
        Cipher and ack receiver scoped to this connection.
    """
    psk = FrameCipher(_PSK)
    session: GoveeBLEV1Session | None = None
    pending: tuple[int, asyncio.Future[bytes]] | None = None
    key = b""

    def on_notify(_sender: object, data: bytearray) -> None:
        nonlocal key, session
        try:
            frame = (session or psk).unwrap(bytes(data))
        except ValueError:
            return
        if build_packet(list(frame[:19])) != frame:
            return
        if session is not None:
            session.on_frame(frame)
        elif pending is not None and not pending[1].done() and frame[:2] == bytes([0xE7, pending[0]]):
            if pending[0] == 1:
                key = frame[2:18]
            else:
                # Switch ciphers in the same callback that sees the confirmation,
                # so the next notification is already read with the session key.
                session = GoveeBLEV1Session(key)
                session.on_report = on_report
            pending[1].set_result(frame)

    try:
        await client.start_notify(notify_uuid, on_notify)
        for step in (1, 2):
            reply: asyncio.Future[bytes] = asyncio.get_running_loop().create_future()
            pending = (step, reply)
            request = build_packet([0xE7, step, *os.urandom(17)])
            try:
                async with asyncio.timeout(timeout):
                    await client.write_gatt_char(write_uuid, psk.wrap(request), response=False)
                    await reply
            finally:
                reply.cancel()
        if session is None:  # pragma: no cover - step 2 resolves only after setting it
            raise BleakError("Govee v1 handshake finished without a session")
        return session
    except BaseException:
        with contextlib.suppress(Exception):
            await client.stop_notify(notify_uuid)
        raise
