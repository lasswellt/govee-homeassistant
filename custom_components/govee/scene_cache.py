"""Scene cache manager for Govee integration.

Manages scene and DIY scene caches with TTL, extracted from the coordinator
to reduce its responsibility surface.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import Counter
from collections.abc import Awaitable, Callable, Iterable
from typing import Any

from .api.client import GoveeApiClient
from .api.exceptions import GoveeApiError
from .const import DOMAIN
from .models.account_diy import AccountDiy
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


def _name_key(name: Any) -> str:
    """A DIY name as compared between the two lists."""
    return str(name or "").strip().casefold()


def _missing_from_developer(diys: list[AccountDiy], developer: list[dict[str, Any]]) -> dict[int, AccountDiy]:
    """The account DIYs the Developer list does not have, by code.

    Govee numbers the same DIY differently in its two lists, so codes alone
    would list every shared DIY twice. Whatever the codes do not match is
    matched by name, one for one: a second DIY with the same name (the app
    calls each unnamed one "New effect") is still added.
    """
    codes = _coerce_codes(scene.get("value") for scene in developer)
    account_codes = {diy.code for diy in diys}
    names = Counter(
        _name_key(scene.get("name")) for scene in developer if not _coerce_codes([scene.get("value")]) & account_codes
    )
    missing: dict[int, AccountDiy] = {}
    for diy in diys:
        if diy.code in codes:
            continue
        key = _name_key(diy.name)
        if names[key] > 0:
            names[key] -= 1
            continue
        missing[diy.code] = diy
    return missing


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


DiyProbe = Callable[[str, GoveeDevice], Awaitable[list[AccountDiy] | None]]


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
    ) -> None:
        """Initialize the scene cache manager.

        Args:
            api_client: Govee REST API client.
            cache_ttl: Cache time-to-live in seconds (default 24 hours).
            diy_probe: Optional account DIY list lookup ``(device_id, device)``. It
                returns the account's DIY scenes, or None when it cannot be
                asked right now (no account login, unknown goods type). The
                DIYs the Developer list misses are added to it (#314, #298).
        """
        self._api_client = api_client
        self._cache_ttl = cache_ttl

        # Scene cache {device_id: (timestamp, [scenes])}
        self._scene_cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}

        # DIY scene cache {device_id: (timestamp, [scenes])}
        self._diy_scene_cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}

        # Last DIY fetch outcome per device: {"count": n} or {"error": "<ExceptionClassName>"}
        self._diy_fetch_results: dict[str, dict[str, Any]] = {}

        # Account (groups-diys) outcome per device, kept apart from the
        # Developer result so a failed account read keeps the last one.
        self._diy_probe_results: dict[str, dict[str, Any]] = {}
        # Account DIYs added to each device's list (those the Developer list misses).
        self._account_diys: dict[str, dict[int, AccountDiy]] = {}
        self._diy_probe = diy_probe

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

    def diy_fetch_result(self, device_id: str) -> dict[str, Any] | None:
        """Return the last DIY scene fetch outcome for a device, or None if never fetched.

        Args:
            device_id: Device identifier.

        Returns:
            ``{"count": n}`` after a successful fetch or ``{"error": "<ExceptionClassName>"}``,
            plus ``account_count``, ``overlap_with_developer``, ``account_added`` and
            ``with_effect`` (or ``account_error``) once the account list was read.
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
        stale_ids |= set(self._account_diys) - active_device_ids
        for stale_id in stale_ids:
            self._account_diys.pop(stale_id, None)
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
            developer = await self._api_client.get_diy_scenes(device_id, device.sku)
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

        self._diy_fetch_results[device_id] = {"count": len(developer)}
        scenes = developer + await self._account_scenes(device_id, device, developer)
        self._diy_scene_cache[device_id] = (time.monotonic(), scenes)
        _LOGGER.debug("Fetched and cached %d DIY scenes for %s", len(scenes), device.name)
        return scenes

    def account_diy(self, device_id: str, code: int) -> AccountDiy | None:
        """The account DIY behind an option the Developer list did not have, or None."""
        return self._account_diys.get(device_id, {}).get(code)

    async def _account_scenes(
        self, device_id: str, device: GoveeDevice, developer: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """DIY options for the account's DIYs the Developer list misses (#314, #298); never raises.

        A failed read keeps the account DIYs from the last good one.
        """
        probe = self._diy_probe
        if probe is None or device.is_group or not device.supports_diy_scenes:
            return []
        try:
            diys = await probe(device_id, device)
        except Exception as err:  # noqa: BLE001 - an account read must not fail the Developer list
            self._diy_probe_results[device_id] = {"account_error": type(err).__name__}
            _LOGGER.debug("Account DIY list for %s failed: %s", device.name, type(err).__name__)
            diys = None
        if diys is not None:
            added = _missing_from_developer(diys, developer)
            self._account_diys[device_id] = added
            self._diy_probe_results[device_id] = {
                "account_count": len(diys),
                "overlap_with_developer": len(diys) - len(added),
                "account_added": len(added),
                "with_effect": sum(1 for diy in added.values() if diy.effect),
            }
            _LOGGER.debug("Account DIY list for %s: %d, %d added", device.name, len(diys), len(added))
        return [{"name": diy.name, "value": diy.code} for diy in self._account_diys.get(device_id, {}).values()]
