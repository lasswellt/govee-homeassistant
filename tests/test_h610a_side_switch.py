"""H610A Glide Lively left/right side switches: ``33 33 <val>`` over ptReal (#355).

Low nibble = left, high nibble = right (0x11 both on, the light's normal
state). Verified on an H610A over LAN ptReal. The light never reports the
sides (``aa 33`` gets no reply), so both switches share one optimistic value
pair in ``state.toggles``, restored across restarts and on by default.
"""

from __future__ import annotations

import base64
import json
from dataclasses import replace
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE
from homeassistant.core import State
from homeassistant.exceptions import HomeAssistantError

from custom_components.govee import switch as switch_mod
from custom_components.govee.api.ble_packet import build_packet, build_side_switch_ptreal
from custom_components.govee.const import SIDE_SWITCH_SKUS, TOGGLE_LEFT_SIDE, TOGGLE_RIGHT_SIDE
from custom_components.govee.models import GoveeCapability, GoveeDevice, GoveeDeviceState
from custom_components.govee.models.device import CAPABILITY_ON_OFF, DEVICE_TYPE_LIGHT, INSTANCE_POWER
from tests.test_cov_coordinator_control import DEV, IP, _add, _coordinator, _FakeWriteClient, _lan_ready

ROOT = Path(__file__).resolve().parent.parent / "custom_components/govee"


def _device(sku: str = "H610A", device_id: str = DEV) -> GoveeDevice:
    return GoveeDevice(
        device_id=device_id,
        sku=sku,
        name="Glide Lively",
        device_type=DEVICE_TYPE_LIGHT,
        capabilities=(GoveeCapability(type=CAPABILITY_ON_OFF, instance=INSTANCE_POWER, parameters={}),),
    )


def _packet(value: int) -> bytes:
    """The 20-byte packet the reporter sent, padded with its XOR checksum."""
    return bytes([0x33, 0x33, value] + [0x00] * 16 + [value])


class TestFrame:
    @pytest.mark.parametrize(
        ("left", "right", "value"),
        [(True, True, 0x11), (True, False, 0x01), (False, True, 0x10), (False, False, 0x00)],
    )
    def test_frame_bytes(self, left, right, value):
        assert build_side_switch_ptreal(left, right) == [0x33, 0x33, value]

    @pytest.mark.parametrize(
        ("left", "right", "value"), [(False, True, 0x10), (True, False, 0x01), (True, True, 0x11)]
    )
    def test_golden_packets_from_the_lamp_test(self, left, right, value):
        # 333310 = left off, 333301 = right off, 333311 = both back on (#355).
        assert build_packet(build_side_switch_ptreal(left, right)) == _packet(value)


class TestSupport:
    def test_h610a_supports_it(self):
        assert SIDE_SWITCH_SKUS == frozenset({"H610A"})
        assert _device().supports_side_switch is True
        assert _device("h610a").supports_side_switch is True

    def test_other_skus_do_not(self):
        assert _device("H6072").supports_side_switch is False

    def test_groups_do_not(self):
        assert replace(_device(), is_group=True).supports_side_switch is False


