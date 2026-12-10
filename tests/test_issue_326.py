"""#326: H1811 projector lights the Developer API omits, set over AWS IoT."""

from __future__ import annotations

import asyncio
import base64
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.govee import light as light_platform
from custom_components.govee import number as number_platform
from custom_components.govee import select as select_platform
from custom_components.govee.api.ble_packet import build_packet, calculate_checksum
from custom_components.govee.api.projector import build_projector_frames, parse_projector_status
from custom_components.govee.models import (
    ColorCommand,
    GoveeDevice,
    GoveeDeviceState,
    PowerCommand,
    RGBColor,
    SegmentBrightnessCommand,
    SegmentColorCommand,
)
from custom_components.govee.models.commands import SnapshotCommand
from custom_components.govee.models.state import ProjectorLight
from custom_components.govee.number import GoveeBubbleFlowNumber
from custom_components.govee.select import GoveeBubbleDirectionSelectEntity
from custom_components.govee.platforms.segment import GoveeProjectorLightEntity, GoveeSegmentEntity
from tests.test_cov_coordinator_control import CREDS, DEV, _coordinator

H1811_API = {
    "device": DEV,
    "sku": "H1811",
    "deviceName": "Projector Light",
    "type": "devices.types.light",
    "capabilities": [
        {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {}},
        {
            "type": "devices.capabilities.color_setting",
            "instance": "colorRgb",
            "parameters": {"dataType": "INTEGER", "range": {"min": 0, "max": 16777215}},
        },
    ],
}


async def _discover(iot, sku="H1811"):
    coord = _coordinator(iot=iot)
    data = {**H1811_API, "sku": sku}
    coord._api_client.get_devices = AsyncMock(return_value=[GoveeDevice.from_api_response(data)])
    await coord._discover_devices()
    return coord


def _frames(*hexes):
    return [bytes.fromhex(value) for value in hexes]


# The two Tap-to-Run uploads captured from the Govee app.
APP_UPLOADS = [
    _frames(
        "33050c0101320100000000000000000000000009",
        "a30001034005000100ff00050001ff00000000e1",
        "a301040000ff0102030401011004010564000128",
        "a3ff020305000000000000000000000000000058",
        "33050c000000000000000000000000000000003a",
    ),
    _frames(
        "33050c010114010000000000000000000000002f",
        "a3000104400b000100ff00020001ff01ff050014",
        "a30101ff0000000001ffff0001000100ffff035e",
        "a30200010000ff0401015002010264000501016b",
        "a3ff460301015a0101013c04000000000000007a",
        "33050c000000000000000000000000000000003a",
    ),
]

# aa a5 groups reported after the first upload was replayed on the projector.
STATUS = _frames(
    "aaa50164ff0000640000ff640000ff640000ff0e",
    "aaa502100000ff6400ff00000000000000000079",
    "aa050c0132010000000000000000000000000091",
)


def _decode_upload(frames):
    """Read an upload back into ({index: ProjectorLight}, flow), checking its layout."""
    assert all(len(frame) == 20 and calculate_checksum(list(frame[:19])) == frame[19] for frame in frames)
    table = frames[1:-1]
    assert [frame[1] for frame in table] == [*range(len(table) - 1), 0xFF]
    data = b"".join(frame[2:19] for frame in table)
    assert data[:3] == bytes([0x01, len(table), 0x40])
    colors, levels, offset = {}, {}, 4
    for _ in range(data[3]):
        kind, count = data[offset : offset + 2]
        size = 3 if kind == 0 else 1
        value = data[offset + 2 : offset + 2 + size]
        for index in data[offset + 2 + size : offset + 2 + size + count]:
            (colors if kind == 0 else levels)[index] = value
        offset += 2 + size + count
    assert not any(data[offset:])
    lights = {index: ProjectorLight(RGBColor(*colors[index]), levels[index][0]) for index in sorted(colors)}
    return lights, frames[0][5]


@pytest.mark.parametrize("captured", APP_UPLOADS)
def test_builder_says_what_the_app_said(captured):
    lights, flow = _decode_upload(captured)

    built = build_projector_frames(lights, flow)

    assert _decode_upload(built) == (lights, flow)
    # The captures predate the direction byte, so only the settings frame's start matches.
    assert [len(built), built[0][:6], built[-1]] == [len(captured), captured[0][:6], captured[-1]]


