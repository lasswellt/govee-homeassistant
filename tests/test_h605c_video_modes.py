"""H605C video modes: Vivid / Smooth / Single colour x Movie / Game (issue #382).

Commands and ``aa 05`` reports are the ones the reporter sent and captured.
"""

from __future__ import annotations

import base64
import dataclasses
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.core import State

from custom_components.govee import select as select_mod
from custom_components.govee.api.ble_packet import (
    DREAMVIEW_DEFAULT_SYNC_MODES,
    DREAMVIEW_SYNC_MODE_FRAMES,
    build_dreamview_packet,
    build_packet,
    parse_video_frame,
)
from custom_components.govee.coordinator import GoveeCoordinator
from custom_components.govee.models import GoveeDevice, GoveeDeviceState
from tests.test_cov_coordinator_control import _add, _ble_manager, _coordinator, _sent
from tests.test_dreamview_sync_mode import _h6099

DEV = "AA:BB:CC:DD:EE:FF:60:99"
SETTINGS = "64 00 01 00 32 32 32 32"
# mode -> (style byte, mode byte, checksum of the captured report)
MODES = {
    "smooth_movie": ("02", "00", 0xC8),
    "smooth_game": ("02", "01", 0xC9),
    "vivid_movie": ("00", "00", 0xCA),
    "vivid_game": ("00", "01", 0xCB),
    "single_color_movie": ("01", "00", 0xCB),
    "single_color_game": ("01", "01", 0xCA),
}


def _tv() -> GoveeDevice:
    return dataclasses.replace(
        _h6099("H605C"),
        capabilities=(
            *_h6099().capabilities,
            MagicMock(is_dreamview=True, type="devices.capabilities.toggle", instance="dreamViewToggle"),
        ),
    )


def _frame(head: str, mode: str, settings: str = SETTINGS) -> bytes:
    style, speed, _ = MODES[mode]
    return build_packet([int(b, 16) for b in f"{head} 05 00 {style} {speed} {settings}".split()])


def _setup() -> tuple[GoveeCoordinator, GoveeDeviceState]:
    coord = _coordinator()
    state = _add(coord, _tv())
    coord._ble_manager = _ble_manager()
    coord.async_set_updated_data = MagicMock()
    return coord, state


def _push(coord: GoveeCoordinator, *frames: bytes) -> None:
    coord._on_mqtt_state_update(DEV, {"_op_frames": [f.hex() for f in frames], "op": _op(*frames)})


def _op(*frames: bytes) -> dict[str, list[str]]:
    return {"command": [base64.b64encode(f).decode() for f in frames]}


class TestFrames:
    @pytest.mark.parametrize("mode", MODES)
    def test_command_and_report_match_the_captures(self, mode: str) -> None:
        assert build_dreamview_packet("H605C", mode) == _frame("33", mode)
        report = _frame("aa", mode)
        assert report[19] == MODES[mode][2]
        parsed = parse_video_frame("H605C", report)
        assert parsed is not None and parsed[0] == mode

    def test_switch_default_is_vivid_not_the_generic_single_colour_frame(self) -> None:
        assert build_dreamview_packet("H605C") == _frame("33", "vivid_movie")

    def test_reported_settings_are_sent_back(self) -> None:
        settings = "50 00 01 00 32 14 32 32"
        parsed = parse_video_frame("H605C", _frame("aa", "vivid_movie", settings))
        assert parsed is not None
        assert build_dreamview_packet("H605C", "smooth_game", parsed[1]) == _frame("33", "smooth_game", settings)

    def test_every_model_with_modes_has_a_default_among_them(self) -> None:
        assert DREAMVIEW_DEFAULT_SYNC_MODES.keys() == DREAMVIEW_SYNC_MODE_FRAMES.keys()
        assert all(default in DREAMVIEW_SYNC_MODE_FRAMES[sku] for sku, default in DREAMVIEW_DEFAULT_SYNC_MODES.items())

    def test_only_an_h605c_in_video_mode_is_parsed(self) -> None:
        assert parse_video_frame("H6099", _frame("aa", "vivid_movie")) is None
        assert parse_video_frame("H605C", build_packet([0xAA, 0x05, 0x15, 0x01])) is None

    def test_unknown_style_has_settings_but_no_mode(self) -> None:
        parsed = parse_video_frame("H605C", build_packet([0xAA, 0x05, 0x00, 0x07, 0x00, 0x64]))
        assert parsed is not None and parsed[0] is None


