"""Select platform for Govee integration.

Provides select entities for scene control - one dropdown per device.
This replaces individual scene entities with a more manageable interface.
"""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from .const import (
    BUBBLE_DIRECTIONS,
    PTREAL_ONLY_SEGMENT_SKUS,
    SUFFIX_BUBBLE_DIRECTION,
    CONF_ENABLE_DIY_SCENES,
    CONF_ENABLE_H6104_BLE,
    DEFAULT_ENABLE_H6104_BLE,
    CONF_ENABLE_SCENES,
    DEFAULT_ENABLE_DIY_SCENES,
    DEFAULT_ENABLE_SCENES,
    DOMAIN,
    SUFFIX_DIY_SCENE_SELECT,
    SUFFIX_DREAMVIEW_SYNC_MODE_SELECT,
    SUFFIX_HDMI_SOURCE_SELECT,
    SUFFIX_HEATER_FAN_SPEED,
    SUFFIX_LIGHT_MODE_SELECT,
    SUFFIX_MUSIC_MODE_SELECT,
    SUFFIX_NIGHTLIGHT_SCENE_SELECT,
    SUFFIX_PRESET_SCENE_SELECT,
    SUFFIX_PURIFIER_MODE_SELECT,
    SUFFIX_SCENE_SELECT,
    SUFFIX_SNAPSHOT_SELECT,
)
from .api.ble_packet import DREAMVIEW_SYNC_MODE_FRAMES
from .coordinator import GoveeConfigEntry, GoveeCoordinator
from .entity import GoveeEntity
from .h6104 import GoveeTVAreaSelect
from .ice_maker import ice_maker_selects
from .kettle.entities import kettle_selects
from .models import (
    GoveeDevice,
    ModeCommand,
    MusicModeCommand,
    SceneCommand,
    SnapshotCommand,
    ToggleCommand,
    WorkModeCommand,
)
from .models.device import (
    INSTANCE_HDMI_SOURCE,
    INSTANCE_NIGHTLIGHT_SCENE,
    INSTANCE_PRESET_SCENE,
    INSTANCE_PURIFIER_MODE,
)
from .scene_cache import scenes_refreshed_signal

_LOGGER = logging.getLogger(__name__)

PARALLEL_UPDATES = 0

# Option for "no scene" / off state
SCENE_NONE = "None"


class _GoveeSelectBase(GoveeEntity, SelectEntity):
    """Shared behaviour for the Govee select entities."""

    def _unknown_option(self, option: str) -> ServiceValidationError:
        """Error for an option that is not in this entity's option list."""
        return ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="unknown_option",
            translation_placeholders={"option": option, "device": self._device.name},
        )

    def _light_is_off(self) -> bool:
        """Return True when the device is known to be switched off.

        The stored scene is kept through power off because the light resumes
        it when switched back on. The scene selects read this to show "None"
        while the light is dark and the scene again once it is back on.
        """
        state = self.coordinator.get_state(self._device_id)
        return state is not None and state.power_state is False

    async def _async_select_none(self) -> None:
        """Handle the "None" option of a scene select."""
        # While the light is off the select already reads "None". Clearing the
        # scene then would send a color command, which switches the light on,
        # so the stored scene is left for the next power-on instead.
        if not self._light_is_off():
            # Send a color/color_temp command to exit the scene on the device
            if not await self.coordinator.async_clear_scene(self._device_id):
                raise self._command_failed()
        self.async_write_ha_state()


def _add_scene_selects_on_refresh(
    hass: HomeAssistant,
    entry: GoveeConfigEntry,
    async_add_entities: AddEntitiesCallback,
    device: GoveeDevice,
    missing: set[type[GoveeSceneSelectEntity | GoveeDIYSceneSelectEntity]],
) -> None:
    """Create the scene selects setup had no scenes for, once a refresh finds some.

    Setup skips a select whose catalog is empty, so without this the first DIY
    made in the Govee app would only show up after a reload.
    """

    @callback
    def _refreshed(scenes: list[dict[str, Any]], diy_scenes: list[dict[str, Any]]) -> None:
        new: list[SelectEntity] = []
        for cls, catalog in ((GoveeSceneSelectEntity, scenes), (GoveeDIYSceneSelectEntity, diy_scenes)):
            if cls in missing and catalog:
                missing.discard(cls)
                new.append(cls(entry.runtime_data, device, catalog))
        if new:
            async_add_entities(new)

    entry.async_on_unload(async_dispatcher_connect(hass, scenes_refreshed_signal(device.device_id), _refreshed))


