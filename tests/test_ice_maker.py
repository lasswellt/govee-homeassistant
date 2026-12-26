"""Ice maker support (H8120 Nugget Ice Maker Pro, issue #329).

The capabilities are those of the H8120 diagnostics attached to #329; the
``stc`` strings are the status pushes posted there.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import ANY, AsyncMock, MagicMock

import pytest
from homeassistant.core import State
from homeassistant.exceptions import ServiceValidationError

from custom_components.govee import binary_sensor, event, light, select, sensor, switch
from custom_components.govee.coordinator import GoveeCoordinator
from custom_components.govee.ice_maker import (
    GoveeIceMakerBinRemovedSensor,
    GoveeIceMakerProductionMass,
    GoveeIceMakerCleaningHours,
    GoveeIceMakerNightlightStyle,
    GoveeIceMakerEvent,
    GoveeIceMakerIceFullSensor,
    GoveeIceMakerModeSelect,
    GoveeIceMakerPrecoolSwitch,
    GoveeIceMakerRunStateSensor,
    GoveeIceMakerSizeSelect,
    GoveeIceMakerWaterShortageSensor,
)
from custom_components.govee.models import GoveeDeviceState, ToggleCommand, WorkModeCommand
from custom_components.govee.models.device import (
    CAPABILITY_COLOR_SETTING,
    CAPABILITY_EVENT,
    CAPABILITY_MODE,
    CAPABILITY_ON_OFF,
    CAPABILITY_RANGE,
    CAPABILITY_TOGGLE,
    CAPABILITY_WORK_MODE,
    DEVICE_TYPE_ICE_MAKER,
    GoveeDevice,
)
from custom_components.govee.models.ice_maker import decode_ice_maker_status
from custom_components.govee.switch import GoveeAppliancePowerSwitchEntity
from custom_components.govee.transport_health import TransportHealthTracker
from tests.test_cov_coordinator_control import _add, _coordinator
from tests.test_cov_switch import _cap, _device

DEV = "AA:BB:CC:DD:EE:FF:81:20"

# Captured H8120 reports, correlated with the app on firmware 1.01.03.
MASS_2760 = "aac1020ac80000000000000000000000000000ab"
MASS_0 = "aac1020000000000000000000000000000000069"
MASS_120 = "aac1020078000000000000000000000000000011"
CLEAN_87 = "aa270101645764640000000000000000000000be"
CLEAN_86 = "aa270101645664640000000000000000000000bf"
LIGHT_OFF_FRAME = "aa1b0100640000000000000000000000000000d4"
LIGHT_65_FRAME = "aa1b0101410000000000000000000000000000f0"
LIGHT_23_FRAME = "aa1b0101170000000000000000000000000000a6"
LOCAL_STYLES = [
    ("ac0004000d01b6040113010008020a1f6401007f", "flow"),
    ("ac0004000d01b6040113060008020a1f64010078", "cyberpunk"),
    ("ac0004000d01b6040113070008020a1f64010079", "cadence"),
    ("ac0004000d01b6040113090008020a1f64010077", "fire"),
    ("ac0004000d01b6040113180008020a1f64010066", "paloma"),
]

H8120_WORK_MODE = {
    "dataType": "STRUCT",
    "fields": [
        {"fieldName": "workMode", "dataType": "ENUM", "options": [{"name": "IceMakingMode", "value": 1}]},
        {
            "fieldName": "modeValue",
            "dataType": "ENUM",
            "options": [
                {
                    "name": "IceMakingMode",
                    "options": [
                        {"name": "Small Nugget", "value": 1},
                        {"name": "Medium Nugget", "value": 2},
                        {"name": "Large Nugget", "value": 3},
                    ],
                }
            ],
        },
    ],
}
H7172_WORK_MODE = {
    "dataType": "STRUCT",
    "fields": [
        {
            "fieldName": "workMode",
            "options": [
                {"name": "LargeIce", "value": 1},
                {"name": "MediumIce", "value": 2},
                {"name": "SmallIce", "value": 3},
            ],
        }
    ],
}

# Status pushes from #329.
STC_FULL = (
    "11_3_59_40261 0_1_1_0 0_0_0_0 1_0_0_0.00_1 2_0_0_1_758 0_704_0_1934_100_8_75_0 "
    "49_120_0_1_94_0_0_0_0_0_0_0_10700_0_0_0_0.85_399"
)
STC_APP_OFF = (
    "01_4_48_20363 0_1_1_0 0_0_0_0 1_0_0_0.01_1 0_0_0_0_1260 0_896_0_1652_8_13_2_0 "
    "23_112_0_1_120_0_0_0_0_0_0_0_10700_4_0_0_0.85_52"
)
STC_MAKING = "01_4_48_20363 1_127_0_0 6_1_2_0 1_0_0_0.01_1 1_0_0_0_300"
STC_NO_WATER = "01_4_48_20363 0_2_2_0 0_0_0_0 1_0_0_0 3_0_0_0_0 0 1_0_0_0_0_0_0_0_0_0_0_0_0_32"
STC_BIN_OUT = "01_4_48_20363 0_3_8_0 0_0_0_0 1_0_0_0 0_0_0_0_0 0 1_0_0_0_0_0_0_0_0_0_0_0_0_64"
STC_DEFROST = "01_4_48_20363 4_18_0_32 0_0_0_0"
STC_IDLE = "01_4_48_20363 0_0_0_0"


def _h8120(sku: str = "H8120", work_mode: dict[str, Any] | None = None) -> GoveeDevice:
    return _device(
        DEV,
        sku,
        "Ice maker",
        DEVICE_TYPE_ICE_MAKER,
        _cap(CAPABILITY_ON_OFF, "powerSwitch"),
        _cap(CAPABILITY_TOGGLE, "iceMakingToggle"),
        _cap(CAPABILITY_WORK_MODE, "workMode", work_mode or H8120_WORK_MODE),
        _cap(CAPABILITY_TOGGLE, "precoolToggle"),
        _cap(CAPABILITY_TOGGLE, "nightlightToggle"),
        _cap(CAPABILITY_RANGE, "brightness", {"range": {"min": 1, "max": 100}}),
        _cap(CAPABILITY_COLOR_SETTING, "colorRgb"),
        _cap(CAPABILITY_MODE, "nightlightScene", {"options": [{"name": "Party", "value": 1}]}),
        _cap(CAPABILITY_EVENT, "lackWaterEvent"),
        _cap(CAPABILITY_EVENT, "iceFull" if sku == "H8120" else "iceFullEvent"),
        _cap(CAPABILITY_EVENT, "cleaningCompletedEvent"),
        _cap(CAPABILITY_EVENT, "runInterruptEvent"),
    )


def _platform_coordinator(device: GoveeDevice, state: GoveeDeviceState | None = None) -> MagicMock:
    coordinator = MagicMock()
    coordinator.devices = {device.device_id: device}
    coordinator.get_state = MagicMock(return_value=state or GoveeDeviceState.create_empty(device.device_id))
    coordinator.async_get_scenes = AsyncMock(return_value=[])
    coordinator.async_get_diy_scenes = AsyncMock(return_value=[])
    coordinator.leak_sensors = {}
    coordinator.async_control_device = AsyncMock(return_value=True)
    return coordinator


async def _setup(module: Any, coordinator: MagicMock) -> list[Any]:
    entry = MagicMock()
    entry.runtime_data = coordinator
    entry.options = {}
    added: list[Any] = []
    await module.async_setup_entry(MagicMock(), entry, added.extend)
    return added


class TestDecoder:
    @pytest.mark.parametrize(
        ("stc", "run_state", "ice_full", "water", "bin_out", "reasons"),
        [
            (STC_FULL, "full", True, False, False, ()),
            (STC_APP_OFF, "full", False, False, False, ("app",)),
            (STC_MAKING, "making", False, False, False, ()),
            (STC_NO_WATER, "no_water", False, True, False, ("no_water",)),
            (STC_BIN_OUT, "bin_removed", False, False, True, ("bin_removed",)),
            (STC_DEFROST, "defrosting", None, False, False, ()),
            (STC_IDLE, "standby", None, False, False, ()),
        ],
    )
    def test_posted_statuses(self, stc, run_state, ice_full, water, bin_out, reasons) -> None:
        status = decode_ice_maker_status({"stc": stc})
        assert status is not None
        assert status.run_state == run_state
        assert status.ice_full is ice_full
        assert status.water_shortage is water
        assert status.bin_removed is bin_out
        assert status.off_reasons == reasons

    def test_off_code_bits_combine(self) -> None:
        status = decode_ice_maker_status({"stc": "0 0_128_0_0 0 0 0 0 1_0_0_0_0_0_0_0_0_0_0_0_0_10"})
        assert status is not None
        assert status.off_reasons == ("button", "schedule")

    def test_water_shortage_from_the_off_code_alone(self) -> None:
        status = decode_ice_maker_status({"stc": "0 0_128_0_0 0 0 0 0 1_0_0_0_0_0_0_0_0_0_0_0_0_32"})
        assert status is not None and status.water_shortage is True

    @pytest.mark.parametrize(
        "sta",
        [None, "stc", {}, {"stc": 5}, {"stc": ""}, {"stc": "1_2_3"}, {"stc": "1 0_1"}, {"stc": "1 a_b_c_d"}],
    )
    def test_unusable_status_is_none(self, sta) -> None:
        assert decode_ice_maker_status(sta) is None


class TestDevice:
    def test_is_not_a_light(self) -> None:
        device = _h8120()
        assert device.is_ice_maker
        assert not device.is_light_device
        assert device.has_nightlight_light
        assert device.decodes_ice_maker_status

    def test_h8120_sizes_are_mode_values(self) -> None:
        assert _h8120().get_ice_maker_size_options() == [
            {"name": "Small Nugget", "work_mode": 1, "mode_value": 1},
            {"name": "Medium Nugget", "work_mode": 1, "mode_value": 2},
            {"name": "Large Nugget", "work_mode": 1, "mode_value": 3},
        ]

    def test_h7172_sizes_are_work_modes(self) -> None:
        device = _h8120("H7172", H7172_WORK_MODE)
        assert [o["name"] for o in device.get_ice_maker_size_options()] == ["LargeIce", "MediumIce", "SmallIce"]
        assert device.get_ice_maker_size_options()[0] == {"name": "LargeIce", "work_mode": 1, "mode_value": 0}
        assert device.supports_ice_full_event
        assert not device.decodes_ice_maker_status

    def test_other_devices_have_no_sizes(self) -> None:
        light_device = _device(DEV, "H6072", "Lamp", "devices.types.light", _cap(CAPABILITY_ON_OFF, "powerSwitch"))
        assert light_device.get_ice_maker_size_options() == []
        no_work_mode = _device(DEV, "H8120", "Ice", DEVICE_TYPE_ICE_MAKER, _cap(CAPABILITY_ON_OFF, "powerSwitch"))
        assert no_work_mode.get_ice_maker_size_options() == []
        assert not no_work_mode.supports_precool
        assert not no_work_mode.supports_ice_maker_run_events


class TestPlatforms:
    @pytest.mark.asyncio
    async def test_entities(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(light.er, "async_get", lambda hass: _Registry())
        coordinator = _platform_coordinator(_h8120())
        assert not [e for e in await _setup(light, coordinator) if type(e).__name__ == "GoveeLightEntity"]
        switches = await _setup(switch, coordinator)
        assert {type(e) for e in switches} >= {GoveeAppliancePowerSwitchEntity, GoveeIceMakerPrecoolSwitch}
        selects = {type(e) for e in await _setup(select, coordinator)}
        assert {GoveeIceMakerSizeSelect, GoveeIceMakerModeSelect} <= selects
        binary = {type(e) for e in await _setup(binary_sensor, coordinator)}
        assert {
            GoveeIceMakerIceFullSensor,
            GoveeIceMakerWaterShortageSensor,
            GoveeIceMakerBinRemovedSensor,
        } <= binary
        assert GoveeIceMakerRunStateSensor in {type(e) for e in await _setup(sensor, coordinator)}
        assert GoveeIceMakerEvent in {type(e) for e in await _setup(event, coordinator)}

    @pytest.mark.asyncio
    async def test_undecoded_ice_maker_gets_only_its_event_sensors(self) -> None:
        coordinator = _platform_coordinator(_h8120("H7172", H7172_WORK_MODE))
        binary = {type(e) for e in await _setup(binary_sensor, coordinator)}
        assert GoveeIceMakerBinRemovedSensor not in binary
        assert GoveeIceMakerIceFullSensor in binary
        assert GoveeIceMakerRunStateSensor not in {type(e) for e in await _setup(sensor, coordinator)}


def _entity(cls: type, state: GoveeDeviceState | None = None, last: State | None = None) -> Any:
    device = _h8120()
    coordinator = _platform_coordinator(device, state)
    entity = cls(coordinator, device)
    entity.hass = MagicMock()
    entity.async_write_ha_state = MagicMock()
    entity.async_get_last_state = AsyncMock(return_value=last)
    return entity


class TestEntities:
    @pytest.mark.asyncio
    async def test_size_select(self) -> None:
        state = GoveeDeviceState.create_empty(DEV)
        entity = _entity(GoveeIceMakerSizeSelect, state, State("select.x", "Large Nugget"))
        assert entity.current_option is None
        await entity.async_added_to_hass()
        assert entity.current_option == "Large Nugget"

        await entity.async_select_option("Small Nugget")
        cmd = entity.coordinator.async_control_device.await_args.args[1]
        assert cmd == WorkModeCommand(work_mode=1, mode_value=1)
        with pytest.raises(ServiceValidationError):
            await entity.async_select_option("Huge")

    @pytest.mark.asyncio
    async def test_size_restore_skips_a_known_or_unknown_value(self) -> None:
        state = GoveeDeviceState.create_empty(DEV)
        state.work_mode, state.mode_value = 1, 2
        entity = _entity(GoveeIceMakerSizeSelect, state, State("select.x", "Large Nugget"))
        await entity.async_added_to_hass()
        assert entity.current_option == "Medium Nugget"
        entity = _entity(GoveeIceMakerSizeSelect, GoveeDeviceState.create_empty(DEV), State("select.x", "?"))
        await entity.async_added_to_hass()
        assert entity.current_option is None
        entity.coordinator.get_state.return_value = None
        assert entity.current_option is None

    @pytest.mark.asyncio
    async def test_mode_select(self) -> None:
        state = GoveeDeviceState.create_empty(DEV)
        entity = _entity(GoveeIceMakerModeSelect, state, State("select.x", "cleaning"))
        assert entity.current_option is None
        await entity.async_added_to_hass()
        assert entity.current_option == "cleaning"
        state.toggles["iceMakingToggle"] = False
        assert entity.current_option == "ice_making"

        await entity.async_select_option("cleaning")
        cmd = entity.coordinator.async_control_device.await_args.args[1]
        assert cmd == ToggleCommand(toggle_instance="iceMakingToggle", enabled=True)
        with pytest.raises(ServiceValidationError):
            await entity.async_select_option("melting")

    @pytest.mark.asyncio
    async def test_toggle_restore_ignores_unknown_and_known_values(self) -> None:
        state = GoveeDeviceState.create_empty(DEV)
        entity = _entity(GoveeIceMakerPrecoolSwitch, state, State("switch.x", "unavailable"))
        await entity.async_added_to_hass()
        assert entity.is_on is None
        state.toggles["precoolToggle"] = False
        entity = _entity(GoveeIceMakerPrecoolSwitch, state, State("switch.x", "on"))
        await entity.async_added_to_hass()
        assert entity.is_on is False

    @pytest.mark.asyncio
    async def test_precool_switch(self) -> None:
        state = GoveeDeviceState.create_empty(DEV)
        entity = _entity(GoveeIceMakerPrecoolSwitch, state, State("switch.x", "on"))
        await entity.async_added_to_hass()
        assert entity.is_on is True
        await entity.async_turn_off()
        assert entity.coordinator.async_control_device.await_args.args[1] == ToggleCommand(
            toggle_instance="precoolToggle", enabled=False
        )
        await entity.async_turn_on()
        assert entity.coordinator.async_control_device.await_args.args[1].enabled is True

    @pytest.mark.asyncio
    async def test_flag_sensors_restore_until_pushed(self) -> None:
        state = GoveeDeviceState.create_empty(DEV)
        water = _entity(GoveeIceMakerWaterShortageSensor, state, State("binary_sensor.x", "on"))
        await water.async_added_to_hass()
        assert water.is_on is True

        state.ice_full = False
        full = _entity(GoveeIceMakerIceFullSensor, state, State("binary_sensor.x", "on"))
        await full.async_added_to_hass()
        assert full.is_on is False

        bin_out = _entity(GoveeIceMakerBinRemovedSensor, state, State("binary_sensor.x", "unknown"))
        await bin_out.async_added_to_hass()
        assert bin_out.is_on is None

    def test_run_state_sensor(self) -> None:
        state = GoveeDeviceState.create_empty(DEV)
        entity = _entity(GoveeIceMakerRunStateSensor, state)
        assert entity.native_value is None
        assert entity.extra_state_attributes == {"off_reasons": None}
        state.update_ice_maker_from_status({"stc": STC_APP_OFF})
        assert entity.native_value == "full"
        assert entity.extra_state_attributes == {"off_reasons": ["app"]}

    @pytest.mark.asyncio
    async def test_event_entity_fires(self) -> None:
        coord = _coordinator()
        device = _h8120()
        _add(coord, device)
        entity = GoveeIceMakerEvent(coord, device)
        entity.hass = MagicMock()
        entity.async_write_ha_state = MagicMock()
        entity._trigger_event = MagicMock()
        await entity.async_added_to_hass()

        coord._on_openapi_event(DEV, "H8120", "cleaningCompletedEvent", [{"value": 1}])
        entity._trigger_event.assert_called_once_with("cleaning_completed")
        entity.async_write_ha_state.assert_called_once()


class TestCoordinator:
    def test_daily_mass_reset_and_cleaning_countdown(self) -> None:
        coord = _coordinator()
        device = _h8120()
        _add(coord, device)
        mass = GoveeIceMakerProductionMass(coord, device)
        hours = GoveeIceMakerCleaningHours(coord, device)
        assert mass.state_class == "total_increasing"
        for frame, grams in ((MASS_2760, 2760), (MASS_0, 0), (MASS_120, 120)):
            coord._on_mqtt_state_update(DEV, {"_op_frames": [frame]})
            assert mass.native_value == grams
        for frame, remaining in ((CLEAN_87, 87), (CLEAN_86, 86)):
            coord._on_mqtt_state_update(DEV, {"_op_frames": [frame, MASS_0[:-2], MASS_0[:-2] + "ff"]})
            assert hours.native_value == remaining
            assert mass.native_value == 120
        coord._on_mqtt_state_update(DEV, {"_op_frames": [MASS_0, MASS_120]})
        assert mass.native_value is None

    def test_physical_nightlight_buttons(self) -> None:
        coord = _coordinator()
        device = _h8120()
        _add(coord, device)
        lamp = light.GoveeNightLightEntity(coord, device)
        style = GoveeIceMakerNightlightStyle(coord, device)
        for frame, expected in LOCAL_STYLES:
            coord._on_mqtt_state_update(DEV, {"_op_frames": [frame]})
            assert style.native_value == expected
        for frame, enabled, level in (
            (LIGHT_OFF_FRAME, False, 100),
            (LIGHT_65_FRAME, True, 65),
            (LIGHT_23_FRAME, True, 23),
        ):
            coord._on_mqtt_state_update(DEV, {"_op_frames": [frame, LOCAL_STYLES[0][0][:-2]]})
            assert lamp.is_on is enabled
            assert lamp.brightness == lamp._device_to_ha_brightness(level)
            assert style.native_value == "paloma"

    def test_status_push_is_decoded(self) -> None:
        coord = _coordinator()
        state = _add(coord, _h8120())
        coord.async_set_updated_data = MagicMock()  # type: ignore[method-assign]

        coord._on_mqtt_state_update(DEV, {"onOff": 0, "sta": {"stc": STC_NO_WATER}})

        assert state.ice_maker_run_state == "no_water"
        assert state.water_shortage is True
        assert state.power_state is False

    def test_other_models_ignore_the_status(self) -> None:
        coord = _coordinator()
        state = _add(coord, _h8120("H7172", H7172_WORK_MODE))
        coord._on_mqtt_state_update(DEV, {"onOff": 1, "sta": {"stc": STC_NO_WATER}})
        assert state.ice_maker_run_state is None

    @pytest.mark.parametrize(
        ("instance", "field"),
        [("lackWaterEvent", "water_shortage"), ("iceFull", "ice_full"), ("iceFullEvent", "ice_full")],
    )
    def test_flag_events(self, instance: str, field: str) -> None:
        coord = _coordinator()
        state = _add(coord, _h8120())
        coord.async_set_updated_data = MagicMock()  # type: ignore[method-assign]

        coord._on_openapi_event(DEV, "H8120", instance, [{"value": 1}])
        assert getattr(state, field) is True
        coord._on_openapi_event(DEV, "H8120", instance, [{"value": 0}])
        assert getattr(state, field) is False
        assert coord.async_set_updated_data.call_count == 2

    def test_run_events_reach_listeners_until_removed(self) -> None:
        coord = _coordinator()
        _add(coord, _h8120())
        seen: list[str] = []
        remove = coord.add_ice_maker_event_listener(DEV, seen.append)

        coord._on_openapi_event(DEV, "H8120", "runInterruptEvent", [{"value": 1}])
        remove()
        coord._on_openapi_event(DEV, "H8120", "cleaningCompletedEvent", [{"value": 1}])

        assert seen == ["run_interrupted"]

    def test_unknown_event_falls_through(self) -> None:
        coord = _coordinator()
        state = _add(coord, _h8120())
        coord.async_set_updated_data = MagicMock()  # type: ignore[method-assign]
        coord._on_openapi_event(DEV, "H8120", "somethingElse", [{"value": 1}])
        coord.async_set_updated_data.assert_not_called()
        assert state.ice_full is None


class TestPollKeepsPushedState:
    @pytest.mark.asyncio
    async def test_status_and_work_mode_survive_a_poll(self) -> None:
        existing = GoveeDeviceState.create_empty(DEV)
        existing.update_ice_maker_from_status({"stc": STC_FULL})
        existing.update_ice_maker_from_frames([bytes.fromhex(MASS_120), bytes.fromhex(CLEAN_86)])
        existing.update_ice_maker_from_frames([bytes.fromhex(LIGHT_23_FRAME), bytes.fromhex(LOCAL_STYLES[0][0])])
        existing.work_mode, existing.mode_value = 1, 3
        fresh = GoveeDeviceState.create_empty(DEV)  # the poll returns "" for all of it
        fresh.power_state = True

        coordinator = GoveeCoordinator.__new__(GoveeCoordinator)
        coordinator._devices = {DEV: _h8120()}
        coordinator._states = {DEV: existing}
        coordinator._transport = TransportHealthTracker()
        coordinator._cloud_power = {}
        coordinator._lan_contradicted_power = {}
        coordinator._bff_thermometer_ids = set()
        coordinator._sensor_reading_changed_at = {}
        coordinator._lan_devices = {}
        coordinator._ble_only_ids = set()
        coordinator.update_interval = None
        coordinator._api_client = MagicMock()
        coordinator._api_client.get_device_state = AsyncMock(return_value=fresh)

        assert await coordinator._fetch_device_state(DEV, coordinator._devices[DEV]) is fresh
        assert fresh.ice_maker_run_state == "full"
        assert (fresh.ice_production_grams, fresh.ice_cleaning_hours) == (120, 86)
        assert (fresh.brightness, fresh.ice_nightlight_style) == (23, "flow")
        assert fresh.ice_full is True
        assert fresh.water_shortage is False
        assert fresh.ice_maker_off_reasons == ()
        assert (fresh.work_mode, fresh.mode_value) == (1, 3)


class _Registry:
    """The bits of the entity registry the legacy-light check reads."""

    def __init__(self, entry: Any = None) -> None:
        self.entry = entry

    def async_get_entity_id(self, domain: str, platform: str, unique_id: str) -> str | None:
        assert (domain, platform, unique_id) == ("light", "govee", DEV)
        return self.entry.entity_id if self.entry else None

    def async_get(self, entity_id: str) -> Any:
        return self.entry


class TestLegacyLight:
    """Installs that already had the ice maker as a light keep it, with a repair (#329)."""

    async def _lights(self, monkeypatch: pytest.MonkeyPatch, reg_entry: Any) -> tuple[list[Any], MagicMock, MagicMock]:
        monkeypatch.setattr(light.er, "async_get", lambda hass: _Registry(reg_entry))
        create, delete = MagicMock(), MagicMock()
        monkeypatch.setattr(light, "async_create_ice_maker_light_issue", create)
        monkeypatch.setattr(light, "async_delete_ice_maker_light_issue", delete)
        coordinator = _platform_coordinator(_h8120())
        entry = MagicMock()
        entry.runtime_data = coordinator
        entry.entry_id = "e1"
        entry.options = {}
        added: list[Any] = []
        await light.async_setup_entry(MagicMock(), entry, added.extend)
        return [e for e in added if type(e).__name__ == "GoveeLightEntity"], create, delete

    @pytest.mark.asyncio
    async def test_existing_enabled_light_is_kept_with_a_repair(self, monkeypatch: pytest.MonkeyPatch) -> None:
        reg = MagicMock(entity_id="light.ice_maker", config_entry_id="e1", disabled_by=None)
        lights, create, delete = await self._lights(monkeypatch, reg)
        assert len(lights) == 1 and lights[0].unique_id == DEV
        create.assert_called_once_with(ANY, DEV, "Ice maker", "light.ice_maker")
        delete.assert_not_called()

    @pytest.mark.parametrize(
        "reg",
        [
            None,
            MagicMock(entity_id="light.ice_maker", config_entry_id="e1", disabled_by="user"),
            MagicMock(entity_id="light.ice_maker", config_entry_id="other", disabled_by=None),
        ],
    )
    @pytest.mark.asyncio
    async def test_new_disabled_or_foreign_light_is_not_created(self, monkeypatch: pytest.MonkeyPatch, reg) -> None:
        lights, create, delete = await self._lights(monkeypatch, reg)
        assert lights == []
        create.assert_not_called()
        delete.assert_called_once_with(ANY, DEV)

    def test_repair_issue(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from custom_components.govee import repairs

        create, delete = MagicMock(), MagicMock()
        monkeypatch.setattr(repairs.ir, "async_create_issue", create)
        monkeypatch.setattr(repairs.ir, "async_delete_issue", delete)
        hass = MagicMock()
        repairs.async_create_ice_maker_light_issue(hass, DEV, "Ice maker", "light.ice_maker")
        assert create.call_args.args[2] == f"ice_maker_light_deprecated_{DEV}"
        assert create.call_args.kwargs["translation_placeholders"] == {
            "name": "Ice maker",
            "entity_id": "light.ice_maker",
        }
        repairs.async_delete_ice_maker_light_issue(hass, DEV)
        delete.assert_called_once_with(hass, "govee", f"ice_maker_light_deprecated_{DEV}")