class TestReadback:
    def test_mode_chosen_in_the_app_shows(self) -> None:
        coord, state = _setup()
        _push(coord, _frame("aa", "smooth_movie"))
        assert state.dreamview_enabled is True
        assert coord.dreamview_sync_mode(DEV) == "smooth_movie"

        # Only the mode moves: entities must still hear about it, once.
        coord.async_set_updated_data.reset_mock()
        _push(coord, _frame("aa", "smooth_game"))
        assert coord.dreamview_sync_mode(DEV) == "smooth_game"
        coord.async_set_updated_data.assert_called_once()
        _push(coord, _frame("aa", "smooth_game"))
        coord.async_set_updated_data.assert_called_once()

    def test_other_frames_keep_the_mode(self) -> None:
        coord, _ = _setup()
        _push(coord, _frame("aa", "vivid_game"))
        _push(coord, build_packet([0xAA, 0xA9, 0x0A, 0x06, 0x01, 0x01, 0x1E]))
        _push(coord)
        _push(coord, build_packet([0xAA, 0x05, 0x00, 0x07, 0x00, 0x64]))
        assert coord.dreamview_sync_mode(DEV) == "vivid_game"

    def test_leaving_video_mode_turns_the_switch_off_and_keeps_the_mode(self) -> None:
        coord, state = _setup()
        _push(coord, _frame("aa", "vivid_game"))
        _push(coord, build_packet([0xAA, 0x05, 0x15, 0x01]))
        assert state.dreamview_enabled is False
        assert coord.dreamview_sync_mode(DEV) == "vivid_game"

    @pytest.mark.asyncio
    async def test_choice_sends_the_reported_settings_and_survives_a_late_report(self) -> None:
        coord, _ = _setup()
        _push(coord, _frame("aa", "vivid_movie"))

        assert await coord.async_set_dreamview_sync_mode(DEV, "smooth_game") is True

        call = coord._ble_manager.async_send_dreamview.await_args
        assert call.args[:3] == (DEV, "H605C", "smooth_game")
        assert call.args[3] == _frame("aa", "vivid_movie")[5:19]
        assert _sent(coord) == []  # never the cloud toggle, which has no mode
        _push(coord, _frame("aa", "vivid_movie"))
        assert coord.dreamview_sync_mode(DEV) == "smooth_game"


class TestSelect:
    def _entity(self, coord: GoveeCoordinator) -> select_mod.GoveeDreamViewSyncModeSelectEntity:
        entity = select_mod.GoveeDreamViewSyncModeSelectEntity(coord, _tv())
        entity.hass = MagicMock()
        entity.async_write_ha_state = MagicMock()
        entity.async_get_last_state = AsyncMock(return_value=State("select.tv", "single_color_game"))
        return entity

    @pytest.mark.asyncio
    async def test_options_default_and_restore(self) -> None:
        coord, _ = _setup()
        entity = self._entity(coord)
        assert set(entity.options) == set(MODES)
        assert entity.current_option == "vivid_movie"
        await entity.async_added_to_hass()
        assert entity.current_option == "single_color_game"

    @pytest.mark.asyncio
    async def test_a_report_beats_the_restored_choice(self) -> None:
        coord, _ = _setup()
        _push(coord, _frame("aa", "smooth_movie"))
        entity = self._entity(coord)
        await entity.async_added_to_hass()
        assert entity.current_option == "smooth_movie"
