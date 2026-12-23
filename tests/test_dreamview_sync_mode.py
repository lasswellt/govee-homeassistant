"""H6099 DreamView sync mode: Part/All x Movie/Game (issue #241).

The four frames are the ones an H6099 owner posted and runs through
``govee.send_raw_ptreal``: byte 3 is Movie 00 / Game 01, byte 4 Part 08 / All 09.
"""

from __future__ import annotations

import base64
import dataclasses
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.core import State
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.govee import select as select_mod
from custom_components.govee.api.ble_packet import build_dreamview_packet, build_packet
from custom_components.govee.ble_passthrough import BlePassthroughManager
from custom_components.govee.models import GoveeDevice
from custom_components.govee.models.device import CAPABILITY_ON_OFF, DEVICE_TYPE_LIGHT, INSTANCE_POWER
from tests.test_cov_coordinator_control import _add, _ble_manager, _coordinator, _sent
from tests.test_cov_switch import _cap, _device

DEV = "AA:BB:CC:DD:EE:FF:60:99"

FRAMES = {
    "part_movie": "33 05 00 00 08 64 00 02",
    "part_game": "33 05 00 01 08 64 00 02",
    "all_movie": "33 05 00 00 09 64 00 02",
    "all_game": "33 05 00 01 09 64 00 02",
}


def _h6099(sku: str = "H6099", *, is_group: bool = False) -> GoveeDevice:
    return dataclasses.replace(
        _device(DEV, sku, "TV", DEVICE_TYPE_LIGHT, _cap(CAPABILITY_ON_OFF, INSTANCE_POWER)),
        is_group=is_group,
    )


def _frame(hex_text: str) -> bytes:
    return build_packet([int(b, 16) for b in hex_text.split()])


class TestFrames:
    @pytest.mark.parametrize(("mode", "frame"), FRAMES.items())
    def test_each_mode_sends_the_posted_frame(self, mode: str, frame: str) -> None:
        assert build_dreamview_packet("H6099", mode) == _frame(frame)
        assert build_dreamview_packet("h6099", mode) == _frame(frame)

    def test_no_or_unknown_mode_keeps_the_switch_frame(self) -> None:
        assert build_dreamview_packet("H6099") == _frame(FRAMES["part_game"])
        assert build_dreamview_packet("H6099", "bogus") == _frame(FRAMES["part_game"])

    def test_other_models_ignore_the_mode(self) -> None:
        assert build_dreamview_packet("H6072", "all_movie") == build_dreamview_packet("H6072")

    @pytest.mark.asyncio
    async def test_passthrough_sends_the_mode_frame(self) -> None:
        manager = BlePassthroughManager.__new__(BlePassthroughManager)
        manager.async_send_ble_packet = AsyncMock(return_value=True)  # type: ignore[method-assign]
        assert await manager.async_send_dreamview(DEV, "H6099", "all_movie") is True
        expected = build_dreamview_packet("H6099", "all_movie")
        call = manager.async_send_ble_packet.await_args
        assert call is not None
        assert base64.b64decode(call.args[2]) == expected


class TestCoordinator:
    @pytest.mark.asyncio
    async def test_choice_while_off_is_only_remembered(self) -> None:
        coord = _coordinator()
        _add(coord, _h6099())
        coord._ble_manager = _ble_manager()

        assert await coord.async_set_dreamview_sync_mode(DEV, "all_movie") is True
        coord._ble_manager.async_send_dreamview.assert_not_awaited()
        assert coord.dreamview_sync_mode(DEV) == "all_movie"

        # The switch then starts syncing in the chosen mode.
        assert await coord.async_send_dreamview(DEV, True) is True
        coord._ble_manager.async_send_dreamview.assert_awaited_once_with(DEV, "H6099", "all_movie", None)
        assert _sent(coord) == []

    @pytest.mark.asyncio
    async def test_choice_while_on_is_sent_at_once(self) -> None:
        coord = _coordinator()
        state = _add(coord, _h6099())
        state.dreamview_enabled = True
        coord._ble_manager = _ble_manager()

        assert await coord.async_set_dreamview_sync_mode(DEV, "part_movie") is True
        coord._ble_manager.async_send_dreamview.assert_awaited_once_with(DEV, "H6099", "part_movie", None)

    @pytest.mark.asyncio
    async def test_rejected_send_while_on_reports_failure(self) -> None:
        coord = _coordinator()
        state = _add(coord, _h6099())
        state.dreamview_enabled = True
        coord._ble_manager = _ble_manager(result=False)

        assert await coord.async_set_dreamview_sync_mode(DEV, "all_game") is False

    def test_unknown_device_has_no_mode(self) -> None:
        coord = _coordinator()
        assert coord.dreamview_sync_mode(DEV) is None