# The builder's own bytes for the two captured uploads. It orders the records
# differently from the app, so these pin the output against accidental change.
BUILT_UPLOADS = [
    _frames(
        "33050c0101320101000000000000000000000008",
        "a300010340050001ff00000000040000ff0102e2",
        "a3010304000100ff00050105640001020305013a",
        "a3ff011004000000000000000000000000000049",
        "33050c000000000000000000000000000000003a",
    ),
    _frames(
        "33050c010114010100000000000000000000002e",
        "a3000104400b0001ff0000000001ffff00010013",
        "a3010100ff0002000100ffff0300010000ff04a6",
        "a3020001ff01ff05010264000501015a0101019d",
        "a3ff50020101460301013c040000000000000073",
        "33050c000000000000000000000000000000003a",
    ),
]


@pytest.mark.parametrize(("captured", "golden"), zip(APP_UPLOADS, BUILT_UPLOADS))
def test_builder_output_is_pinned(captured, golden):
    assert build_projector_frames(*_decode_upload(captured)) == golden


def test_builder_decodes_the_second_capture_as_set_in_the_app():
    lights, flow = _decode_upload(APP_UPLOADS[1])

    assert flow == 20
    assert [light.color.as_tuple for light in lights.values()] == [
        (255, 0, 0),
        (255, 255, 0),
        (0, 255, 0),
        (0, 255, 255),
        (0, 0, 255),
        (255, 1, 255),
    ]
    assert [light.brightness for light in lights.values()] == [100, 90, 80, 70, 60, 100]


def test_status_frames_give_lights_and_flow():
    lights, flow, direction = parse_projector_status(STATUS)

    assert flow == 50
    assert lights == _decode_upload(APP_UPLOADS[0])[0]


def test_status_ignores_other_and_damaged_frames():
    damaged = STATUS[0][:19] + bytes([STATUS[0][19] ^ 1])
    scene_mode = build_packet([0xAA, 0x05, 0x04, 0x01, 0x32])
    out_of_range = build_packet([0xAA, 0xA5, 0x01, 200])

    lights, flow, direction = parse_projector_status([damaged, scene_mode, STATUS[0][:10], out_of_range])

    assert flow is None
    assert 0 not in lights


async def _ready(sent=True, known=True):
    coord = await _discover(CREDS)
    coord._ble_manager = MagicMock(available=True)
    coord._ble_manager.async_send_ble_packet = AsyncMock(return_value=sent)
    coord.async_request_status = AsyncMock(return_value=True)
    coord._states[DEV].power_state = True
    if known:
        coord._on_mqtt_state_update(DEV, {"_op_frames": [frame.hex() for frame in STATUS]})
    return coord


def _sent(coord):
    payload = coord._ble_manager.async_send_ble_packet.await_args.args[2]
    return _decode_upload([base64.b64decode(value) for value in payload])


@pytest.mark.asyncio
async def test_push_fills_state():
    coord = await _ready()

    assert len(coord._states[DEV].projector_lights) == 6
    assert coord._states[DEV].bubble_flow == 50


@pytest.mark.asyncio
async def test_colour_write_keeps_the_other_lights():
    coord = await _ready()
    before = dict(coord._states[DEV].projector_lights)

    command = SegmentColorCommand(segment_indices=(5,), color=RGBColor(255, 127, 0))
    assert await coord.async_control_device(DEV, command) is True

    lights, flow = _sent(coord)
    assert lights == {**before, 5: ProjectorLight(RGBColor(255, 127, 0), 100)}
    assert flow == 50
    assert coord._states[DEV].projector_lights == lights
    coord._api_client.control_device.assert_not_awaited()
    coord.async_request_status.assert_not_awaited()


@pytest.mark.asyncio
async def test_writes_accumulate_including_bubble_brightness():
    coord = await _ready()

    await coord.async_control_device(DEV, SegmentBrightnessCommand(segment_indices=(5,), brightness=30))
    await coord.async_control_device(DEV, SegmentBrightnessCommand(segment_indices=(0, 4), brightness=130))

    lights, _ = _sent(coord)
    assert [lights[index].brightness for index in range(6)] == [100, 100, 100, 100, 100, 30]


