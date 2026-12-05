"""A slow Govee cloud must not stall setup on the scene lists (issue #330)."""

from __future__ import annotations

import asyncio
import time
from unittest.mock import AsyncMock, MagicMock

from custom_components.govee.scene_cache import SceneCacheManager

from .test_cov_select import _DIY, _POWER, _SCENES, _device

SCENES = [{"name": "Christmas Gift", "value": {"id": 1, "paramId": 2}}]
DIY = [{"name": "Christmas 02", "value": 18449689}]


class FakeStore:
    """In-memory stand-in for homeassistant.helpers.storage.Store."""

    def __init__(self, data=None):
        self.data = data
        self.saved = None

    async def async_load(self):
        return self.data

    def async_delay_save(self, func, delay):
        self.saved = func()


def _lights(count: int = 12):
    return [_device(f"dev{i}", "H6810", "devices.types.light", _POWER, _SCENES, _DIY) for i in range(count)]


def _api(delay: float | None):
    """API whose scene calls take ``delay`` seconds (None: never answer)."""

    async def answer(*_args):
        await asyncio.sleep(3600 if delay is None else delay)
        return SCENES

    api = MagicMock()
    api.get_dynamic_scenes = AsyncMock(side_effect=answer)
    api.get_diy_scenes = AsyncMock(side_effect=answer)
    return api


async def test_saved_lists_are_served_without_network():
    api = _api(None)
    cache = SceneCacheManager(api)
    cache.attach_store(FakeStore({"scenes": {"dev0": SCENES}, "diy": {"dev0": DIY}}))

    assert await cache.async_load_persisted() == 2
    assert await cache.async_prefetch(_lights(1), True, True, timeout=0.2) == 0
    assert await cache.async_get_scenes("dev0", MagicMock()) == SCENES
    assert await cache.async_get_diy_scenes("dev0", MagicMock()) == DIY
    api.get_dynamic_scenes.assert_not_awaited()


async def test_fetched_lists_are_saved():
    cache = SceneCacheManager(_api(0))
    store = FakeStore()
    cache.attach_store(store)

    await cache.async_prefetch(_lights(2), True, False, timeout=1)
    assert store.saved == {"scenes": {"dev0": SCENES, "dev1": SCENES}, "diy": {}}


async def test_broken_or_missing_store_never_blocks():
    cache = SceneCacheManager(_api(0))
    assert await cache.async_load_persisted() == 0

    broken = MagicMock()
    broken.async_load = AsyncMock(side_effect=OSError("disk"))
    cache.attach_store(broken)
    assert await cache.async_load_persisted() == 0

    cache.attach_store(FakeStore("garbage"))
    assert await cache.async_load_persisted() == 0


async def test_prefetch_runs_devices_in_parallel():
    """24 calls of 0.3 s each would take about 7 s one after the other."""
    cache = SceneCacheManager(_api(0.3))
    start = time.monotonic()
    assert await cache.async_prefetch(_lights(), True, True, timeout=5) == 0
    assert time.monotonic() - start < 1.5
    assert cache.scene_cache_count == 12
    assert cache.diy_scene_cache_count == 12


async def test_hung_cloud_releases_callers_after_the_deadline():
    """The cloud never answers: prefetch ends at its deadline and later callers do not wait."""
    cache = SceneCacheManager(_api(None))
    cache.attach_store(FakeStore({"scenes": {"dev0": SCENES}}))
    await cache.async_load_persisted()

    start = time.monotonic()
    pending = await cache.async_prefetch(_lights(), True, True, timeout=0.2)
    assert pending == 23  # dev0 scenes came from the saved copy
    for i in range(12):
        await cache.async_get_scenes(f"dev{i}", MagicMock())
        await cache.async_get_diy_scenes(f"dev{i}", MagicMock())
    assert time.monotonic() - start < 1.0
    assert await cache.async_get_scenes("dev0", MagicMock()) == SCENES
    assert await cache.async_get_scenes("dev5", MagicMock()) == []
