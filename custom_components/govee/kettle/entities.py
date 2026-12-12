"""H7175 kettle entities shared by the platforms.

Status entities (added by the sensor and binary_sensor platforms) read the
kettle's AWS IoT frames and stay unknown until the kettle has pushed (account
login is required for the push). The Brew mode select (select platform)
changes the mode without switching the kettle on, as the Govee app does.
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.components.event import EventDeviceClass, EventEntity
from homeassistant.components.number import NumberDeviceClass, NumberEntity, NumberMode
from homeassistant.components.select import SelectEntity
from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory, UnitOfTemperature, UnitOfTime
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.restore_state import RestoredExtraData, RestoreEntity

from ..const import (
    DOMAIN,
    SUFFIX_KETTLE_BREW_MODE,
    SUFFIX_KETTLE_DIY_SLOT,
    SUFFIX_KETTLE_HEATING_STATUS,
    SUFFIX_KETTLE_KEEP_WARM_MINUTES,
    SUFFIX_KETTLE_KEEP_WARM_REMAINING,
    SUFFIX_KETTLE_KEEP_WARM_STATUS,
    SUFFIX_KETTLE_BUTTON,
    SUFFIX_KETTLE_FAULT,
    SUFFIX_KETTLE_NO_WATER,
    SUFFIX_KETTLE_ON_BASE,
    SUFFIX_KETTLE_SCHEDULED_START,
    SUFFIX_KETTLE_BEEP,
    SUFFIX_KETTLE_KEEP_WARM_DURATION,
    SUFFIX_KETTLE_KEEP_WARM_SWITCH,
    SUFFIX_KETTLE_PRESET,
)
from ..entity import GoveeEntity
from .frames import HEATING_STATUS, KETTLE_CUSTOM_WORK_MODE
from ..models import WorkModeCommand
from .labels import slot_labels
from .modes import (
    KETTLE_MANUAL_MODE,
    kettle_modes,
    manual_command,
    manual_work_mode,
    mode_key,
    restore_slot,
    selected_mode,
    slot_restore_data,
)

if TYPE_CHECKING:
    from ..coordinator import GoveeCoordinator
    from ..models import GoveeDevice

ATTR_LABELS = "labels"


class _KettleEntity(GoveeEntity):
    """A status entity of one H7175 kettle."""

    _suffix: str

    def __init__(self, coordinator: GoveeCoordinator, device: GoveeDevice) -> None:
        """Initialize the entity."""
        super().__init__(coordinator, device)
        self._attr_unique_id = f"{device.device_id}{self._suffix}"


class GoveeKettleHeatingStatusSensor(_KettleEntity, SensorEntity):
    """What the kettle is doing: idle, heating, keeping warm, ..."""

    _attr_translation_key = "kettle_heating_status"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = list(HEATING_STATUS.values())
    _suffix = SUFFIX_KETTLE_HEATING_STATUS

    @property
    def native_value(self) -> str | None:
        """The heating status; None until reported, or for an undocumented code."""
        state = self.device_state
        return state.kettle_heating_status if state else None


class GoveeKettleKeepWarmMinutesSensor(_KettleEntity, SensorEntity):
    """How long the kettle keeps warm, as set on it."""

    _attr_translation_key = "kettle_keep_warm_minutes"
    _attr_device_class = SensorDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _suffix = SUFFIX_KETTLE_KEEP_WARM_MINUTES

    @property
    def native_value(self) -> int | None:
        """The keep-warm duration in minutes."""
        state = self.device_state
        return state.kettle_keep_warm_minutes if state else None


class GoveeKettleKeepWarmRemainingSensor(_KettleEntity, SensorEntity):
    """Minutes of keep warm left, as the kettle last reported (while keep warm is on)."""

    _attr_translation_key = "kettle_keep_warm_remaining"
    _attr_device_class = SensorDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _suffix = SUFFIX_KETTLE_KEEP_WARM_REMAINING

    @property
    def native_value(self) -> int | None:
        """Minutes left; unknown while keep warm is off or not reported."""
        state = self.device_state
        if state is None or not state.kettle_keep_warm_enabled:
            return None
        return state.kettle_keep_warm_remaining


class GoveeKettleDiySlotSensor(_KettleEntity, SensorEntity):
    """The custom slot the Govee app marks "DIY" (its current custom slot).

    Not the selected mode: after the target is set directly the kettle is in
    manual and the DIY mark stays on the last custom slot.
    """

    _attr_translation_key = "kettle_diy_slot"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _suffix = SUFFIX_KETTLE_DIY_SLOT

    def __init__(self, coordinator: GoveeCoordinator, device: GoveeDevice) -> None:
        """Initialize the DIY slot sensor."""
        super().__init__(coordinator, device)
        self._modes = kettle_modes(device)
        self._attr_options = [key for key, (wm, _) in self._modes.items() if wm == KETTLE_CUSTOM_WORK_MODE]

    @property
    def native_value(self) -> str | None:
        """The DIY slot's mode key (``custom_N``)."""
        state = self.device_state
        if state is None or state.kettle_diy_slot is None:
            return None
        return mode_key(self._modes, KETTLE_CUSTOM_WORK_MODE, state.kettle_diy_slot)