def _select(coord: MagicMock | None = None) -> select_mod.GoveeDreamViewSyncModeSelectEntity:
    if coord is None:
        coord = _coordinator()
        _add(coord, _h6099())
    entity = select_mod.GoveeDreamViewSyncModeSelectEntity(coord, _h6099())
    entity.hass = MagicMock()
    entity.async_write_ha_state = MagicMock()
    return entity


class TestSelect:
    @pytest.mark.asyncio
    async def test_created_for_h6099_only(self) -> None:
        tv = _h6099()
        other = dataclasses.replace(_h6099("H66A0"), device_id="AA:BB:CC:DD:EE:FF:66:A0")
        group = dataclasses.replace(_h6099(is_group=True), device_id="11825917")
        coordinator = MagicMock()
        coordinator.devices = {d.device_id: d for d in (tv, other, group)}
        coordinator.async_get_scenes = AsyncMock(return_value=[])
        coordinator.async_get_diy_scenes = AsyncMock(return_value=[])
        entry = MagicMock()
        entry.runtime_data = coordinator
        entry.options = {}
        added: list = []
        await select_mod.async_setup_entry(MagicMock(), entry, added.extend)

        modes = [e for e in added if isinstance(e, select_mod.GoveeDreamViewSyncModeSelectEntity)]
        assert [e._device_id for e in modes] == [DEV]
        assert modes[0].options == list(FRAMES)
        assert modes[0].unique_id == f"{DEV}_dreamview_sync_mode"
        assert modes[0].translation_key == "govee_dreamview_sync_mode"

    def test_defaults_to_the_switch_frame(self) -> None:
        assert _select().current_option == "part_game"

    @pytest.mark.asyncio
    async def test_restores_the_last_choice_into_the_coordinator(self) -> None:
        entity = _select()
        entity.async_get_last_state = AsyncMock(return_value=State("select.tv_sync", "all_game"))
        await entity.async_added_to_hass()
        assert entity.current_option == "all_game"
        assert entity.coordinator.dreamview_sync_mode(DEV) == "all_game"

    @pytest.mark.asyncio
    async def test_ignores_restored_garbage(self) -> None:
        entity = _select()
        entity.async_get_last_state = AsyncMock(return_value=State("select.tv_sync", "unknown"))
        await entity.async_added_to_hass()
        assert entity.current_option == "part_game"

    @pytest.mark.asyncio
    async def test_select_option(self) -> None:
        entity = _select()
        await entity.async_select_option("all_movie")
        assert entity.current_option == "all_movie"
        entity.async_write_ha_state.assert_called_once()

    @pytest.mark.asyncio
    async def test_unknown_option_is_rejected(self) -> None:
        with pytest.raises(ServiceValidationError):
            await _select().async_select_option("bogus")

    @pytest.mark.asyncio
    async def test_rejected_send_raises(self) -> None:
        coord = _coordinator()
        state = _add(coord, _h6099())
        state.dreamview_enabled = True
        coord._ble_manager = _ble_manager(result=False)
        entity = _select(coord)
        with pytest.raises(HomeAssistantError):
            await entity.async_select_option("all_game")
        entity.async_write_ha_state.assert_not_called()