@pytest.mark.asyncio
async def test_bubble_flow_keeps_the_lights():
    coord = await _ready()
    before = dict(coord._states[DEV].projector_lights)

    assert await coord.async_set_bubble_flow(DEV, 20) is True

    assert _sent(coord) == (before, 20)
    assert coord._states[DEV].bubble_flow == 20
    coord._api_client.control_device.assert_not_awaited()


def _answering(coord, *frames):
    """Make a status request deliver ``frames``."""

    async def answer(*_args, **_kwargs):
        coord._on_mqtt_state_update(DEV, {"_op_frames": [frame.hex() for frame in frames]})
        return True

    coord.async_request_status = AsyncMock(side_effect=answer)


@pytest.mark.asyncio
async def test_an_unknown_flow_is_asked_for_before_a_light_write():
    coord = await _ready()
    coord._states[DEV].bubble_flow = None
    # The app had set the flow to 0.
    _answering(coord, *STATUS[:2], build_packet([0xAA, 0x05, 0x0C, 0x01, 0x00, 0x01]))

    await coord.async_control_device(DEV, SegmentBrightnessCommand(segment_indices=(0,), brightness=5))

    coord.async_request_status.assert_awaited_once_with(DEV, user=True)
    assert _sent(coord)[1] == 0


@pytest.mark.asyncio
async def test_a_flow_that_never_arrives_is_sent_as_50_once_asked():
    coord = await _ready()
    coord._states[DEV].bubble_flow = None
    command = SegmentBrightnessCommand(segment_indices=(0,), brightness=5)

    with patch("custom_components.govee.coordinator.asyncio.sleep", AsyncMock()):
        await coord.async_control_device(DEV, command)
        await coord.async_control_device(DEV, command)

    assert _sent(coord)[1] == 50
    assert coord._states[DEV].bubble_flow == 50
    # The 50 now on the projector is known, so the next write does not ask again.
    coord.async_request_status.assert_awaited_once()


@pytest.mark.asyncio
async def test_bubble_flow_refused_for_other_devices():
    coord = await _discover(CREDS, sku="H6072")

    assert await coord.async_set_bubble_flow(DEV, 20) is False
    assert await coord.async_set_bubble_flow("unknown", 20) is False


@pytest.mark.asyncio
async def test_unknown_lights_are_requested_before_writing():
    coord = await _ready(known=False)

    async def answer(*_args, **_kwargs):
        coord._on_mqtt_state_update(DEV, {"_op_frames": [frame.hex() for frame in STATUS]})
        return True

    coord.async_request_status = AsyncMock(side_effect=answer)

    assert await coord.async_set_bubble_flow(DEV, 20) is True
    coord.async_request_status.assert_awaited_once_with(DEV, user=True)


@pytest.mark.asyncio
async def test_status_arriving_late_is_waited_for():
    coord = await _ready(known=False)
    real_sleep = asyncio.sleep

    async def sleep(_seconds):
        coord._on_mqtt_state_update(DEV, {"_op_frames": [frame.hex() for frame in STATUS]})
        await real_sleep(0)

    with patch("custom_components.govee.coordinator.asyncio.sleep", sleep):
        assert await coord.async_set_bubble_flow(DEV, 20) is True


@pytest.mark.asyncio
async def test_write_without_status_sends_nothing():
    coord = await _ready(known=False)

    with patch("custom_components.govee.coordinator.asyncio.sleep", AsyncMock()):
        with pytest.raises(HomeAssistantError) as err:
            await coord.async_set_bubble_flow(DEV, 20)

    assert err.value.translation_key == "projector_state_unknown"
    coord._ble_manager.async_send_ble_packet.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("available", [True, False])
