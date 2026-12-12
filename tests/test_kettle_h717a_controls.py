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
        coordinator = _entity_coordinator(_polled(power_state=False, kettle_preset_temperatures={2: {0: 201.0}}))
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

    async def test_preset_only_while_off(self):
        """As in the app: a preset write selects it, so while the kettle is on it would start heating."""
        coordinator = _entity_coordinator(_polled(power_state=True))
        number = GoveeKettlePresetNumber(coordinator, _device(), 2, "Black Tea/Boil")
        with pytest.raises(ServiceValidationError) as err:
            await number.async_set_native_value(212.0)
        assert err.value.translation_key == "kettle_preset_while_on"
        coordinator.kettles.async_set_preset_temperature.assert_not_awaited()


async def test_a_preset_edit_sends_nothing_after_it(hass: HomeAssistant):
    """2026-12-12: switching back with the cloud workMode command turned the kettle on; nothing follows the write."""
    coordinator = _coordinator(hass)
    coordinator._ble_manager.async_send_ble_packet = AsyncMock(return_value=True)
    coordinator.kettles.schedule_followup = MagicMock()
    coordinator.async_control_device = AsyncMock(return_value=True)
    coordinator._states[H717A_DEVICE_ID].work_mode = 3
    await coordinator.kettles.async_set_preset_temperature(H717A_DEVICE_ID, 4, 195)
    frames = [build_packet([0xAA, 0x05, 0x00, 0x04]), build_packet([0xAA, 0x05, 0x04, 0xC3])]
    coordinator._on_mqtt_state_update(H717A_DEVICE_ID, {"_op_frames": [f.hex() for f in frames]})
    await hass.async_block_till_done()
    coordinator.async_control_device.assert_not_awaited()
    assert coordinator._states[H717A_DEVICE_ID].work_mode == 4


class TestSelectWithoutStarting:
    """Mode and target changes go out as ``33 05 <wm> <°F>``: the cloud command also starts the kettle.

    2026-12-12: the cloud workMode command started an off kettle (12:13:09),
    the preset frame selected without starting (12:13:02).
    """

    def _coordinator(self, hass: HomeAssistant, *, mqtt: bool = True):
        coordinator = _coordinator(hass)
        coordinator._ble_manager = MagicMock(available=mqtt, async_send_ble_packet=AsyncMock(return_value=True))
        coordinator.kettles.schedule_followup = MagicMock()
        state = coordinator._states[H717A_DEVICE_ID]
        state.kettle_preset_temperatures = {1: {0: 190.0}, 2: {0: 212.0}, 3: {0: 180.0}, 4: {0: 195.0}}
        return coordinator

    def _sent(self, coordinator) -> list[str]:
        return coordinator._ble_manager.async_send_ble_packet.await_args.args[2]

    async def test_a_brew_mode_with_its_temperature(self, hass: HomeAssistant):
        from custom_components.govee.models import WorkModeCommand

        coordinator = self._coordinator(hass)
        assert await coordinator.async_control_device(H717A_DEVICE_ID, WorkModeCommand(work_mode=3, mode_value=0))
        assert self._sent(coordinator) == [_frame(0x33, 0x05, 0x03, 0xB4)]
        coordinator._api_client.control_device.assert_not_awaited()

    @pytest.mark.parametrize(("temperature", "unit"), [(190, "Fahrenheit"), (88, "Celsius")])
    async def test_a_target_selects_mode_1(self, hass: HomeAssistant, temperature, unit):
        from custom_components.govee.models import TemperatureSettingCommand
        from custom_components.govee.models.device import INSTANCE_SLIDER_TEMPERATURE

        coordinator = self._coordinator(hass)
        command = TemperatureSettingCommand(
            temperature=temperature, unit=unit, auto_stop=None, setting_instance=INSTANCE_SLIDER_TEMPERATURE
        )
        assert await coordinator.async_control_device(H717A_DEVICE_ID, command)
        assert self._sent(coordinator) == [_frame(0x33, 0x05, 0x01, 0xBE)]  # 88 °C = 190.4 °F
        coordinator._api_client.control_device.assert_not_awaited()

    async def test_manual_uses_its_stored_temperature(self, hass: HomeAssistant):
        from custom_components.govee.models import WorkModeCommand

        coordinator = self._coordinator(hass)
        await coordinator.async_control_device(H717A_DEVICE_ID, WorkModeCommand(work_mode=1, mode_value=0))
        assert self._sent(coordinator) == [_frame(0x33, 0x05, 0x01, 0xBE)]

    async def test_unknown_preset_temperature_falls_back_to_the_cloud(self, hass: HomeAssistant):
        from custom_components.govee.models import WorkModeCommand

        coordinator = self._coordinator(hass)
        await coordinator.async_control_device(H717A_DEVICE_ID, WorkModeCommand(work_mode=5, mode_value=0))
        coordinator._ble_manager.async_send_ble_packet.assert_not_awaited()
        coordinator._api_client.control_device.assert_awaited_once()
        coordinator.kettles.async_shutdown()

    async def test_without_aws_iot_the_cloud_carries_it(self, hass: HomeAssistant):
        from custom_components.govee.models import WorkModeCommand

        coordinator = self._coordinator(hass, mqtt=False)
        await coordinator.async_control_device(H717A_DEVICE_ID, WorkModeCommand(work_mode=3, mode_value=0))
        coordinator._ble_manager.async_send_ble_packet.assert_not_awaited()
        coordinator._api_client.control_device.assert_awaited_once()
        coordinator.kettles.async_shutdown()

    async def test_power_still_goes_to_the_cloud(self, hass: HomeAssistant):
        from custom_components.govee.models import PowerCommand

        coordinator = self._coordinator(hass)
        await coordinator.async_control_device(H717A_DEVICE_ID, PowerCommand(power_on=True))
        coordinator._ble_manager.async_send_ble_packet.assert_not_awaited()
        coordinator.kettles.async_shutdown()


