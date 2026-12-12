"""H717A as a decoded kettle: live state from its pushes, app-named modes, schedule.

Built from a user's live capture (2026-12-12): the H717A's pushes and app
changes (multiSync) carry its mode, set points, water temperature, heating
status, keep warm and scheduled start in frames (see test_kettle_h717a_frames);
the cloud poll lags behind them. Its on-base and button frames are not
confirmed, so those entities stay with the H7175 layout.
"""

from __future__ import annotations

import base64
import json

import pytest
from datetime import UTC, datetime
from unittest.mock import MagicMock

from homeassistant.core import HomeAssistant

from custom_components.govee.kettle.entities import (
    GoveeKettleBrewModeSelect,
    kettle_binary_sensors,
    kettle_events,
    kettle_sensors,
)
from custom_components.govee.kettle.modes import kettle_modes
from custom_components.govee.models import GoveeDevice, TemperatureSettingCommand
from custom_components.govee.models.device import INSTANCE_SLIDER_TEMPERATURE

from .kettle_samples import H717A_DEVICE, H717A_DEVICE_ID, H717A_MQTT
from .test_kettle_cloud_controls import _coordinator as _cloud_coordinator
from .test_kettle_cloud_controls import _polled
from .test_kettle_h717a_frames import KEEPING_WARM_PUSH
from .test_kettle_multisync import _client, _message

MODES = {
    "black_tea_boil": (2, 0),
    "green_tea": (3, 0),
    "oolong_tea": (4, 0),
    "coffee": (5, 0),
    "manual": (1, 0),
}


def _device(**changes) -> GoveeDevice:
    return GoveeDevice.from_api_response({**H717A_DEVICE, **changes})


def _coordinator(hass: HomeAssistant):
    return _cloud_coordinator(hass, _device())


def _push(coordinator, frames: list[bytes], **state) -> None:
    coordinator._on_mqtt_state_update(H717A_DEVICE_ID, {**state, "_op_frames": [f.hex() for f in frames]})


def _multisync(*frame_hexes: str, set_tem: int) -> dict:
    command = [base64.b64encode(bytes.fromhex(h)).decode() for h in frame_hexes]
    return {
        "sku": "H717A",
        "device": H717A_DEVICE_ID,
        "cmd": "multiSync",
        "state": {"result": 1, "sta": {"setTem": set_tem, "temp_ctrlerr": 0}},
        "op": {"command": command},
    }


class TestDevice:
    def test_layouts(self):
        assert _device().decodes_kettle_frames is True
        assert _device().kettle_frame_layout == "h717a"
        assert GoveeDevice.from_api_response({**H717A_DEVICE, "sku": "H7175"}).kettle_frame_layout == "h7175"
        other = GoveeDevice.from_api_response({**H717A_DEVICE, "sku": "H7171"})
        assert (other.decodes_kettle_frames, other.kettle_frame_layout) == (False, None)

    def test_modes_take_the_app_names_and_manual_is_workmode_1(self):
        assert kettle_modes(_device()) == MODES


