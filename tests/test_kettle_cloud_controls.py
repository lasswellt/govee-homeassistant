"""Kettles without decoded frames: water heater and Brew mode over the cloud API.

The H717A Smart Kettle Pro declares ``sliderTemperature`` (40-100 °C) and
``workMode`` M1-M4 (workMode 2-5) in its Developer API capabilities. Those
are enough for the water heater and the Brew mode select of a kettle whose
frames are not decoded. The H717A's frames are decoded since 2026-12-12
(test_kettle_h717a), so these tests use its capabilities under a stand-in SKU
(``CLOUD_ONLY_SKU``) that stays cloud-only: no frame-based status entities,
follow-up reads or "manual" mode, and its pushed frames are only recorded.
"""

from __future__ import annotations

import logging
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.components.water_heater import WaterHeaterEntityFeature
from homeassistant.const import STATE_OFF
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.govee.const import SUFFIX_KETTLE, SUFFIX_KETTLE_BREW_MODE
from custom_components.govee.coordinator import GoveeCoordinator
from custom_components.govee.diagnostics import _device_diag
from custom_components.govee.kettle.entities import (
    GoveeKettleBrewModeSelect,
    kettle_binary_sensors,
    kettle_events,
    kettle_selects,
    kettle_sensors,
)
from custom_components.govee.kettle.modes import kettle_modes
from custom_components.govee.models import (
    GoveeDevice,
    GoveeDeviceState,
    PowerCommand,
    TemperatureSettingCommand,
    WorkModeCommand,
)
from custom_components.govee.models.device import INSTANCE_SLIDER_TEMPERATURE
from custom_components.govee.switch import GoveeAppliancePowerSwitchEntity
from custom_components.govee.water_heater import GoveeKettleWaterHeater

from .kettle_samples import H717A_DEVICE, H717A_DEVICE_ID, H717A_MQTT, H717A_STATE
from .test_setup_entry import _setup_entry

MODES = {"m1": (2, 0), "m2": (3, 0), "m3": (4, 0), "m4": (5, 0)}
# A kettle with the H717A's capabilities whose frames are not decoded.
CLOUD_ONLY_SKU = "H7171"


def _device(**changes) -> GoveeDevice:
    return GoveeDevice.from_api_response({**H717A_DEVICE, "sku": CLOUD_ONLY_SKU, **changes})


def _without(instance: str) -> GoveeDevice:
    return _device(
        device=f"no-{instance}",
        capabilities=[c for c in H717A_DEVICE["capabilities"] if c["instance"] != instance],
    )


def _polled(**fields) -> GoveeDeviceState:
    state = GoveeDeviceState.create_empty(H717A_DEVICE_ID)
    state.update_from_api(H717A_STATE)
    for name, value in fields.items():
        setattr(state, name, value)
    return state


def _slider(temperature: int) -> TemperatureSettingCommand:
    return TemperatureSettingCommand(
        temperature=temperature, unit="Fahrenheit", auto_stop=None, setting_instance=INSTANCE_SLIDER_TEMPERATURE
    )


def _entity_coordinator(state: GoveeDeviceState | None) -> MagicMock:
    coordinator = MagicMock()
    coordinator.get_state = MagicMock(return_value=state)
    coordinator.async_control_device = AsyncMock(return_value=True)
    coordinator.kettles.reports_fahrenheit = MagicMock(return_value=True)
    coordinator.last_update_success = True
    return coordinator


def _coordinator(hass: HomeAssistant, device: GoveeDevice | None = None) -> GoveeCoordinator:
    coordinator = GoveeCoordinator(
        hass=hass,
        config_entry=MagicMock(entry_id="entry", options={}),
        api_client=MagicMock(),
        iot_credentials=None,
        poll_interval=60,
    )
    coordinator._devices[H717A_DEVICE_ID] = device or _device()
    coordinator._states[H717A_DEVICE_ID] = _polled()
    coordinator._api_client.rate_limit_remaining = 100
    coordinator._api_client.requests_today = 0
    coordinator._api_client.control_device = AsyncMock(return_value=True)
    coordinator.async_set_updated_data = MagicMock()
    coordinator.async_update_listeners = MagicMock()
    return coordinator


