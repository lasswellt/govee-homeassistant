"""Scene cache manager for Govee integration.

Manages scene and DIY scene caches with TTL, extracted from the coordinator
to reduce its responsibility surface.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import Counter
from collections.abc import Awaitable, Callable, Coroutine, Iterable
from typing import Any

from homeassistant.helpers.storage import Store

from .api.client import GoveeApiClient
from .api.exceptions import GoveeApiError
from .const import DOMAIN
from .models.account_diy import AccountDiy
from .models.device import GoveeDevice
from .scene_library_cache import SceneLibraryCache

_LOGGER = logging.getLogger(__name__)

# Scene cache time-to-live (24 hours)
SCENE_CACHE_TTL = 86400

# Delay before the scene lists are written to disk after a fetch (seconds)
SCENE_STORE_SAVE_DELAY = 15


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
        library: SceneLibraryCache | None = None,
    ) -> None:
        """Initialize the scene cache manager.

        Args:
            api_client: Govee REST API client.
            cache_ttl: Cache time-to-live in seconds (default 24 hours).
            diy_probe: Optional account DIY list lookup ``(device_id, device)``. It
                returns the account's DIY scenes, or None when it cannot be
                asked right now (no account login, unknown goods type). The
                DIYs the Developer list misses are added to it (#314, #298).
            library: The app's scene libraries, saved on disk with the lists.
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

        # Scene lists saved on disk, so a restart or reload does not have to
        # wait on the Govee cloud for every device again (issue #330).
        self._store: Store[dict[str, Any]] | None = None
        self._library = library
        if library is not None:
            library.on_update = self._schedule_save
        # Set once the startup prefetch is over: from then on a caller never
        # waits on a fetch still in flight, it gets what is cached.
        self._startup_done = False
        # Prefetch jobs still running after the deadline; cancelled on unload.
        self._prefetch_jobs: set[asyncio.Future[list[dict[str, Any]]]] = set()

        # In-flight request deduplication
        self._scene_inflight: dict[str, asyncio.Task[list[dict[str, Any]]]] = {}
        self._diy_scene_inflight: dict[str, asyncio.Task[list[dict[str, Any]]]] = {}

    def attach_store(self, store: Store[dict[str, Any]]) -> None:
        """Keep the scene lists in ``store`` between restarts."""
        self._store = store

    async def async_load_persisted(self) -> int:
        """Fill the caches from the store. Returns the number of lists loaded.

        Saved lists are loaded as already expired: the prefetch still asks the
        cloud, so a restart or reload picks up scenes added in the Govee app.
        The saved copy is only served while that fetch is late or failing.
        """
        if self._store is None:
            return 0
        try:
            data = await self._store.async_load()
        except Exception as err:  # noqa: BLE001 - a bad file must never block setup
            _LOGGER.warning("Could not read the saved Govee scene lists: %s", err)
            return 0
        if not isinstance(data, dict):
            return 0
        if self._library is not None:
            self._library.import_saved(data.get("library"))
        expired = time.monotonic() - self._cache_ttl
        loaded = 0
        for key, cache in (("scenes", self._scene_cache), ("diy", self._diy_scene_cache)):
            for device_id, scenes in (data.get(key) or {}).items():
                if isinstance(scenes, list) and device_id not in cache:
                    cache[device_id] = (expired, scenes)
                    loaded += 1
        _LOGGER.debug("Loaded %d saved scene lists", loaded)
        return loaded

    def _data_to_save(self) -> dict[str, Any]:
        """Return the scene lists in the shape saved to disk."""
        data: dict[str, Any] = {
            "scenes": {k: v[1] for k, v in self._scene_cache.items()},
            "diy": {k: v[1] for k, v in self._diy_scene_cache.items()},
        }
        if self._library is not None:
            data["library"] = self._library.export()
        return data

    def _schedule_save(self) -> None:
        """Write the scene lists to disk shortly; saving never breaks a fetch."""
        if self._store is None:
            return
        try:
            self._store.async_delay_save(self._data_to_save, SCENE_STORE_SAVE_DELAY)
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("Scene lists not saved: %s", err)

    async def async_prefetch(
        self,
        devices: Iterable[GoveeDevice],
        enable_scenes: bool,
        enable_diy_scenes: bool,
        timeout: float,
        create_task: (
            Callable[[Coroutine[Any, Any, list[dict[str, Any]]], str], asyncio.Future[list[dict[str, Any]]]] | None
        ) = None,
    ) -> int:
        """Fetch every device's scene lists at once, waiting at most ``timeout``.

        Called before the platforms start, so the light and select setup find
        the lists in the cache instead of asking the cloud one device after the
        other (issue #330). Fetches still running at the deadline keep going in
        the background; until they finish, callers get the cached list (the
        saved one, if any) instead of waiting.

        ``create_task(coro, name)`` starts each job (the coordinator passes the
        config entry's background task factory, so the jobs end with the
        entry); ``async_cancel_pending`` stops whatever is left.

        Returns:
            Number of fetches not finished by the deadline.
        """

        def start(coro: Coroutine[Any, Any, list[dict[str, Any]]], name: str) -> asyncio.Future[list[dict[str, Any]]]:
            job = create_task(coro, name) if create_task is not None else asyncio.ensure_future(coro)
            self._prefetch_jobs.add(job)
            job.add_done_callback(self._prefetch_jobs.discard)
            return job

        jobs: list[asyncio.Future[list[dict[str, Any]]]] = []
        for device in devices:
            if device.is_group:
                continue
            if enable_scenes and device.supports_scenes:
                jobs.append(start(self.async_get_scenes(device.device_id, device), "govee_scene_prefetch"))
            if enable_diy_scenes and device.supports_diy_scenes:
                jobs.append(start(self.async_get_diy_scenes(device.device_id, device), "govee_diy_scene_prefetch"))
        pending: set[asyncio.Future[list[dict[str, Any]]]] = set()
        if jobs:
            _done, pending = await asyncio.wait(jobs, timeout=timeout)
        self._startup_done = True
        if pending:
            _LOGGER.warning(
                "Govee cloud did not return %d scene lists within %ss; using saved lists for those",
                len(pending),
                timeout,
            )
        return len(pending)

    async def async_cancel_pending(self) -> None:
        """Cancel prefetch jobs and scene fetches still in flight (entry unload).

        A fetch hung on the Govee cloud must not keep running against a
        coordinator that has been torn down.
        """
        tasks: list[asyncio.Future[Any]] = [
            *self._prefetch_jobs,
            *self._scene_inflight.values(),
            *self._diy_scene_inflight.values(),
        ]
        tasks = [task for task in tasks if not task.done()]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._prefetch_jobs.clear()
        self._scene_inflight.clear()
        self._diy_scene_inflight.clear()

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
            if self._startup_done and not refresh:
                # Do not hold a caller on a slow cloud after startup (#330).
                cached_entry = self._scene_cache.get(device_id)
                return cached_entry[1] if cached_entry else []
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
            self._schedule_save()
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
            if self._startup_done and not refresh:
                cached_entry = self._diy_scene_cache.get(device_id)
                return cached_entry[1] if cached_entry else []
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
        self._schedule_save()
        _LOGGER.debug("Fetched and cached %d DIY scenes for %s", len(scenes), device.name)
        return scenes

    def cached_scenes(self, device_id: str) -> list[dict[str, Any]]:
        """The device's last fetched scene catalog, however old; empty when never fetched. No I/O."""
        entry = self._scene_cache.get(device_id)
        return entry[1] if entry else []

    def knows_diy(self, device_id: str, diy_id: str) -> bool:
        """Whether ``diy_id`` (as ``active_diy_scene`` holds it) is in the device's cached DIY list. No I/O."""
        entry = self._diy_scene_cache.get(device_id)
        return entry is not None and any(str(scene.get("value")) == diy_id for scene in entry[1])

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
