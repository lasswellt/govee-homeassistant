"""H60B0 ripple, side and bottom lights: their own colour and brightness over ptReal."""

from __future__ import annotations

import base64
import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.components.light import ColorMode
from homeassistant.core import State
from homeassistant.exceptions import HomeAssistantError

from custom_components.govee import light as light_platform
from custom_components.govee.api.ble_packet import (
    build_bottom_brightness_ptreal,
    build_bottom_color_temp_ptreal,
    build_ripple_brightness_ptreal,
    build_ripple_color_ptreal,
)
from custom_components.govee.light import GoveeBottomLight, GoveeRippleLight, GoveeSideLight
from custom_components.govee.models import GoveeDevice, RGBColor, ToggleCommand
from tests.test_cov_coordinator_control import CREDS, DEV, _coordinator


def _toggle(instance):
    return {
        "type": "devices.capabilities.toggle",
        "instance": instance,
        "parameters": {"dataType": "ENUM", "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]},
    }


H60B0_API = {
    "device": DEV,
    "sku": "H60B0",
    "deviceName": "Uplighter",
    "type": "devices.types.light",
    "capabilities": [
        {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {}},
        _toggle("rippleLightToggle"),
        _toggle("sideLightToggle"),
        _toggle("bottomLightToggle"),
    ],
}


async def _ready(*, sku="H60B0", toggles=True):
    coord = _coordinator(iot=CREDS)
    data = {**H60B0_API, "sku": sku}
    if not toggles:
        data["capabilities"] = data["capabilities"][:1]
    coord._api_client.get_devices = AsyncMock(return_value=[GoveeDevice.from_api_response(data)])
    await coord._discover_devices()
    coord._ble_manager = MagicMock(available=True)
    coord._ble_manager.async_send_ble_packet = AsyncMock(return_value=True)
    return coord


def _sent(coord):
    payload = coord._ble_manager.async_send_ble_packet.await_args.args[2]
    return [base64.b64decode(value) for value in payload]


def test_ripple_frames():
    assert build_ripple_color_ptreal(RGBColor(1, 2, 3)) == [0x33, 0x05, 0x2C, 0x01, 0x01, 1, 2, 3, 0, 0]
    assert build_ripple_color_ptreal(RGBColor(9, 9, 9), 2700)[8:] == [0x0A, 0x8C]
    assert build_ripple_brightness_ptreal(0) == [0x33, 0x05, 0x2C, 0x01, 0x02, 1]
    assert build_ripple_brightness_ptreal(150)[5] == 100


@pytest.mark.asyncio
async def test_colour_and_brightness_go_in_one_message():
    coord = await _ready()

    assert await coord.async_set_ripple_light(DEV, rgb=RGBColor(0, 0, 255), brightness=40) is True

    frames = _sent(coord)
    assert [frame[:9].hex() for frame in frames] == ["33052c01010000ff00", "33052c0102280000" + "00"]


@pytest.mark.asyncio
async def test_colour_temperature_sends_kelvin_with_its_rgb():
    coord = await _ready()

    assert await coord.async_set_ripple_light(DEV, kelvin=9000) is True

    (frame,) = _sent(coord)
    assert frame[:5].hex() == "33052c0101"
    assert frame[8:10] == (6500).to_bytes(2, "big")
    assert frame[5:8] != b"\x00\x00\x00"


@pytest.mark.asyncio
async def test_nothing_to_send_sends_nothing():
    coord = await _ready()

    assert await coord.async_set_ripple_light(DEV) is True

    coord._ble_manager.async_send_ble_packet.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(("sku", "toggles"), [("H6088", True), ("H60B0", False)])
async def test_other_lamps_have_no_ripple_light(sku, toggles):
    coord = await _ready(sku=sku, toggles=toggles)

    assert await coord.async_set_ripple_light(DEV, brightness=5) is False
    assert await coord.async_set_ripple_light("unknown", brightness=5) is False
    coord._ble_manager.async_send_ble_packet.assert_not_awaited()


@pytest.mark.asyncio
async def test_platform_creates_the_ripple_light_only_for_the_h60b0():
    for sku, expected in (("H60B0", 1), ("H6088", 0)):
        coord = await _ready(sku=sku)
        entities = []
        await light_platform.async_setup_entry(MagicMock(), MagicMock(runtime_data=coord, options={}), entities.extend)
        assert sum(isinstance(entity, GoveeRippleLight) for entity in entities) == expected


@pytest.mark.asyncio
async def test_turning_the_ripple_light_on_switches_it_on_then_sets_it():
    coord = await _ready()
    coord._states[DEV].toggles["rippleLightToggle"] = False
    calls = []
    real_control = coord.async_control_device

    async def control(device_id, command):
        calls.append(command)
        return await real_control(device_id, command)

    coord.async_control_device = control
    coord._api_client.control_device = AsyncMock(return_value=True)
    entity = GoveeRippleLight(coord, coord.devices[DEV])
    entity.async_write_ha_state = MagicMock()

    await entity.async_turn_on(rgb_color=(0, 0, 255), brightness=255)

    assert calls == [ToggleCommand(toggle_instance="rippleLightToggle", enabled=True)]
    assert entity.is_on is True
    assert (entity.rgb_color, entity.brightness, entity.color_mode) == ((0, 0, 255), 255, ColorMode.RGB)
    assert [frame[:6].hex() for frame in _sent(coord)] == ["33052c010100", "33052c010264"]


@pytest.mark.asyncio
async def test_a_failed_send_keeps_the_old_values():
    coord = await _ready()
    coord._states[DEV].toggles["rippleLightToggle"] = True
    coord._ble_manager.async_send_ble_packet = AsyncMock(return_value=False)
    entity = GoveeRippleLight(coord, coord.devices[DEV])
    entity.async_write_ha_state = MagicMock()

    with pytest.raises(HomeAssistantError):
        await entity.async_turn_on(color_temp_kelvin=3000)

    assert entity.color_mode == ColorMode.RGB


def test_bottom_frames_never_carry_colour():
    assert build_bottom_color_temp_ptreal(2700) == [0x33, 0x05, 0x2C, 0x03, 0x01, 0x0A, 0x8C]
    assert build_bottom_color_temp_ptreal(1000)[5:] == list((2700).to_bytes(2, "big"))
    assert build_bottom_color_temp_ptreal(9000)[5:] == list((6500).to_bytes(2, "big"))
    assert build_bottom_brightness_ptreal(0) == [0x33, 0x05, 0x2C, 0x03, 0x02, 1]


@pytest.mark.asyncio
async def test_bottom_temperature_and_brightness_go_in_one_message():
    coord = await _ready()

    assert await coord.async_set_bottom_light(DEV, kelvin=4000, brightness=50) is True

    assert [frame[:7].hex() for frame in _sent(coord)] == ["33052c03010fa0", "33052c03023200"]


@pytest.mark.asyncio
async def test_bottom_light_nothing_to_send_and_other_lamps():
    coord = await _ready()
    assert await coord.async_set_bottom_light(DEV) is True
    coord._ble_manager.async_send_ble_packet.assert_not_awaited()

    other = await _ready(sku="H6088")
    assert await other.async_set_bottom_light(DEV, brightness=5) is False
    assert await other.async_set_bottom_light("unknown", brightness=5) is False


@pytest.mark.asyncio
async def test_platform_creates_the_bottom_light_only_for_the_h60b0():
    for sku, expected in (("H60B0", 1), ("H6088", 0)):
        coord = await _ready(sku=sku)
        entities = []
        await light_platform.async_setup_entry(MagicMock(), MagicMock(runtime_data=coord, options={}), entities.extend)
        assert sum(isinstance(entity, GoveeBottomLight) for entity in entities) == expected


@pytest.mark.asyncio
async def test_the_bottom_light_is_white_only():
    coord = await _ready()
    coord._states[DEV].toggles["bottomLightToggle"] = True
    entity = GoveeBottomLight(coord, coord.devices[DEV])
    entity.async_write_ha_state = MagicMock()

    assert entity.supported_color_modes == {ColorMode.COLOR_TEMP}
    await entity.async_turn_on(rgb_color=(255, 0, 0), brightness=128)

    # The colour is dropped; only the brightness goes out.
    assert [frame[:5].hex() for frame in _sent(coord)] == ["33052c0302"]
    assert (entity.color_mode, entity.rgb_color) == (ColorMode.COLOR_TEMP, None)

    await entity.async_turn_on(color_temp_kelvin=3000)

    assert _sent(coord)[0][:7].hex() == "33052c03010bb8"
    assert entity.color_temp_kelvin == 3000


@pytest.mark.asyncio
async def test_the_side_light_sets_every_segment_in_one_message():
    coord = await _ready()

    assert await coord.async_set_side_light(DEV, rgb=RGBColor(255, 0, 0), brightness=40) is True

    color, brightness = _sent(coord)
    # No segment capability in this fixture: all 8 side segments.
    assert color[:12].hex() == "33052c0201ff00000000ff00"
    assert brightness[:8].hex() == "33052c020228ff00"


@pytest.mark.asyncio
async def test_the_side_light_mask_follows_the_segment_count():
    coord = await _ready()
    device = coord.devices[DEV]
    with patch.object(type(device), "segment_count", new=property(lambda _self: 15)):
        assert await coord.async_set_side_light(DEV, kelvin=2700) is True

    (frame,) = _sent(coord)
    assert frame[8:12].hex() == "0a8cff7f"
    assert frame[5:8] != bytes(3)


@pytest.mark.asyncio
async def test_side_light_nothing_to_send_and_other_lamps():
    coord = await _ready()
    assert await coord.async_set_side_light(DEV) is True
    coord._ble_manager.async_send_ble_packet.assert_not_awaited()

    other = await _ready(sku="H6088")
    assert await other.async_set_side_light(DEV, brightness=5) is False
    assert await other.async_set_side_light("unknown", brightness=5) is False


@pytest.mark.asyncio
async def test_platform_creates_the_side_light_only_for_the_h60b0():
    for sku, expected in (("H60B0", 1), ("H6088", 0)):
        coord = await _ready(sku=sku)
        entities = []
        await light_platform.async_setup_entry(MagicMock(), MagicMock(runtime_data=coord, options={}), entities.extend)
        assert sum(isinstance(entity, GoveeSideLight) for entity in entities) == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kwargs", "segments"),
    [
        ({"rgb_color": (1, 2, 3), "brightness": 128}, (True, 128, (1, 2, 3))),
        ({"color_temp_kelvin": 2700}, "white"),
        ({"brightness": 50}, None),
    ],
)
async def test_the_segment_lights_follow_the_side_light(kwargs, segments):
    coord = await _ready()
    coord._states[DEV].toggles["sideLightToggle"] = True
    entity = GoveeSideLight(coord, coord.devices[DEV])
    entity.async_write_ha_state = MagicMock()
    entity.hass = MagicMock()

    with patch("custom_components.govee.light.async_dispatcher_send") as send:
        await entity.async_turn_on(**kwargs)

    if segments is None:
        send.assert_not_called()
        return
    _hass, signal, *values = send.call_args.args
    assert signal.endswith(DEV)
    if segments == "white":
        assert values[0] is True and values[2][0] == 255 and values[2][2] < 255
    else:
        assert tuple(values) == segments


