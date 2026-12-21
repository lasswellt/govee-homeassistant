"""Ice maker entities shared by the platforms (H8120 Nugget Ice Maker Pro, #329).

The machine's power is the appliance power switch (switch platform). This
module adds the ice size and ice making / cleaning selects, the pre-cool
switch, the full bin / water shortage / ice bin binary sensors, the run state
sensor and the cleaning-completed / run-interrupted event entity.

Before #329 an ice maker was set up as a light whose on/off powered the whole
machine. New installs no longer get that light; an install that already has it
keeps it, with a repair asking to move to the power switch (light.py,
``_legacy_ice_maker_light``).

The Developer API returns "" for the toggles and the work mode on poll, so the
selects and the switch show what was last sent and restore it across restarts.
The status entities follow the AWS IoT status push (account login needed) and
the OpenAPI event pushes.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.components.event import EventEntity
from homeassistant.components.select import SelectEntity
from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.components.switch import SwitchEntity
from homeassistant.const import STATE_OFF, STATE_ON, EntityCategory, UnitOfMass, UnitOfTime
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.restore_state import RestoreEntity

from .const import (
    DOMAIN,
    SUFFIX_ICE_MAKER_BIN_REMOVED,
    SUFFIX_ICE_MAKER_EVENT,
    SUFFIX_ICE_MAKER_ICE_FULL,
    SUFFIX_ICE_MAKER_MODE,
    SUFFIX_ICE_MAKER_PRECOOL,
    SUFFIX_ICE_MAKER_RUN_STATE,
    SUFFIX_ICE_MAKER_SIZE,
    SUFFIX_ICE_MAKER_WATER_SHORTAGE,
)
from .entity import GoveeEntity
from .models import ToggleCommand, WorkModeCommand
from .models.device import INSTANCE_ICE_MAKING_TOGGLE, INSTANCE_PRECOOL_TOGGLE
from .models.ice_maker import H8120_LIGHT_STYLES, ICE_MAKER_RUN_STATES

if TYPE_CHECKING:
    from .coordinator import GoveeCoordinator
    from .models import GoveeDevice

ICE_MAKING = "ice_making"
CLEANING = "cleaning"
ICE_MAKER_EVENT_TYPES = ["cleaning_completed", "run_interrupted"]
ATTR_OFF_REASONS = "off_reasons"


class _IceMakerEntity(GoveeEntity):
    """An entity of one ice maker."""

    _suffix: str

    def __init__(self, coordinator: GoveeCoordinator, device: GoveeDevice) -> None:
        """Initialize the entity."""
        super().__init__(coordinator, device)
        self._attr_unique_id = f"{device.device_id}{self._suffix}"


class GoveeIceMakerSizeSelect(_IceMakerEntity, SelectEntity, RestoreEntity):
    """Nugget size (``workMode`` / ``modeValue``)."""

    _attr_translation_key = "ice_maker_size"
    _suffix = SUFFIX_ICE_MAKER_SIZE

    def __init__(self, coordinator: GoveeCoordinator, device: GoveeDevice) -> None:
        """Initialize the select from the device's size options."""
        super().__init__(coordinator, device)
        self._sizes: dict[str, tuple[int, int]] = {
            opt["name"]: (opt["work_mode"], opt["mode_value"]) for opt in device.get_ice_maker_size_options()
        }
        self._attr_options = list(self._sizes)

    async def async_added_to_hass(self) -> None:
        """Restore the last size when the poll has none."""
        await super().async_added_to_hass()
        state = self.device_state
        last = await self.async_get_last_state()
        if state is None or state.work_mode is not None or last is None or last.state not in self._sizes:
            return
        state.work_mode, state.mode_value = self._sizes[last.state]

    @property
    def current_option(self) -> str | None:
        """The size last reported or sent."""
        state = self.device_state
        if state is None:
            return None
        for name, (work_mode, mode_value) in self._sizes.items():
            if state.work_mode == work_mode and (state.mode_value or 0) == mode_value:
                return name
        return None

    async def async_select_option(self, option: str) -> None:
        """Send the size."""
        if option not in self._sizes:
            raise _unknown_option(option, self._device.name)
        work_mode, mode_value = self._sizes[option]
        await self._async_send_command(WorkModeCommand(work_mode=work_mode, mode_value=mode_value))
        self.async_write_ha_state()


