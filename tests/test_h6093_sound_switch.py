"""H6093 Star Light Projector sound on/off switch (#378).

The app stops and starts the projector's sound with the ptReal frames
``33 31 00`` and ``33 31 01 <sound id>``. The status push says whether it
plays (``aa 34`` byte 4 bit 7) and which sound the running scene has
(``aa 05 04`` byte 5). The frames are the reporter's captures (#377, #378).
"""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.govee import switch as switch_mod
from custom_components.govee.api.ble_packet import build_packet, build_sound_play_ptreal
from custom_components.govee.models import GoveeDeviceState
from tests.test_cov_coordinator_control import _add, _coordinator
from tests.test_h6093_sound_volume import DEV, ROOT, TestPollPreservesVolume, _device, _push_coordinator

STOPPED = bytes.fromhex("aa34ee3920001d40f0f000000000000000000034")
PLAYING_5 = bytes.fromhex("aa34ee39a0051d40f0f0000000000000000000b1")
SCENE_OCEAN = bytes.fromhex("aa0504cf2108000000000000000000000000004d")
SCENE_FOREST = bytes.fromhex("aa050464000500000000000000000000000000ca")
SCENE_SILENT = bytes.fromhex("aa050464000000000000000000000000000000cf")
COLOUR_MODE = build_packet([0xAA, 0x05, 0x02])


def _state(*frames: bytes) -> GoveeDeviceState:
    state = GoveeDeviceState.create_empty(DEV)
    state.update_sound_from_frames(frames)
    return state


class TestFrame:
    def test_captured_frames(self):
        assert build_packet(build_sound_play_ptreal(None)).hex() == "3331000000000000000000000000000000000002"
        assert build_packet(build_sound_play_ptreal(5)).hex() == "3331010500000000000000000000000000000006"

    @pytest.mark.parametrize("sound_id", [0, -1, 256])
    def test_refuses_an_id_the_device_ignores(self, sound_id):
        with pytest.raises(ValueError):
            build_sound_play_ptreal(sound_id)


class TestReport:
    @pytest.mark.parametrize(
        ("frames", "playing", "sound_id"),
        [
            ([PLAYING_5], True, 5),
            ([STOPPED], False, None),
            ([STOPPED, SCENE_FOREST], False, 5),
            ([SCENE_OCEAN], None, 8),
            ([PLAYING_5, SCENE_OCEAN], True, 8),  # the scene's own sound wins
            ([SCENE_SILENT, STOPPED], False, 0),
            ([SCENE_SILENT, PLAYING_5], True, 5),
            ([], None, None),
        ],
    )
    def test_reads_the_captured_frames(self, frames, playing, sound_id):
        state = _state(*frames)
        assert (state.sound_playing, state.sound_id) == (playing, sound_id)

    def test_the_sound_is_remembered_once_stopped(self):
        state = _state(PLAYING_5)
        assert state.update_sound_from_frames([STOPPED]) is True
        assert (state.sound_playing, state.sound_id) == (False, 5)
        assert state.update_sound_from_frames([STOPPED]) is False

    def test_leaving_the_scene_forgets_its_sound(self):
        state = _state(SCENE_FOREST, STOPPED)
        state.update_sound_from_frames([COLOUR_MODE, STOPPED])
        assert state.sound_id is None

    def test_ignores_damaged_frames(self):
        state = _state(PLAYING_5[:-1] + b"\x00", PLAYING_5[:19], SCENE_OCEAN[:-1] + b"\x00")
        assert (state.sound_playing, state.sound_id) == (None, None)


