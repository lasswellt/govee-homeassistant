"""BLE packet construction for Govee devices.

Builds 20-byte BLE packets that can be sent via the AWS IoT MQTT
ptReal (passthrough real) command to control device features not
exposed via the REST API.

Packet format:
- Bytes 0-18: Command data (padded with 0x00)
- Byte 19: XOR checksum of bytes 0-18

Music Mode packet:
- Byte 0: 0x33 (standard command prefix)
- Byte 1: 0x05 (color/mode command)
- Byte 2: 0x01 (music mode indicator)
- Byte 3: enabled (0x01=on, 0x00=off)
- Byte 4: sensitivity (0-100)
"""

from __future__ import annotations

import base64

from ..const import PTREAL_ZONE_MAX_KELVIN, PTREAL_ZONE_MIN_KELVIN
from ..models.state import RGBColor

# Music mode packet constants
MUSIC_PACKET_PREFIX = 0x33
MUSIC_MODE_COMMAND = 0x05
MUSIC_MODE_INDICATOR = 0x01

# DreamView (Video/Movie Mode) packet constants
DREAMVIEW_COMMAND = 0x05  # Same as music mode command byte
DREAMVIEW_INDICATOR = 0x00  # Video mode indicator (0x04 is a scene preset!)
DREAMVIEW_SEGMENTS_ALL = 0x01  # 0x00 = partial, 0x01 = all segments
DREAMVIEW_STYLE_MOVIE = 0x00  # 0x00 = movie, 0x01 = game
DREAMVIEW_SATURATION_MAX = 0x64  # Saturation, 0x00-0x64
# Per-model ON frames that replace the generic one. Models with several sync
# modes have theirs in DREAMVIEW_SYNC_MODE_FRAMES: the H6099 enters video mode on
# the generic frame but shows nothing (the app lists neither Part nor All, #241),
# and on the H605C the generic frame is the single-colour style (#382).
DREAMVIEW_FRAME_OVERRIDES: dict[str, tuple[int, ...]] = {
    # AI Sync Box 2: same layout as the H6099 (byte 5 = saturation, 0x50 = 80%). The short frame left neither
    # Part nor All selected and the backlight one solid colour; this one restores Part sync (owner-verified 2026-12-05).
    "H6604": (0x33, 0x05, 0x00, 0x01, 0x08, 0x50, 0x00, 0x02),
}

# Bytes 5-12 of every H605C video frame captured (#382): 0x64 is probably the
# saturation, the rest is not decoded.
_H605C_VIDEO_SETTINGS: tuple[int, ...] = (0x64, 0x00, 0x01, 0x00, 0x32, 0x32, 0x32, 0x32)

# Sync modes the app offers, per model: Part (zone aware) or All (average
# screen colour), each as Movie (smooth) or Game (fast). Byte 3 is Movie 00 /
# Game 01 and byte 4 Part 08 / All 09; all four frames were posted and used
# by an H6099 owner (#241). The DreamView switch sends the chosen mode's frame.
DREAMVIEW_SYNC_MODE_FRAMES: dict[str, dict[str, tuple[int, ...]]] = {
    "H6099": {
        "part_movie": (0x33, 0x05, 0x00, 0x00, 0x08, 0x64, 0x00, 0x02),
        "part_game": (0x33, 0x05, 0x00, 0x01, 0x08, 0x64, 0x00, 0x02),
        "all_movie": (0x33, 0x05, 0x00, 0x00, 0x09, 0x64, 0x00, 0x02),
        "all_game": (0x33, 0x05, 0x00, 0x01, 0x09, 0x64, 0x00, 0x02),
    },
    # Byte 3 is the style (Vivid 00 / Single colour 01 / Smooth 02) and byte 4
    # Movie 00 / Game 01; all six sent and read back on an H605C (#382). The
    # rest are that light's own settings, see VIDEO_FRAME_READBACK_SKUS.
    "H605C": {
        "vivid_movie": (0x33, 0x05, 0x00, 0x00, 0x00, *_H605C_VIDEO_SETTINGS),
        "vivid_game": (0x33, 0x05, 0x00, 0x00, 0x01, *_H605C_VIDEO_SETTINGS),
        "smooth_movie": (0x33, 0x05, 0x00, 0x02, 0x00, *_H605C_VIDEO_SETTINGS),
        "smooth_game": (0x33, 0x05, 0x00, 0x02, 0x01, *_H605C_VIDEO_SETTINGS),
        "single_color_movie": (0x33, 0x05, 0x00, 0x01, 0x00, *_H605C_VIDEO_SETTINGS),
        "single_color_game": (0x33, 0x05, 0x00, 0x01, 0x01, *_H605C_VIDEO_SETTINGS),
    },
}
# The mode the DreamView switch starts in until one is chosen or reported.
DREAMVIEW_DEFAULT_SYNC_MODES: dict[str, str] = {"H6099": "part_game", "H605C": "vivid_movie"}
# Models whose ``aa 05 00`` report mirrors the command: bytes 3-4 name the sync
# mode, and bytes 5-18 hold settings made in the Govee app (saturation and
# others not decoded), which a mode change must send back unchanged (#382).
VIDEO_FRAME_READBACK_SKUS: frozenset[str] = frozenset({"H605C"})
DIY_MODE_INDICATOR = 0x0A  # DIY mode indicator