async def test_failed_passthrough_raises_and_keeps_the_lights(available):
    coord = await _ready(sent=False)
    coord._ble_manager.available = available
    before = dict(coord._states[DEV].projector_lights)

    command = SegmentColorCommand(segment_indices=(0,), color=RGBColor(1, 2, 3))
    with pytest.raises(HomeAssistantError) as err:
        await coord.async_control_device(DEV, command)

    assert err.value.translation_key == "segment_passthrough_required"
    assert coord._states[DEV].projector_lights == before
    coord._api_client.control_device.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("indices", [(), (6,)])
async def test_invalid_indices_send_nothing(indices):
    coord = await _ready()

    command = SegmentBrightnessCommand(segment_indices=indices, brightness=50)
    assert await coord.async_control_device(DEV, command) is False

    coord._ble_manager.async_send_ble_packet.assert_not_awaited()
    coord._api_client.control_device.assert_not_awaited()


@pytest.mark.asyncio
async def test_whole_colour_updates_every_light_and_scenes_forget_them():
    coord = await _ready()
    state = coord._states[DEV]

    coord._apply_optimistic_update(DEV, ColorCommand(color=RGBColor(9, 9, 9)))

    assert {light.color.as_tuple for light in state.projector_lights.values()} == {(9, 9, 9)}
    assert state.projector_lights[4].brightness == 16

    coord._apply_optimistic_update(DEV, SnapshotCommand(snapshot_value=1))

    assert state.projector_lights == {}


@pytest.mark.asyncio
async def test_cloud_poll_keeps_lights_and_flow():
    coord = await _ready()
    coord._api_client.get_device_state = AsyncMock(return_value=GoveeDeviceState.create_empty(DEV))

    polled = await coord._fetch_device_state(DEV, coord.devices[DEV])

    assert len(polled.projector_lights) == 6
    assert polled.bubble_flow == 50


@pytest.mark.asyncio
async def test_light_entity_follows_the_projector_and_remembers_colour_when_off():
    coord = await _ready()
    entity = GoveeProjectorLightEntity(coord, coord.devices[DEV], 4)

    entity._sync_from_device()

    assert (entity.is_on, entity.rgb_color, entity.brightness) == (True, (0, 0, 255), 41)

    await coord.async_control_device(DEV, SegmentColorCommand(segment_indices=(4,), color=RGBColor(0, 0, 0)))
    entity._sync_from_device()

    assert (entity.is_on, entity.rgb_color) == (False, (0, 0, 255))


@pytest.mark.asyncio
async def test_light_entity_without_a_report_keeps_its_own_values():
    coord = await _ready(known=False)
    entity = GoveeProjectorLightEntity(coord, coord.devices[DEV], 0)

    with patch.object(GoveeSegmentEntity, "async_added_to_hass", AsyncMock()):
        await entity.async_added_to_hass()
    with patch.object(GoveeSegmentEntity, "_handle_coordinator_update", create=True) as parent:
        entity._handle_coordinator_update()

    assert (entity.is_on, entity.rgb_color) == (True, (255, 255, 255))
    parent.assert_called_once()


@pytest.mark.asyncio
async def test_platforms_create_projector_entities():
    coord = await _ready()
    entry = MagicMock(runtime_data=coord, options={})
    lights, numbers = [], []

    await light_platform.async_setup_entry(MagicMock(), entry, lights.extend)
    await number_platform.async_setup_entry(MagicMock(), entry, numbers.extend)

    assert sum(isinstance(entity, GoveeProjectorLightEntity) for entity in lights) == 6
    (flow,) = [entity for entity in numbers if isinstance(entity, GoveeBubbleFlowNumber)]
    assert flow.native_value == 50.0

    await flow.async_set_native_value(19.6)

    assert flow.native_value == 20.0
    coord._states[DEV].bubble_flow = None
    assert flow.native_value is None
    with patch.object(coord, "async_set_bubble_flow", AsyncMock(return_value=False)):
        with pytest.raises(HomeAssistantError):
            await flow.async_set_native_value(1)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("index", "color", "sent"),
    [
        (5, (255, 254, 250), (255, 255, 255)),
        (5, (250, 250, 250), (255, 255, 255)),
        (5, (255, 255, 249), (255, 255, 249)),
        (4, (255, 254, 250), (255, 254, 250)),
    ],
)
async def test_only_the_bubble_light_snaps_near_white_to_its_white_emitter(index, color, sent):
    coord = await _ready()

    await coord.async_control_device(DEV, SegmentColorCommand(segment_indices=(index,), color=RGBColor(*color)))

    assert _sent(coord)[0][index].color.as_tuple == sent