async def async_setup_entry(
    hass: HomeAssistant,
    entry: GoveeConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Govee scene selects from a config entry."""
    coordinator: GoveeCoordinator = entry.runtime_data

    entities: list[SelectEntity] = []

    # Check if scenes are enabled
    enable_scenes = entry.options.get(CONF_ENABLE_SCENES, DEFAULT_ENABLE_SCENES)
    enable_diy_scenes = entry.options.get(CONF_ENABLE_DIY_SCENES, DEFAULT_ENABLE_DIY_SCENES)

    _LOGGER.debug(
        "Scene entity setup: enable_scenes=%s enable_diy_scenes=%s",
        enable_scenes,
        enable_diy_scenes,
    )

    for device in coordinator.devices.values():
        # Bubble direction of the H1811 projector, set with its light uploads.
        if device.sku.upper() in PTREAL_ONLY_SEGMENT_SKUS and device.supports_segments:
            entities.append(GoveeBubbleDirectionSelectEntity(coordinator, device))

        if (
            device.sku == "H6104"
            and not device.is_group
            and entry.options.get(CONF_ENABLE_H6104_BLE, DEFAULT_ENABLE_H6104_BLE) is True
        ):
            entities.append(GoveeTVAreaSelect(coordinator, device))
        _LOGGER.debug(
            "Device %s: supports_scenes=%s supports_diy_scenes=%s is_group=%s",
            device.name,
            device.supports_scenes,
            device.supports_diy_scenes,
            device.is_group,
        )

        # Skip scene/DIY/music mode entities for group devices
        # Groups are virtual aggregation entities that don't support these features
        # via the API - they only support basic power/brightness/color control
        if device.is_group:
            _LOGGER.debug(
                "Skipping scene/DIY/music entities for group device %s " "(groups don't support these features)",
                device.name,
            )
            continue

        # DreamView sync mode (Part/All x Movie/Game) for models whose four
        # frames are known (#241). Created alongside the DreamView switch.
        if device.supports_dreamview and device.sku.upper() in DREAMVIEW_SYNC_MODE_FRAMES:
            entities.append(GoveeDreamViewSyncModeSelectEntity(coordinator, device))
            _LOGGER.debug("Created DreamView sync mode select for %s", device.name)

        # Light mode for lamps whose parts are mutually exclusive (H60B0:
        # bottom or ripple; side runs with either). Not gated on scenes.
        if device.light_toggle_modes:
            entities.append(GoveeLightModeSelectEntity(coordinator, device))
            _LOGGER.debug(
                "Created light mode select for %s with modes %s",
                device.name,
                list(device.light_toggle_modes),
            )

        # Selects left out because there is nothing to list yet
        missing: set[type[GoveeSceneSelectEntity | GoveeDIYSceneSelectEntity]] = set()

        # Dynamic scenes
        if enable_scenes and device.supports_scenes:
            scenes = await coordinator.async_get_scenes(device.device_id)
            _LOGGER.debug("Fetched %d scenes for %s", len(scenes), device.name)
            if scenes:
                entities.append(
                    GoveeSceneSelectEntity(
                        coordinator=coordinator,
                        device=device,
                        scenes=scenes,
                    )
                )
                _LOGGER.debug("Created scene select entity for %s", device.name)
            else:
                missing.add(GoveeSceneSelectEntity)

        # Saved snapshots (e.g. H1310 "Ambient Light w/ Fan") — carried inline
        # in the device capability, gated with regular scenes (issue #114).
        if enable_scenes and device.supports_snapshots:
            snapshot_options = device.get_snapshot_options()
            if snapshot_options:
                entities.append(
                    GoveeSnapshotSelectEntity(
                        coordinator=coordinator,
                        device=device,
                        options=snapshot_options,
                    )
                )
                _LOGGER.debug(
                    "Created snapshot select entity for %s with %d snapshots",
                    device.name,
                    len(snapshot_options),
                )

        # DIY scenes (REST first, BLE passthrough fallback)
        if enable_diy_scenes and device.supports_diy_scenes:
            diy_scenes = await coordinator.async_get_diy_scenes(device.device_id)
            _LOGGER.debug("Fetched %d DIY scenes for %s", len(diy_scenes), device.name)
            if not diy_scenes:
                _LOGGER.debug("no DIY scenes returned for %s (sku=%s)", device.device_id, device.sku)
                missing.add(GoveeDIYSceneSelectEntity)
            if diy_scenes:
                entities.append(
                    GoveeDIYSceneSelectEntity(
                        coordinator=coordinator,
                        device=device,
                        scenes=diy_scenes,
                    )
                )
                _LOGGER.debug("Created DIY scene select entity for %s", device.name)
        if missing:
            _add_scene_selects_on_refresh(hass, entry, async_add_entities, device, missing)

        # HDMI source selector (for devices like AI Sync Box H6604)
        if device.supports_hdmi_source:
            hdmi_options = device.get_hdmi_source_options()
            if hdmi_options:
                entities.append(
                    GoveeHdmiSourceSelectEntity(
                        coordinator=coordinator,
                        device=device,
                        options=hdmi_options,
                    )
                )
                _LOGGER.debug("Created HDMI source select entity for %s", device.name)

        # Music mode selector (for devices with STRUCT-based music mode)
        if device.has_struct_music_mode:
            music_options = device.get_music_mode_options()
            if music_options:
                entities.append(
                    GoveeMusicModeSelectEntity(
                        coordinator=coordinator,
                        device=device,
                        options=music_options,
                    )
                )
                _LOGGER.debug(
                    "Created music mode select entity for %s with %d modes",
                    device.name,
                    len(music_options),
                )

        # Heater fan speed selector
        if device.is_heater:
            fan_options = device.get_fan_speed_options()
            if fan_options:
                entities.append(
                    GoveeFanSpeedSelectEntity(
                        coordinator=coordinator,
                        device=device,
                        options=fan_options,
                    )
                )
                _LOGGER.debug(
                    "Created fan speed select entity for %s with %d speeds",
                    device.name,
                    len(fan_options),
                )

        # Purifier mode selector
        if device.is_purifier:
            purifier_options = device.get_purifier_mode_options()
            if purifier_options:
                entities.append(
                    GoveePurifierModeSelectEntity(
                        coordinator=coordinator,
                        device=device,
                        options=purifier_options,
                    )
                )
                _LOGGER.debug(
                    "Created purifier mode select entity for %s with %d modes",
                    device.name,
                    len(purifier_options),
                )

        # Aroma diffuser preset scene selector (H7161, issue #99)
        if device.is_aroma_diffuser:
            preset_scene_options = device.get_preset_scene_options()
            if preset_scene_options:
                entities.append(
                    GoveePresetSceneSelectEntity(
                        coordinator=coordinator,
                        device=device,
                        options=preset_scene_options,
                    )
                )
                _LOGGER.debug(
                    "Created preset scene select entity for %s with %d scenes",
                    device.name,
                    len(preset_scene_options),
                )

        # Nightlight scene selector for appliances with a nightlight (H5089
        # outlet extender, H7124 purifier) — issue #114.
        if device.supports_nightlight_scene:
            nightlight_scene_options = device.get_nightlight_scene_options()
            if nightlight_scene_options:
                entities.append(
                    GoveeNightlightSceneSelectEntity(
                        coordinator=coordinator,
                        device=device,
                        options=nightlight_scene_options,
                    )
                )
                _LOGGER.debug(
                    "Created nightlight scene select entity for %s with %d scenes",
                    device.name,
                    len(nightlight_scene_options),
                )

    # H7175 kettles: Brew mode (selects without switching the kettle on).
    entities.extend(kettle_selects(coordinator))
    # Ice makers (#329): nugget size, ice making / cleaning.
    entities.extend(ice_maker_selects(coordinator))

    async_add_entities(entities)
    _LOGGER.debug("Set up %d Govee scene select entities", len(entities))


class GoveeBubbleDirectionSelectEntity(_GoveeSelectBase):
    """Whether the H1811 projector's bubbles rise or sink.

    Unavailable until the projector reports a direction, which only firmware
    1.00.07 and later does.
    """

    _attr_translation_key = "govee_bubble_direction"
    _attr_options = list(BUBBLE_DIRECTIONS)

    def __init__(self, coordinator: GoveeCoordinator, device: GoveeDevice) -> None:
        """Initialize the bubble direction select."""
        super().__init__(coordinator, device)
        self._attr_unique_id = f"{device.device_id}{SUFFIX_BUBBLE_DIRECTION}"

    @property
    def available(self) -> bool:
        """Available once a direction is known."""
        return super().available and self.current_option is not None

    @property
    def current_option(self) -> str | None:
        """Return the reported or last chosen direction."""
        state = self.coordinator.get_state(self._device_id)
        value = None if state is None else state.bubble_direction
        return next((name for name, byte in BUBBLE_DIRECTIONS.items() if byte == value), None)

    async def async_select_option(self, option: str) -> None:
        """Set the direction."""
        if option not in BUBBLE_DIRECTIONS:
            raise self._unknown_option(option)
        if not await self.coordinator.async_set_bubble_direction(self._device_id, BUBBLE_DIRECTIONS[option]):
            raise self._command_failed()
        self.async_write_ha_state()


class _GoveeSceneListSelectBase(_GoveeSelectBase):
    """Scene / DIY scene select whose options follow a scene refresh."""

    def _scene_id_and_name(self, scene_data: dict[str, Any]) -> tuple[int, str]:
        """Return (scene id, display name) for one catalog entry."""
        raise NotImplementedError

    def _scene_param_id(self, scene_data: dict[str, Any]) -> int | None:
        """Return the scene's paramId; only regular scenes carry one."""
        return None

    def _option_for_scene(self, scene_id: str, param_id: int | None) -> str | None:
        """Return the option for an active scene: exact (id, paramId) match, else the first with that id."""
        option = self._scene_id_to_option.get((scene_id, param_id))
        if option:
            return option
        return next((name for (sid, _), name in self._scene_id_to_option.items() if sid == scene_id), None)

    def _refreshed_scenes(
        self, scenes: list[dict[str, Any]], diy_scenes: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """Pick this select's catalog out of a refresh signal."""
        raise NotImplementedError

    def _build_options(self, scenes: list[dict[str, Any]]) -> None:
        """Build the option list and both lookup maps from a scene catalog."""
        # name -> (id, paramId, name), and (scene_id as string, paramId) -> option name
        self._scene_map: dict[str, tuple[int, int | None, str]] = {}
        self._scene_id_to_option: dict[tuple[str, int | None], str] = {}
        options = [SCENE_NONE]

        for scene_data in scenes:
            scene_id, scene_name = self._scene_id_and_name(scene_data)
            param_id = self._scene_param_id(scene_data)

            # Handle duplicate names by appending a counter
            unique_name = scene_name
            counter = 1
            while unique_name in self._scene_map:
                unique_name = f"{scene_name} ({counter})"
                counter += 1

            self._scene_map[unique_name] = (scene_id, param_id, scene_name)
            self._scene_id_to_option[(str(scene_id), param_id)] = unique_name
            options.append(unique_name)

        self._attr_options = options

    async def async_added_to_hass(self) -> None:
        """Rebuild the options whenever the scenes are refreshed."""
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                scenes_refreshed_signal(self._device_id),
                self._handle_scenes_refreshed,
            )
        )

    @callback
    def _handle_scenes_refreshed(self, scenes: list[dict[str, Any]], diy_scenes: list[dict[str, Any]]) -> None:
        """Adopt a refreshed catalog; an empty one (e.g. a failed fetch) keeps the current options."""
        catalog = self._refreshed_scenes(scenes, diy_scenes)
        if not catalog:
            return
        self._build_options(catalog)
        self.async_write_ha_state()