class TestCoordinator:
    @pytest.mark.asyncio
    async def test_sides_share_one_value_pair(self):
        coord = _coordinator()
        state = _add(coord, _device())
        coord.async_send_raw_ptreal = AsyncMock(return_value=True)

        # Both on by default: switching the left off keeps the right on.
        assert await coord.async_set_side_switch(DEV, TOGGLE_LEFT_SIDE, False) is True
        coord.async_send_raw_ptreal.assert_awaited_with(DEV, bytes([0x33, 0x33, 0x10]))
        assert state.toggles == {TOGGLE_LEFT_SIDE: False, TOGGLE_RIGHT_SIDE: True}

        assert await coord.async_set_side_switch(DEV, TOGGLE_RIGHT_SIDE, False) is True
        coord.async_send_raw_ptreal.assert_awaited_with(DEV, bytes([0x33, 0x33, 0x00]))

        assert await coord.async_set_side_switch(DEV, TOGGLE_LEFT_SIDE, True) is True
        coord.async_send_raw_ptreal.assert_awaited_with(DEV, bytes([0x33, 0x33, 0x01]))

        assert await coord.async_set_side_switch(DEV, TOGGLE_RIGHT_SIDE, True) is True
        coord.async_send_raw_ptreal.assert_awaited_with(DEV, bytes([0x33, 0x33, 0x11]))
        assert state.toggles == {TOGGLE_LEFT_SIDE: True, TOGGLE_RIGHT_SIDE: True}
        assert coord.async_set_updated_data.call_count == 4

    @pytest.mark.asyncio
    async def test_uses_the_restored_other_side(self):
        coord = _coordinator()
        state = GoveeDeviceState.create_empty(DEV)
        state.toggles[TOGGLE_LEFT_SIDE] = False
        _add(coord, _device(), state)
        coord.async_send_raw_ptreal = AsyncMock(return_value=True)

        assert await coord.async_set_side_switch(DEV, TOGGLE_RIGHT_SIDE, False) is True
        coord.async_send_raw_ptreal.assert_awaited_once_with(DEV, bytes([0x33, 0x33, 0x00]))

    @pytest.mark.asyncio
    async def test_failed_send_keeps_the_old_values(self):
        coord = _coordinator()
        state = _add(coord, _device())
        coord.async_send_raw_ptreal = AsyncMock(return_value=False)

        assert await coord.async_set_side_switch(DEV, TOGGLE_LEFT_SIDE, False) is False
        assert state.toggles == {}
        coord.async_set_updated_data.assert_not_called()

    @pytest.mark.asyncio
    async def test_refuses_unsupported_unknown_or_bad_side(self):
        coord = _coordinator()
        _add(coord, _device("H6072"))
        _add(coord, _device(device_id="AA:BB:CC:DD:EE:FF:61:0A"))
        coord._devices["AA:BB:CC:DD:EE:FF:00:00"] = _device(device_id="AA:BB:CC:DD:EE:FF:00:00")
        coord.async_send_raw_ptreal = AsyncMock(return_value=True)

        assert await coord.async_set_side_switch(DEV, TOGGLE_LEFT_SIDE, False) is False
        assert await coord.async_set_side_switch("nope", TOGGLE_LEFT_SIDE, False) is False
        assert await coord.async_set_side_switch("AA:BB:CC:DD:EE:FF:00:00", TOGGLE_LEFT_SIDE, False) is False
        assert await coord.async_set_side_switch("AA:BB:CC:DD:EE:FF:61:0A", "middle", False) is False
        coord.async_send_raw_ptreal.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_goes_over_lan_ptreal(self):
        coord = _coordinator()
        _add(coord, _device())
        client = _FakeWriteClient()
        _lan_ready(coord, client)

        assert await coord.async_set_side_switch(DEV, TOGGLE_LEFT_SIDE, False) is True
        assert client.send_calls == [(IP, "ptReal", {"command": [base64.b64encode(_packet(0x10)).decode()]})]


def _switch(side: str = TOGGLE_LEFT_SIDE, *, sent: bool = True, state: GoveeDeviceState | None = None):
    coordinator = MagicMock()
    coordinator.async_set_side_switch = AsyncMock(return_value=sent)
    coordinator.get_state = MagicMock(return_value=state)
    entity = switch_mod.GoveeSideSwitchEntity(coordinator, _device(), side)
    entity.hass = MagicMock()
    entity.async_write_ha_state = MagicMock()
    return entity


class TestSetup:
    @pytest.mark.asyncio
    async def test_created_for_h610a_only(self):
        lamp, other = _device(), _device("H6072", device_id="AA:BB:CC:DD:EE:FF:60:72")
        group = replace(_device(device_id="11825917"), is_group=True)
        coordinator = MagicMock()
        coordinator.devices = {d.device_id: d for d in (lamp, other, group)}
        entry = MagicMock()
        entry.runtime_data = coordinator
        entry.options = {}
        added: list = []
        await switch_mod.async_setup_entry(MagicMock(), entry, added.extend)

        sides = [e for e in added if isinstance(e, switch_mod.GoveeSideSwitchEntity)]
        assert [(e._device_id, e.unique_id, e.translation_key) for e in sides] == [
            (DEV, f"{DEV}_left_side", "govee_left_side"),
            (DEV, f"{DEV}_right_side", "govee_right_side"),
        ]
        assert all(e.assumed_state for e in sides)


