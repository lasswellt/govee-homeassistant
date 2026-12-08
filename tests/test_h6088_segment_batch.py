"""H6088 sconces and H60B0 lamp: segment changes made together go out as one ptReal message."""

from __future__ import annotations

import asyncio
import base64
import dataclasses
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.govee.models import GoveeDevice, RGBColor, SegmentBrightnessCommand, SegmentColorCommand
from custom_components.govee.platforms.grouped_segment import GoveeGroupedSegmentEntity
from custom_components.govee.platforms.segment import GoveeSegmentEntity
from tests.test_cov_coordinator_control import CREDS, DEV, _coordinator

H6088_API = {
    "device": DEV,
    "sku": "H6088",
    "deviceName": "Sconce",
    "type": "devices.types.light",
    "capabilities": [
        {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {}},
        {
            "type": "devices.capabilities.segment_color_setting",
            "instance": "segmentedColorRgb",
            "parameters": {
                "dataType": "STRUCT",
                "fields": [
                    {"fieldName": "segment", "size": {"min": 1, "max": 6}, "elementRange": {"min": 0, "max": 14}},
                    {"fieldName": "rgb", "range": {"min": 0, "max": 16777215}},
                ],
            },
        },
        {
            "type": "devices.capabilities.segment_color_setting",
            "instance": "segmentedBrightness",
            "parameters": {
                "dataType": "STRUCT",
                "fields": [
                    {"fieldName": "segment", "size": {"min": 1, "max": 6}, "elementRange": {"min": 0, "max": 14}},
                    {"fieldName": "brightness", "range": {"min": 0, "max": 100}},
                ],
            },
        },
    ],
}


async def _ready(*, sent=True, available=True, sku="H6088", group=False):
    coord = _coordinator(iot=CREDS)
    data = {**H6088_API, "sku": sku}
    coord._api_client.get_devices = AsyncMock(return_value=[GoveeDevice.from_api_response(data)])
    await coord._discover_devices()
    if group:
        coord._devices[DEV] = dataclasses.replace(coord._devices[DEV], is_group=True)
    coord._ble_manager = MagicMock(available=available)
    coord._ble_manager.async_send_ble_packet = AsyncMock(return_value=sent)
    coord._api_client.control_device = AsyncMock(return_value=True)
    return coord


def _color(index, rgb):
    return SegmentColorCommand(segment_indices=(index,), color=RGBColor(*rgb))


def _messages(coord):
    """Each published message as [(kind, value, segments)], checking its frames."""
    messages = []
    for call in coord._ble_manager.async_send_ble_packet.await_args_list:
        frames = [base64.b64decode(value) for value in call.args[2]]
        decoded = []
        for frame in frames:
            assert len(frame) == 20
            assert frame[:3] == bytes([0x33, 0x05, 0x15])
            if frame[3] == 0x01:
                mask = int.from_bytes(frame[12:16], "little")
                decoded.append(("color", tuple(frame[4:7]), [i for i in range(24) if mask >> i & 1]))
            else:
                mask = int.from_bytes(frame[5:8], "little")
                decoded.append(("brightness", frame[4], [i for i in range(24) if mask >> i & 1]))
        messages.append(decoded)
    return messages


@pytest.mark.asyncio
async def test_a_scene_across_every_bulb_is_one_message():
    coord = await _ready()
    colors = [(255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0), (0, 255, 255), (255, 0, 255)]

    results = await asyncio.gather(
        *(coord.async_control_device(DEV, _color(i, rgb)) for i, rgb in enumerate(colors)),
        *(
            coord.async_control_device(DEV, SegmentBrightnessCommand(segment_indices=(i,), brightness=10 * (i + 1)))
            for i in range(6)
        ),
    )

    assert all(results)
    (message,) = _messages(coord)
    assert message[:6] == [("color", rgb, [i]) for i, rgb in enumerate(colors)]
    assert message[6:] == [("brightness", 10 * (i + 1), [i]) for i in range(6)]
    coord._api_client.control_device.assert_not_awaited()


@pytest.mark.asyncio
async def test_bulbs_sharing_a_value_share_a_frame_and_the_last_write_wins():
    coord = await _ready()

    await asyncio.gather(
        coord.async_control_device(DEV, SegmentColorCommand(segment_indices=(0, 1, 2), color=RGBColor(9, 9, 9))),
        coord.async_control_device(DEV, _color(1, (1, 2, 3))),
        coord.async_control_device(DEV, SegmentBrightnessCommand(segment_indices=(0, 1, 2, 3), brightness=50)),
    )

    (message,) = _messages(coord)
    assert message == [("color", (9, 9, 9), [0, 2]), ("color", (1, 2, 3), [1]), ("brightness", 50, [0, 1, 2, 3])]