# DIY style name to value mapping for select entity
DIY_STYLE_NAMES: dict[str, int] = {
    "Fade": 0x00,
    "Jumping": 0x01,
    "Flicker": 0x02,
    "Marquee": 0x03,
    "Music": 0x04,
}


def calculate_checksum(data: list[int]) -> int:
    """Calculate XOR checksum of all bytes.

    Args:
        data: List of byte values to checksum.

    Returns:
        XOR of all bytes, masked to 8 bits.
    """
    checksum = 0
    for byte in data:
        checksum ^= byte
    return checksum & 0xFF


def build_packet(data: list[int]) -> bytes:
    """Build a 20-byte BLE packet with checksum.

    Pads the data to 19 bytes and appends XOR checksum.

    Args:
        data: Command bytes (will be padded to 19 bytes).

    Returns:
        20-byte packet as bytes.
    """
    packet = list(data)

    # Pad to 19 bytes
    while len(packet) < 19:
        packet.append(0x00)

    # Truncate if too long
    packet = packet[:19]

    # Append checksum
    packet.append(calculate_checksum(packet))

    return bytes(packet)


def build_music_mode_packet(enabled: bool, sensitivity: int = 50) -> bytes:
    """Build music mode control packet.

    Args:
        enabled: True to enable music mode, False to disable.
        sensitivity: Microphone sensitivity 0-100.

    Returns:
        20-byte BLE packet for music mode command.
    """
    # Clamp sensitivity to valid range
    sensitivity = max(0, min(100, sensitivity))

    # Build command data
    # Packet: 33 05 01 [ENABLED] [SENSITIVITY] ...
    data = [
        MUSIC_PACKET_PREFIX,  # 0x33 - Standard command prefix
        MUSIC_MODE_COMMAND,  # 0x05 - Color/mode command
        MUSIC_MODE_INDICATOR,  # 0x01 - Music mode indicator
        0x01 if enabled else 0x00,  # Enabled state
        sensitivity,  # Sensitivity 0-100
    ]

    return build_packet(data)


# Music mode as the Govee app writes it (sub-mode 0x13, the app's
# SubModeMusicV3). Layout per teh-hippo/ha-govee-led-ble, decompiled from the
# Android app 7.6.01 and captured on the H617A/H6099/H6199/H6102:
#   33 05 13 <effect> <sensitivity 0-100> [<style> <fixed colour> <R G B>]
# The bracketed tail exists only for the four legacy effects. An H612F status
# frame confirms the shape: aa 05 13 31 19 = Shiny at sensitivity 25 (#215).
MUSIC_V3_INDICATOR = 0x13
MUSIC_V3_LEGACY_EFFECTS = frozenset({0x03, 0x04, 0x05, 0x06})
# The Developer API's musicMode values are per-model list positions (the
# H612F lists Rhythm=0, Shiny=2), so the effect is matched by name. Keys are
# lowercased with non-letters removed; "energic" is the API's own spelling.
MUSIC_V3_EFFECT_CODES: dict[str, int] = {
    "rhythm": 0x03,
    "spectrum": 0x04,
    "energic": 0x05,
    "energetic": 0x05,
    "rolling": 0x06,
    "bloom": 0x30,
    "shiny": 0x31,
    "separation": 0x32,
    "hopping": 0x33,
    "pianokeys": 0x34,
    "fountain": 0x35,
    "dayandnight": 0x37,
}


def music_v3_effect_code(name: str) -> int | None:
    """App effect code for a Developer-API music mode name, or None if unknown."""
    key = "".join(ch for ch in name.lower() if ch.isalpha())
    return MUSIC_V3_EFFECT_CODES.get(key)