async def _restore(coord, cls, last):
    """Add a section light whose last state before the restart was ``last``."""
    entity = cls(coord, coord.devices[DEV])
    entity.async_get_last_state = AsyncMock(return_value=None if last is None else State("light.part", last))
    entity.hass = MagicMock()
    await entity.async_added_to_hass()
    return entity


@pytest.mark.asyncio
@pytest.mark.parametrize("cls", [GoveeRippleLight, GoveeSideLight, GoveeBottomLight])
@pytest.mark.parametrize(("last", "is_on"), [("on", True), ("off", False), ("unavailable", None), (None, None)])
async def test_section_lights_restore_on_off_after_a_restart(cls, last, is_on):
    coord = await _ready()
    coord._states[DEV].toggles.clear()

    entity = await _restore(coord, cls, last)

    assert entity.is_on is is_on
    assert coord._states[DEV].toggles.get(entity._toggle_instance) is is_on
    # Without any state the restored value still shows.
    coord._states.pop(DEV)
    assert entity.is_on is is_on


@pytest.mark.asyncio
async def test_a_known_toggle_beats_the_restored_state():
    coord = await _ready()
    coord._states[DEV].toggles["rippleLightToggle"] = False

    entity = await _restore(coord, GoveeRippleLight, "on")

    assert entity.is_on is False


@pytest.mark.asyncio
async def test_the_light_limit_works_from_restored_states():
    coord = await _ready()
    coord._states[DEV].toggles.clear()
    coord._api_client.control_device = AsyncMock(return_value=True)
    side = await _restore(coord, GoveeSideLight, "on")
    bottom = await _restore(coord, GoveeBottomLight, "on")
    ripple = await _restore(coord, GoveeRippleLight, "off")
    ripple.async_write_ha_state = MagicMock()

    await ripple.async_turn_on()

    assert (ripple.is_on, side.is_on, bottom.is_on) == (True, True, False)


@pytest.mark.parametrize("language", ["strings.json", "translations/ca.json", "translations/es.json"])
def test_section_light_names_exist(language):
    root = Path(__file__).resolve().parent.parent / "custom_components/govee"
    lights = json.loads((root / language).read_text(encoding="utf-8"))["entity"]["light"]
    assert {"govee_ripple", "govee_side", "govee_bottom"} <= set(lights)