@pytest.mark.asyncio
async def test_each_command_is_recorded_for_diagnostics():
    coord = await _ready()
    coord._record_local_command = MagicMock()

    await asyncio.gather(
        coord.async_control_device(DEV, _color(0, (1, 2, 3))),
        coord.async_control_device(DEV, SegmentBrightnessCommand(segment_indices=(0,), brightness=5)),
    )

    assert coord._record_local_command.call_count == 2
    assert all(call.kwargs["delivered"] for call in coord._record_local_command.call_args_list)


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["publish_fails", "passthrough_down"])
async def test_the_cloud_api_takes_over_when_the_message_cannot_go_out(failure):
    coord = await _ready(sent=failure != "publish_fails", available=failure != "passthrough_down")

    results = await asyncio.gather(
        coord.async_control_device(DEV, _color(0, (1, 2, 3))),
        coord.async_control_device(DEV, SegmentBrightnessCommand(segment_indices=(1,), brightness=5)),
    )

    assert results == [True, True]
    assert coord._api_client.control_device.await_count == 2
    assert coord._ble_manager.async_send_ble_packet.await_count == (1 if failure == "publish_fails" else 0)


@pytest.mark.asyncio
@pytest.mark.parametrize("indices", [(), (24,), (-1,)])
async def test_indices_that_do_not_fit_the_mask_use_the_cloud_api(indices):
    coord = await _ready()

    assert await coord.async_control_device(DEV, SegmentBrightnessCommand(segment_indices=indices, brightness=5))

    coord._ble_manager.async_send_ble_packet.assert_not_awaited()
    coord._api_client.control_device.assert_awaited_once()


@pytest.mark.asyncio
async def test_other_devices_keep_using_the_cloud_api():
    coord = await _ready(sku="H6072")

    assert await coord.async_control_device(DEV, SegmentBrightnessCommand(segment_indices=(0,), brightness=5))

    coord._ble_manager.async_send_ble_packet.assert_not_awaited()
    coord._api_client.control_device.assert_awaited_once()


@pytest.mark.asyncio
async def test_groups_use_the_cloud_api():
    coord = await _ready(group=True)

    assert coord._devices[DEV].is_group
    assert await coord.async_control_device(DEV, SegmentBrightnessCommand(segment_indices=(0,), brightness=5))

    coord._ble_manager.async_send_ble_packet.assert_not_awaited()


@pytest.mark.asyncio
async def test_changes_during_a_send_go_out_together_in_the_next_message():
    coord = await _ready()
    started, release = asyncio.Event(), asyncio.Event()

    async def send(*_args):
        started.set()
        await release.wait()
        return True

    coord._ble_manager.async_send_ble_packet = AsyncMock(side_effect=send)
    first = asyncio.create_task(coord.async_control_device(DEV, _color(0, (1, 1, 1))))
    await started.wait()
    later = [
        asyncio.create_task(coord.async_control_device(DEV, _color(1, (2, 2, 2)))),
        asyncio.create_task(coord.async_control_device(DEV, _color(2, (2, 2, 2)))),
    ]
    await asyncio.sleep(0.15)
    release.set()

    assert await asyncio.gather(first, *later) == [True, True, True]
    assert _messages(coord) == [[("color", (1, 1, 1), [0])], [("color", (2, 2, 2), [1, 2])]]


@pytest.mark.asyncio
async def test_a_failed_message_does_not_stop_a_later_one():
    coord = await _ready(sent=False)
    assert await coord.async_control_device(DEV, _color(0, (1, 2, 3))) is True
    coord._ble_manager.async_send_ble_packet.return_value = True

    assert await coord.async_control_device(DEV, _color(0, (4, 5, 6))) is True

    assert coord._ble_manager.async_send_ble_packet.await_count == 2
    assert coord._api_client.control_device.await_count == 1


def _side_light(frames):
    """H60B0 frames as [(kind, value, segments)], checking the side-light layout."""
    decoded = []
    for frame in frames:
        assert len(frame) == 20
        assert frame[:4] == bytes([0x33, 0x05, 0x2C, 0x02])
        if frame[4] == 0x01:
            assert frame[8:10] == b"\x00\x00"
            mask = int.from_bytes(frame[10:12], "little")
            decoded.append(("color", tuple(frame[5:8]), [i for i in range(16) if mask >> i & 1]))
        else:
            mask = int.from_bytes(frame[6:8], "little")
            decoded.append(("brightness", frame[5], [i for i in range(16) if mask >> i & 1]))
    return decoded


@pytest.mark.asyncio
async def test_the_h60b0_side_light_gets_its_own_frames():
    coord = await _ready(sku="H60B0")

    await asyncio.gather(
        coord.async_control_device(DEV, _color(0, (255, 0, 0))),
        coord.async_control_device(DEV, _color(7, (0, 255, 0))),
        coord.async_control_device(DEV, SegmentBrightnessCommand(segment_indices=(0, 7), brightness=0)),
    )

    frames = [base64.b64decode(value) for value in coord._ble_manager.async_send_ble_packet.await_args.args[2]]
    # 0 is outside the side light's 1-100.
    assert _side_light(frames) == [
        ("color", (255, 0, 0), [0]),
        ("color", (0, 255, 0), [7]),
        ("brightness", 1, [0, 7]),
    ]
    coord._api_client.control_device.assert_not_awaited()