def build_music_mode_v3_packet(effect_code: int, sensitivity: int) -> bytes:
    """Build the app's music-mode selector frame.

    Legacy effects get the dynamic style and automatic colour; newer effects
    carry only the effect and sensitivity and play the palette the device
    already holds.

    Args:
        effect_code: App effect code (see ``MUSIC_V3_EFFECT_CODES``).
        sensitivity: Microphone sensitivity 0-100.

    Returns:
        20-byte BLE packet.
    """
    data = [
        MUSIC_PACKET_PREFIX,
        MUSIC_MODE_COMMAND,
        MUSIC_V3_INDICATOR,
        effect_code & 0xFF,
        max(0, min(100, sensitivity)),
    ]
    if effect_code in MUSIC_V3_LEGACY_EFFECTS:
        data.extend([0x00, 0x00])  # dynamic style, no fixed colour
    return build_packet(data)


# H1232 "Ceiling Light Pro" ptReal segment frames (issue #223). The fixture has
# 17 internal segments (1-16 = RGBIC ring, 17 = main panel) behind a single
# 4-byte little-endian bitmask (the 4th byte is the old pad, #310), bit i = internal segment i+1 (bits 0-15 =
# ring, bit 16 = main panel). Verified visually on hardware with
# ``send_raw_ptreal``, frames before the ``build_packet`` checksum:
#   ring + panel green:          33 05 15 01 00 FF 00 00 00 00 00 00 FF FF 01
#   segments 14-16 + panel red:  33 05 15 01 FF 00 00 00 00 00 00 00 00 E0 01
#   panel only blue:             33 05 15 01 00 00 FF 00 00 00 00 00 00 00 01
#   ring only at 10 %:           33 05 15 02 0A FF FF 00
SEGMENT_PTREAL_COMMAND = 0x05
SEGMENT_PTREAL_INDICATOR = 0x15
SEGMENT_PTREAL_COLOR_OP = 0x01
SEGMENT_PTREAL_BRIGHTNESS_OP = 0x02

# Ceiling Light Pro light-zone switch (H1252, issue #223): ``33 30 <zone> <on>``
# switches one zone; the device reports both as ``aa 30 <main> <ring>``.
LIGHT_ZONE_PTREAL_COMMAND = 0x30
LIGHT_ZONE_MAIN = 0x00
LIGHT_ZONE_RING = 0x01


def build_segment_color_ptreal(rgb: RGBColor, mask: int) -> list[int]:
    """Build the masked ptReal segment colour frame data (H1232, issue #223).

    Args:
        rgb: Target colour.
        mask: 4-byte little-endian segment bitmask, bit i = internal
              segment i+1 (bits 0-15 = ring, bit 16 = main panel; the
              H7038 uses bits 0-29 for its 30 bulbs, #310).

    Returns:
        Packet data bytes (before ``build_packet`` padding/checksum).
    """
    return [
        MUSIC_PACKET_PREFIX,  # 0x33
        SEGMENT_PTREAL_COMMAND,  # 0x05
        SEGMENT_PTREAL_INDICATOR,  # 0x15
        SEGMENT_PTREAL_COLOR_OP,  # 0x01
        rgb.r,
        rgb.g,
        rgb.b,
        0x00,
        0x00,
        0x00,
        0x00,
        0x00,
        mask & 0xFF,
        (mask >> 8) & 0xFF,
        (mask >> 16) & 0xFF,
        (mask >> 24) & 0xFF,
    ]


def build_segment_brightness_ptreal(pct: int, mask: int) -> list[int]:
    """Build the masked ptReal segment brightness frame data (H1232, issue #223).

    Args:
        pct: Brightness percentage, clamped to 0-100.
        mask: 3-byte little-endian segment bitmask, bit i = internal
              segment i+1 (bits 0-15 = ring, bit 16 = main panel).

    Returns:
        Packet data bytes (before ``build_packet`` padding/checksum).
    """
    pct = max(0, min(100, pct))
    return [
        MUSIC_PACKET_PREFIX,  # 0x33
        SEGMENT_PTREAL_COMMAND,  # 0x05
        SEGMENT_PTREAL_INDICATOR,  # 0x15
        SEGMENT_PTREAL_BRIGHTNESS_OP,  # 0x02
        pct,
        mask & 0xFF,
        (mask >> 8) & 0xFF,
        (mask >> 16) & 0xFF,
    ]