class GoveeKettleScheduledStartSensor(_KettleEntity, SensorEntity):
    """When the kettle's scheduled start (set in the Govee app) will heat; unknown when none is set."""

    _attr_translation_key = "kettle_scheduled_start"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _suffix = SUFFIX_KETTLE_SCHEDULED_START

    @property
    def native_value(self) -> datetime | None:
        """The start while a schedule is set."""
        state = self.device_state
        if state is None or not state.kettle_schedule_enabled:
            return None
        return state.kettle_schedule_start


class GoveeKettleKeepWarmBinarySensor(_KettleEntity, BinarySensorEntity):
    """Whether keep warm is on, as set on the kettle."""

    _attr_translation_key = "kettle_keep_warm"
    _suffix = SUFFIX_KETTLE_KEEP_WARM_STATUS

    @property
    def is_on(self) -> bool | None:
        """Keep warm on or off."""
        state = self.device_state
        return state.kettle_keep_warm_enabled if state else None


class KettleModeMixin(GoveeEntity, RestoreEntity):
    """Shared by the entities that show the brew mode.

    Restores the selected custom slot, which the poll does not report: after
    a restart a kettle in a custom slot is reported as ``{"workMode": 1}``
    until it pushes. The slot is stored by value; a restore that arrives
    before the kettle's first state is kept until that state is in. Also
    exposes the user's slot labels (see :mod:`.labels`).
    """

    _modes: dict[str, tuple[int, int]]
    _pending_restore: dict[str, Any] | None = None

    async def async_added_to_hass(self) -> None:
        """Restore the stored slot."""
        await super().async_added_to_hass()
        extra = await self.async_get_last_extra_data()
        if extra is not None:
            self._pending_restore = extra.as_dict()
            self._apply_pending_restore()

    def _apply_pending_restore(self) -> None:
        state = self.device_state
        if self._pending_restore is not None and state is not None:
            restore_slot(self._modes, state, self._pending_restore)
            self._pending_restore = None

    def _handle_coordinator_update(self) -> None:
        """Apply a pending restore once the kettle's first state is in."""
        self._apply_pending_restore()
        super()._handle_coordinator_update()

    @property
    def extra_restore_state_data(self) -> RestoredExtraData | None:
        """Keep the selected custom slot by value."""
        data = slot_restore_data(self._modes, self.device_state)
        return RestoredExtraData(data) if data is not None else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """The custom-slot labels set in the options, ``{"custom_1": label}``."""
        attrs = dict(super().extra_state_attributes)
        entry = self.coordinator.config_entry
        labels = slot_labels(entry.options, self._device) if entry is not None else {}
        if labels:
            attrs[ATTR_LABELS] = labels
        return attrs