@pytest.mark.asyncio
async def test_bubble_brightness_write_leaves_a_reported_near_white_alone():
    coord = await _ready()
    coord._states[DEV].projector_lights[5] = ProjectorLight(RGBColor(255, 254, 250), 100)

    await coord.async_control_device(DEV, SegmentBrightnessCommand(segment_indices=(5,), brightness=50))

    assert _sent(coord)[0][5].color.as_tuple == (255, 254, 250)


@pytest.mark.asyncio
async def test_light_entity_shows_the_white_that_was_sent():
    coord = await _ready()
    entity = GoveeProjectorLightEntity(coord, coord.devices[DEV], 5)
    entity.async_write_ha_state = MagicMock()

    await entity.async_turn_on(rgb_color=(255, 254, 250))

    assert entity.rgb_color == (255, 255, 255)


@pytest.mark.asyncio
async def test_changes_made_together_share_one_upload():
    coord = await _ready()
    entities = [GoveeProjectorLightEntity(coord, coord.devices[DEV], index) for index in range(6)]
    for entity in entities:
        entity.async_write_ha_state = MagicMock()

    await asyncio.gather(
        *(entity.async_turn_on(rgb_color=(10, index, 0), brightness=255) for index, entity in enumerate(entities)),
        coord.async_set_bubble_flow(DEV, 7),
    )

    coord._ble_manager.async_send_ble_packet.assert_awaited_once()
    lights, flow = _sent(coord)
    assert [(light.color.as_tuple, light.brightness) for light in lights.values()] == [
        ((10, index, 0), 100) for index in range(6)
    ]
    assert flow == 7


@pytest.mark.asyncio
async def test_a_failed_shared_upload_fails_every_caller():
    coord = await _ready(sent=False)

    results = await asyncio.gather(
        coord.async_set_bubble_flow(DEV, 7),
        coord.async_control_device(DEV, SegmentBrightnessCommand(segment_indices=(0,), brightness=5)),
        return_exceptions=True,
    )

    assert [error.translation_key for error in results] == ["segment_passthrough_required"] * 2
    coord._ble_manager.async_send_ble_packet.assert_awaited_once()


@pytest.mark.asyncio
async def test_changes_during_an_upload_go_out_together_in_the_next():
    coord = await _ready()
    started, release = asyncio.Event(), asyncio.Event()

    async def send(*_args):
        started.set()
        await release.wait()
        return True

    coord._ble_manager.async_send_ble_packet = AsyncMock(side_effect=send)
    first = asyncio.create_task(coord.async_set_bubble_flow(DEV, 1))
    await started.wait()
    later = [asyncio.create_task(coord.async_set_bubble_flow(DEV, 2))]
    # Longer than the batch window: the lock alone keeps the next batch open.
    await asyncio.sleep(0.15)
    later.append(
        asyncio.create_task(
            coord.async_control_device(DEV, SegmentBrightnessCommand(segment_indices=(0,), brightness=5))
        )
    )
    await asyncio.sleep(0)
    release.set()

    await asyncio.gather(first, *later)

    assert coord._ble_manager.async_send_ble_packet.await_count == 2
    lights, flow = _sent(coord)
    assert (lights[0].brightness, flow) == (5, 2)


@pytest.mark.asyncio
async def test_a_powered_off_projector_shows_every_light_off():
    coord = await _ready()
    entity = GoveeProjectorLightEntity(coord, coord.devices[DEV], 4)
    coord._states[DEV].power_state = False

    # The projector goes on reporting its colours while off.
    coord._on_mqtt_state_update(DEV, {"onOff": 0, "_op_frames": [frame.hex() for frame in STATUS]})
    entity._sync_from_device()

    assert entity.is_on is False
    coord._states[DEV].power_state = True
    assert entity.is_on is True