def build_segment_color_temp_ptreal(kelvin: int, white: RGBColor, mask: int) -> list[int]:
    """Build the masked ptReal segment colour-temperature frame data (H1252, issue #223).

    Same layout as ``build_segment_color_ptreal``, but the five bytes after
    the colour carry the colour temperature (big-endian Kelvin) and its RGB
    white point, with the colour itself full white. Verified on an H1252
    (6500 K and 2700 K on the main panel and the ring, from holger-dunst).

    Args:
        kelvin: Colour temperature, clamped to PTREAL_ZONE_MIN_KELVIN -
                PTREAL_ZONE_MAX_KELVIN.
        white: RGB approximation of ``kelvin``.
        mask: 4-byte little-endian segment bitmask, as for
              ``build_segment_color_ptreal``.

    Returns:
        Packet data bytes (before ``build_packet`` padding/checksum).
    """
    kelvin = max(PTREAL_ZONE_MIN_KELVIN, min(PTREAL_ZONE_MAX_KELVIN, int(kelvin)))
    return [
        MUSIC_PACKET_PREFIX,  # 0x33
        SEGMENT_PTREAL_COMMAND,  # 0x05
        SEGMENT_PTREAL_INDICATOR,  # 0x15
        SEGMENT_PTREAL_COLOR_OP,  # 0x01
        0xFF,
        0xFF,
        0xFF,
        (kelvin >> 8) & 0xFF,
        kelvin & 0xFF,
        white.r,
        white.g,
        white.b,
        mask & 0xFF,
        (mask >> 8) & 0xFF,
        (mask >> 16) & 0xFF,
        (mask >> 24) & 0xFF,
    ]


def build_light_zone_ptreal(zone: int, on: bool) -> list[int]:
    """Build the ptReal light-zone on/off frame data (H1252, issue #223).

    Args:
        zone: ``LIGHT_ZONE_MAIN`` (main panel) or ``LIGHT_ZONE_RING`` (ring).
        on: True to light the zone, False to switch it off.

    Returns:
        Packet data bytes (before ``build_packet`` padding/checksum).

    Raises:
        ValueError: ``zone`` is neither zone.
    """
    if zone not in (LIGHT_ZONE_MAIN, LIGHT_ZONE_RING):
        raise ValueError(f"unknown light zone {zone}")
    return [
        MUSIC_PACKET_PREFIX,  # 0x33
        LIGHT_ZONE_PTREAL_COMMAND,  # 0x30
        zone,
        0x01 if on else 0x00,
    ]


def build_side_light_color_ptreal(rgb: RGBColor, mask: int, kelvin: int = 0) -> list[int]:
    """Build the H60B0 side-light segment colour frame data: ``33 05 2c 02 01 R G B <Kelvin> <mask>``.

    From the H60B0 frame table posted on #211; verified on an H60B0 (2026-12).
    For a colour the Kelvin bytes are ``00 00``; for a colour temperature the
    app sends the temperature (big-endian) with an RGB approximation of it.

    Args:
        rgb: Target colour, or the RGB approximation of ``kelvin``.
        mask: 2-byte little-endian segment bitmask, bit i = segment i.
        kelvin: Colour temperature, or 0 for a plain colour.

    Returns:
        Packet data bytes (before ``build_packet`` padding/checksum).
    """
    return [
        MUSIC_PACKET_PREFIX,
        0x05,
        0x2C,
        0x02,
        0x01,
        rgb.r,
        rgb.g,
        rgb.b,
        (kelvin >> 8) & 0xFF,
        kelvin & 0xFF,
        mask & 0xFF,
        (mask >> 8) & 0xFF,
    ]


def build_side_light_brightness_ptreal(pct: int, mask: int) -> list[int]:
    """Build the H60B0 side-light segment brightness frame data: ``33 05 2c 02 02 <1-100> <mask>``.

    From the H60B0 frame table posted on #211, which gives the range as 1-100;
    verified on an H60B0 (2026-12).

    Args:
        pct: Brightness percentage, clamped to 1-100.
        mask: 2-byte little-endian segment bitmask, bit i = segment i.

    Returns:
        Packet data bytes (before ``build_packet`` padding/checksum).
    """
    return [MUSIC_PACKET_PREFIX, 0x05, 0x2C, 0x02, 0x02, max(1, min(100, pct)), mask & 0xFF, (mask >> 8) & 0xFF]


def build_ripple_color_ptreal(rgb: RGBColor, kelvin: int = 0) -> list[int]:
    """Build the H60B0 ripple light colour frame data: ``33 05 2c 01 01 R G B <Kelvin>``.

    From the H60B0 frame table posted on #211. For a colour the Kelvin bytes
    are ``00 00``; for a colour temperature the app sends the temperature
    (big-endian) with an RGB approximation of it.

    Args:
        rgb: Colour, or the RGB approximation of ``kelvin``.
        kelvin: Colour temperature, or 0 for a plain colour.

    Returns:
        Packet data bytes (before ``build_packet`` padding/checksum).
    """
    return [MUSIC_PACKET_PREFIX, 0x05, 0x2C, 0x01, 0x01, rgb.r, rgb.g, rgb.b, (kelvin >> 8) & 0xFF, kelvin & 0xFF]