class TestPresetAvailability:
    """As in the Govee app, a preset can be changed only while the kettle is off: while on it is not offered."""

    def _number(self, power_state):
        coordinator = _entity_coordinator(_polled(power_state=power_state))
        coordinator.last_update_success = True
        coordinator.device_reachable = MagicMock(return_value=True)
        return GoveeKettlePresetNumber(coordinator, _device(), 2, "Black Tea/Boil"), coordinator

    @pytest.mark.parametrize(("power_state", "available"), [(False, True), (True, False), (None, False)])
    def test_only_while_off(self, power_state, available):
        number, _ = self._number(power_state)
        assert number.available is available

    def test_an_unreachable_kettle_stays_unavailable(self):
        number, coordinator = self._number(False)
        coordinator.device_reachable = MagicMock(return_value=False)
        assert number.available is False


def test_the_kettle_power_switch_has_a_kettle_icon():
    """A kettle with controls has its own "Power" key, so it gets a kettle icon instead of the generic switch."""
    import json
    from pathlib import Path

    from custom_components.govee.switch import GoveeAppliancePowerSwitchEntity

    root = Path(__file__).parents[1] / "custom_components" / "govee"
    coordinator = _entity_coordinator(_polled())
    switch = GoveeAppliancePowerSwitchEntity(coordinator, _device())
    assert switch.translation_key == "kettle_power"
    icons = json.loads((root / "icons.json").read_text())["entity"]["switch"]["kettle_power"]
    assert icons == {"default": "mdi:kettle", "state": {"off": "mdi:kettle-off"}}
    names = json.loads((root / "strings.json").read_text())["entity"]["switch"]["kettle_power"]
    assert names == {"name": "Power"}
    # Other appliances (and kettles without controls) keep the generic key.
    bare = GoveeAppliancePowerSwitchEntity(coordinator, _device("H7171"))
    bare_without = GoveeAppliancePowerSwitchEntity(
        coordinator,
        GoveeDevice.from_api_response(
            {
                **H717A_DEVICE,
                "sku": "H7171",
                "capabilities": [c for c in H717A_DEVICE["capabilities"] if c["instance"] == "powerSwitch"],
            }
        ),
    )
    assert bare.translation_key == "kettle_power"
    assert bare_without.translation_key == "govee_appliance_power"


class TestBeepAcknowledged:
    """The kettle reports Beep Alert only in a full status (10 s later on 2026-12-12 13:22), but it
    acknowledges the write at once with ``33 1f 00``: the switch follows that acknowledgement."""

    ACK = "331f00000000000000000000000000000000002c"

    async def _sent(self, hass: HomeAssistant, enabled: bool = True):
        coordinator = _coordinator(hass)
        coordinator._ble_manager.async_send_ble_packet = AsyncMock(return_value=True)
        coordinator.kettles.schedule_followup = MagicMock()
        coordinator._states[H717A_DEVICE_ID].kettle_beep = not enabled
        await coordinator.kettles.async_set_beep(H717A_DEVICE_ID, enabled)
        return coordinator

    def _push(self, coordinator, *frames: str):
        coordinator._on_mqtt_state_update(H717A_DEVICE_ID, {"_op_frames": list(frames)})

    @pytest.mark.parametrize("enabled", [True, False])
    async def test_the_acknowledgement_sets_it(self, hass: HomeAssistant, enabled):
        coordinator = await self._sent(hass, enabled)
        assert coordinator._states[H717A_DEVICE_ID].kettle_beep is (not enabled)  # nothing before the kettle answers
        self._push(coordinator, self.ACK)
        assert coordinator._states[H717A_DEVICE_ID].kettle_beep is enabled

    async def test_the_full_status_still_decides(self, hass: HomeAssistant):
        coordinator = await self._sent(hass, True)
        self._push(coordinator, self.ACK)
        self._push(coordinator, "aa1f0600000000000000000000000000000000b3")
        assert coordinator._states[H717A_DEVICE_ID].kettle_beep is False

    async def test_an_acknowledgement_without_a_write_changes_nothing(self, hass: HomeAssistant):
        coordinator = _coordinator(hass)
        coordinator._states[H717A_DEVICE_ID].kettle_beep = False
        self._push(coordinator, self.ACK)
        assert coordinator._states[H717A_DEVICE_ID].kettle_beep is False

    async def test_a_late_acknowledgement_is_ignored(self, hass: HomeAssistant, monkeypatch):
        import custom_components.govee.kettle.manager as manager

        coordinator = await self._sent(hass, True)
        later = manager.time.monotonic() + manager.KETTLE_ACK_SECONDS + 1
        monkeypatch.setattr(manager.time, "monotonic", lambda: later)
        self._push(coordinator, self.ACK)
        assert coordinator._states[H717A_DEVICE_ID].kettle_beep is False

    async def test_a_failed_send_waits_for_nothing(self, hass: HomeAssistant):
        coordinator = _coordinator(hass)
        coordinator._ble_manager.async_send_ble_packet = AsyncMock(return_value=False)
        coordinator._states[H717A_DEVICE_ID].kettle_beep = False
        await coordinator.kettles.async_set_beep(H717A_DEVICE_ID, True)
        self._push(coordinator, self.ACK)
        assert coordinator._states[H717A_DEVICE_ID].kettle_beep is False