class TestGate:
    def test_h717a_has_controls_but_no_frames(self):
        device = _device()
        assert device.has_kettle_controls is True
        assert device.decodes_kettle_frames is False

    def test_either_capability_is_enough(self):
        assert _without("workMode").has_kettle_controls is True
        assert _without("sliderTemperature").has_kettle_controls is True

    def test_a_kettle_with_neither_has_none(self):
        bare = _device(
            capabilities=[
                c for c in H717A_DEVICE["capabilities"] if c["instance"] in ("powerSwitch", "sensorTemperature")
            ]
        )
        assert bare.has_kettle_controls is False

    def test_only_kettles(self):
        assert _device(type="devices.types.heater").has_kettle_controls is False


class TestModes:
    def test_m1_to_m4_without_manual(self):
        """workMode 6 "manual" is H7175 behaviour; the H717A reports workMode 1 instead (unmapped)."""
        assert kettle_modes(_device()) == MODES

    def test_poll_workmode_1_is_unknown(self):
        entity = GoveeKettleBrewModeSelect(_entity_coordinator(_polled()), _device())
        assert entity.current_option is None


class TestEntities:
    def test_select_for_capability_kettles(self):
        devices = [_device(), _without("workMode")]
        coordinator = MagicMock(devices={d.device_id: d for d in devices})
        assert [e._device.device_id for e in kettle_selects(coordinator)] == [H717A_DEVICE_ID]

    def test_no_frame_status_entities(self):
        coordinator = MagicMock(devices={H717A_DEVICE_ID: _device()})
        assert kettle_sensors(coordinator) == []
        assert kettle_binary_sensors(coordinator) == []
        assert kettle_events(coordinator) == []

    def test_power_switch_is_named_power_beside_the_water_heater(self):
        switch = GoveeAppliancePowerSwitchEntity(_entity_coordinator(_polled()), _device())
        assert "_attr_name" not in vars(switch)

    async def test_select_sends_work_mode(self):
        coordinator = _entity_coordinator(_polled(power_state=False))
        entity = GoveeKettleBrewModeSelect(coordinator, _device())
        assert entity.options == list(MODES)
        await entity.async_select_option("m3")
        assert coordinator.async_control_device.await_args.args[1] == WorkModeCommand(work_mode=4, mode_value=0)


class TestWaterHeater:
    def _heater(self, state: GoveeDeviceState) -> tuple[GoveeKettleWaterHeater, MagicMock]:
        coordinator = _entity_coordinator(state)
        entity = GoveeKettleWaterHeater(coordinator, _device())
        entity.hass = MagicMock()
        entity.async_write_ha_state = MagicMock()
        return entity, coordinator

    def test_features_range_and_values(self):
        entity, _ = self._heater(_polled())
        assert entity.supported_features == (
            WaterHeaterEntityFeature.TARGET_TEMPERATURE
            | WaterHeaterEntityFeature.OPERATION_MODE
            | WaterHeaterEntityFeature.ON_OFF
        )
        assert entity.operation_list == [STATE_OFF, *MODES]
        # 40-100 °C on a kettle that declares Fahrenheit.
        assert (entity.min_temp, entity.max_temp) == (104, 212)
        assert entity.current_operation == STATE_OFF
        temps = (entity._water_temperature, entity._target)
        assert temps == (166.0, 211.0)

    async def test_mode_switches_it_on(self):
        entity, coordinator = self._heater(_polled(power_state=False))
        await entity.async_set_operation_mode("m2")
        assert [c.args[1] for c in coordinator.async_control_device.await_args_list] == [
            WorkModeCommand(work_mode=3, mode_value=0),
            PowerCommand(power_on=True),
        ]

    async def test_target(self):
        entity, coordinator = self._heater(_polled())
        await entity.async_set_temperature(temperature=500)
        assert coordinator.async_control_device.await_args.args[1] == _slider(212)