class GoveeKettleBrewModeSelect(KettleModeMixin, SelectEntity):
    """The kettle's brew mode, selected without switching it on (as the Govee app does)."""

    _attr_translation_key = "kettle_brew_mode"

    def __init__(self, coordinator: GoveeCoordinator, device: GoveeDevice) -> None:
        """Initialize the Brew mode select."""
        super().__init__(coordinator, device)
        self._attr_unique_id = f"{device.device_id}{SUFFIX_KETTLE_BREW_MODE}"
        self._modes = kettle_modes(device)
        self._attr_options = list(self._modes)

    @property
    def current_option(self) -> str | None:
        """The mode the kettle has selected, also while it is off."""
        return selected_mode(self._modes, self.device_state)

    def _error(self, key: str, **placeholders: str) -> ServiceValidationError:
        return ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key=key,
            translation_placeholders={"device": self._device.name, **placeholders},
        )

    async def async_select_option(self, option: str) -> None:
        """Select a mode; the kettle stays on or off. ``manual`` re-sends the target."""
        target = self._modes.get(option)
        if target is None:
            raise self._error("unknown_option", option=option)
        if option != KETTLE_MANUAL_MODE:
            await self._async_send_command(WorkModeCommand(work_mode=target[0], mode_value=target[1]))
            return
        state = self.device_state
        current = state.kettle_target_temperature if state is not None else None
        if current is None:
            raise self._error("kettle_manual_no_target")
        await self._async_send_command(
            manual_command(current, self.coordinator.kettles.reports_fahrenheit(self._device_id))
        )


def kettle_selects(coordinator: GoveeCoordinator) -> list[SelectEntity]:
    """The Brew mode select of every kettle with ``workMode`` options (H7175, H7170, H717A)."""
    return [
        GoveeKettleBrewModeSelect(coordinator, device)
        for device in coordinator.devices.values()
        if device.is_kettle and not device.is_group and device.get_kettle_mode_options()
    ]


class GoveeKettleOnBaseBinarySensor(_KettleEntity, BinarySensorEntity):
    """Whether the kettle sits on its base (``aa 17``).

    Shown as plugged in / unplugged: the base is what powers the kettle.
    """

    _attr_translation_key = "kettle_on_base"
    _attr_device_class = BinarySensorDeviceClass.PLUG
    _suffix = SUFFIX_KETTLE_ON_BASE

    @property
    def is_on(self) -> bool | None:
        """On the base; unknown until reported."""
        state = self.device_state
        return state.kettle_on_base if state else None


class GoveeKettleNoWaterBinarySensor(_KettleEntity, BinarySensorEntity):
    """H717A boil-dry stop: switched on empty, it switched itself off (``aa 17 00 01 01``).

    Clears when the kettle is lifted (to fill it).
    """

    _attr_translation_key = "kettle_no_water"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _suffix = SUFFIX_KETTLE_NO_WATER

    @property
    def is_on(self) -> bool | None:
        """Stopped dry; unknown until reported."""
        state = self.device_state
        return state.kettle_no_water if state else None


class GoveeKettleFaultBinarySensor(_KettleEntity, BinarySensorEntity):
    """H717A fault: ``sta.temp_ctrlerr`` other than 0 (the raw value is the ``code`` attribute).

    Always 0 in captures. The manual's only fault codes are E1/E2 on the
    screen, for which it says to unplug the kettle and contact support; the
    value is taken to carry them, unconfirmed (no safe way to trigger one).
    """

    _attr_translation_key = "kettle_fault"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _suffix = SUFFIX_KETTLE_FAULT

    def _code(self) -> int | None:
        state = self.device_state
        return state.kettle_fault_code if state else None

    @property
    def is_on(self) -> bool | None:
        """A non-zero code; unknown until reported."""
        code = self._code()
        return None if code is None else code != 0

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """The raw ``temp_ctrlerr`` value, once reported, with the base attributes."""
        attributes = super().extra_state_attributes
        code = self._code()
        return attributes if code is None else {**attributes, "code": code}


class GoveeKettleButtonEvent(_KettleEntity, EventEntity):
    """A press of the kettle's own button (``aa 17``, byte 4 top bit)."""

    _attr_translation_key = "kettle_button"
    _attr_device_class = EventDeviceClass.BUTTON
    _attr_event_types = ["pressed"]
    _suffix = SUFFIX_KETTLE_BUTTON

    async def async_added_to_hass(self) -> None:
        """Listen for presses."""
        await super().async_added_to_hass()
        self.async_on_remove(self.coordinator.kettles.add_button_listener(self._device_id, self._pressed))

    def _pressed(self) -> None:
        self._trigger_event("pressed")
        self.async_write_ha_state()


def kettle_events(coordinator: GoveeCoordinator) -> list[EventEntity]:
    """The button event of every H7175-layout kettle (unconfirmed on the H717A)."""
    return [
        GoveeKettleButtonEvent(coordinator, device)
        for device in coordinator.devices.values()
        if device.kettle_frame_layout == "h7175" and not device.is_group
    ]