class _IceMakerToggleEntity(_IceMakerEntity, RestoreEntity):
    """An entity driven by one ``toggle`` instance, restored across restarts."""

    _instance: str

    def _restored_on(self, restored: str) -> bool | None:
        return {STATE_ON: True, STATE_OFF: False}.get(restored)

    async def async_added_to_hass(self) -> None:
        """Restore the last value when the poll has none."""
        await super().async_added_to_hass()
        state = self.device_state
        last = await self.async_get_last_state()
        if state is None or self._instance in state.toggles or last is None:
            return
        restored = self._restored_on(last.state)
        if restored is not None:
            state.toggles[self._instance] = restored

    def _toggle(self) -> bool | None:
        state = self.device_state
        return state.toggles.get(self._instance) if state else None

    async def _send(self, enabled: bool) -> None:
        await self._async_send_command(ToggleCommand(toggle_instance=self._instance, enabled=enabled))
        self.async_write_ha_state()


class GoveeIceMakerModeSelect(_IceMakerToggleEntity, SelectEntity):
    """Ice making or self-cleaning (``iceMakingToggle``: 0 ice making, 1 clean)."""

    _attr_translation_key = "ice_maker_mode"
    _attr_options = [ICE_MAKING, CLEANING]
    _suffix = SUFFIX_ICE_MAKER_MODE
    _instance = INSTANCE_ICE_MAKING_TOGGLE

    def _restored_on(self, restored: str) -> bool | None:
        return {ICE_MAKING: False, CLEANING: True}.get(restored)

    @property
    def current_option(self) -> str | None:
        """The mode last reported or sent."""
        cleaning = self._toggle()
        if cleaning is None:
            return None
        return CLEANING if cleaning else ICE_MAKING

    async def async_select_option(self, option: str) -> None:
        """Start ice making or cleaning."""
        if option not in self._attr_options:
            raise _unknown_option(option, self._device.name)
        await self._send(option == CLEANING)


class GoveeIceMakerPrecoolSwitch(_IceMakerToggleEntity, SwitchEntity):
    """Pre-cool (``precoolToggle``)."""

    _attr_translation_key = "ice_maker_precool"
    _suffix = SUFFIX_ICE_MAKER_PRECOOL
    _instance = INSTANCE_PRECOOL_TOGGLE

    @property
    def is_on(self) -> bool | None:
        """Pre-cool as last reported or sent."""
        return self._toggle()

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn pre-cool on."""
        await self._send(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn pre-cool off."""
        await self._send(False)


class _IceMakerFlagSensor(_IceMakerEntity, BinarySensorEntity, RestoreEntity):
    """A flag on the device state, restored across restarts until a push arrives."""

    _field: str

    async def async_added_to_hass(self) -> None:
        """Restore the last value when nothing has been pushed yet."""
        await super().async_added_to_hass()
        state = self.device_state
        last = await self.async_get_last_state()
        if state is None or getattr(state, self._field) is not None or last is None:
            return
        if last.state in (STATE_ON, STATE_OFF):
            setattr(state, self._field, last.state == STATE_ON)

    @property
    def is_on(self) -> bool | None:
        """The flag; unknown until reported."""
        state = self.device_state
        value: bool | None = getattr(state, self._field) if state else None
        return value


class GoveeIceMakerIceFullSensor(_IceMakerFlagSensor):
    """The ice bin is full."""

    _attr_translation_key = "ice_maker_ice_full"
    _suffix = SUFFIX_ICE_MAKER_ICE_FULL
    _field = "ice_full"


class GoveeIceMakerWaterShortageSensor(_IceMakerFlagSensor):
    """Out of water. Stays on after the machine switches itself off for it."""

    _attr_translation_key = "ice_maker_water_shortage"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _suffix = SUFFIX_ICE_MAKER_WATER_SHORTAGE
    _field = "water_shortage"


class GoveeIceMakerBinRemovedSensor(_IceMakerFlagSensor):
    """The ice bin was left out (the machine stops after about 5 minutes)."""

    _attr_translation_key = "ice_maker_bin_removed"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _suffix = SUFFIX_ICE_MAKER_BIN_REMOVED
    _field = "ice_bin_removed"


class GoveeIceMakerProductionMass(_IceMakerEntity, SensorEntity):
    """Mass shown by the app's Today production display."""

    _attr_translation_key = "ice_maker_production_mass"
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_device_class = SensorDeviceClass.WEIGHT
    _attr_native_unit_of_measurement = UnitOfMass.GRAMS

    _suffix = "_ice_maker_production_mass"

    @property
    def native_value(self) -> int | None:
        """Return the last reported value."""
        state = self.device_state
        return state.ice_production_grams if state else None


class GoveeIceMakerCleaningHours(_IceMakerEntity, SensorEntity):
    """Hours shown on the app's cleaning recommendation."""

    _attr_translation_key = "ice_maker_cleaning_hours"
    _attr_device_class = SensorDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.HOURS

    _suffix = "_ice_maker_cleaning_hours"

    @property
    def native_value(self) -> int | None:
        """Return the last reported value."""
        state = self.device_state
        return state.ice_cleaning_hours if state else None