@pytest.mark.asyncio
async def test_lights_turned_on_while_off_power_the_projector_once_before_uploading():
    coord = await _ready()
    coord._states[DEV].power_state = False
    calls = []
    control = coord.async_control_device

    async def spy(device_id, command):
        if isinstance(command, PowerCommand):
            await asyncio.sleep(0)
            coord._states[device_id].power_state = True
            calls.append("power")
            return True
        return await control(device_id, command)

    async def send(*_args):
        calls.append("upload")
        return True

    coord.async_control_device = spy
    coord._ble_manager.async_send_ble_packet = AsyncMock(side_effect=send)
    entities = [GoveeProjectorLightEntity(coord, coord.devices[DEV], index) for index in range(6)]
    for entity in entities:
        entity.async_write_ha_state = MagicMock()

    await asyncio.gather(*(entity.async_turn_on(rgb_color=(1, 2, 3)) for entity in entities))

    assert calls == ["power", "upload"]
    assert all(entity.is_on for entity in entities)


@pytest.mark.asyncio
@pytest.mark.parametrize("powered", [True, False])
async def test_a_plain_turn_on_of_lit_lights_only_powers_the_projector(powered):
    coord = await _ready()
    coord._states[DEV].power_state = powered
    coord.async_power_on_projector = AsyncMock(return_value=True)
    entities = [GoveeProjectorLightEntity(coord, coord.devices[DEV], index) for index in range(6)]
    for entity in entities:
        entity.async_write_ha_state = MagicMock()
        entity._sync_from_device()

    await asyncio.gather(*(entity.async_turn_on() for entity in entities))

    assert coord.async_power_on_projector.await_count == (0 if powered else 6)
    coord._ble_manager.async_send_ble_packet.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_plain_turn_on_of_a_black_light_restores_its_colour():
    coord = await _ready()
    entity = GoveeProjectorLightEntity(coord, coord.devices[DEV], 4)
    entity.async_write_ha_state = MagicMock()
    entity._sync_from_device()
    await coord.async_control_device(DEV, SegmentColorCommand(segment_indices=(4,), color=RGBColor(0, 0, 0)))
    entity._sync_from_device()

    await entity.async_turn_on()

    assert _sent(coord)[0][4].color.as_tuple == (0, 0, 255)


@pytest.mark.asyncio
async def test_a_refused_power_on_uploads_nothing():
    coord = await _ready()
    coord._states[DEV].power_state = False
    coord.async_control_device = AsyncMock(return_value=False)
    entity = GoveeProjectorLightEntity(coord, coord.devices[DEV], 0)

    with pytest.raises(HomeAssistantError):
        await entity.async_turn_on(rgb_color=(1, 2, 3))

    coord._ble_manager.async_send_ble_packet.assert_not_awaited()


@pytest.mark.asyncio
async def test_changes_made_during_an_upload_are_not_overwritten_by_it():
    coord = await _ready()
    red = RGBColor(255, 0, 0)

    async def send(*_args):
        # A whole-projector colour lands while the upload is being published.
        coord._apply_optimistic_update(DEV, ColorCommand(color=red))
        return True

    coord._ble_manager.async_send_ble_packet = AsyncMock(side_effect=send)

    await coord.async_control_device(DEV, SegmentColorCommand(segment_indices=(5,), color=RGBColor(0, 0, 255)))

    lights = coord._states[DEV].projector_lights
    assert [lights[index].color for index in range(5)] == [red] * 5
    assert lights[5].color == RGBColor(0, 0, 255)


@pytest.mark.asyncio
async def test_the_upload_and_power_tasks_belong_to_the_config_entry():
    coord = await _ready()
    coord._states[DEV].power_state = False
    coord.async_control_device = AsyncMock(return_value=True)

    await coord.async_power_on_projector(DEV)
    await coord.async_set_bubble_flow(DEV, 7)

    names = [call.kwargs["name"] for call in coord._config_entry.async_create_background_task.call_args_list]
    assert {f"govee_projector_power_{DEV}", f"govee_projector_upload_{DEV}"} <= set(names)