@pytest.mark.asyncio
async def test_an_h60b0_index_past_the_mask_uses_the_cloud_api():
    coord = await _ready(sku="H60B0")

    assert await coord.async_control_device(DEV, _color(16, (1, 2, 3)))

    coord._ble_manager.async_send_ble_packet.assert_not_awaited()


def _with_lan(coord, *, sent=True):
    coord._lan_client = MagicMock()
    coord._lan_client.async_send_command = AsyncMock(return_value=sent)
    coord._lan_ptreal_ip = MagicMock(return_value="10.0.0.5")
    coord._record_local_command = MagicMock()


@pytest.mark.asyncio
@pytest.mark.parametrize("iot", [True, False])
async def test_a_healthy_lan_carries_the_message(iot):
    coord = await _ready(available=iot)
    _with_lan(coord)

    assert await coord.async_control_device(DEV, _color(0, (1, 2, 3))) is True

    ip, verb, data = coord._lan_client.async_send_command.await_args.args
    assert (ip, verb, len(data["command"])) == ("10.0.0.5", "ptReal", 1)
    coord._ble_manager.async_send_ble_packet.assert_not_awaited()
    coord._api_client.control_device.assert_not_awaited()
    assert coord._record_local_command.call_args.args[2] == "lan"


@pytest.mark.asyncio
async def test_a_failed_lan_send_goes_over_aws_iot():
    coord = await _ready()
    _with_lan(coord, sent=False)

    assert await coord.async_control_device(DEV, _color(0, (1, 2, 3))) is True

    coord._ble_manager.async_send_ble_packet.assert_awaited_once()
    coord._api_client.control_device.assert_not_awaited()
    assert coord._record_local_command.call_args.args[2] == "mqtt"


@pytest.mark.asyncio
async def test_a_failed_lan_send_without_aws_iot_uses_the_cloud_api():
    coord = await _ready(available=False)
    _with_lan(coord, sent=False)

    assert await coord.async_control_device(DEV, _color(0, (1, 2, 3))) is True

    coord._api_client.control_device.assert_awaited_once()
    assert coord._record_local_command.call_args.kwargs["delivered"] is False


@pytest.mark.asyncio
@pytest.mark.parametrize(("sku", "messages"), [("H6088", 1), ("H6072", 0)])
async def test_a_segment_light_sends_colour_and_brightness_in_one_message(sku, messages):
    coord = await _ready(sku=sku)
    entity = GoveeSegmentEntity(coord, coord.devices[DEV], 0)
    entity.async_write_ha_state = MagicMock()

    await entity.async_turn_on(rgb_color=(1, 2, 3), brightness=128)

    assert coord._ble_manager.async_send_ble_packet.await_count == messages
    assert coord._api_client.control_device.await_count == (0 if messages else 2)
    assert (entity.is_on, entity.rgb_color, entity.brightness) == (True, (1, 2, 3), 128)
    if messages:
        (message,) = _messages(coord)
        assert [kind for kind, _, _ in message] == ["color", "brightness"]


@pytest.mark.asyncio
@pytest.mark.parametrize("rejected", [SegmentColorCommand, SegmentBrightnessCommand])
async def test_a_segment_light_keeps_whichever_value_was_accepted(rejected):
    coord = await _ready()

    async def control(_device_id, command):
        return not isinstance(command, rejected)

    coord.async_control_device = control
    entity = GoveeSegmentEntity(coord, coord.devices[DEV], 0)
    entity.async_write_ha_state = MagicMock()

    with pytest.raises(HomeAssistantError):
        await entity.async_turn_on(rgb_color=(1, 2, 3), brightness=128)

    color_kept = rejected is not SegmentColorCommand
    assert entity.rgb_color == ((1, 2, 3) if color_kept else (255, 255, 255))
    assert entity.brightness == (255 if color_kept else 128)
    entity.async_write_ha_state.assert_called_once()


@pytest.mark.asyncio
async def test_the_grouped_entity_listens_for_writes_to_every_segment():
    coord = await _ready()
    entity = GoveeGroupedSegmentEntity(coord, coord.devices[DEV])
    entity.async_get_last_state = AsyncMock(return_value=None)
    entity.async_write_ha_state = MagicMock()
    entity.hass = MagicMock()

    with patch("custom_components.govee.platforms.grouped_segment.async_dispatcher_connect") as connect:
        await entity.async_added_to_hass()
    _hass, signal, handler = connect.call_args.args
    handler(True, 128, (1, 2, 3))

    assert signal.endswith(DEV)
    assert (entity.is_on, entity.brightness, entity.rgb_color) == (True, 128, (1, 2, 3))
    entity.async_write_ha_state.assert_called_once()


@pytest.mark.asyncio
async def test_the_batch_task_belongs_to_the_config_entry():
    coord = await _ready()

    assert await coord.async_control_device(DEV, _color(0, (1, 2, 3)))

    names = [call.kwargs["name"] for call in coord._config_entry.async_create_background_task.call_args_list]
    assert f"govee_segment_batch_{DEV}" in names