class GoveeIceMakerRunStateSensor(_IceMakerEntity, SensorEntity):
    """What the machine is doing: making ice, full, out of water, ..."""

    _attr_translation_key = "ice_maker_run_state"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = list(ICE_MAKER_RUN_STATES)
    _suffix = SUFFIX_ICE_MAKER_RUN_STATE

    @property
    def native_value(self) -> str | None:
        """The run state; unknown until the machine has pushed a status."""
        state = self.device_state
        return state.ice_maker_run_state if state else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Why the machine last stopped, as it reported."""
        state = self.device_state
        reasons = state.ice_maker_off_reasons if state else None
        return {ATTR_OFF_REASONS: list(reasons) if reasons is not None else None}


class GoveeIceMakerNightlightStyle(_IceMakerEntity, SensorEntity):
    """Report the current named style from the physical nightlight controls."""

    _attr_translation_key = "ice_maker_nightlight_style"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = sorted(H8120_LIGHT_STYLES.values())

    _suffix = "_ice_maker_nightlight_style"

    @property
    def native_value(self) -> str | None:
        """Return the last reported value."""
        state = self.device_state
        return state.ice_nightlight_style if state else None


class GoveeIceMakerEvent(_IceMakerEntity, EventEntity):
    """Cleaning completed and run interrupted, from the OpenAPI event push."""

    _attr_translation_key = "ice_maker_event"
    _attr_event_types = ICE_MAKER_EVENT_TYPES
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _suffix = SUFFIX_ICE_MAKER_EVENT

    async def async_added_to_hass(self) -> None:
        """Listen for the events."""
        await super().async_added_to_hass()
        self.async_on_remove(self.coordinator.add_ice_maker_event_listener(self._device_id, self._fired))

    def _fired(self, event_type: str) -> None:
        self._trigger_event(event_type)
        self.async_write_ha_state()


def _unknown_option(option: str, device_name: str) -> ServiceValidationError:
    return ServiceValidationError(
        translation_domain=DOMAIN,
        translation_key="unknown_option",
        translation_placeholders={"option": option, "device": device_name},
    )


def _ice_makers(coordinator: GoveeCoordinator) -> list[GoveeDevice]:
    return [d for d in coordinator.devices.values() if d.is_ice_maker and not d.is_group]


def ice_maker_selects(coordinator: GoveeCoordinator) -> list[SelectEntity]:
    """Size and ice making / cleaning selects of every ice maker."""
    entities: list[SelectEntity] = []
    for device in _ice_makers(coordinator):
        if device.get_ice_maker_size_options():
            entities.append(GoveeIceMakerSizeSelect(coordinator, device))
        if device.supports_ice_making_toggle:
            entities.append(GoveeIceMakerModeSelect(coordinator, device))
    return entities


def ice_maker_switches(coordinator: GoveeCoordinator) -> list[SwitchEntity]:
    """Pre-cool switch of every ice maker that has one."""
    return [GoveeIceMakerPrecoolSwitch(coordinator, d) for d in _ice_makers(coordinator) if d.supports_precool]


def ice_maker_binary_sensors(coordinator: GoveeCoordinator) -> list[BinarySensorEntity]:
    """Full bin, water shortage and ice bin sensors of every ice maker."""
    entities: list[BinarySensorEntity] = []
    for device in _ice_makers(coordinator):
        if device.supports_ice_full_event or device.decodes_ice_maker_status:
            entities.append(GoveeIceMakerIceFullSensor(coordinator, device))
        if device.supports_lack_water_event or device.decodes_ice_maker_status:
            entities.append(GoveeIceMakerWaterShortageSensor(coordinator, device))
        if device.decodes_ice_maker_status:
            entities.append(GoveeIceMakerBinRemovedSensor(coordinator, device))
    return entities


def ice_maker_sensors(coordinator: GoveeCoordinator) -> list[SensorEntity]:
    """Run state sensor of every ice maker whose status push is decoded."""
    return [
        cls(coordinator, d)
        for d in _ice_makers(coordinator)
        if d.decodes_ice_maker_status
        for cls in (
            GoveeIceMakerRunStateSensor,
            GoveeIceMakerProductionMass,
            GoveeIceMakerCleaningHours,
            GoveeIceMakerNightlightStyle,
        )
    ]


def ice_maker_events(coordinator: GoveeCoordinator) -> list[EventEntity]:
    """Event entity of every ice maker with the run events."""
    return [GoveeIceMakerEvent(coordinator, d) for d in _ice_makers(coordinator) if d.supports_ice_maker_run_events]
