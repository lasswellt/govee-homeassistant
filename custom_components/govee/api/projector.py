"""Per-light frames of the H1811 projector (issue #326).

The projector has no single-light write. The Govee app uploads every light and
the bubble flow rate together, as one ptReal message:

``33 05 0c 01 01 <flow> 01``  settings, flow 0-100
``a3 <index> <17 bytes>``     light table; the last packet's index is ``ff``
``33 05 0c 00``               end of the upload

The ``a3`` data, joined, is ``01 <packet count> 40 <record count>`` and then
the records, zero padded. A colour record is ``00 <n> R G B <n light indices>``
and a brightness record ``01 <n> <0-100> <n light indices>``.

The projector reports the same values back in AWS IoT status frames:
``aa a5 <group 1-2>`` with four ``<brightness> R G B`` slots, and
``aa 05 0c 01 <flow> 01``.

The layout was read from two Tap-to-Run captures. Uploads built here were
checked on an H1811 over AWS IoT (Wi-Fi software 1.00.16, hardware 3.03.01).
"""

from __future__ import annotations

from collections.abc import Hashable, Iterable, Mapping

from ..models.state import ProjectorLight, RGBColor
from .ble_packet import build_packet, calculate_checksum

# Five ambient lights (0-4, clockwise from 12 o'clock) and the bubble light (5).
LIGHT_COUNT = 6

_MULTI_PACKET_PREFIX = 0xA3
_MULTI_PACKET_LAST = 0xFF
_MULTI_PACKET_DATA = 17
_LIGHT_TABLE = 0x40
_RECORD_COLOR = 0x00
_RECORD_BRIGHTNESS = 0x01
_MODE_PROJECTOR = 0x0C
_SLOTS_PER_GROUP = 4


def _records(record_type: int, values: Iterable[tuple[Hashable, bytes]]) -> list[list[int]]:
    """One record per distinct value, listing the lights that share it."""
    grouped: dict[bytes, list[int]] = {}
    for index, (_, value) in enumerate(values):
        grouped.setdefault(value, []).append(index)
    return [[record_type, len(indices), *value, *indices] for value, indices in grouped.items()]


def build_projector_frames(lights: Mapping[int, ProjectorLight], flow: int) -> list[bytes]:
    """Build the upload that sets all six lights and the bubble flow rate.

    Args:
        lights: Colour and brightness of every light, keyed 0-5.
        flow: Bubble flow rate, clamped to 0-100.

    Returns:
        The 20-byte frames, to be sent together in one ptReal message.

    Raises:
        KeyError: A light is missing.
    """
    ordered = [lights[index] for index in range(LIGHT_COUNT)]
    colors = [(index, bytes(light.color.as_tuple)) for index, light in enumerate(ordered)]
    levels = [(index, bytes([max(0, min(100, light.brightness))])) for index, light in enumerate(ordered)]
    records = _records(_RECORD_COLOR, colors) + _records(_RECORD_BRIGHTNESS, levels)

    body = [_LIGHT_TABLE, len(records)]
    for record in records:
        body.extend(record)
    # The two bytes ahead of the table (01, packet count) share the packets.
    packet_count = -(-(len(body) + 2) // _MULTI_PACKET_DATA)
    data = [0x01, packet_count, *body]
    table = [
        build_packet(
            [
                _MULTI_PACKET_PREFIX,
                _MULTI_PACKET_LAST if number == packet_count - 1 else number,
                *data[number * _MULTI_PACKET_DATA : (number + 1) * _MULTI_PACKET_DATA],
            ]
        )
        for number in range(packet_count)
    ]
    return [
        build_packet([0x33, 0x05, _MODE_PROJECTOR, 0x01, 0x01, max(0, min(100, flow)), 0x01]),
        *table,
        build_packet([0x33, 0x05, _MODE_PROJECTOR, 0x00]),
    ]


def parse_projector_status(frames: Iterable[bytes]) -> tuple[dict[int, ProjectorLight], int | None]:
    """Read lights and bubble flow rate from AWS IoT status frames.

    Only full 20-byte frames with a valid XOR checksum count.

    Args:
        frames: Decoded (not base64) frames from ``op.command``.

    Returns:
        The lights the frames carried (possibly none or only one group), and
        the flow rate, or None when no frame carried it.
    """
    lights: dict[int, ProjectorLight] = {}
    flow: int | None = None
    for frame in frames:
        if len(frame) != 20 or frame[0] != 0xAA or calculate_checksum(list(frame[:19])) != frame[19]:
            continue
        if frame[1] == 0x05 and frame[2] == _MODE_PROJECTOR and frame[4] <= 100:
            flow = frame[4]
        elif frame[1] == 0xA5 and frame[2] >= 1:
            for slot in range(_SLOTS_PER_GROUP):
                index = (frame[2] - 1) * _SLOTS_PER_GROUP + slot
                if index >= LIGHT_COUNT:
                    break
                brightness, red, green, blue = frame[3 + slot * 4 : 7 + slot * 4]
                if brightness <= 100:
                    lights[index] = ProjectorLight(RGBColor(red, green, blue), brightness)
    return lights, flow
