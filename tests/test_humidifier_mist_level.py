"""Numbered manual mist levels (#363).

The fixture is the H7147 Smart Mini Humidifier's capability list from a real
developer API response: workMode ``Manual`` (1) whose modeValue sub-options are
unnamed values 1-9, and ``Auto`` (3). Before this change the humidifier only
offered ``auto`` and the mist level could not be read or set.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.exceptions import ServiceValidationError

from custom_components.govee import number as number_mod
from custom_components.govee.humidifier import MODE_AUTO, MODE_MANUAL, GoveeHumidifierEntity
from custom_components.govee.models import GoveeDevice, GoveeDeviceState, WorkModeCommand

DEV = "AA:BB:CC:DD:EE:FF:71:47"


def _h7147_api() -> dict[str, Any]:
    """The H7147 developer API device entry (identifiers replaced)."""
    return {
        "sku": "H7147",
        "device": DEV,
        "deviceName": "Smart Mini Humidifier",
        "type": "devices.types.humidifier",
        "capabilities": [
            {
                "type": "devices.capabilities.on_off",
                "instance": "powerSwitch",
                "parameters": {
                    "dataType": "ENUM",
                    "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}],
                },
            },
            {
                "type": "devices.capabilities.work_mode",
                "instance": "workMode",
                "parameters": {
                    "dataType": "STRUCT",
                    "fields": [
                        {
                            "fieldName": "workMode",
                            "dataType": "ENUM",
                            "options": [{"name": "Manual", "value": 1}, {"name": "Auto", "value": 3}],
                            "required": True,
                        },
                        {
                            "fieldName": "modeValue",
                            "dataType": "ENUM",
                            "options": [
                                {"name": "Manual", "options": [{"value": v} for v in range(1, 10)]},
                                {"defaultValue": 0, "name": "Auto"},
                            ],
                            "required": False,
                        },
                    ],
                },
            },
            {
                "type": "devices.capabilities.range",
                "instance": "humidity",
                "parameters": {
                    "unit": "unit.percent",
                    "dataType": "INTEGER",
                    "range": {"min": 40, "max": 80, "precision": 1},
                },
            },
            {
                "type": "devices.capabilities.toggle",
                "instance": "nightlightToggle",
                "parameters": {
                    "dataType": "ENUM",
                    "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}],
                },
            },
            {
                "type": "devices.capabilities.event",
                "instance": "lackWaterEvent",
                "parameters": {},
            },
        ],
    }


def _work_mode_cap(work_modes: list[dict[str, Any]], mode_values: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "type": "devices.capabilities.work_mode",
        "instance": "workMode",
        "parameters": {
            "dataType": "STRUCT",
            "fields": [
                {"fieldName": "workMode", "dataType": "ENUM", "options": work_modes},
                {"fieldName": "modeValue", "dataType": "ENUM", "options": mode_values},
            ],
        },
    }


def _device(
    capabilities: list[dict[str, Any]] | None = None, dev_type: str = "devices.types.humidifier"
) -> GoveeDevice:
    api = _h7147_api()
    if capabilities is not None:
        api["capabilities"] = capabilities
    api["type"] = dev_type
    return GoveeDevice.from_api_response(api)


def _coordinator(device: GoveeDevice, state: GoveeDeviceState | None) -> MagicMock:
    coordinator = MagicMock()
    coordinator.devices = {device.device_id: device}
    coordinator.get_state = MagicMock(return_value=state)
    coordinator.async_control_device = AsyncMock(return_value=True)
    return coordinator


def _state(work_mode: int | None, mode_value: int | None) -> GoveeDeviceState:
    state = GoveeDeviceState.create_empty(DEV)
    state.power_state = True
    state.work_mode = work_mode
    state.mode_value = mode_value
    return state


class TestLevelOptions:
    def test_h7147_lists_manual_levels_1_to_9(self):
        assert _device().get_humidifier_level_options() == (1, list(range(1, 10)))

    def test_numeric_names_count_as_levels(self):
        cap = _work_mode_cap(
            [{"name": "gearMode", "value": 1}, {"name": "Auto", "value": 3}],
            [{"name": "gearMode", "options": [{"name": str(v), "value": v} for v in (3, 1, 2)]}],
        )
        assert _device([cap]).get_humidifier_level_options() == (1, [1, 2, 3])

    @pytest.mark.parametrize(
        "subs",
        [
            [{"name": "Low", "value": 1}, {"name": "High", "value": 3}],  # H7150 gears
            [{"name": "Sleep", "value": 1}, {"name": "Low", "value": 2}, {"name": "High", "value": 3}],  # H7126
            [{"value": 1}, {"name": "Turbo", "value": 2}],  # one named option is enough to refuse
        ],
    )
    def test_named_gears_are_not_levels(self, subs):
        cap = _work_mode_cap([{"name": "gearMode", "value": 1}], [{"name": "gearMode", "options": subs}])
        assert _device([cap]).get_humidifier_level_options() is None

    def test_mode_value_without_matching_work_mode_is_ignored(self):
        cap = _work_mode_cap([{"name": "Auto", "value": 3}], [{"name": "Manual", "options": [{"value": 1}]}])
        assert _device([cap]).get_humidifier_level_options() is None

    def test_values_missing_or_empty_lists_are_ignored(self):
        cap = _work_mode_cap(
            [{"name": "Manual", "value": 1}, {"name": "Auto", "value": 3}],
            [{"name": "Manual", "options": [{"name": "1"}]}, {"name": "Auto", "options": []}],
        )
        assert _device([cap]).get_humidifier_level_options() is None

    def test_no_work_mode_capability(self):
        assert _device([]).get_humidifier_level_options() is None


class TestHumidifierManualMode:
    def test_h7147_offers_manual_and_auto(self):
        device = _device()
        entity = GoveeHumidifierEntity(_coordinator(device, _state(3, 0)), device)
        assert entity.available_modes == [MODE_MANUAL, MODE_AUTO]

    def test_reports_manual_and_auto(self):
        device = _device()
        state = _state(1, 5)
        entity = GoveeHumidifierEntity(_coordinator(device, state), device)
        assert entity.mode == MODE_MANUAL
        state.work_mode, state.mode_value = 3, 0
        assert entity.mode == MODE_AUTO

    def test_dehumidifier_with_numbered_gears_gets_no_manual_mode(self):
        device = _device(dev_type="devices.types.dehumidifier")
        entity = GoveeHumidifierEntity(_coordinator(device, None), device)
        assert MODE_MANUAL not in entity.available_modes

    @pytest.mark.asyncio
    async def test_manual_keeps_the_current_level(self):
        device = _device()
        coordinator = _coordinator(device, _state(1, 6))
        entity = GoveeHumidifierEntity(coordinator, device)
        await entity.async_set_mode(MODE_MANUAL)
        coordinator.async_control_device.assert_awaited_once_with(DEV, WorkModeCommand(work_mode=1, mode_value=6))

    @pytest.mark.asyncio
    async def test_manual_from_auto_resumes_the_last_level_seen(self):
        device = _device()
        state = _state(1, 7)
        coordinator = _coordinator(device, state)
        entity = GoveeHumidifierEntity(coordinator, device)
        entity.async_write_ha_state = MagicMock()
        entity._handle_coordinator_update()
        state.work_mode, state.mode_value = 3, 0
        entity._handle_coordinator_update()
        await entity.async_set_mode(MODE_MANUAL)
        coordinator.async_control_device.assert_awaited_once_with(DEV, WorkModeCommand(work_mode=1, mode_value=7))

    @pytest.mark.asyncio
    async def test_manual_without_a_known_level_uses_the_lowest(self):
        device = _device()
        coordinator = _coordinator(device, _state(3, 0))
        entity = GoveeHumidifierEntity(coordinator, device)
        await entity.async_set_mode(MODE_MANUAL)
        coordinator.async_control_device.assert_awaited_once_with(DEV, WorkModeCommand(work_mode=1, mode_value=1))

    @pytest.mark.asyncio
    async def test_auto_from_manual_sends_the_default_value(self):
        # Govee answers {3, 40} with "Parameter value out of range" on an H7147.
        device = _device()
        coordinator = _coordinator(device, _state(1, 8))
        entity = GoveeHumidifierEntity(coordinator, device)
        await entity.async_set_mode(MODE_AUTO)
        coordinator.async_control_device.assert_awaited_once_with(DEV, WorkModeCommand(work_mode=3, mode_value=0))

    @pytest.mark.parametrize(
        ("auto", "expected"),
        [
            ({"name": "Auto", "defaultValue": 0}, 0),
            ({"name": "Auto", "value": 2}, 2),
            ({"name": "auto", "range": {"min": 80, "max": 80}}, 80),
            ({"name": "Auto", "range": {"min": 30, "max": 80}}, None),  # H7150: a real setpoint
            ({"name": "Auto"}, None),
            ({"name": "Manual", "defaultValue": 0}, None),
        ],
    )
    def test_auto_fixed_mode_value(self, auto, expected):
        cap = _work_mode_cap([{"name": "Manual", "value": 1}, {"name": "Auto", "value": 3}], [auto])
        assert _device([cap]).get_auto_fixed_mode_value() == expected

    def test_auto_fixed_mode_value_without_work_mode(self):
        assert _device([]).get_auto_fixed_mode_value() is None

    @pytest.mark.asyncio
    async def test_unknown_mode_still_rejected(self):
        device = _device()
        entity = GoveeHumidifierEntity(_coordinator(device, _state(3, 0)), device)
        with pytest.raises(ServiceValidationError):
            await entity.async_set_mode("low")


class TestMistLevelNumber:
    @pytest.mark.asyncio
    async def test_created_for_numbered_humidifiers_only(self):
        humidifier = _device()
        purifier_like = _device(
            [
                _work_mode_cap(
                    [{"name": "gearMode", "value": 1}],
                    [{"name": "gearMode", "options": [{"name": "Low", "value": 1}]}],
                )
            ]
        )
        dehumidifier = _device(dev_type="devices.types.dehumidifier")
        coordinator = MagicMock()
        coordinator.devices = {"a": humidifier, "b": purifier_like, "c": dehumidifier}
        entry = MagicMock()
        entry.runtime_data = coordinator
        entry.options = {}
        added: list = []
        await number_mod.async_setup_entry(MagicMock(), entry, added.extend)
        levels = [e for e in added if isinstance(e, number_mod.GoveeMistLevelNumber)]
        assert len(levels) == 1
        assert levels[0].unique_id == f"{DEV}_mist_level"
        assert (levels[0].native_min_value, levels[0].native_max_value, levels[0].native_step) == (1, 9, 1)
        assert levels[0].translation_key == "govee_mist_level"

    def _number(self, state: GoveeDeviceState | None) -> tuple[number_mod.GoveeMistLevelNumber, MagicMock]:
        device = _device()
        coordinator = _coordinator(device, state)
        return number_mod.GoveeMistLevelNumber(coordinator, device, 1, list(range(1, 10))), coordinator

    def test_reads_the_level_in_manual(self):
        entity, _ = self._number(_state(1, 4))
        assert entity.native_value == 4

    @pytest.mark.parametrize(("work_mode", "mode_value"), [(3, 0), (1, None), (1, 12), (None, None)])
    def test_unknown_outside_manual_or_out_of_range(self, work_mode, mode_value):
        entity, _ = self._number(_state(work_mode, mode_value))
        assert entity.native_value is None

    def test_unknown_without_state(self):
        entity, _ = self._number(None)
        assert entity.native_value is None

    @pytest.mark.asyncio
    async def test_setting_a_level_switches_to_manual(self):
        entity, coordinator = self._number(_state(3, 0))
        await entity.async_set_native_value(8.0)
        coordinator.async_control_device.assert_awaited_once_with(DEV, WorkModeCommand(work_mode=1, mode_value=8))

    @pytest.mark.asyncio
    async def test_snaps_to_the_nearest_listed_level(self):
        device = _device()
        coordinator = _coordinator(device, _state(1, 1))
        entity = number_mod.GoveeMistLevelNumber(coordinator, device, 1, [1, 3, 5])
        await entity.async_set_native_value(4.4)
        coordinator.async_control_device.assert_awaited_once_with(DEV, WorkModeCommand(work_mode=1, mode_value=5))