def kettle_sensors(coordinator: GoveeCoordinator) -> list[SensorEntity]:
    """The status sensors of every decoded kettle (H7175 layout and H717A)."""
    entities: list[SensorEntity] = []
    for device in coordinator.devices.values():
        if device.decodes_kettle_frames and not device.is_group:
            entities.append(GoveeKettleHeatingStatusSensor(coordinator, device))
            if device.kettle_frame_layout != "h717a":  # the H717A has its duration as a number
                entities.append(GoveeKettleKeepWarmMinutesSensor(coordinator, device))
            entities.append(GoveeKettleKeepWarmRemainingSensor(coordinator, device))
            if any(opt["slotted"] for opt in device.get_kettle_mode_options()):
                entities.append(GoveeKettleDiySlotSensor(coordinator, device))
            if device.kettle_frame_layout == "h717a":
                entities.append(GoveeKettleScheduledStartSensor(coordinator, device))
    return entities


def kettle_binary_sensors(coordinator: GoveeCoordinator) -> list[BinarySensorEntity]:
    """Keep warm and on base of every decoded kettle (the H717A's keep warm is a switch), and the H717A's No water and Fault."""
    entities: list[BinarySensorEntity] = []
    for device in coordinator.devices.values():
        if device.decodes_kettle_frames and not device.is_group:
            if device.kettle_frame_layout != "h717a":  # the H717A's keep warm is a switch
                entities.append(GoveeKettleKeepWarmBinarySensor(coordinator, device))
            entities.append(GoveeKettleOnBaseBinarySensor(coordinator, device))
            if device.kettle_frame_layout == "h717a":
                entities.append(GoveeKettleNoWaterBinarySensor(coordinator, device))
                entities.append(GoveeKettleFaultBinarySensor(coordinator, device))
    return entities


# --------------------------------------------------------------------------- #
# H717A controls, written as frames over AWS IoT (kettle/manager.py)
# --------------------------------------------------------------------------- #

# Keep-warm durations the app offers (30 minutes to 2 hours).
KETTLE_KEEP_WARM_MIN_MINUTES = 30
KETTLE_KEEP_WARM_MAX_MINUTES = 120
# Preset temperatures: the kettle's 40-100 °C range in °F.
KETTLE_PRESET_MIN_F = 104
KETTLE_PRESET_MAX_F = 212


class _KettleControl(_KettleEntity):
    """An H717A control. Its state is only what the kettle reports, never optimistic.

    The write frames were confirmed on hardware (2026-12-12). Showing only the
    kettle's report keeps a write the kettle refuses from showing as done.
    """

    def _error(self, key: str) -> ServiceValidationError:
        return ServiceValidationError(
            translation_domain=DOMAIN, translation_key=key, translation_placeholders={"device": self._device.name}
        )


class GoveeKettleKeepWarmSwitch(_KettleControl, SwitchEntity):
    """Keep warm on or off, for its current duration."""

    _attr_translation_key = "kettle_keep_warm_switch"
    _suffix = SUFFIX_KETTLE_KEEP_WARM_SWITCH

    @property
    def is_on(self) -> bool | None:
        """Whether keep warm is on."""
        state = self.device_state
        return state.kettle_keep_warm_enabled if state else None

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Switch keep warm on."""
        if not await self.coordinator.kettles.async_set_keep_warm(self._device_id, True):
            raise self._command_failed()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Switch keep warm off."""
        if not await self.coordinator.kettles.async_set_keep_warm(self._device_id, False):
            raise self._command_failed()


class GoveeKettleBeepSwitch(_KettleControl, SwitchEntity):
    """Beep Alert: whether the kettle beeps (a Govee app setting).

    The kettle reports a changed setting with its next full status, so the
    switch may follow a moment later.
    """

    _attr_translation_key = "kettle_beep"
    _attr_entity_category = EntityCategory.CONFIG
    _suffix = SUFFIX_KETTLE_BEEP

    @property
    def is_on(self) -> bool | None:
        """Whether Beep Alert is on."""
        state = self.device_state
        return state.kettle_beep if state else None

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Switch Beep Alert on."""
        if not await self.coordinator.kettles.async_set_beep(self._device_id, True):
            raise self._command_failed()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Switch Beep Alert off."""
        if not await self.coordinator.kettles.async_set_beep(self._device_id, False):
            raise self._command_failed()


