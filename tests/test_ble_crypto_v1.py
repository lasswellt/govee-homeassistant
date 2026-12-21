"""Known-answer vectors from govee-ble-local 1.10.0 (not self-generated)."""

import asyncio
from collections.abc import Callable
from unittest.mock import AsyncMock, MagicMock

from custom_components.govee.api import ble_crypto_v1 as v1
from custom_components.govee.api.ble_packet import build_packet

import pytest


@pytest.mark.parametrize(
    ("key", "plain", "sealed"),
    [
        (
            bytes(range(16)),
            bytes(range(20)),
            "0a940bb5416ef045f1c39458c653ea5af98d52ea",
        ),
        (
            bytes(range(16)),
            bytes.fromhex("3305000164000000000000000000000000000053"),
            "afbe63400610563b4637975f81ff25dbe99c40aa",
        ),
        (
            b"MakingLifeSmarte",
            bytes(range(20)),
            "f7945081941d0ddf2d77cfdd8907904878ff524c",
        ),
        (
            b"MakingLifeSmarte",
            bytes.fromhex("3305000164000000000000000000000000000053"),
            "51af858e749cf5511a8e051a986b285d68ee400c",
        ),
    ],
)
def test_reference_vectors(key: bytes, plain: bytes, sealed: str) -> None:
    """AES first block and per-frame RC4 tail match the independent reference."""
    cipher = v1.FrameCipher(key)
    assert cipher.wrap(plain).hex() == sealed
    assert cipher.unwrap(bytes.fromhex(sealed)) == plain
    assert cipher.wrap(plain).hex() == sealed  # RC4 restarts for every frame


async def test_handshake_then_acknowledged_write() -> None:
    """Both e7 steps use PSK; subsequent commands/replies use the device key."""
    psk = v1.FrameCipher(b"MakingLifeSmarte")
    key = bytes(range(16))
    cipher = v1.FrameCipher(key)
    client = MagicMock()
    notify: Callable[[object, bytearray], None] | None = None
    sent: list[bytes] = []

    async def subscribe(uuid: str, callback: Callable[[object, bytearray], None]) -> None:
        nonlocal notify
        notify = callback

    async def write(uuid: str, packet: bytes, response: bool) -> None:
        assert response is False
        decoder = psk if len(sent) < 2 else cipher
        plain = decoder.unwrap(packet)
        sent.append(plain)
        assert build_packet(list(plain[:19])) == plain
        reply = build_packet([0xE7, 1, *key]) if len(sent) == 1 else build_packet([0xE7, 2])
        if len(sent) > 2:
            reply = build_packet([0x33, plain[1], 0])
        assert notify is not None
        notify(None, bytearray(decoder.wrap(reply)))

    client.start_notify = AsyncMock(side_effect=subscribe)
    client.stop_notify = AsyncMock()
    client.write_gatt_char = AsyncMock(side_effect=write)
    session = await v1.async_establish_v1_session(client, "write", "notify")
    await session.async_write(client, "write", build_packet([0x33, 5, 0, 1, 100]))
    assert [frame[:2] for frame in sent] == [b"\xe7\x01", b"\xe7\x02", b"\x33\x05"]
    client.stop_notify.assert_not_awaited()


@pytest.mark.parametrize("key", [b"", bytes(15), bytes(17), bytes(32)])
def test_invalid_key(key: bytes) -> None:
    """The protocol requires exactly 16 bytes, even though AES allows 32."""
    with pytest.raises(ValueError, match="16 bytes"):
        v1.FrameCipher(key)


@pytest.mark.parametrize("length", [0, 19, 21])
def test_invalid_frame_length(length: int) -> None:
    """Never pad or truncate corrupt wire data."""
    cipher = v1.FrameCipher(bytes(16))
    with pytest.raises(ValueError, match="20 bytes"):
        cipher.wrap(bytes(length))
    with pytest.raises(ValueError, match="20 bytes"):
        cipher.unwrap(bytes(length))


@pytest.mark.parametrize("step", [1, 2])
async def test_handshake_timeout_unsubscribes(step: int) -> None:
    """Neither partial handshake may leave a notification handler behind."""
    psk = v1.FrameCipher(b"MakingLifeSmarte")
    callback: Callable[[object, bytearray], None] | None = None
    client = MagicMock()

    async def subscribe(uuid: str, handler: Callable[[object, bytearray], None]) -> None:
        nonlocal callback
        callback = handler

    async def write(uuid: str, packet: bytes, response: bool) -> None:
        assert callback is not None
        # Malformed, bad checksum and unrelated valid packets do not finish setup.
        callback(None, bytearray(b"short"))
        callback(None, bytearray(psk.wrap(bytes([1]) + bytes(19))))
        callback(None, bytearray(psk.wrap(build_packet([0x33, 1]))))
        if step == 2 and psk.unwrap(packet)[1] == 1:
            callback(None, bytearray(psk.wrap(build_packet([0xE7, 1, *bytes(range(16))]))))

    client.start_notify = AsyncMock(side_effect=subscribe)
    client.stop_notify = AsyncMock()
    client.write_gatt_char = AsyncMock(side_effect=write)
    with pytest.raises(TimeoutError):
        await v1.async_establish_v1_session(client, "write", "notify", timeout=0.001)
    client.stop_notify.assert_awaited_once_with("notify")


async def test_handshake_cancellation_unsubscribes() -> None:
    """Cancellation is a failed setup, not permission to send plaintext next time."""
    client = MagicMock()
    client.start_notify = AsyncMock()
    client.stop_notify = AsyncMock()
    client.write_gatt_char = AsyncMock(side_effect=asyncio.CancelledError)
    with pytest.raises(asyncio.CancelledError):
        await v1.async_establish_v1_session(client, "write", "notify")
    client.stop_notify.assert_awaited_once()


async def test_write_rejection_and_unrelated_reply() -> None:
    """Only the pending command's ack counts; nonzero status is a failure."""
    from bleak.exc import BleakError

    session = v1.GoveeBLEV1Session(bytes(16))
    client = MagicMock()

    async def write(uuid: str, packet: bytes, response: bool) -> None:
        session.on_frame(build_packet([0x33, 4, 0]))
        session.on_frame(build_packet([0x33, 5, 1]))
        session.on_frame(build_packet([0x33, 5, 0]))  # Duplicate cannot overwrite refusal.

    client.write_gatt_char = AsyncMock(side_effect=write)
    with pytest.raises(BleakError, match="rejected"):
        await session.async_write(client, "write", build_packet([0x33, 5]))
    assert session._pending is None
    session.on_frame(build_packet([0x33, 5]))  # Idle push is ignored.


async def test_write_timeout_clears_pending() -> None:
    """GATT success alone never means that the command was accepted."""
    session = v1.GoveeBLEV1Session(bytes(16))
    client = MagicMock()
    client.write_gatt_char = AsyncMock()
    with pytest.raises(TimeoutError):
        await session.async_write(client, "write", build_packet([0x33, 5]), timeout=0.001)
    assert session._pending is None