class TestCoordinator:
    async def test_mode_kept_over_an_older_poll(self, hass: HomeAssistant):
        coordinator = _coordinator(hass)
        await coordinator.async_control_device(H717A_DEVICE_ID, WorkModeCommand(work_mode=3, mode_value=0))
        state = coordinator._states[H717A_DEVICE_ID]
        assert state.work_mode == 3
        coordinator._api_client.get_device_state = AsyncMock(return_value=_polled())
        result = await coordinator._fetch_device_state(H717A_DEVICE_ID, coordinator._devices[H717A_DEVICE_ID])
        assert result.work_mode == 3  # the command beats a cloud read still saying 1
        assert coordinator.kettles._followups == {}  # follow-ups stay with decoded kettles

    async def test_target_shown_without_guessing_the_mode(self, hass: HomeAssistant):
        coordinator = _coordinator(hass)
        await coordinator.async_control_device(H717A_DEVICE_ID, _slider(200))
        state = coordinator._states[H717A_DEVICE_ID]
        assert state.kettle_target_temperature == 200.0
        assert state.work_mode == 1  # not forced to the H7175's workMode 6
        assert state.heater_temperature is None

    async def test_target_kept_when_the_poll_has_none(self, hass: HomeAssistant):
        coordinator = _coordinator(hass)
        coordinator._api_client.get_device_state = AsyncMock(
            return_value=GoveeDeviceState.create_empty(H717A_DEVICE_ID)
        )
        result = await coordinator._fetch_device_state(H717A_DEVICE_ID, coordinator._devices[H717A_DEVICE_ID])
        assert result.kettle_target_temperature == 211.0

    def test_push_frames_are_not_decoded(self, hass: HomeAssistant):
        coordinator = _coordinator(hass)
        coordinator._on_mqtt_state_update(H717A_DEVICE_ID, dict(H717A_MQTT))
        state = coordinator._states[H717A_DEVICE_ID]
        assert state.work_mode == 1
        assert state.kettle_preset_temperatures == {}
        assert state.kettle_heating_status is None


def _frame(hex19: str) -> str:
    """A status or command frame with its XOR checksum appended."""
    body = bytes.fromhex(hex19)
    checksum = 0
    for byte in body:
        checksum ^= byte
    return (body + bytes([checksum])).hex()


# M1 changed from 212 to 208 °F, and a keep-warm echo, as they might arrive
# after a change in the Govee app; recorded, never decoded.
M1_208 = _frame("aa0502d0" + "00" * 15)
ECHO = _frame("3a2201001e1e" + "00" * 13)


def _push(coordinator: GoveeCoordinator, frames: list[str]) -> None:
    coordinator._on_mqtt_state_update(H717A_DEVICE_ID, {**H717A_MQTT, "_op_frames": frames})