class GoveeSceneSelectEntity(_GoveeSceneListSelectBase):
    """Govee scene select entity.

    Provides a dropdown to select and activate scenes on a device.
    Much more manageable than individual scene entities.

    Scene, Music Mode, and DreamView are mutually exclusive.
    When Music Mode or DreamView is activated, the scene selection shows "None".
    """

    _attr_translation_key = "govee_scene_select"

    def __init__(
        self,
        coordinator: GoveeCoordinator,
        device: GoveeDevice,
        scenes: list[dict[str, Any]],
    ) -> None:
        """Initialize the scene select entity.

        Args:
            coordinator: Govee data coordinator.
            device: Device this select belongs to.
            scenes: List of scene data from API.
        """
        super().__init__(coordinator, device)
        self._build_options(scenes)

        # Unique ID
        self._attr_unique_id = f"{device.device_id}{SUFFIX_SCENE_SELECT}"

    def _scene_id_and_name(self, scene_data: dict[str, Any]) -> tuple[int, str]:
        """Regular scenes carry their id in a ``{"id": ...}`` value."""
        scene_id = scene_data.get("value", {}).get("id", 0)
        return scene_id, scene_data.get("name", f"Scene {scene_id}")

    def _scene_param_id(self, scene_data: dict[str, Any]) -> int | None:
        """Read the optional ``paramId`` that tells -A/-B variants of one scene id apart."""
        param_id = scene_data.get("value", {}).get("paramId")
        return param_id if isinstance(param_id, int) and not isinstance(param_id, bool) else None

    def _refreshed_scenes(
        self, scenes: list[dict[str, Any]], diy_scenes: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """Use the regular scene catalog."""
        return scenes

    @property
    def current_option(self) -> str | None:
        """Return current selected option from state.

        Reads from coordinator state to reflect mutual exclusion.
        When DreamView or Music Mode is active, scene is cleared.
        Reads "None" while the light is off.
        """
        if self._light_is_off():
            return SCENE_NONE
        state = self.coordinator.get_state(self._device_id)
        if state and state.active_scene:
            # Look up option name from scene ID
            option = self._option_for_scene(state.active_scene, state.active_scene_param_id)
            if option:
                return option
        return SCENE_NONE

    async def async_select_option(self, option: str) -> None:
        """Handle scene selection.

        Selecting a scene clears Music Mode and DreamView states.
        """
        if option == SCENE_NONE:
            await self._async_select_none()
            return

        scene_info = self._scene_map.get(option)
        if not scene_info:
            raise self._unknown_option(option)

        scene_id, param_id, scene_name = scene_info
        await self._async_send_command(SceneCommand(scene_id=scene_id, scene_name=scene_name, param_id=param_id))
        # State update with mutual exclusion is handled in coordinator
        self.async_write_ha_state()
        _LOGGER.debug("Activated scene '%s' on %s", scene_name, self._device.name)


class GoveeDIYSceneSelectEntity(_GoveeSceneListSelectBase):
    """Govee DIY scene select entity.

    Provides a dropdown to select and activate DIY scenes on a device.
    DIY scenes are user-created custom effects stored on the device.

    DIY Scene, Music Mode, and DreamView are mutually exclusive.
    When Music Mode or DreamView is activated, the scene selection shows "None".
    """

    _attr_translation_key = "govee_diy_scene_select"

    def __init__(
        self,
        coordinator: GoveeCoordinator,
        device: GoveeDevice,
        scenes: list[dict[str, Any]],
    ) -> None:
        """Initialize the DIY scene select entity.

        Args:
            coordinator: Govee data coordinator.
            device: Device this select belongs to.
            scenes: List of DIY scene data from API.
        """
        super().__init__(coordinator, device)
        self._build_options(scenes)

        # Unique ID
        self._attr_unique_id = f"{device.device_id}{SUFFIX_DIY_SCENE_SELECT}"

    def _scene_id_and_name(self, scene_data: dict[str, Any]) -> tuple[int, str]:
        """DIY scenes: value is an int (scene ID), not a dict like regular scenes."""
        scene_id = scene_data.get("value", 0)
        return scene_id, scene_data.get("name", f"DIY {scene_id}")

    def _refreshed_scenes(
        self, scenes: list[dict[str, Any]], diy_scenes: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """Use the DIY scene catalog."""
        return diy_scenes

    @property
    def available(self) -> bool:
        """Return True if entity is available."""
        return super().available

    @property
    def current_option(self) -> str | None:
        """Return current selected option from state.

        Reads from coordinator state to reflect mutual exclusion.
        When DreamView or Music Mode is active, DIY scene is cleared.
        Reads "None" while the light is off.
        """
        if self._light_is_off():
            return SCENE_NONE
        state = self.coordinator.get_state(self._device_id)
        if state and state.active_diy_scene:
            # Look up option name from scene ID
            option = self._option_for_scene(state.active_diy_scene, None)
            if option:
                return option
        return SCENE_NONE

    async def async_select_option(self, option: str) -> None:
        """Handle DIY scene selection.

        Selecting a DIY scene clears Music Mode and DreamView states.
        """
        if option == SCENE_NONE:
            await self._async_select_none()
            return

        scene_info = self._scene_map.get(option)
        if not scene_info:
            raise self._unknown_option(option)

        scene_id, _, scene_name = scene_info
        if not await self.coordinator.async_send_diy_scene(
            self._device_id,
            scene_id=scene_id,
            scene_name=scene_name,
        ):
            raise self._command_failed()
        self.async_write_ha_state()
        _LOGGER.debug("Activated DIY scene '%s' on %s", scene_name, self._device.name)


class GoveeHdmiSourceSelectEntity(_GoveeSelectBase):
    """Govee HDMI source select entity.

    Provides a dropdown to select HDMI input source on devices like
    the Govee AI Sync Box (H6604).
    """

    _attr_translation_key = "govee_hdmi_source_select"

    def __init__(
        self,
        coordinator: GoveeCoordinator,
        device: GoveeDevice,
        options: list[dict[str, Any]],
    ) -> None:
        """Initialize the HDMI source select entity.

        Args:
            coordinator: Govee data coordinator.
            device: Device this select belongs to.
            options: List of HDMI source options from capability parameters.
        """
        super().__init__(coordinator, device)

        # Build option mapping: display name -> value
        self._option_map: dict[str, int] = {}
        option_names: list[str] = []

        for opt in options:
            name = opt.get("name", "")
            value = opt.get("value")
            if name and value is not None:
                self._option_map[name] = value
                option_names.append(name)

        self._attr_options = option_names

        # Unique ID
        self._attr_unique_id = f"{device.device_id}{SUFFIX_HDMI_SOURCE_SELECT}"

    @property
    def current_option(self) -> str | None:
        """Return current selected option from state."""
        state = self.coordinator.get_state(self._device_id)
        if state and state.hdmi_source is not None:
            # Find option name matching the current value
            for name, value in self._option_map.items():
                if value == state.hdmi_source:
                    return name
        # Unknown source: show unknown rather than a made-up first option.
        return None

    async def async_select_option(self, option: str) -> None:
        """Handle HDMI source selection."""
        value = self._option_map.get(option)
        if value is None:
            raise self._unknown_option(option)

        await self._async_send_command(ModeCommand(mode_instance=INSTANCE_HDMI_SOURCE, value=value))
        self.async_write_ha_state()
        _LOGGER.debug("Set HDMI source '%s' (value=%d) on %s", option, value, self._device.name)


class GoveeNightlightSceneSelectEntity(_GoveeSelectBase):
    """Govee nightlight scene select entity (issue #114).

    Dropdown of the named ``nightlightScene`` modes (e.g. Forest, Ocean) on
    appliances with a nightlight — the H5089 outlet extender and H7124 air
    purifier.
    """

    _attr_translation_key = "govee_nightlight_scene_select"

    def __init__(
        self,
        coordinator: GoveeCoordinator,
        device: GoveeDevice,
        options: list[dict[str, Any]],
    ) -> None:
        """Initialize the nightlight scene select entity."""
        super().__init__(coordinator, device)

        self._option_map: dict[str, int] = {}
        option_names: list[str] = []
        for opt in options:
            name = opt.get("name", "")
            value = opt.get("value")
            if name and value is not None:
                self._option_map[name] = value
                option_names.append(name)

        self._attr_options = option_names
        self._attr_unique_id = f"{device.device_id}{SUFFIX_NIGHTLIGHT_SCENE_SELECT}"

    @property
    def current_option(self) -> str | None:
        """Return the active nightlight scene name from state."""
        state = self.coordinator.get_state(self._device_id)
        if state and state.nightlight_scene is not None:
            for name, value in self._option_map.items():
                if value == state.nightlight_scene:
                    return name
        return None

    async def async_select_option(self, option: str) -> None:
        """Handle nightlight scene selection."""
        value = self._option_map.get(option)
        if value is None:
            raise self._unknown_option(option)

        await self._async_send_command(
            ModeCommand(mode_instance=INSTANCE_NIGHTLIGHT_SCENE, value=value),
        )
        self.async_write_ha_state()
        _LOGGER.debug("Set nightlight scene '%s' (value=%d) on %s", option, value, self._device.name)


def _snapshot_id(value: Any) -> int | None:
    """Normalize a snapshot option value to a comparable scalar id."""
    if isinstance(value, dict):
        raw = value.get("id") or value.get("paramId")
    else:
        raw = value
    if raw is None:
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


class GoveeSnapshotSelectEntity(_GoveeSelectBase):
    """Govee snapshot select entity (issue #114).

    Dropdown of saved device "snapshots" (e.g. the H1310's "Ambient Light w/
    Fan"). Snapshot options live inline in the dynamic_scene::snapshot
    capability; selecting one recalls it. Govee returns "" for the active
    snapshot on poll, so the current option is tracked optimistically.
    """

    _attr_translation_key = "govee_snapshot_select"

    def __init__(
        self,
        coordinator: GoveeCoordinator,
        device: GoveeDevice,
        options: list[dict[str, Any]],
    ) -> None:
        """Initialize the snapshot select entity."""
        super().__init__(coordinator, device)

        self._option_map: dict[str, Any] = {}
        option_names: list[str] = []
        for opt in options:
            name = opt.get("name", "")
            value = opt.get("value")
            if name and value is not None:
                self._option_map[name] = value
                option_names.append(name)

        self._attr_options = option_names
        self._attr_unique_id = f"{device.device_id}{SUFFIX_SNAPSHOT_SELECT}"

    @property
    def current_option(self) -> str | None:
        """Return the active snapshot name from state, if known."""
        state = self.coordinator.get_state(self._device_id)
        if state and state.active_snapshot is not None:
            for name, value in self._option_map.items():
                if _snapshot_id(value) == state.active_snapshot:
                    return name
        return None

    async def async_select_option(self, option: str) -> None:
        """Recall the selected snapshot."""
        if option not in self._option_map:
            raise self._unknown_option(option)

        value = self._option_map[option]
        await self._async_send_command(SnapshotCommand(snapshot_value=value))
        state = self.coordinator.get_state(self._device_id)
        if state is not None:
            state.active_snapshot = _snapshot_id(value)
        self.async_write_ha_state()
        _LOGGER.debug("Recalled snapshot '%s' on %s", option, self._device.name)


class GoveeMusicModeSelectEntity(_GoveeSelectBase):
    """Govee music mode select entity.

    Provides a dropdown to select music reactive mode on devices with
    STRUCT-based music mode capability. This sends the mode via REST API
    with a structured payload containing musicMode and sensitivity.

    Music mode options vary by device but typically include:
    - Rhythm (1)
    - Spectrum (2)
    - Rolling (3)
    - Separation (4)
    - Hopping (5)
    - PianoKeys (6)
    - Fountain (7)
    - DayAndNight (8)
    - Sprouting (9)
    - Shiny (10)
    - Energic (11)
    """

    _attr_translation_key = "govee_music_mode_select"

    def __init__(
        self,
        coordinator: GoveeCoordinator,
        device: GoveeDevice,
        options: list[dict[str, Any]],
    ) -> None:
        """Initialize the music mode select entity.

        Args:
            coordinator: Govee data coordinator.
            device: Device this select belongs to.
            options: List of music mode options from capability parameters.
        """
        super().__init__(coordinator, device)

        # Build option mapping: display name -> value
        self._option_map: dict[str, int] = {}
        option_names: list[str] = []

        for opt in options:
            name = opt.get("name", "")
            value = opt.get("value")
            if name and value is not None:
                self._option_map[name] = value
                option_names.append(name)

        self._attr_options = option_names

        # Unique ID
        self._attr_unique_id = f"{device.device_id}{SUFFIX_MUSIC_MODE_SELECT}"

    @property
    def current_option(self) -> str | None:
        """Return current selected option from state."""
        state = self.coordinator.get_state(self._device_id)
        if (
            self._device.sku == "H6104"
            and self.coordinator.h6104_ble_enabled
            and (state is None or state.music_mode_enabled is not True)
        ):
            return None
        if state and state.music_mode_name is not None:
            # Check if the name is in our options
            if state.music_mode_name in self._option_map:
                return state.music_mode_name
        if self._device.sku == "H6104" and self.coordinator.h6104_ble_enabled:
            return None
        # Return first option as default if available
        return self._attr_options[0] if self._attr_options else None

    async def async_select_option(self, option: str) -> None:
        """Handle music mode selection."""
        value = self._option_map.get(option)
        if value is None:
            raise self._unknown_option(option)

        # Get current sensitivity from state, default to 50
        state = self.coordinator.get_state(self._device_id)
        sensitivity = 50
        if state and state.music_sensitivity is not None:
            sensitivity = state.music_sensitivity

        await self._async_send_command(
            MusicModeCommand(
                music_mode=value,
                sensitivity=sensitivity,
                auto_color=1,  # Use automatic colors
            )
        )
        self.async_write_ha_state()
        _LOGGER.debug(
            "Set music mode '%s' (value=%d, sensitivity=%d) on %s",
            option,
            value,
            sensitivity,
            self._device.name,
        )


class GoveeFanSpeedSelectEntity(_GoveeSelectBase):
    """Govee heater fan speed select entity.

    Provides a dropdown to select fan speed mode on heater devices
    (typically Low, Medium, High).
    """

    _attr_translation_key = "govee_fan_speed_select"

    def __init__(
        self,
        coordinator: GoveeCoordinator,
        device: GoveeDevice,
        options: list[dict[str, Any]],
    ) -> None:
        """Initialize the fan speed select entity.

        Args:
            coordinator: Govee data coordinator.
            device: Device this select belongs to.
            options: List of fan speed options from capability parameters.
        """
        super().__init__(coordinator, device)

        # Build option mapping: display name -> (work_mode, mode_value)
        self._option_map: dict[str, tuple[int, int]] = {}
        option_names: list[str] = []

        for opt in options:
            name = opt.get("name", "")
            work_mode = opt.get("work_mode")
            mode_value = opt.get("mode_value")
            if name and work_mode is not None and mode_value is not None:
                self._option_map[name] = (work_mode, mode_value)
                option_names.append(name)

        self._attr_options = option_names

        # Unique ID
        self._attr_unique_id = f"{device.device_id}{SUFFIX_HEATER_FAN_SPEED}"

    @property
    def current_option(self) -> str | None:
        """Return current selected option from state."""
        state = self.coordinator.get_state(self._device_id)
        if state and state.work_mode is not None:
            # Try matching both work_mode and mode_value
            if state.mode_value is not None:
                for name, (wm, mv) in self._option_map.items():
                    if wm == state.work_mode and mv == state.mode_value:
                        return name
            # Fallback: match on work_mode only
            for name, (wm, _mv) in self._option_map.items():
                if wm == state.work_mode:
                    return name
        # Unknown speed: show unknown rather than a made-up first option.
        return None

    async def async_select_option(self, option: str) -> None:
        """Handle fan speed selection."""
        values = self._option_map.get(option)
        if values is None:
            raise self._unknown_option(option)

        work_mode, mode_value = values
        await self._async_send_command(WorkModeCommand(work_mode=work_mode, mode_value=mode_value))
        self.async_write_ha_state()
        _LOGGER.debug(
            "Set fan speed '%s' (work_mode=%d, mode_value=%d) on %s",
            option,
            work_mode,
            mode_value,
            self._device.name,
        )


class GoveePurifierModeSelectEntity(_GoveeSelectBase):
    """Govee air purifier mode select entity.

    Provides a dropdown to select purifier mode on air purifier devices
    (typically Sleep, Low, High, Custom).
    """

    _attr_translation_key = "govee_purifier_mode_select"

    def __init__(
        self,
        coordinator: GoveeCoordinator,
        device: GoveeDevice,
        options: list[dict[str, Any]],
    ) -> None:
        """Initialize the purifier mode select entity.

        Args:
            coordinator: Govee data coordinator.
            device: Device this select belongs to.
            options: List of purifier mode options from capability parameters.
        """
        super().__init__(coordinator, device)

        # Build option mapping: display name -> value
        self._option_map: dict[str, int] = {}
        option_names: list[str] = []

        for opt in options:
            name = opt.get("name", "")
            value = opt.get("value")
            if name and value is not None:
                self._option_map[name] = value
                option_names.append(name)

        self._attr_options = option_names

        # H7124/H7129/H7126-style purifiers have no purifierMode capability;
        # their options come from the workMode capability's gearMode
        # sub-options and must be sent through WorkModeCommand (#221).
        self._gear_work_mode = device.purifier_gear_work_mode

        # Unique ID
        self._attr_unique_id = f"{device.device_id}{SUFFIX_PURIFIER_MODE_SELECT}"

    @property
    def current_option(self) -> str | None:
        """Return current selected option from state."""
        state = self.coordinator.get_state(self._device_id)
        if state and self._gear_work_mode is not None:
            if state.work_mode == self._gear_work_mode and state.mode_value is not None:
                for name, value in self._option_map.items():
                    if value == state.mode_value:
                        return name
        elif state and state.purifier_mode is not None:
            # Find option name matching the current value
            for name, value in self._option_map.items():
                if value == state.purifier_mode:
                    return name
        # Unknown, or the unit is in a non-gear mode (e.g. Auto): none of the
        # options is active, so report unknown rather than the first option.
        return None

    async def async_select_option(self, option: str) -> None:
        """Handle purifier mode selection."""
        value = self._option_map.get(option)
        if value is None:
            raise self._unknown_option(option)

        if self._gear_work_mode is not None:
            await self._async_send_command(WorkModeCommand(work_mode=self._gear_work_mode, mode_value=value))
        else:
            await self._async_send_command(ModeCommand(mode_instance=INSTANCE_PURIFIER_MODE, value=value))
        self.async_write_ha_state()
        _LOGGER.debug("Set purifier mode '%s' (value=%d) on %s", option, value, self._device.name)


class GoveePresetSceneSelectEntity(_GoveeSelectBase):
    """Govee aroma diffuser preset scene select entity (H7161, issue #99).

    Provides a dropdown of the diffuser's named light+mist scenes (e.g. Bach,
    Morgen). Scene names are localized, so the entity maps the display name to
    the integer id the control payload requires. Like the HDMI/purifier selects,
    the active scene is not reliably returned by the cloud, so current_option is
    optimistic — it reflects the last selection.
    """

    _attr_translation_key = "govee_preset_scene_select"

    def __init__(
        self,
        coordinator: GoveeCoordinator,
        device: GoveeDevice,
        options: list[dict[str, Any]],
    ) -> None:
        """Initialize the preset scene select entity.

        Args:
            coordinator: Govee data coordinator.
            device: Device this select belongs to.
            options: Preset scene options from the capability parameters.
        """
        super().__init__(coordinator, device)

        # Build option mapping: localized display name -> integer scene id.
        self._option_map: dict[str, int] = {}
        option_names: list[str] = []

        for opt in options:
            name = opt.get("name", "")
            value = opt.get("value")
            if name and value is not None:
                self._option_map[name] = value
                option_names.append(name)

        self._attr_options = option_names

        self._attr_unique_id = f"{device.device_id}{SUFFIX_PRESET_SCENE_SELECT}"

    @property
    def current_option(self) -> str | None:
        """Return current selected scene from state (optimistic)."""
        state = self.coordinator.get_state(self._device_id)
        if state and state.preset_scene is not None:
            for name, value in self._option_map.items():
                if value == state.preset_scene:
                    return name
        # The cloud reports nothing until a scene is picked: show unknown.
        return None

    async def async_select_option(self, option: str) -> None:
        """Handle preset scene selection."""
        value = self._option_map.get(option)
        if value is None:
            raise self._unknown_option(option)

        await self._async_send_command(ModeCommand(mode_instance=INSTANCE_PRESET_SCENE, value=value))
        self.async_write_ha_state()
        _LOGGER.debug("Set preset scene '%s' (value=%d) on %s", option, value, self._device.name)


class GoveeLightModeSelectEntity(_GoveeSelectBase, RestoreEntity):
    """Pick which of a lamp's exclusive parts is lit (H60B0: bottom or ripple).

    The lamp never lights these parts together, so one dropdown is easier
    than juggling the per-part switches. Choosing a mode switches on every
    toggle in it; the device turns the other mode off itself, and the
    coordinator mirrors that in the shared toggle state so the part switches
    follow. Parts in no mode (the H60B0's side light) are left alone.

    Govee returns ``""`` for these toggles on poll, so the current mode comes
    from the shared toggle state when anything has written it, and otherwise
    from the restored last choice.
    """

    _attr_translation_key = "govee_light_mode"

    def __init__(self, coordinator: GoveeCoordinator, device: GoveeDevice) -> None:
        """Initialize the light mode select entity."""
        super().__init__(coordinator, device)
        self._modes = device.light_toggle_modes
        self._attr_options = list(self._modes)
        self._attr_unique_id = f"{device.device_id}{SUFFIX_LIGHT_MODE_SELECT}"
        self._restored_option: str | None = None

    async def async_added_to_hass(self) -> None:
        """Restore the last chosen mode."""
        await super().async_added_to_hass()
        last_state = await self.async_get_last_state()
        if last_state is not None and last_state.state in self._modes:
            self._restored_option = last_state.state

    @property
    def current_option(self) -> str | None:
        """Return the lit mode, or the restored choice when nothing is known."""
        state = self.coordinator.get_state(self._device_id)
        if state is None:
            return self._restored_option
        known = [(mode, state.toggles.get(t)) for mode, toggles in self._modes.items() for t in toggles]
        for mode, value in known:
            if value:
                return mode
        # Every known toggle is off (e.g. ripple switched off): no mode is lit.
        if any(value is not None for _, value in known):
            return None
        return self._restored_option

    async def async_select_option(self, option: str) -> None:
        """Switch on every part of ``option``; the lamp turns the other mode off."""
        toggles = self._modes.get(option)
        if toggles is None:
            raise self._unknown_option(option)
        for toggle in toggles:
            await self._async_send_command(ToggleCommand(toggle_instance=toggle, enabled=True))
        self._restored_option = option
        self.async_write_ha_state()
        _LOGGER.debug("Set light mode '%s' on %s", option, self._device.name)


class GoveeDreamViewSyncModeSelectEntity(_GoveeSelectBase, RestoreEntity):
    """Pick how DreamView syncs with the TV: Part or All, Movie or Game (#241).

    The device never reports which mode it is in, so the select shows the last
    choice (restored across restarts, Part + Game until one is made). While
    DreamView is on, a new choice is sent at once; while it is off, the choice
    is kept for the next time the DreamView switch turns on.
    """

    _attr_translation_key = "govee_dreamview_sync_mode"

    def __init__(self, coordinator: GoveeCoordinator, device: GoveeDevice) -> None:
        """Initialize the DreamView sync mode select entity."""
        super().__init__(coordinator, device)
        self._attr_options = list(DREAMVIEW_SYNC_MODE_FRAMES[device.sku.upper()])
        self._attr_unique_id = f"{device.device_id}{SUFFIX_DREAMVIEW_SYNC_MODE_SELECT}"

    async def async_added_to_hass(self) -> None:
        """Restore the last chosen mode into the coordinator."""
        await super().async_added_to_hass()
        last_state = await self.async_get_last_state()
        if last_state is not None and last_state.state in self._attr_options:
            self.coordinator.set_dreamview_sync_mode(self._device_id, last_state.state)

    @property
    def current_option(self) -> str | None:
        """Return the chosen mode; Part + Game, the switch's frame, until one is chosen."""
        return self.coordinator.dreamview_sync_mode(self._device_id) or "part_game"

    async def async_select_option(self, option: str) -> None:
        """Choose a sync mode, resending DreamView ON when it is on."""
        if option not in self._attr_options:
            raise self._unknown_option(option)
        if not await self.coordinator.async_set_dreamview_sync_mode(self._device_id, option):
            raise self._command_failed()
        self.async_write_ha_state()
        _LOGGER.debug("Set DreamView sync mode '%s' on %s", option, self._device.name)