class TestPush:
    def test_a_status_push_sets_the_live_state(self, hass: HomeAssistant):
        coordinator = _coordinator(hass)
        _push(coordinator, KEEPING_WARM_PUSH, onOff=1, sta={"setTem": 20500, "temp_ctrlerr": 0})
        state = coordinator._states[H717A_DEVICE_ID]
        assert (state.work_mode, state.kettle_target_temperature, state.sensor_temperature) == (5, 205.0, 207.0)
        assert state.kettle_heating_status == "keeping_warm"
        assert (state.kettle_keep_warm_enabled, state.kettle_keep_warm_minutes) == (True, 30)
        assert state.kettle_keep_warm_remaining == 28
        assert state.kettle_preset_temperatures[2] == {0: 212.0}
        assert state.kettle_schedule_enabled is False
        assert state.kettle_schedule_start == datetime(2026, 12, 12, 10, 55, tzinfo=UTC)
        assert state.kettle_beep is True
        assert state.kettle_on_base is True

    def test_water_temperature_unit_is_the_kettles(self, hass: HomeAssistant):
        """The water-temperature sensor now takes the kettle's declared unit (°F here), not the API option."""
        from custom_components.govee.sensor import GoveeTemperatureSensor

        coordinator = _coordinator(hass)
        assert coordinator._states[H717A_DEVICE_ID].device_temperature_unit == "Fahrenheit"
        assert coordinator.kettles.reports_fahrenheit(H717A_DEVICE_ID) is True
        sensor = GoveeTemperatureSensor(coordinator, _device())
        assert round(sensor.native_value, 1) == 74.4  # the sample's 166 °F

    def test_the_stored_sample_push(self, hass: HomeAssistant):
        """The first diagnostics' push: temperature set directly (211 °F), idle, water 170 °F."""
        coordinator = _coordinator(hass)
        coordinator._on_mqtt_state_update(H717A_DEVICE_ID, dict(H717A_MQTT))
        state = coordinator._states[H717A_DEVICE_ID]
        assert (state.work_mode, state.kettle_target_temperature, state.sensor_temperature) == (1, 211.0, 170.0)
        assert state.kettle_heating_status == "idle"
        assert state.kettle_schedule_start is None  # aa 23 carried no start

    async def test_selecting_green_tea_in_the_app(self, hass: HomeAssistant):
        """06:15:44: M2 (Green Tea) pressed in the app, by multiSync."""
        coordinator = _coordinator(hass)
        client = _client(kettle=None)[0]
        client._on_state_update = coordinator._on_mqtt_state_update
        client._is_kettle = coordinator._mqtt_is_kettle
        await client._handle_message(
            _message(
                _multisync(
                    "aa050003000000000000000000000000000000ac",
                    "aa0503b400000000000000000000000000000018",
                    set_tem=18000,
                )
            )
        )
        state = coordinator._states[H717A_DEVICE_ID]
        assert (state.work_mode, state.kettle_target_temperature) == (3, 180.0)
        select = GoveeKettleBrewModeSelect(MagicMock(get_state=MagicMock(return_value=state)), _device())
        assert select.current_option == "green_tea"

    async def test_a_target_from_home_assistant_selects_manual(self, hass: HomeAssistant):
        coordinator = _coordinator(hass)
        command = TemperatureSettingCommand(
            temperature=190, unit="Fahrenheit", auto_stop=None, setting_instance=INSTANCE_SLIDER_TEMPERATURE
        )
        await coordinator.async_control_device(H717A_DEVICE_ID, command)
        state = coordinator._states[H717A_DEVICE_ID]
        assert (state.work_mode, state.kettle_target_temperature) == (1, 190.0)
        coordinator.kettles.async_shutdown()


class TestEntities:
    def _coordinator(self, state):
        return MagicMock(devices={H717A_DEVICE_ID: _device()}, get_state=MagicMock(return_value=state))

    def test_status_entities_without_base_and_button(self):
        coordinator = self._coordinator(_polled())
        assert [type(e).__name__ for e in kettle_sensors(coordinator)] == [
            "GoveeKettleHeatingStatusSensor",
            "GoveeKettleKeepWarmRemainingSensor",
            "GoveeKettleScheduledStartSensor",
        ]
        # Keep warm is the switch (kettle_switches); on base is confirmed (2026-12-12 13:08).
        assert [type(e).__name__ for e in kettle_binary_sensors(coordinator)] == [
            "GoveeKettleOnBaseBinarySensor",
            "GoveeKettleNoWaterBinarySensor",
            "GoveeKettleFaultBinarySensor",
        ]
        assert kettle_events(coordinator) == []

    def test_scheduled_start(self):
        start = datetime(2026, 12, 12, 14, 22, tzinfo=UTC)
        on = _polled(kettle_schedule_enabled=True, kettle_schedule_start=start)
        off = _polled(kettle_schedule_enabled=False, kettle_schedule_start=start)
        sensors = [kettle_sensors(self._coordinator(s))[-1] for s in (on, off)]
        assert [s.native_value for s in sensors] == [start, None]
        assert sensors[0].unique_id == f"{H717A_DEVICE_ID}_kettle_scheduled_start"


