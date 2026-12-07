"""Scene cache manager for Govee integration.

Manages scene and DIY scene caches with TTL, extracted from the coordinator
to reduce its responsibility surface.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Coroutine, Iterable
from typing import Any

from .api.client import GoveeApiClient
from .api.exceptions import GoveeApiError
from .const import DOMAIN
from .models.device import GoveeDevice

_LOGGER = logging.getLogger(__name__)

# Scene cache time-to-live (24 hours)
SCENE_CACHE_TTL = 86400


def scenes_refreshed_signal(device_id: str) -> str:
    """Per-device dispatcher signal sent after a forced scene refresh.

    Carries ``(scenes, diy_scenes)``. The scene / DIY scene selects and the
    light's effect list build their options once at setup, so without this a
    "Refresh scenes" press or ``govee.refresh_scenes`` call would only update
    the cache, never what the user sees.
    """
    return f"{DOMAIN}_scenes_refreshed_{device_id}"


def _coerce_codes(values: Iterable[Any]) -> set[int]:
    """Return the integer codes in ``values``, coercing numeric strings and skipping the rest."""
    codes: set[int] = set()
    for value in values:
        if isinstance(value, bool):
            continue
        try:
            codes.add(int(value))
        except (TypeError, ValueError):
            continue
    return codes


def _forget_when_done(
    inflight: dict[str, asyncio.Task[list[dict[str, Any]]]],
    device_id: str,
    task: asyncio.Task[list[dict[str, Any]]],
) -> None:
    """Drop ``task`` from ``inflight`` once it finishes, whoever was awaiting it.

    Popping in the creating caller's ``finally`` missed the case the shield
    exists for: a cancelled first caller leaves before the fetch is done, and
    the finished task then stayed in the map, so every later request (refresh
    included) joined it and got its stale result.
    """

    def _forget(done: asyncio.Task[list[dict[str, Any]]]) -> None:
        if inflight.get(device_id) is done:
            del inflight[device_id]

    task.add_done_callback(_forget)


DiyProbe = Callable[[str, GoveeDevice], Awaitable[list[int] | None]]


class SceneCacheManager:
    """Manages scene and DIY scene caches with TTL.

    Provides lazy-loading scene data from the Govee API with a 24-hour
    cache to avoid rate limit pressure. Concurrent requests for the same
    device are deduplicated so only one API call is made. Stale entries
    for removed devices are cleaned up when requested.
    """

    def __init__(
        self,
        api_client: GoveeApiClient,
        cache_ttl: int = SCENE_CACHE_TTL,
        diy_probe: DiyProbe | None = None,
        schedule: Callable[[Coroutine[Any, Any, None]], object] | None = None,
    ) -> None:
        """Initialize the scene cache manager.

        Args:
            api_client: Govee REST API client.
            cache_ttl: Cache time-to-live in seconds (default 24 hours).
            diy_probe: Optional account DIY list lookup ``(device_id, device)``. It
                returns the account's DIY codes, or None when the probe is not
                possible right now (no account login, unknown goods type), in
                which case nothing is recorded and a later fetch may try again.
            schedule: Runs the probe coroutine as a tracked background task.
        """
        self._api_client = api_client
        self._cache_ttl = cache_ttl

        # Scene cache {device_id: (timestamp, [scenes])}
        self._scene_cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}

        # DIY scene cache {device_id: (timestamp, [scenes])}
        self._diy_scene_cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}

        # Last DIY fetch outcome per device: {"count": n} or {"error": "<ExceptionClassName>"}
        self._diy_fetch_results: dict[str, dict[str, Any]] = {}

        # Account (groups-diys) probe outcome per device, kept apart from the
        # Developer result so a Developer refetch does not erase it.
        self._diy_probe_results: dict[str, dict[str, Any]] = {}
        # Devices probed during this integration load (probe at most once each).
        self._diy_probed: set[str] = set()
        self._diy_probe = diy_probe
        self._schedule = schedule

        # In-flight request deduplication
        self._scene_inflight: dict[str, asyncio.Task[list[dict[str, Any]]]] = {}
        self._diy_scene_inflight: dict[str, asyncio.Task[list[dict[str, Any]]]] = {}

    @property
    def scene_cache_count(self) -> int:
        """Return number of devices with cached scenes."""
        return len(self._scene_cache)

    @property
    def diy_scene_cache_count(self) -> int:
        """Return number of devices with cached DIY scenes."""
        return len(self._diy_scene_cache)

    def cached_scenes(self, device_id: str) -> list[dict[str, Any]]:
        """Return the scenes cached for a device, whatever their age, without fetching."""
        entry = self._scene_cache.get(device_id)
        return entry[1] if entry else []

    def diy_fetch_result(self, device_id: str) -> dict[str, Any] | None:
        """Return the last DIY scene fetch outcome for a device, or None if never fetched.

        Args:
            device_id: Device identifier.

        Returns:
            ``{"count": n}`` after a successful fetch or ``{"error": "<ExceptionClassName>"}``,
            plus ``account_count`` and ``overlap_with_developer`` (or ``account_error``)
            once the account probe has run.
        """
        result = self._diy_fetch_results.get(device_id)
        if result is None:
            return None
        return {**result, **self._diy_probe_results.get(device_id, {})}

    def cleanup_stale(self, active_device_ids: set[str]) -> None:
        """Remove cache entries for devices no longer discovered.

        Args:
            active_device_ids: Set of currently active device IDs.
        """
        stale_ids = set(self._scene_cache) - active_device_ids
        stale_ids |= set(self._diy_scene_cache) - active_device_ids
        stale_ids |= set(self._diy_fetch_results) - active_device_ids
        stale_ids |= set(self._diy_probe_results) - active_device_ids
        for stale_id in stale_ids:
            self._scene_cache.pop(stale_id, None)
            self._diy_scene_cache.pop(stale_id, None)
            self._diy_fetch_results.pop(stale_id, None)
            self._diy_probe_results.pop(stale_id, None)
        if stale_ids:
            _LOGGER.debug("Cleaned scene cache for %d removed devices", len(stale_ids))

    async def async_get_scenes(
        self,
        device_id: str,
        device: GoveeDevice | None,
        refresh: bool = False,
    ) -> list[dict[str, Any]]:
        """Get available scenes for a device.

        Concurrent requests for the same device are deduplicated so only
        one API call is made; additional callers share the result.

        Args:
            device_id: Device identifier.
            device: Device instance (needed for sku on cache miss).
            refresh: Force refresh from API.

        Returns:
            List of scene definitions.
        """
        if not refresh and device_id in self._scene_cache:
            cached_ts, cached_scenes = self._scene_cache[device_id]
            cache_age = time.monotonic() - cached_ts
            if cache_age < self._cache_ttl:
                _LOGGER.debug(
                    "Returning %d cached scenes for %s (age: %ds)",
                    len(cached_scenes),
                    device_id,
                    int(cache_age),
                )
                return cached_scenes
            _LOGGER.debug(
                "Scene cache expired for %s (age: %ds), refreshing",
                device_id,
                int(cache_age),
            )

        if not device:
            _LOGGER.warning("Device %s not found for scene fetch", device_id)
            return []

        # Deduplicate concurrent requests for the same device
        # Shielded so a cancelled caller (an entity being removed mid-add)
        # does not cancel the fetch every other waiter shares.
        if device_id in self._scene_inflight:
            _LOGGER.debug("Joining in-flight scene request for %s", device.name)
            return await asyncio.shield(self._scene_inflight[device_id])

        task = asyncio.ensure_future(self._fetch_and_cache_scenes(device_id, device))
        self._scene_inflight[device_id] = task
        _forget_when_done(self._scene_inflight, device_id, task)
        return await asyncio.shield(task)

    async def _fetch_and_cache_scenes(self, device_id: str, device: GoveeDevice) -> list[dict[str, Any]]:
        """Fetch scenes from API and update cache.

        Args:
            device_id: Device identifier.
            device: Device instance.

        Returns:
            List of scene definitions.
        """
        _LOGGER.debug(
            "Fetching scenes from API for %s (sku=%s)",
            device.name,
            device.sku,
        )

        try:
            scenes = await self._api_client.get_dynamic_scenes(device_id, device.sku)
            self._scene_cache[device_id] = (time.monotonic(), scenes)
            _LOGGER.debug(
                "Fetched and cached %d scenes for %s",
                len(scenes),
                device.name,
            )
            return scenes
        except (GoveeApiError, TimeoutError) as err:
            # TimeoutError (a raw aiohttp read timeout, not wrapped in
            # GoveeApiError) must be caught here too: scenes are fetched from
            # light/select ``async_added_to_hass``, so an uncaught timeout there
            # aborts adding the entity entirely (issue #146). Scenes are optional
            # effect support — degrade to cached/empty and let the entity load.
            _LOGGER.error(
                "%s fetching scenes for %s: %s",
                type(err).__name__,
                device.name,
                err,
            )
            # Return cached scenes if available, otherwise empty list
            cached_entry = self._scene_cache.get(device_id)
            cached = cached_entry[1] if cached_entry else []
            _LOGGER.debug("Returning %d cached scenes after error", len(cached))
            return cached

    async def async_get_diy_scenes(
        self,
        device_id: str,
        device: GoveeDevice | None,
        refresh: bool = False,
    ) -> list[dict[str, Any]]:
        """Get available DIY scenes for a device.

        Concurrent requests for the same device are deduplicated so only
        one API call is made; additional callers share the result.

        Args:
            device_id: Device identifier.
            device: Device instance (needed for sku on cache miss).
            refresh: Force refresh from API.

        Returns:
            List of DIY scene definitions.
        """
        if not refresh and device_id in self._diy_scene_cache:
            cached_ts, cached_scenes = self._diy_scene_cache[device_id]
            cache_age = time.monotonic() - cached_ts
            if cache_age < self._cache_ttl:
                _LOGGER.debug(
                    "Returning %d cached DIY scenes for %s (age: %ds)",
                    len(cached_scenes),
                    device_id,
                    int(cache_age),
                )
                return cached_scenes
            _LOGGER.debug(
                "DIY scene cache expired for %s (age: %ds), refreshing",
                device_id,
                int(cache_age),
            )

        if not device:
            _LOGGER.warning("Device %s not found for DIY scene fetch", device_id)
            return []

        # Deduplicate concurrent requests for the same device
        # Shielded for the same reason as the scene fetch above.
        if device_id in self._diy_scene_inflight:
            _LOGGER.debug("Joining in-flight DIY scene request for %s", device.name)
            return await asyncio.shield(self._diy_scene_inflight[device_id])

        task = asyncio.ensure_future(self._fetch_and_cache_diy_scenes(device_id, device))
        self._diy_scene_inflight[device_id] = task
        _forget_when_done(self._diy_scene_inflight, device_id, task)
        return await asyncio.shield(task)

    async def _fetch_and_cache_diy_scenes(self, device_id: str, device: GoveeDevice) -> list[dict[str, Any]]:
        """Fetch DIY scenes from API and update cache.

        Args:
            device_id: Device identifier.
            device: Device instance.

        Returns:
            List of DIY scene definitions.
        """
        _LOGGER.debug(
            "Fetching DIY scenes from API for %s (sku=%s)",
            device.name,
            device.sku,
        )

        try:
            scenes = await self._api_client.get_diy_scenes(device_id, device.sku)
            self._diy_scene_cache[device_id] = (time.monotonic(), scenes)
            self._diy_fetch_results[device_id] = {"count": len(scenes)}
            _LOGGER.debug(
                "Fetched and cached %d DIY scenes for %s",
                len(scenes),
                device.name,
            )
            self._maybe_schedule_diy_probe(device_id, device, scenes)
            return scenes
        except (GoveeApiError, TimeoutError) as err:
            # See _fetch_and_cache_scenes: a raw read TimeoutError here would
            # otherwise abort adding the entity (issue #146).
            self._diy_fetch_results[device_id] = {"error": type(err).__name__}
            _LOGGER.error(
                "%s fetching DIY scenes for %s: %s",
                type(err).__name__,
                device.name,
                err,
            )
            # Return cached scenes if available, otherwise empty list
            cached_entry = self._diy_scene_cache.get(device_id)
            cached = cached_entry[1] if cached_entry else []
            _LOGGER.debug("Returning %d cached DIY scenes after error", len(cached))
            return cached

    def _maybe_schedule_diy_probe(self, device_id: str, device: GoveeDevice, scenes: list[dict[str, Any]]) -> None:
        """Schedule the account DIY probe once per device per load, never awaiting it."""
        if (
            self._diy_probe is None
            or self._schedule is None
            or device_id in self._diy_probed
            or device.is_group
            or not device.supports_diy_scenes
        ):
            return
        self._diy_probed.add(device_id)
        developer_codes = _coerce_codes(scene.get("value") for scene in scenes)
        self._schedule(self._run_diy_probe(device_id, device, developer_codes))

    async def _run_diy_probe(self, device_id: str, device: GoveeDevice, developer_codes: set[int]) -> None:
        """Record how the account's DIY codes relate to the Developer DIY options; never raises."""
        probe = self._diy_probe
        if probe is None:
            return
        try:
            codes = await probe(device_id, device)
        except Exception as err:  # noqa: BLE001 - diagnostics only, must not escape the task
            self._diy_probe_results[device_id] = {"account_error": type(err).__name__}
            _LOGGER.debug("Account DIY probe for %s failed: %s", device.name, type(err).__name__)
            return
        if codes is None:
            # Not possible right now (no login or goods type): allow a later try.
            self._diy_probed.discard(device_id)
            return
        account_codes = _coerce_codes(codes)
        self._diy_probe_results[device_id] = {
            "account_count": len(codes),
            "overlap_with_developer": len(account_codes & developer_codes),
        }
        _LOGGER.debug("Account DIY probe for %s: %d codes", device.name, len(codes))