class TestEntity:
    def test_on_by_default(self):
        assert _switch().is_on is True
        assert _switch(state=GoveeDeviceState.create_empty(DEV)).is_on is True

    def test_reads_the_shared_value(self):
        state = GoveeDeviceState.create_empty(DEV)
        state.toggles[TOGGLE_RIGHT_SIDE] = False
        assert _switch(TOGGLE_RIGHT_SIDE, state=state).is_on is False
        assert _switch(TOGGLE_LEFT_SIDE, state=state).is_on is True

    @pytest.mark.asyncio
    @pytest.mark.parametrize(("method", "enabled"), [("async_turn_on", True), ("async_turn_off", False)])
    async def test_turn_sends_the_side(self, method, enabled):
        entity = _switch(TOGGLE_RIGHT_SIDE)
        await getattr(entity, method)()
        entity.coordinator.async_set_side_switch.assert_awaited_once_with(DEV, TOGGLE_RIGHT_SIDE, enabled)
        entity.async_write_ha_state.assert_called_once()

    @pytest.mark.asyncio
    async def test_failed_send_raises(self):
        entity = _switch(sent=False)
        with pytest.raises(HomeAssistantError):
            await entity.async_turn_off()
        entity.async_write_ha_state.assert_not_called()


class TestRestore:
    async def _restore(self, side: str, last: State | None, state: GoveeDeviceState | None) -> None:
        entity = _switch(side, state=state)
        entity.async_get_last_state = AsyncMock(return_value=last)
        await entity.async_added_to_hass()

    @pytest.mark.asyncio
    @pytest.mark.parametrize(("last", "expected"), [(STATE_OFF, False), (STATE_ON, True)])
    async def test_restores_into_the_shared_state(self, last, expected):
        state = GoveeDeviceState.create_empty(DEV)
        await self._restore(TOGGLE_LEFT_SIDE, State("switch.left_side", last), state)
        assert state.toggles == {TOGGLE_LEFT_SIDE: expected}

    @pytest.mark.asyncio
    async def test_unavailable_or_missing_last_state_stays_default(self):
        state = GoveeDeviceState.create_empty(DEV)
        await self._restore(TOGGLE_LEFT_SIDE, State("switch.left_side", STATE_UNAVAILABLE), state)
        await self._restore(TOGGLE_RIGHT_SIDE, None, state)
        assert state.toggles == {}

    @pytest.mark.asyncio
    async def test_a_value_already_sent_wins(self):
        state = GoveeDeviceState.create_empty(DEV)
        state.toggles[TOGGLE_LEFT_SIDE] = True
        await self._restore(TOGGLE_LEFT_SIDE, State("switch.left_side", STATE_OFF), state)
        assert state.toggles == {TOGGLE_LEFT_SIDE: True}

    @pytest.mark.asyncio
    async def test_no_device_state_yet(self):
        # Nothing to restore into; the switch reads as on.
        entity = _switch(state=None)
        entity.async_get_last_state = AsyncMock(return_value=State("switch.left_side", STATE_OFF))
        await entity.async_added_to_hass()
        assert entity.is_on is True


def test_name_and_icon_exist_for_every_language():
    icons = json.loads((ROOT / "icons.json").read_text())
    for key in ("govee_left_side", "govee_right_side"):
        assert icons["entity"]["switch"][key]["default"].startswith("mdi:")
        for path in [ROOT / "strings.json", *sorted((ROOT / "translations").glob("*.json"))]:
            strings = json.loads(path.read_text())
            assert strings["entity"]["switch"][key]["name"], path.name