class TestCoordinator:
    @pytest.mark.parametrize(("sku", "expected"), [("H6093", (True, 5)), ("H6094", (None, None))])
    def test_push_is_read_for_the_h6093_only(self, sku, expected):
        coordinator = _push_coordinator(sku)
        coordinator._on_mqtt_state_update(DEV, {"onOff": 1, "_op_frames": [PLAYING_5.hex()]})
        state = coordinator._states[DEV]
        assert (state.sound_playing, state.sound_id) == expected

    async def test_survives_a_poll(self):
        fresh = GoveeDeviceState.create_empty(DEV)
        coordinator = TestPollPreservesVolume()._coordinator(fresh, _state(SCENE_FOREST, STOPPED))
        await coordinator._fetch_device_state(DEV, coordinator._devices[DEV])
        assert (fresh.sound_playing, fresh.sound_id) == (False, 5)

    @pytest.mark.parametrize(("enabled", "frame"), [(True, b"\x33\x31\x01\x05"), (False, b"\x33\x31\x00")])
    async def test_sends_the_frame_and_keeps_the_value(self, enabled, frame):
        coord = _coordinator()
        state = _add(coord, _device())
        state.sound_id = 5
        coord.async_send_raw_ptreal = AsyncMock(return_value=True)
        assert await coord.async_set_sound(DEV, enabled) is True
        coord.async_send_raw_ptreal.assert_awaited_once_with(DEV, frame)
        assert state.sound_playing is enabled

    async def test_a_failed_send_keeps_the_old_value(self):
        coord = _coordinator()
        state = _add(coord, _device())
        state.sound_playing = True
        coord.async_send_raw_ptreal = AsyncMock(return_value=False)
        assert await coord.async_set_sound(DEV, False) is False
        assert state.sound_playing is True

    async def test_nothing_is_sent_without_a_sound_or_support(self):
        coord = _coordinator()
        state = _add(coord, _device())
        coord.async_send_raw_ptreal = AsyncMock(return_value=True)
        assert await coord.async_set_sound(DEV, True) is False
        assert await coord.async_set_sound("nope", False) is False
        coord._devices[DEV] = _device("H6094")
        state.sound_id = 5
        assert await coord.async_set_sound(DEV, True) is False
        coord.async_send_raw_ptreal.assert_not_awaited()


def _switch(state: GoveeDeviceState | None, sent: bool = True) -> switch_mod.GoveeSoundSwitchEntity:
    coordinator = MagicMock()
    coordinator.last_update_success = True
    coordinator.device_reachable = MagicMock(return_value=True)
    coordinator.async_set_sound = AsyncMock(return_value=sent)
    coordinator.get_state = MagicMock(return_value=state)
    return switch_mod.GoveeSoundSwitchEntity(coordinator, _device())


class TestSwitch:
    async def test_created_for_h6093_only(self):
        projector, other = _device(), _device("H6094", device_id="AA:BB:CC:DD:EE:FF:60:94")
        coordinator = MagicMock()
        coordinator.devices = {projector.device_id: projector, other.device_id: other}
        entry = MagicMock()
        entry.runtime_data = coordinator
        entry.options = {}
        added: list = []
        await switch_mod.async_setup_entry(MagicMock(), entry, added.extend)
        sounds = [e for e in added if isinstance(e, switch_mod.GoveeSoundSwitchEntity)]
        assert [e.unique_id for e in sounds] == [f"{DEV}_sound"]

    @pytest.mark.parametrize(
        ("frames", "is_on", "available"),
        [
            ((), None, True),
            ((PLAYING_5,), True, True),
            ((SCENE_FOREST, STOPPED), False, True),
            ((SCENE_SILENT, STOPPED), False, False),
            ((SCENE_SILENT, PLAYING_5), True, True),
        ],
    )
    def test_state_and_availability(self, frames, is_on, available):
        entity = _switch(_state(*frames))
        assert entity.is_on is is_on
        assert entity.available is available

    def test_no_state(self):
        assert _switch(None).is_on is None

    async def test_turn_on_and_off(self):
        entity = _switch(_state(SCENE_FOREST, STOPPED))
        await entity.async_turn_on()
        await entity.async_turn_off()
        assert [call.args for call in entity.coordinator.async_set_sound.await_args_list] == [
            (DEV, True),
            (DEV, False),
        ]

    @pytest.mark.parametrize("state", [None, GoveeDeviceState.create_empty(DEV)])
    async def test_turn_on_without_a_known_sound_raises(self, state):
        entity = _switch(state)
        with pytest.raises(ServiceValidationError) as err:
            await entity.async_turn_on()
        assert err.value.translation_key == "no_sound_to_start"
        entity.coordinator.async_set_sound.assert_not_awaited()

    async def test_a_failed_send_raises(self):
        with pytest.raises(HomeAssistantError):
            await _switch(_state(PLAYING_5), sent=False).async_turn_off()


def test_name_and_icon_exist_for_every_language():
    icons = json.loads((ROOT / "icons.json").read_text())
    assert icons["entity"]["switch"]["govee_sound"]["default"].startswith("mdi:")
    for path in [ROOT / "strings.json", *sorted((ROOT / "translations").glob("*.json"))]:
        assert json.loads(path.read_text())["entity"]["switch"]["govee_sound"]["name"], path.name
    assert "no_sound_to_start" in json.loads((ROOT / "strings.json").read_text())["exceptions"]