# The clockwise (sinking) upload confirmed on firmware 1.00.07, and the status
# the projector reported there with that direction set.
SINKING_UPLOAD = _frames(
    "33050c010114000100000000000000000000002f",
    "a3000104400b0001ff0000000001ffff00010013",
    "a3010100ff0002000100ffff0300010000ff04a6",
    "a3020001ff01ff05010264000501015a0101019d",
    "a3ff50020101460301013c040000000000000073",
    "33050c000000000000000000000000000000003a",
)
SINKING_STATUS = "aa050c01140001000000000000000000000000b7"


def test_builder_matches_the_upload_confirmed_on_the_new_firmware():
    lights, flow = _decode_upload(SINKING_UPLOAD)

    assert build_projector_frames(lights, flow, 0) == SINKING_UPLOAD


@pytest.mark.parametrize(
    ("frame", "flow", "direction"),
    [
        (SINKING_STATUS, 20, 0),
        (build_packet([0xAA, 0x05, 0x0C, 0x01, 0x14, 0x01, 0x01]).hex(), 20, 1),
        # Firmware without a direction byte: "<flow> 01 00".
        (STATUS[2].hex(), 50, None),
    ],
)
def test_status_direction(frame, flow, direction):
    assert parse_projector_status([bytes.fromhex(frame)]) == ({}, flow, direction)


def _header(coord):
    return base64.b64decode(coord._ble_manager.async_send_ble_packet.await_args.args[2][0])


@pytest.mark.asyncio
async def test_a_light_write_keeps_the_reported_direction():
    coord = await _ready()
    coord._on_mqtt_state_update(DEV, {"_op_frames": [SINKING_STATUS]})

    await coord.async_control_device(DEV, SegmentBrightnessCommand(segment_indices=(0,), brightness=5))

    assert _header(coord)[:8].hex() == "33050c0101140001"
    assert coord._states[DEV].bubble_direction == 0


@pytest.mark.asyncio
async def test_an_unreported_direction_is_sent_as_rising_and_stays_unknown():
    coord = await _ready()

    await coord.async_control_device(DEV, SegmentBrightnessCommand(segment_indices=(0,), brightness=5))

    assert _header(coord)[:8].hex() == "33050c0101320101"
    assert coord._states[DEV].bubble_direction is None


@pytest.mark.asyncio
async def test_setting_the_direction_keeps_the_lights_and_flow():
    coord = await _ready()
    before = dict(coord._states[DEV].projector_lights)

    assert await coord.async_set_bubble_direction(DEV, 0) is True

    assert _sent(coord) == (before, 50)
    assert _header(coord)[6] == 0
    assert coord._states[DEV].bubble_direction == 0


@pytest.mark.asyncio
async def test_the_cloud_poll_keeps_the_direction():
    coord = await _ready()
    coord._states[DEV].bubble_direction = 0
    coord._api_client.get_device_state = AsyncMock(return_value=GoveeDeviceState.create_empty(DEV))

    polled = await coord._fetch_device_state(DEV, coord.devices[DEV])

    assert polled.bubble_direction == 0


@pytest.mark.asyncio
async def test_direction_refused_for_other_devices():
    coord = await _discover(CREDS, sku="H6072")

    assert await coord.async_set_bubble_direction(DEV, 0) is False
    assert await coord.async_set_bubble_direction("unknown", 0) is False


@pytest.mark.asyncio
async def test_the_direction_select():
    coord = await _ready()
    entry = MagicMock(runtime_data=coord, options={})
    added: list = []
    await select_platform.async_setup_entry(MagicMock(), entry, added.extend)
    (select,) = [entity for entity in added if isinstance(entity, GoveeBubbleDirectionSelectEntity)]
    select.async_write_ha_state = MagicMock()

    assert select.options == ["rising", "sinking"]
    assert (select.current_option, select.available) == (None, False)

    coord._on_mqtt_state_update(DEV, {"_op_frames": [SINKING_STATUS]})
    assert select.current_option == "sinking"

    await select.async_select_option("rising")
    assert (select.current_option, _header(coord)[6]) == ("rising", 1)

    with pytest.raises(ServiceValidationError):
        await select.async_select_option("sideways")
    with patch.object(coord, "async_set_bubble_direction", AsyncMock(return_value=False)):
        with pytest.raises(HomeAssistantError):
            await select.async_select_option("sinking")