def build_ripple_brightness_ptreal(pct: int) -> list[int]:
    """Build the H60B0 ripple light brightness frame data: ``33 05 2c 01 02 <1-100>``.

    From the H60B0 frame table posted on #211.

    Args:
        pct: Brightness percentage, clamped to 1-100.

    Returns:
        Packet data bytes (before ``build_packet`` padding/checksum).
    """
    return [MUSIC_PACKET_PREFIX, 0x05, 0x2C, 0x01, 0x02, max(1, min(100, pct))]


def build_bottom_color_temp_ptreal(kelvin: int) -> list[int]:
    """Build the H60B0 bottom light colour-temperature frame data: ``33 05 2c 03 01 <Kelvin>``.

    From the H60B0 frame table posted on #211. Unlike the ripple and side
    frames there are no RGB bytes: per the table's author, sending them, or a
    temperature outside 2700-6500 K, blacks the lamp out.

    Args:
        kelvin: Colour temperature, clamped to PTREAL_ZONE_MIN_KELVIN - PTREAL_ZONE_MAX_KELVIN.

    Returns:
        Packet data bytes (before ``build_packet`` padding/checksum).
    """
    kelvin = max(PTREAL_ZONE_MIN_KELVIN, min(PTREAL_ZONE_MAX_KELVIN, int(kelvin)))
    return [MUSIC_PACKET_PREFIX, 0x05, 0x2C, 0x03, 0x01, (kelvin >> 8) & 0xFF, kelvin & 0xFF]


def build_bottom_brightness_ptreal(pct: int) -> list[int]:
    """Build the H60B0 bottom light brightness frame data: ``33 05 2c 03 02 <1-100>``.

    From the H60B0 frame table posted on #211.

    Args:
        pct: Brightness percentage, clamped to 1-100.

    Returns:
        Packet data bytes (before ``build_packet`` padding/checksum).
    """
    return [MUSIC_PACKET_PREFIX, 0x05, 0x2C, 0x03, 0x02, max(1, min(100, pct))]


# Glide Lively side switch (H610A, #355): ``33 33 <val>``, low nibble = left,
# high nibble = right.
SIDE_SWITCH_PTREAL_COMMAND = 0x33
SIDE_SWITCH_LEFT_ON = 0x01
SIDE_SWITCH_RIGHT_ON = 0x10


def build_side_switch_ptreal(left: bool, right: bool) -> list[int]:
    """Build the H610A side-switch frame data: ``33 33 <val>`` (#355).

    Verified on an H610A over LAN ptReal: ``33 33 10`` switched the left side
    off, ``33 33 01`` the right side, and ``33 33 11`` brought both back.

    Args:
        left: True to light the left side.
        right: True to light the right side.

    Returns:
        Packet data bytes (before ``build_packet`` padding/checksum).
    """
    value = (SIDE_SWITCH_LEFT_ON if left else 0) | (SIDE_SWITCH_RIGHT_ON if right else 0)
    return [MUSIC_PACKET_PREFIX, SIDE_SWITCH_PTREAL_COMMAND, value]


def build_ripple_flow_ptreal(speed: int) -> list[int]:
    """Build the H60B0 ripple flow-speed frame data: ``33 05 2c 01 03 <speed>``.

    From the H60B0 frame table posted on #211; verified on an H60B0 over
    LAN ptReal (2026-11): 10 slowed the ripple lens and 0 stopped it.

    Args:
        speed: Flow speed 0-100 (0 stops the ripple); clamped to that range.

    Returns:
        Packet data bytes (before ``build_packet`` padding/checksum).
    """
    return [MUSIC_PACKET_PREFIX, 0x05, 0x2C, 0x01, 0x03, max(0, min(100, int(speed)))]


SOUND_VOLUME_MIN = 1
SOUND_VOLUME_MAX = 100


def build_sound_volume_ptreal(volume: int) -> list[int]:
    """Build the H6093 speaker volume frame data: ``33 32 <volume>``.

    Verified on an H6093 over AWS IoT ptReal (#366): 10 made the app show
    10 % and the device then reported ``0a`` in its ``aa 34`` frame. The
    app's lowest setting is 1 %.

    Args:
        volume: Volume 1-100; clamped to that range.

    Returns:
        Packet data bytes (before ``build_packet`` padding/checksum).
    """
    return [MUSIC_PACKET_PREFIX, 0x32, max(SOUND_VOLUME_MIN, min(SOUND_VOLUME_MAX, int(volume)))]


