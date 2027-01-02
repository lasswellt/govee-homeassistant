"""Per-SKU cache of the Govee app's scene library (see ``models/scene_library.py``).

A light's push names the scene it runs only by its BLE scene code, and the
library turns that code into the scene. The library is fetched in the
background, at most once per SKU a day, so the MQTT callback never waits on
it: a push that arrives before the library has loaded is resolved by a later
push. A failed fetch keeps whatever was cached before and is not retried
until the day is up. ``SceneCacheManager`` saves the libraries on disk with its
scene lists, so after a restart a scene can be named, and sent over LAN, while
Govee's cloud is out of reach.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable, Coroutine, Mapping
from dataclasses import asdict
from typing import Any

from .models.scene_library import LibraryScene

_LOGGER = logging.getLogger(__name__)

# One fetch per SKU a day at most, failed or not.
SCENE_LIBRARY_TTL = 86400.0

SceneLibraryFetch = Callable[[str], Awaitable[Mapping[int, LibraryScene]]]
TaskStarter = Callable[[Coroutine[Any, Any, None], str], object]


class SceneLibraryCache:
    """Scene code to scene, per SKU, refreshed in the background."""

    def __init__(
        self,
        fetch: SceneLibraryFetch,
        create_task: TaskStarter,
        ttl: float = SCENE_LIBRARY_TTL,
    ) -> None:
        """Initialize the cache.

        Args:
            fetch: Fetches one SKU's library (code to scene); may raise.
            create_task: Starts a background task ``(coroutine, name)``.
            ttl: Seconds between two fetches of one SKU.
        """
        self._fetch = fetch
        self._create_task = create_task
        self._ttl = ttl
        self._libraries: dict[str, Mapping[int, LibraryScene]] = {}
        self._attempted: dict[str, float] = {}
        self._inflight: set[str] = set()
        # Called after each library fetched, to save them.
        self.on_update: Callable[[], None] | None = None

    def import_saved(self, data: Any) -> None:
        """Take the libraries saved at the last run; never raises on a bad file.

        A library already fetched wins over its saved copy. A saved one does not
        count as fetched, so the first use still asks the cloud for a newer one.
        """
        try:
            saved = {
                sku: {int(code): LibraryScene(**scene) for code, scene in library.items()}
                for sku, library in (data or {}).items()
            }
        except (AttributeError, TypeError, ValueError) as err:
            _LOGGER.warning("Could not read the saved Govee scene libraries: %s", type(err).__name__)
            return
        self._libraries = {**saved, **self._libraries}

    def export(self) -> dict[str, Any]:
        """The libraries in the shape saved to disk."""
        return {
            sku: {str(code): asdict(scene) for code, scene in library.items()}
            for sku, library in self._libraries.items()
        }

    def get(self, sku: str) -> Mapping[int, LibraryScene] | None:
        """The SKU's library, or None until one has loaded. Starts a fetch when one is due; never raises."""
        key = sku.upper()
        self._fetch_if_due(key)
        return self._libraries.get(key)

    def _fetch_if_due(self, sku: str) -> None:
        """Start a background fetch unless one runs or the last one was under a day ago."""
        if sku in self._inflight:
            return
        last = self._attempted.get(sku)
        now = time.monotonic()
        if last is not None and now - last < self._ttl:
            return
        self._attempted[sku] = now
        self._inflight.add(sku)
        refresh = self._refresh(sku)
        try:
            self._create_task(refresh, f"govee_scene_library_{sku}")
        except Exception as err:  # noqa: BLE001 - nothing may raise into the MQTT callback
            refresh.close()
            self._inflight.discard(sku)
            _LOGGER.debug("Scene library fetch for %s not started: %s", sku, err)

    async def _refresh(self, sku: str) -> None:
        """Fetch one SKU's library; a failure or an empty answer keeps the cached one."""
        try:
            library = await self._fetch(sku)
        except Exception as err:  # noqa: BLE001 - the library only names scenes
            _LOGGER.debug("Scene library for %s not fetched: %s", sku, type(err).__name__)
            return
        finally:
            self._inflight.discard(sku)
        if not library:
            _LOGGER.debug("Scene library for %s was empty; keeping the cached one", sku)
            return
        self._libraries[sku] = library
        if self.on_update is not None:
            self.on_update()
        _LOGGER.debug("Scene library for %s: %d scene codes", sku, len(library))