class TestCapture:
    """The H717A's frames are recorded (diagnostics and capture log) so app changes can be mapped."""

    def test_every_frame_of_a_push_is_recorded(self, hass: HomeAssistant):
        coordinator = _coordinator(hass)
        _push(coordinator, H717A_MQTT["_op_frames"])
        recent = [entry["frame"] for entry in coordinator.kettles.recent_frames(H717A_DEVICE_ID)]
        assert sorted(recent) == sorted(H717A_MQTT["_op_frames"])

    def test_a_changed_set_point_is_kept_beside_the_old_one(self, hass: HomeAssistant):
        coordinator = _coordinator(hass)
        _push(coordinator, H717A_MQTT["_op_frames"])
        _push(coordinator, [*H717A_MQTT["_op_frames"], M1_208, ECHO])
        recent = [entry["frame"] for entry in coordinator.kettles.recent_frames(H717A_DEVICE_ID)]
        assert "aa0502d400000000000000000000000000000079" in recent
        assert M1_208 in recent
        assert ECHO in recent
        # Unchanged frames are not repeated.
        assert len(recent) == len(H717A_MQTT["_op_frames"]) + 2

    def test_mode_1_target_changes_stay_one_kind(self, hass: HomeAssistant):
        """``aa 05 01`` is a set point here, not an H7175 slot page: its value must not open a new kind."""
        coordinator = _coordinator(hass)
        for temperature in range(0xA0, 0xA0 + 40):
            _push(coordinator, [_frame(f"aa0501{temperature:02x}" + "00" * 15)])
        _push(coordinator, [H717A_MQTT["_op_frames"][-1]])
        recent = [entry["frame"] for entry in coordinator.kettles.recent_frames(H717A_DEVICE_ID)]
        assert H717A_MQTT["_op_frames"][-1] in recent

    def test_a_return_to_an_earlier_value_is_recorded(self, hass: HomeAssistant):
        """Heating then idle again, keep warm on then off again: each change gets an entry (2026-12-12 capture)."""
        coordinator = _coordinator(hass)
        idle, heating = "aa190000000000000000000000000000000000b3", "aa190100000000000000000000000000000000b2"
        for frame in (idle, heating, idle):
            _push(coordinator, [frame])
        recent = [entry["frame"] for entry in coordinator.kettles.recent_frames(H717A_DEVICE_ID)]
        assert recent == [idle, heating, idle]

    def test_an_unchanged_frame_is_not_repeated_after_a_partial_push(self, hass: HomeAssistant):
        """A push carrying only the temperature does not make the next full push look new."""
        coordinator = _coordinator(hass)
        full = H717A_MQTT["_op_frames"]
        _push(coordinator, full)
        _push(coordinator, ["aa100138a4010000000000000000000000000026"])
        _push(coordinator, full)
        recent = [entry["frame"] for entry in coordinator.kettles.recent_frames(H717A_DEVICE_ID)]
        # Only the temperature changed (and changed back).
        assert len(recent) == len(full) + 2

    def test_capture_log(self, hass: HomeAssistant, caplog: pytest.LogCaptureFixture):
        coordinator = _coordinator(hass)
        with caplog.at_level(logging.DEBUG, logger="custom_components.govee.kettle.capture"):
            _push(coordinator, [M1_208, ECHO])
        logged = " ".join(r.getMessage() for r in caplog.records if r.name.endswith("kettle.capture"))
        assert f"status {M1_208}" in logged
        assert f"command {ECHO}" in logged

    def test_in_diagnostics(self, hass: HomeAssistant):
        coordinator = _coordinator(hass)
        _push(coordinator, [M1_208])
        diag = _device_diag(coordinator, H717A_DEVICE_ID, _device(), {}, {})
        assert [entry["frame"] for entry in diag["recent_frames"]] == [M1_208]


@pytest.fixture
def _custom_integrations(hass: HomeAssistant, enable_custom_integrations: None) -> None:
    """Load the integration without starting Bluetooth (as in test_setup_entry)."""
    hass.config.components.add("bluetooth_adapters")
    hass.config.components.add("network")


@pytest.mark.usefixtures("_custom_integrations")
async def test_through_home_assistant(hass: HomeAssistant):
    entry = await _setup_entry(hass, _device(), _polled())
    registry = er.async_get(hass)
    by_unique_id = {e.unique_id: e for e in er.async_entries_for_config_entry(registry, entry.entry_id)}
    assert by_unique_id[H717A_DEVICE_ID].domain == "switch"
    assert by_unique_id[f"{H717A_DEVICE_ID}{SUFFIX_KETTLE}"].domain == "water_heater"
    assert by_unique_id[f"{H717A_DEVICE_ID}{SUFFIX_KETTLE_BREW_MODE}"].domain == "select"
    assert not any(uid.endswith(("_kettle_heating_status", "_kettle_keep_warm_status")) for uid in by_unique_id)

    heater = hass.states.get(by_unique_id[f"{H717A_DEVICE_ID}{SUFFIX_KETTLE}"].entity_id)
    assert heater.state == STATE_OFF
    assert heater.attributes["operation_list"] == [STATE_OFF, *MODES]
    # Metric test instance: 211 °F and 166 °F shown in °C.
    assert (heater.attributes["temperature"], heater.attributes["current_temperature"]) == (99, 74)

    coordinator = entry.runtime_data
    coordinator._api_client.control_device = AsyncMock(return_value=True)
    select = by_unique_id[f"{H717A_DEVICE_ID}{SUFFIX_KETTLE_BREW_MODE}"].entity_id
    await hass.services.async_call("select", "select_option", {"entity_id": select, "option": "m4"}, True)
    assert hass.states.get(select).state == "m4"
    assert await hass.config_entries.async_unload(entry.entry_id)