def build_sound_play_ptreal(sound_id: int | None) -> list[int]:
    """Build the H6093 sound start / stop frame data.

    ``33 31 01 <sound id>`` starts that built-in sound and ``33 31 00`` stops
    it; the light keeps running either way. Verified on an H6093 over AWS IoT
    ptReal (#378). A start without a sound id does nothing on the device.

    Args:
        sound_id: Sound to start (1-255), or None to stop.

    Returns:
        Packet data bytes (before ``build_packet`` padding/checksum).

    Raises:
        ValueError: The sound id is out of range.
    """
    if sound_id is None:
        return [MUSIC_PACKET_PREFIX, 0x31, 0x00]
    if not 1 <= sound_id <= 0xFF:
        raise ValueError(f"invalid sound id {sound_id}")
    return [MUSIC_PACKET_PREFIX, 0x31, 0x01, sound_id]


def parse_video_frame(sku: str, frame: bytes) -> tuple[str | None, bytes] | None:
    """Read the sync mode and the settings bytes from a light's ``aa 05 00`` report.

    Args:
        sku: Device model.
        frame: A checksum-checked 20-byte ``aa 05`` status frame.

    Returns:
        The sync mode (None for a combination not known) and bytes 5-18, or
        None when the model has no such report or is not in video mode.
    """
    if sku.upper() not in VIDEO_FRAME_READBACK_SKUS or frame[2] != DREAMVIEW_INDICATOR:
        return None
    modes = DREAMVIEW_SYNC_MODE_FRAMES[sku.upper()]
    mode = next((name for name, command in modes.items() if command[3:5] == tuple(frame[3:5])), None)
    return mode, bytes(frame[5:19])


def build_dreamview_packet(
    sku: str | None = None, sync_mode: str | None = None, settings: bytes | None = None
) -> bytes:
    """Build the DreamView (video/camera sync) activation packet.

    Byte 2 of a ``0x33 0x05`` frame selects the colour operation mode, and
    video mode is ``0x00`` — see ``docs/govee-protocol-reference.md`` 6.4,
    which already documents ``0x00 = Video/DreamView mode``.

    This previously used ``0x04``, which is the *scene preset* sub-command:
    ``33 05 04 01`` is byte-for-byte the documented ``Scene(Sunset)`` frame,
    so "DreamView ON" put the device into a static orange scene instead of
    video sync.

    There is deliberately no "disable" counterpart: the protocol has no
    video-off opcode. A device leaves video mode by being given another
    mode, which the integration already does over the REST colour path.

    Args:
        sku: Device model; a model in ``DREAMVIEW_FRAME_OVERRIDES`` gets its own frame.
        sync_mode: A key of the model's ``DREAMVIEW_SYNC_MODE_FRAMES`` entry; an
            unknown mode, or a model without one, gets the default frame.
        settings: Bytes 5-18 the light last reported (``parse_video_frame``), sent
            back in place of the captured ones.

    Returns:
        20-byte BLE packet that enables video mode.
    """
    if sku:
        modes = DREAMVIEW_SYNC_MODE_FRAMES.get(sku.upper(), {})
        mode_frame = modes.get(sync_mode or "") or modes.get(DREAMVIEW_DEFAULT_SYNC_MODES.get(sku.upper(), ""))
        if mode_frame is not None:
            if settings is not None:
                mode_frame = (*mode_frame[:5], *settings)
            return build_packet(list(mode_frame))
    override = DREAMVIEW_FRAME_OVERRIDES.get(sku.upper()) if sku else None
    if override is not None:
        return build_packet(list(override))
    # Packet: 33 05 00 [segments] [style] [saturation] 00...00 [XOR]
    data = [
        MUSIC_PACKET_PREFIX,  # 0x33 - Standard command prefix
        DREAMVIEW_COMMAND,  # 0x05 - Color/mode command
        DREAMVIEW_INDICATOR,  # 0x00 - Video mode indicator
        DREAMVIEW_SEGMENTS_ALL,
        DREAMVIEW_STYLE_MOVIE,
        DREAMVIEW_SATURATION_MAX,
    ]
    return build_packet(data)


