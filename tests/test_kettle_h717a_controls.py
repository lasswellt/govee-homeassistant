"""H717A keep warm and preset temperatures, written as frames over AWS IoT (ptReal).

Not hardware-confirmed: the frames follow the ``33`` = command / ``aa`` =
status convention (``33 05 00 <workMode>`` selects a mode, as ``aa 05 00``
reports it). The controls therefore show only what the kettle pushes back,
never an optimistic value, so a frame the kettle ignores shows as no change.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.components.number import NumberMode
from homeassistant.const import UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.govee.api.ble_packet import build_packet, encode_packet_base64
from custom_components.govee.kettle.entities import (
    GoveeKettleBeepSwitch,
    GoveeKettleKeepWarmDurationNumber,
    GoveeKettleKeepWarmSwitch,
    GoveeKettlePresetNumber,
    kettle_numbers,
    kettle_sensors,
    kettle_switches,
)
from custom_components.govee.models import GoveeDevice

from .kettle_samples import H717A_DEVICE, H717A_DEVICE_ID
from .test_kettle_cloud_controls import _polled
from .test_kettle_h717a import _coordinator


def _device(sku: str = "H717A") -> GoveeDevice:
    return GoveeDevice.from_api_response({**H717A_DEVICE, "sku": sku})


def _frame(*head: int) -> str:
    return encode_packet_base64(build_packet(list(head)))


def _entity_coordinator(state):
    coordinator = MagicMock(devices={H717A_DEVICE_ID: _device()}, get_state=MagicMock(return_value=state))
    coordinator.kettles.async_set_keep_warm = AsyncMock(return_value=True)
    coordinator.kettles.async_set_preset_temperature = AsyncMock(return_value=True)
    coordinator.kettles.async_set_beep = AsyncMock(return_value=True)
    return coordinator


class TestManager:
    async def _sent(self, hass: HomeAssistant, call):
        coordinator = _coordinator(hass)
        coordinator._ble_manager.async_send_ble_packet = AsyncMock(return_value=True)
        coordinator.kettles.schedule_followup = MagicMock()
        ok = await call(coordinator)
        send = coordinator._ble_manager.async_send_ble_packet
        return coordinator, ok, send

    async def test_keep_warm_on_keeps_its_duration(self, hass: HomeAssistant):
        async def call(coordinator):
            coordinator._states[H717A_DEVICE_ID].kettle_keep_warm_minutes = 60
            return await coordinator.kettles.async_set_keep_warm(H717A_DEVICE_ID, True)

        coordinator, ok, send = await self._sent(hass, call)
        assert ok is True
        send.assert_awaited_once_with(H717A_DEVICE_ID, "H717A", [_frame(0x33, 0x22, 0x01, 0x00, 0x3C)])
        coordinator.kettles.schedule_followup.assert_called_once_with(H717A_DEVICE_ID)
        # Nothing optimistic: the kettle's push says whether it took.
        assert coordinator._states[H717A_DEVICE_ID].kettle_keep_warm_enabled is None

    async def test_keep_warm_defaults_to_30_minutes(self, hass: HomeAssistant):
        _, _, send = await self._sent(hass, lambda c: c.kettles.async_set_keep_warm(H717A_DEVICE_ID, True))
        assert send.await_args.args[2] == [_frame(0x33, 0x22, 0x01, 0x00, 0x1E)]

    async def test_keep_warm_off_and_a_duration(self, hass: HomeAssistant):
        _, _, send = await self._sent(hass, lambda c: c.kettles.async_set_keep_warm(H717A_DEVICE_ID, False, 90))
        assert send.await_args.args[2] == [_frame(0x33, 0x22, 0x00, 0x00, 0x5A)]

    async def test_preset_temperature_of_the_current_mode(self, hass: HomeAssistant):
        async def call(coordinator):
            coordinator._states[H717A_DEVICE_ID].work_mode = 2
            return await coordinator.kettles.async_set_preset_temperature(H717A_DEVICE_ID, 2, 212)

        _, ok, send = await self._sent(hass, call)
        assert ok is True
        assert send.await_args.args[2] == [_frame(0x33, 0x05, 0x02, 0xD4)]

    async def test_preset_temperature_of_another_mode_is_one_frame(self, hass: HomeAssistant):
        """A re-select in the same message is too early (2026-12-12): the kettle switches after both."""

        async def call(coordinator):
            coordinator._states[H717A_DEVICE_ID].work_mode = 2
            return await coordinator.kettles.async_set_preset_temperature(H717A_DEVICE_ID, 3, 175)

        _, _, send = await self._sent(hass, call)
        assert send.await_args.args[2] == [_frame(0x33, 0x05, 0x03, 0xAF)]

    async def test_preset_temperature_with_no_known_mode(self, hass: HomeAssistant):
        async def call(coordinator):
            coordinator._states[H717A_DEVICE_ID].work_mode = None
            return await coordinator.kettles.async_set_preset_temperature(H717A_DEVICE_ID, 3, 175)

        _, _, send = await self._sent(hass, call)
        assert send.await_args.args[2] == [_frame(0x33, 0x05, 0x03, 0xAF)]

    async def test_beep(self, hass: HomeAssistant):
        _, ok, send = await self._sent(hass, lambda c: c.kettles.async_set_beep(H717A_DEVICE_ID, True))
        assert ok is True
        assert send.await_args.args[2] == [_frame(0x33, 0x1F, 0x06, 0x01)]

    async def test_the_send_is_in_the_command_history(self, hass: HomeAssistant):
        coordinator, _, _ = await self._sent(hass, lambda c: c.kettles.async_set_keep_warm(H717A_DEVICE_ID, True))
        call = coordinator._api_client.record_local_command.call_args
        assert call.args[2] == "mqtt"
        assert call.kwargs["detail"] == f"ptReal {build_packet([0x33, 0x22, 0x01, 0x00, 0x1E]).hex()}"
        assert call.kwargs["delivered"] is True

    async def test_a_failed_send_is_not_followed_up(self, hass: HomeAssistant):
        coordinator = _coordinator(hass)
        coordinator._ble_manager.async_send_ble_packet = AsyncMock(return_value=False)
        coordinator.kettles.schedule_followup = MagicMock()
        assert await coordinator.kettles.async_set_keep_warm(H717A_DEVICE_ID, True) is False
        coordinator.kettles.schedule_followup.assert_not_called()

    async def test_unknown_device(self, hass: HomeAssistant):
        coordinator = _coordinator(hass)
        assert await coordinator.kettles.async_set_keep_warm("nope", True) is False


class TestEntities:
    def test_only_the_h717a_layout_gets_them(self):
        coordinator = MagicMock(
            devices={"a": _device(), "b": _device("H7175"), "c": _device("H7171")},
            get_state=MagicMock(return_value=_polled()),
        )
        assert [(type(e).__name__, e._device_id) for e in kettle_switches(coordinator)] == [
            ("GoveeKettleKeepWarmSwitch", H717A_DEVICE_ID),
            ("GoveeKettleBeepSwitch", H717A_DEVICE_ID),
        ]
        numbers = kettle_numbers(coordinator)
        assert [type(e).__name__ for e in numbers] == [
            "GoveeKettleKeepWarmDurationNumber",
            *["GoveeKettlePresetNumber"] * 4,
        ]
        assert [e.unique_id for e in numbers][1:] == [f"{H717A_DEVICE_ID}_kettle_preset_{wm}" for wm in (2, 3, 4, 5)]
        assert [e.translation_placeholders for e in numbers[1:]] == [
            {"mode": "Black Tea/Boil"},
            {"mode": "Green Tea"},
            {"mode": "Oolong Tea"},
            {"mode": "Coffee"},
        ]

    def test_the_h717a_has_no_separate_minutes_sensor(self):
        coordinator = MagicMock(devices={"a": _device()}, get_state=MagicMock(return_value=_polled()))
        assert "GoveeKettleKeepWarmMinutesSensor" not in [type(e).__name__ for e in kettle_sensors(coordinator)]

    async def test_keep_warm_switch(self):
        coordinator = _entity_coordinator(_polled(kettle_keep_warm_enabled=True))
        switch = GoveeKettleKeepWarmSwitch(coordinator, _device())
        assert switch.is_on is True
        await switch.async_turn_off()
        await switch.async_turn_on()
        assert [c.args for c in coordinator.kettles.async_set_keep_warm.await_args_list] == [
            (H717A_DEVICE_ID, False),
            (H717A_DEVICE_ID, True),
        ]

    async def test_a_refused_send_raises(self):
        coordinator = _entity_coordinator(_polled())
        coordinator.kettles.async_set_keep_warm = AsyncMock(return_value=False)
        with pytest.raises(HomeAssistantError):
            await GoveeKettleKeepWarmSwitch(coordinator, _device()).async_turn_on()

    async def test_duration(self):
        coordinator = _entity_coordinator(_polled(kettle_keep_warm_enabled=True, kettle_keep_warm_minutes=60))
        number = GoveeKettleKeepWarmDurationNumber(coordinator, _device())
        assert (number.native_value, number.native_min_value, number.native_max_value) == (60, 30, 120)
        await number.async_set_native_value(90.0)
        coordinator.kettles.async_set_keep_warm.assert_awaited_once_with(H717A_DEVICE_ID, True, 90)

    async def test_duration_needs_keep_warm_on(self):
        """As in the app: the duration is only offered while keep warm is on."""
        coordinator = _entity_coordinator(_polled(kettle_keep_warm_enabled=False, kettle_keep_warm_minutes=60))
        with pytest.raises(ServiceValidationError):
            await GoveeKettleKeepWarmDurationNumber(coordinator, _device()).async_set_native_value(90.0)
        coordinator.kettles.async_set_keep_warm.assert_not_awaited()

    async def test_preset(self):
        coordinator = _entity_coordinator(_polled(kettle_preset_temperatures={2: {0: 201.0}}))
        number = GoveeKettlePresetNumber(coordinator, _device(), 2, "Black Tea/Boil")
        assert number.native_unit_of_measurement == UnitOfTemperature.FAHRENHEIT
        assert number.mode == NumberMode.BOX
        assert (number.native_value, number.native_min_value, number.native_max_value) == (201.0, 104, 212)
        await number.async_set_native_value(212.0)
        coordinator.kettles.async_set_preset_temperature.assert_awaited_once_with(H717A_DEVICE_ID, 2, 212)
        assert GoveeKettlePresetNumber(_entity_coordinator(_polled()), _device(), 3, "Green Tea").native_value is None

    async def test_beep_switch(self):
        coordinator = _entity_coordinator(_polled(kettle_beep=False))
        switch = GoveeKettleBeepSwitch(coordinator, _device())
        assert (switch.is_on, switch.unique_id) == (False, f"{H717A_DEVICE_ID}_kettle_beep")
        await switch.async_turn_on()
        coordinator.kettles.async_set_beep.assert_awaited_once_with(H717A_DEVICE_ID, True)


def _selected(wm: int, fahrenheit: int) -> list[bytes]:
    """The pair the kettle pushes when it selects a mode (``aa 05 00 <wm>`` + ``aa 05 <wm> <°F>``)."""
    return [build_packet([0xAA, 0x05, 0x00, wm]), build_packet([0xAA, 0x05, wm, fahrenheit])]


class TestModeKept:
    """A preset edit selects that preset on the kettle; once it reports so, the earlier mode is restored."""

    async def _edit(self, hass: HomeAssistant, current: int, edited: int):
        coordinator = _coordinator(hass)
        coordinator._ble_manager.async_send_ble_packet = AsyncMock(return_value=True)
        coordinator.kettles.schedule_followup = MagicMock()
        coordinator.async_control_device = AsyncMock(return_value=True)
        state = coordinator._states[H717A_DEVICE_ID]
        state.work_mode = current
        state.kettle_preset_temperatures = {1: {0: 190.0}, 2: {0: 212.0}, 3: {0: 180.0}, 4: {0: 195.0}}
        await coordinator.kettles.async_set_preset_temperature(H717A_DEVICE_ID, edited, 175)
        return coordinator

    def _push(self, coordinator, frames):
        coordinator._on_mqtt_state_update(H717A_DEVICE_ID, {"_op_frames": [f.hex() for f in frames]})

    async def test_restored_by_a_cloud_work_mode(self, hass: HomeAssistant):
        from custom_components.govee.models import WorkModeCommand

        coordinator = await self._edit(hass, current=3, edited=4)
        self._push(coordinator, _selected(4, 175))
        await hass.async_block_till_done()
        coordinator.async_control_device.assert_awaited_once_with(
            H717A_DEVICE_ID, WorkModeCommand(work_mode=3, mode_value=0)
        )
        # Only once: the push that confirms the restore does not start another.
        self._push(coordinator, _selected(3, 180))
        self._push(coordinator, _selected(4, 175))
        await hass.async_block_till_done()
        assert coordinator.async_control_device.await_count == 1
        coordinator.kettles.async_shutdown()

    async def test_a_temperature_set_directly_is_sent_again(self, hass: HomeAssistant):
        """Mode 1 is no workMode option of the H717A: its temperature is set again (as the water heater does)."""
        from custom_components.govee.models import TemperatureSettingCommand

        coordinator = await self._edit(hass, current=1, edited=4)
        self._push(coordinator, _selected(4, 175))
        await hass.async_block_till_done()
        command = coordinator.async_control_device.await_args.args[1]
        assert isinstance(command, TemperatureSettingCommand)
        assert (command.temperature, command.unit) == (190, "Fahrenheit")
        coordinator.kettles.async_shutdown()

    async def test_nothing_to_restore(self, hass: HomeAssistant):
        coordinator = await self._edit(hass, current=4, edited=4)  # its own mode
        self._push(coordinator, _selected(4, 175))
        await hass.async_block_till_done()
        coordinator.async_control_device.assert_not_awaited()

    async def test_a_restore_expires(self, hass: HomeAssistant, monkeypatch):
        """A preset selected long after the edit (in the app, say) is left alone."""
        import custom_components.govee.kettle.manager as manager

        coordinator = await self._edit(hass, current=3, edited=4)
        clock = manager.time.monotonic() + manager.KETTLE_PRESET_RESTORE_SECONDS + 1
        monkeypatch.setattr(manager.time, "monotonic", lambda: clock)
        self._push(coordinator, _selected(4, 175))
        await hass.async_block_till_done()
        coordinator.async_control_device.assert_not_awaited()

    async def test_another_mode_change_cancels_it(self, hass: HomeAssistant):
        coordinator = await self._edit(hass, current=3, edited=4)
        self._push(coordinator, _selected(5, 205))  # someone picked Coffee first
        self._push(coordinator, _selected(4, 175))
        await hass.async_block_till_done()
        coordinator.async_control_device.assert_not_awaited()
