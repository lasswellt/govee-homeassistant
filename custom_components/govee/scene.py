"""Scene platform for Govee integration.

Provides one scene per Tap-to-Run of the Govee account (#288), on the entry's
hub device. Activating the scene publishes the Tap-to-Run's steps over AWS IoT.
"""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.components.scene import Scene
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import GoveeConfigEntry, GoveeCoordinator, one_clicks_updated_signal
from .models.one_click import OneClick
from .sensor import _hub_device_info

_LOGGER = logging.getLogger(__name__)

PARALLEL_UPDATES = 0


def _unique_id_prefix(entry_id: str) -> str:
    """Prefix shared by the unique ids of an entry's Tap-to-Run scenes."""
    return f"{entry_id}_one_click_"


@callback
def _remove_stale(hass: HomeAssistant, entry_id: str, keep: set[str]) -> None:
    """Remove the entry's Tap-to-Run scene registry entries whose Tap-to-Run id is not in ``keep``."""
    registry = er.async_get(hass)
    prefix = _unique_id_prefix(entry_id)
    for reg_entry in er.async_entries_for_config_entry(registry, entry_id):
        if reg_entry.domain != "scene" or reg_entry.platform != DOMAIN:
            continue
        if reg_entry.unique_id.startswith(prefix) and reg_entry.unique_id[len(prefix) :] not in keep:
            registry.async_remove(reg_entry.entity_id)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: GoveeConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Tap-to-Run scenes from a config entry."""
    coordinator: GoveeCoordinator = entry.runtime_data

    if not coordinator.one_clicks_enabled:
        # The user turned the feature off: drop the scenes it created earlier.
        _remove_stale(hass, entry.entry_id, set())
        return

    entities: dict[str, GoveeOneClickScene] = {}

    @callback
    def _sync() -> None:
        current = coordinator.one_clicks
        _remove_stale(hass, entry.entry_id, set(current))
        new: list[GoveeOneClickScene] = []
        for one_click_id, one_click in current.items():
            existing = entities.get(one_click_id)
            if existing is None or existing.hass is None:
                scene = GoveeOneClickScene(coordinator, entry.entry_id, one_click)
                entities[one_click_id] = scene
                new.append(scene)
            else:
                existing.rename(one_click)
        for one_click_id in [i for i in entities if i not in current]:
            del entities[one_click_id]
        if new:
            async_add_entities(new)

    # An empty list at setup may only mean no fetch has finished, so stale
    # entries are cleaned up from the first non-empty list or a change signal.
    if coordinator.one_clicks:
        _sync()
    entry.async_on_unload(async_dispatcher_connect(hass, one_clicks_updated_signal(entry.entry_id), _sync))
    _LOGGER.debug("Set up %d Tap-to-Run scenes", len(entities))


class GoveeOneClickScene(CoordinatorEntity[GoveeCoordinator], Scene):
    """A Govee Tap-to-Run exposed as a Home Assistant scene."""

    _attr_has_entity_name = True
    _attr_translation_key = "one_click"

    def __init__(self, coordinator: GoveeCoordinator, entry_id: str, one_click: OneClick) -> None:
        """Initialize the scene.

        Args:
            coordinator: The integration coordinator.
            entry_id: Config entry id the hub device belongs to.
            one_click: The Tap-to-Run this scene runs.
        """
        super().__init__(coordinator)
        self._one_click_id = one_click.id
        self._attr_unique_id = f"{_unique_id_prefix(entry_id)}{one_click.id}"
        self._attr_translation_placeholders = {"name": one_click.name}
        self._attr_device_info = _hub_device_info(entry_id)

    @property
    def available(self) -> bool:
        """Tap-to-Runs are published over AWS IoT, so they need the MQTT link."""
        return self.coordinator.mqtt_connected

    @callback
    def rename(self, one_click: OneClick) -> None:
        """Adopt a changed Tap-to-Run name and write the new state."""
        if self._attr_translation_placeholders.get("name") == one_click.name:
            return
        self._attr_translation_placeholders = {"name": one_click.name}
        # Entity.name is a cached_property that setting the placeholders does not reset.
        self.__dict__.pop("name", None)
        self.async_write_ha_state()

    async def async_activate(self, **kwargs: Any) -> None:
        """Publish the Tap-to-Run's steps.

        Raises:
            HomeAssistantError: Govee/MQTT did not accept a step.
        """
        if not await self.coordinator.async_activate_one_click(self._one_click_id):
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="one_click_failed",
                translation_placeholders={"name": self._attr_translation_placeholders["name"]},
            )