def build_diy_scene_packet(scene_id: int) -> bytes:
    """Build DIY scene activation packet.

    Activates a saved DIY scene by ID. Uses the DIY mode indicator (0x0A)
    with the scene ID encoded as 4-byte little-endian.

    Args:
        scene_id: DIY scene ID from the API (e.g., 21104832).

    Returns:
        20-byte BLE packet for DIY scene activation.
    """
    # Encode scene_id as 4-byte little-endian
    id_bytes = scene_id.to_bytes(4, byteorder="little")

    # Packet: 33 05 0A [id_byte0] [id_byte1] [id_byte2] [id_byte3] 00...00 [XOR]
    data = [
        MUSIC_PACKET_PREFIX,  # 0x33 - Standard command prefix
        MUSIC_MODE_COMMAND,  # 0x05 - Color/mode command
        DIY_MODE_INDICATOR,  # 0x0A - DIY mode indicator
        id_bytes[0],
        id_bytes[1],
        id_bytes[2],
        id_bytes[3],
    ]

    return build_packet(data)


# A DIY effect goes out as ``a3`` frames carrying the effect data, then the
# DIY mode frame with the code, then a mode report request. Layout from the
# govee-ultimate / ultimate-govee clients (DiyModeState._rebuild_diy_commands,
# op-code.ts), not yet confirmed on hardware (#314, #298): the first byte of
# the app's effect data is replaced by ``01 02 04``, the result is cut into
# 17-byte chunks, and each chunk's frame carries its index (``ff`` on the last).
DIY_EFFECT_FRAME = 0xA3
DIY_EFFECT_PREFIX = (0x01, 0x02, 0x04)
DIY_EFFECT_CHUNK = 17
DIY_EFFECT_LAST = 0xFF
MODE_REPORT_REQUEST = (0xAA, 0x05, 0x01)


def build_diy_effect_packets(code: int, effect_b64: str) -> list[bytes]:
    """Build the frames that send a Govee app DIY's effect and start it.

    Args:
        code: The DIY's code.
        effect_b64: The app's effect data (``diyOpCodeBase64`` / ``effectStr``).

    Returns:
        The 20-byte frames in send order, or an empty list when the effect
        data is not base64 or is empty.
    """
    try:
        decoded = base64.b64decode(effect_b64, validate=True)
    except (ValueError, TypeError):
        return []
    if not decoded:
        return []
    payload = [*DIY_EFFECT_PREFIX, *decoded[1:]]
    chunks = [payload[i : i + DIY_EFFECT_CHUNK] for i in range(0, len(payload), DIY_EFFECT_CHUNK)]
    frames = [
        build_packet([DIY_EFFECT_FRAME, DIY_EFFECT_LAST if index == len(chunks) - 1 else index, *chunk])
        for index, chunk in enumerate(chunks)
    ]
    frames.append(build_diy_scene_packet(code))
    frames.append(build_packet(list(MODE_REPORT_REQUEST)))
    return frames


# A catalog scene goes out like a DIY effect: ``a3`` frames carrying the scene's
# data from the app's library, then the scene mode frame with its code. The first
# ``a3`` frame also holds ``01`` and the number of ``a3`` frames, so it has room
# for 15 bytes and the others for 17. The header in front of the data depends on
# the library's ``sceneType``; type 5 drops the data's first byte and picks its
# header from it. Layout documented by wez/govee2mqtt, AlgoClaw/Govee,
# casi-3/ha-govee-local-scenes and Coernel82/homeassistant-govee-lan-scenes.
# The H6810's type 5 pictures (data ``43 5e``), animated ones (``50 5f``) and GIF
# (``45 5d``) need ``a4`` frames instead: two-byte little-endian frame count and
# index, so 12 bytes fit in the first frame and 16 in the others. Sent as ``a3`` the
# light reports the scene but draws something else. Layout documented by
# ternarybits/govee-ble-local.
SCENE_MODE_INDICATOR = 0x04
SCENE_DATA_FIRST_CHUNK = 15
SCENE_DATA_CHUNK = 17
SCENE_TYPE_HEADERS = {1: (0x01,), 2: (0x02,)}
SCENE_TYPE_DIY = 5
SCENE_DIY_HEADERS = {0x00: (0x04,), 0x41: (0x58, 0x5A)}
SCENE_DIY_DEFAULT_HEADER = (0x58,)
SCENE_PICTURE_PREFIXES = (b"\x43\x5e", b"\x45\x5d", b"\x50\x5f")
SCENE_PICTURE_FRAME = 0xA4
SCENE_PICTURE_FIRST_CHUNK = 12
SCENE_PICTURE_CHUNK = 16


