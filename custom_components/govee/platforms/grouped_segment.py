"""Grouped segment light entity for RGBIC devices.

Controls all segments of an RGBIC LED strip as a single grouped light entity.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_RGB_COLOR,
    ColorMode,
    LightEntity,
)
from homeassistant.core import callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect, async_dispatcher_send
from homeassistant.helpers.restore_state import RestoreEntity

from ..brightness import ha_to_device_brightness
from ..const import DOMAIN, SUFFIX_GROUPED_SEGMENT
from ..coordinator import GoveeCoordinator
from ..entity import GoveeEntity
from ..models import GoveeDevice, RGBColor, SegmentBrightnessCommand, SegmentColorCommand

_LOGGER = logging.getLogger(__name__)

PARALLEL_UPDATES = 0


def segments_optimistic_signal(device_id: str) -> str:
    """Per-device dispatcher signal carrying the grouped entity's last write.

    SEGMENT_MODE_BOTH runs the grouped entity and the individual segment
    entities side by side, and Govee never reports real per-segment state
    back (both are purely optimistic — see the class docstrings), so nothing
    else keeps them honest with each other. The grouped entity sends
    ``(is_on, brightness, rgb_color)`` on this signal after every write;
    ``GoveeSegmentEntity`` listens and mirrors it, so a `light.turn_off` on
    the group doesn't leave the 12 individual entities still showing "on".
    Mirrors the existing ``f"{DOMAIN}_leak_update"`` dispatcher pattern
    (coordinator.py / sensor.py).

    The H60B0 Side light sends it too, and the grouped entity listens for that.

    Writing an individual segment does NOT update the
    grouped entity, so the group can show a stale colour after a single
    segment is changed on its own. Syncing back would need a loop guard on
    both sides for little gain: the group is a write-mostly convenience, and
    "all segments" is not meaningfully wrong just because one of them moved.
    """
    return f"{DOMAIN}_segments_optimistic_{device_id}"


class GoveeGroupedSegmentEntity(GoveeEntity, LightEntity, RestoreEntity):
    """Govee grouped segment light entity.

    Controls all segments of an RGBIC LED strip as a single grouped light.
    Sends a command to all segments at once for synchronized control.

    API Limitation: Govee API returns empty strings for segment colors.
    We use purely optimistic/local state that persists via RestoreEntity.
    This entity intentionally does NOT subscribe to coordinator updates
    to prevent API responses from overwriting local state.
    """

    _attr_translation_key = "govee_grouped_segment"
    _attr_supported_color_modes = {ColorMode.RGB}
    _attr_color_mode = ColorMode.RGB

    def __init__(
        self,
        coordinator: GoveeCoordinator,
        device: GoveeDevice,
    ) -> None:
        """Initialize the grouped segment entity.

        Args:
            coordinator: Govee data coordinator.
            device: Device with segments to control.
        """
        super().__init__(coordinator, device)
        self._device = device

        # Segment indices for all segments (0 to segment_count-1)
        self._segment_indices = tuple(range(device.segment_count))

        # Unique ID for grouped segments
        self._attr_unique_id = f"{device.device_id}{SUFFIX_GROUPED_SEGMENT}"

        # Name comes from the ``govee_grouped_segment`` translation.

        # Optimistic state (API doesn't return per-segment state)
        self._is_on = True
        self._brightness = 255
        self._rgb_color: tuple[int, int, int] = (255, 255, 255)

        # See GoveeSegmentEntity: brightness is only claimed when it can be sent.
        self._brightness_supported = device.supports_segment_brightness
        self._brightness_range = device.segment_brightness_range

    @property
    def is_on(self) -> bool:
        """Return True if segments are on."""
        return self._is_on

    @property
    def brightness(self) -> int | None:
        """Return brightness (0-255), or None when the device cannot set it per segment."""
        return self._brightness if self._brightness_supported else None

    @property
    def rgb_color(self) -> tuple[int, int, int]:
        """Return RGB color."""
        return self._rgb_color

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn the segments on with optional parameters.

        The optimistic values are only stored once the write is accepted (see
        the same method in segment.py).
        """
        send_brightness = self._brightness_supported and ATTR_BRIGHTNESS in kwargs
        brightness = kwargs[ATTR_BRIGHTNESS] if send_brightness else self._brightness
        rgb_color = tuple(kwargs.get(ATTR_RGB_COLOR, self._rgb_color))

        r, g, b = rgb_color
        color = RGBColor(r=r, g=g, b=b)
        indices = self._segment_indices

        # See GoveeSegmentEntity.async_turn_on for when the colour is resent.
        if ATTR_RGB_COLOR in kwargs or not send_brightness or not self._is_on:
            await self._async_send_command(SegmentColorCommand(segment_indices=indices, color=color))
            self._rgb_color = (r, g, b)
            self._is_on = True
        if send_brightness:
            device_brightness = ha_to_device_brightness(self._brightness_range, brightness)
            await self._async_send_command(
                SegmentBrightnessCommand(segment_indices=indices, brightness=device_brightness)
            )
            self._brightness = brightness

        self.async_write_ha_state()
        async_dispatcher_send(
            self.hass,
            segments_optimistic_signal(self._device_id),
            self._is_on,
            self._brightness,
            self._rgb_color,
        )

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the segments off (set to black).

        Skips the API call if a power-off is already in flight or the device
        is already off — prevents race conditions in area-targeted turn_off
        that cause firmware glitches on RGBIC devices (issue #16).
        """
        # Yield to the event loop so that a concurrent PowerCommand (from the
        # main light entity in an area-targeted turn_off) gets a chance to set
        # the _pending_power_off flag before we check it.
        await asyncio.sleep(0)

        device_state = self.coordinator.get_state(self._device_id)
        device_already_off = device_state is not None and not device_state.power_state
        power_off_pending = self.coordinator.is_power_off_pending(self._device_id)

        if not device_already_off and not power_off_pending:
            await self._async_send_command(
                SegmentColorCommand(
                    segment_indices=self._segment_indices,
                    color=RGBColor(r=0, g=0, b=0),
                )
            )
        else:
            _LOGGER.debug(
                "Skipping grouped segments turn_off for %s (power_off_pending=%s, device_already_off=%s)",
                self._device_id,
                power_off_pending,
                device_already_off,
            )

        self._is_on = False

        # Record black even when the write was skipped above — see the same
        # block in segment.py for why (issue #131).
        for segment_index in self._segment_indices:
            self.coordinator.record_segment_color(self._device_id, segment_index, (0, 0, 0))
        self.async_write_ha_state()
        async_dispatcher_send(
            self.hass,
            segments_optimistic_signal(self._device_id),
            self._is_on,
            self._brightness,
            self._rgb_color,
        )

    async def async_added_to_hass(self) -> None:
        """Restore previous state."""
        await super().async_added_to_hass()

        last_state = await self.async_get_last_state()
        if last_state:
            self._is_on = last_state.state == "on"

            if last_state.attributes.get("brightness"):
                self._brightness = last_state.attributes["brightness"]

            if last_state.attributes.get("rgb_color"):
                self._rgb_color = tuple(last_state.attributes["rgb_color"])

        # Seed the coordinator's segment tracking from the restored state — see
        # the same block in segment.py for why (issue #131).
        rgb = self._rgb_color if self._is_on else (0, 0, 0)
        for segment_index in self._segment_indices:
            self.coordinator.record_segment_color(self._device_id, segment_index, rgb)

        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                segments_optimistic_signal(self._device_id),
                self._handle_all_segments_update,
            )
        )

    @callback
    def _handle_all_segments_update(
        self,
        is_on: bool,
        brightness: int,
        rgb_color: tuple[int, int, int],
    ) -> None:
        """Mirror a write to every segment made elsewhere (the H60B0 Side light).

        This entity's own writes arrive here too and change nothing.
        """
        self._is_on = is_on
        self._brightness = brightness
        self._rgb_color = rgb_color
        self.async_write_ha_state()