def test_payload_helper_is_valid_json():
    assert json.loads(json.dumps(_multisync("aa050001000000000000000000000000000000ae", set_tem=19000)))


async def test_no_water_from_the_dry_boil_push(hass: HomeAssistant):
    """The dry-boil push (13:30:17) sets No water and keeps the kettle on its base; lifting it clears No water."""
    from custom_components.govee.kettle.entities import GoveeKettleNoWaterBinarySensor, kettle_binary_sensors

    coordinator = _coordinator(hass)
    push = {
        "onOff": 0,
        "_op_frames": ["aa170001010000000000000000000000000000bd", "aa190000000000000000000000000000000000b3"],
    }
    coordinator._on_mqtt_state_update(H717A_DEVICE_ID, push)
    state = coordinator._states[H717A_DEVICE_ID]
    assert (state.kettle_on_base, state.kettle_no_water) == (True, True)
    sensor = next(e for e in kettle_binary_sensors(coordinator) if isinstance(e, GoveeKettleNoWaterBinarySensor))
    assert sensor.is_on is True
    assert sensor.device_class == "problem"
    assert sensor.translation_key == "kettle_no_water"
    coordinator._on_mqtt_state_update(H717A_DEVICE_ID, {"_op_frames": ["aa170002020000000000000000000000000000bd"]})
    assert (state.kettle_on_base, state.kettle_no_water) == (False, False)


class TestFault:
    """``sta.temp_ctrlerr``: 0 in every capture. The manual's only fault codes are E1/E2 on the screen
    ("unplug the kettle, contact Customer Support"); a non-zero value is taken as a fault, shown raw."""

    def _sensor(self, coordinator):
        from custom_components.govee.kettle.entities import GoveeKettleFaultBinarySensor, kettle_binary_sensors

        return next(e for e in kettle_binary_sensors(coordinator) if isinstance(e, GoveeKettleFaultBinarySensor))

    async def test_zero_is_no_fault(self, hass: HomeAssistant):
        coordinator = _coordinator(hass)
        sensor = self._sensor(coordinator)
        assert sensor.is_on is None  # unknown until reported
        _push(coordinator, [], onOff=0, sta={"setTem": 21100, "temp_ctrlerr": 0})
        assert coordinator._states[H717A_DEVICE_ID].kettle_fault_code == 0
        assert sensor.is_on is False
        assert sensor.extra_state_attributes == {"code": 0}
        assert (sensor.device_class, sensor.translation_key) == ("problem", "kettle_fault")

    async def test_non_zero_is_a_fault_even_before_the_unit_is_known(self, hass: HomeAssistant):
        coordinator = _coordinator(hass)
        coordinator.kettles.unit_known = MagicMock(return_value=False)
        _push(coordinator, [], sta={"setTem": 21100, "temp_ctrlerr": 2})
        sensor = self._sensor(coordinator)
        assert sensor.is_on is True
        assert sensor.extra_state_attributes == {"code": 2}

    @pytest.mark.parametrize("sta", [{"setTem": 21100}, {"temp_ctrlerr": "x"}, {"temp_ctrlerr": True}, None])
    async def test_absent_or_odd_values_change_nothing(self, hass: HomeAssistant, sta):
        coordinator = _coordinator(hass)
        _push(coordinator, [], sta={"temp_ctrlerr": 1})
        _push(coordinator, [], sta=sta)
        assert coordinator._states[H717A_DEVICE_ID].kettle_fault_code == 1

    async def test_a_poll_keeps_it(self, hass: HomeAssistant):
        from custom_components.govee.kettle.manager import _PUSH_ONLY_FIELDS

        assert "kettle_fault_code" in _PUSH_ONLY_FIELDS