class GoveeKettleKeepWarmDurationNumber(_KettleControl, NumberEntity):
    """How long keep warm lasts; set while keep warm is on, as in the app."""

    _attr_translation_key = "kettle_keep_warm_duration"
    _attr_device_class = NumberDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES
    _attr_native_min_value = KETTLE_KEEP_WARM_MIN_MINUTES
    _attr_native_max_value = KETTLE_KEEP_WARM_MAX_MINUTES
    _attr_native_step = 1
    _attr_mode = NumberMode.BOX
    _suffix = SUFFIX_KETTLE_KEEP_WARM_DURATION

    @property
    def native_value(self) -> int | None:
        """The keep-warm duration in minutes."""
        state = self.device_state
        return state.kettle_keep_warm_minutes if state else None

    async def async_set_native_value(self, value: float) -> None:
        """Set the duration; refused while keep warm is off."""
        state = self.device_state
        if state is None or not state.kettle_keep_warm_enabled:
            raise self._error("kettle_keep_warm_off")
        if not await self.coordinator.kettles.async_set_keep_warm(self._device_id, True, int(value)):
            raise self._command_failed()


class GoveeKettlePresetNumber(_KettleControl, NumberEntity):
    """One preset mode's temperature (Black Tea/Boil, Green Tea, ...), in °F as the kettle keeps it.

    As in the Govee app it is offered only while the kettle is off (unavailable
    while on), and the kettle then selects that preset: the last one changed is
    the current mode.
    """

    _attr_translation_key = "kettle_preset_temperature"
    _attr_device_class = NumberDeviceClass.TEMPERATURE
    _attr_native_unit_of_measurement = UnitOfTemperature.FAHRENHEIT
    _attr_native_min_value = KETTLE_PRESET_MIN_F
    _attr_native_max_value = KETTLE_PRESET_MAX_F
    _attr_native_step = 1
    _attr_mode = NumberMode.BOX
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: GoveeCoordinator, device: GoveeDevice, work_mode: int, name: str) -> None:
        """Initialize the preset's number."""
        self._suffix = f"{SUFFIX_KETTLE_PRESET}{work_mode}"
        super().__init__(coordinator, device)
        self._work_mode = work_mode
        self._attr_translation_placeholders = {"mode": name}

    @property
    def available(self) -> bool:
        """Offered only while the kettle is known to be off, as in the Govee app."""
        state = self.device_state
        return super().available and state is not None and state.power_state is False

    @property
    def native_value(self) -> float | None:
        """The preset's temperature, once the kettle reported it."""
        state = self.device_state
        return state.kettle_preset_temperatures.get(self._work_mode, {}).get(0) if state else None

    async def async_set_native_value(self, value: float) -> None:
        """Set the preset's temperature; only while the kettle is off, as in the Govee app."""
        state = self.device_state
        if state is not None and state.power_state:
            raise self._error("kettle_preset_while_on")
        if not await self.coordinator.kettles.async_set_preset_temperature(
            self._device_id, self._work_mode, round(value)
        ):
            raise self._command_failed()


def _h717a_kettles(coordinator: GoveeCoordinator) -> list[GoveeDevice]:
    return [d for d in coordinator.devices.values() if d.kettle_frame_layout == "h717a" and not d.is_group]


def kettle_switches(coordinator: GoveeCoordinator) -> list[SwitchEntity]:
    """Keep warm and Beep Alert of every H717A."""
    entities: list[SwitchEntity] = []
    for device in _h717a_kettles(coordinator):
        entities.append(GoveeKettleKeepWarmSwitch(coordinator, device))
        entities.append(GoveeKettleBeepSwitch(coordinator, device))
    return entities


def kettle_numbers(coordinator: GoveeCoordinator) -> list[NumberEntity]:
    """Keep-warm duration and the preset temperatures of every H717A."""
    entities: list[NumberEntity] = []
    for device in _h717a_kettles(coordinator):
        entities.append(GoveeKettleKeepWarmDurationNumber(coordinator, device))
        manual = manual_work_mode(device)
        for option in device.get_kettle_mode_options():
            if option["work_mode"] != manual and not option["slotted"]:
                entities.append(GoveeKettlePresetNumber(coordinator, device, option["work_mode"], option["name"]))
    return entities