def _build_picture_frames(payload: list[int]) -> list[bytes]:
    """Split a picture scene's header and data over ``a4`` frames."""
    size = SCENE_PICTURE_FIRST_CHUNK + 1  # the header byte comes on top of the data
    rest = payload[size:]
    chunks = [rest[i : i + SCENE_PICTURE_CHUNK] for i in range(0, len(rest), SCENE_PICTURE_CHUNK)] or [[]]
    count = (len(chunks) + 1).to_bytes(2, byteorder="little")
    frames = [build_packet([SCENE_PICTURE_FRAME, 0x00, 0x00, 0x01, *count, *payload[:size]])]
    for index, chunk in enumerate(chunks, start=1):
        position = 0xFFFF if index == len(chunks) else index
        frames.append(build_packet([SCENE_PICTURE_FRAME, *position.to_bytes(2, byteorder="little"), *chunk]))
    return frames


def build_scene_packets(code: int, effect_b64: str, scene_type: int) -> list[bytes]:
    """Build the frames that upload a catalog scene's data and start it.

    Args:
        code: The scene's BLE code from the app's library.
        effect_b64: The library's ``scenceParam``; "" for a scene built into the firmware.
        scene_type: The library's ``sceneType``.

    Returns:
        The 20-byte frames in send order, or an empty list when the code does
        not fit, the data is not base64, or the type's layout is not known.
    """
    if not 0 < code <= 0xFFFF:
        return []
    activation = build_packet(
        [MUSIC_PACKET_PREFIX, MUSIC_MODE_COMMAND, SCENE_MODE_INDICATOR, *code.to_bytes(2, byteorder="little")]
    )
    if not effect_b64:
        return [activation]
    try:
        data = base64.b64decode(effect_b64, validate=True)
    except (ValueError, TypeError):
        return []
    if not data:
        return []
    if scene_type == SCENE_TYPE_DIY:
        payload = [*SCENE_DIY_HEADERS.get(data[0], SCENE_DIY_DEFAULT_HEADER), *data[1:]]
    elif scene_type in SCENE_TYPE_HEADERS:
        payload = [*SCENE_TYPE_HEADERS[scene_type], *data]
    else:
        return []
    if scene_type == SCENE_TYPE_DIY and data.startswith(SCENE_PICTURE_PREFIXES):
        return [*_build_picture_frames(payload), activation]
    rest = payload[SCENE_DATA_FIRST_CHUNK:]
    # A last frame (``ff``) is always sent, empty when everything fits in the first.
    chunks = [rest[i : i + SCENE_DATA_CHUNK] for i in range(0, len(rest), SCENE_DATA_CHUNK)] or [[]]
    frames = [build_packet([DIY_EFFECT_FRAME, 0x00, 0x01, len(chunks) + 1, *payload[:SCENE_DATA_FIRST_CHUNK]])]
    frames.extend(
        build_packet([DIY_EFFECT_FRAME, DIY_EFFECT_LAST if index == len(chunks) else index, *chunk])
        for index, chunk in enumerate(chunks, start=1)
    )
    frames.append(activation)
    return frames


# Tower Fan oscillation (H7105/H7107 "Tower Fan 2" family). Reverse-engineered
# from homebridge-govee lib/device/fan-H7107.js (2026-08, hardware-confirmed).
# The dev-API oscillationToggle is a no-op for this family; only these raw
# ptReal/multiSync frames move the sweep motor. The ON frame carries 4
# "swing-range" bytes copied from the fan's own inbound aa1d status frame so the
# physically-configured arc is preserved; OFF is a bare zero-padded frame.
FAN_OSC_PTREAL_PREFIX = 0x33
FAN_OSC_MULTISYNC_PREFIX = 0x3A
FAN_OSC_COMMAND = 0x1D


def build_fan_oscillation_packet(
    enabled: bool,
    swing_tail: list[int] | None = None,
    *,
    prefix: int = FAN_OSC_PTREAL_PREFIX,
) -> bytes:
    """Build a Tower-Fan oscillation on/off packet.

    Args:
        enabled: True = oscillate (sweep), False = hold still.
        swing_tail: 4 swing-range bytes copied from the fan's aa1d report,
                    used only for the ON frame; None sends a bare ON.
        prefix: 0x33 for the ptReal frame, 0x3A for the multiSync twin.

    Returns:
        20-byte packet (19 data bytes + XOR checksum).
    """
    data = [prefix, FAN_OSC_COMMAND, 0x01 if enabled else 0x00]
    if enabled and swing_tail:
        data.extend(int(b) & 0xFF for b in swing_tail[:4])
    return build_packet(data)


def encode_packet_base64(packet: bytes) -> str:
    """Base64 encode a packet for ptReal command.

    Args:
        packet: Raw BLE packet bytes.

    Returns:
        Base64-encoded ASCII string.
    """
    return base64.b64encode(packet).decode("ascii")
