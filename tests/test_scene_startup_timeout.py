"""A slow Govee cloud must not stall setup on the scene lists (issue #330)."""

from __future__ import annotations

import asyncio
import time
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.govee.const import CONF_API_KEY, DOMAIN
from custom_components.govee.scene_cache import SceneCacheManager

from .test_cov_select import _DIY, _POWER, _SCENES, _device

SCENES = [{"name": "Christmas Gift", "value": {"id": 1, "paramId": 2}}]
DIY = [{"name": "Christmas 02", "value": 18449689}]
API_KEY = "12345678-1234-1234-1234-123456789abc"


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


async def test_saved_lists_are_served_when_the_cloud_is_late():
    api = _api(None)
    cache = SceneCacheManager(api)
    cache.attach_store(FakeStore({"scenes": {"dev0": SCENES}, "diy": {"dev0": DIY}}))

    assert await cache.async_load_persisted() == 2
    assert await cache.async_prefetch(_lights(1), True, True, timeout=0.2) == 2
    assert await cache.async_get_scenes("dev0", MagicMock()) == SCENES
    assert await cache.async_get_diy_scenes("dev0", MagicMock()) == DIY
    await cache.async_cancel_pending()


async def test_a_reload_still_fetches_over_saved_lists():
    """Saved lists load as expired, so scenes added in the Govee app show up after a reload."""
    new_scenes = [*SCENES, {"name": "New Year", "value": {"id": 3, "paramId": 4}}]
    api = MagicMock()
    api.get_dynamic_scenes = AsyncMock(return_value=new_scenes)
    api.get_diy_scenes = AsyncMock(return_value=DIY)
    cache = SceneCacheManager(api)
    store = FakeStore({"scenes": {"dev0": SCENES}, "diy": {"dev0": DIY}})
    cache.attach_store(store)

    await cache.async_load_persisted()
    assert await cache.async_prefetch(_lights(1), True, True, timeout=1) == 0
    api.get_dynamic_scenes.assert_awaited_once()
    assert await cache.async_get_scenes("dev0", MagicMock()) == new_scenes
    assert store.saved["scenes"] == {"dev0": new_scenes}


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
    assert pending == 24  # the saved dev0 list is still refreshed
    try:
        for i in range(12):
            await cache.async_get_scenes(f"dev{i}", MagicMock())
            await cache.async_get_diy_scenes(f"dev{i}", MagicMock())
        assert time.monotonic() - start < 1.0
        assert await cache.async_get_scenes("dev0", MagicMock()) == SCENES
        assert await cache.async_get_scenes("dev5", MagicMock()) == []
    finally:
        await cache.async_cancel_pending()


async def test_unload_cancels_fetches_hung_on_the_cloud():
    """Nothing keeps running against a torn-down coordinator."""
    cache = SceneCacheManager(_api(None))
    created = []

    def create_task(coro, name):
        task = asyncio.ensure_future(coro)
        created.append((name, task))
        return task

    assert await cache.async_prefetch(_lights(2), True, True, timeout=0.1, create_task=create_task) == 4
    assert sorted(name for name, _ in created) == ["govee_diy_scene_prefetch"] * 2 + ["govee_scene_prefetch"] * 2
    inflight = [*cache._scene_inflight.values(), *cache._diy_scene_inflight.values()]
    assert len(inflight) == 4

    await cache.async_cancel_pending()
    assert all(task.done() for _, task in created)
    assert all(task.cancelled() for task in inflight)
    assert not cache._scene_inflight and not cache._diy_scene_inflight
    await cache.async_cancel_pending()  # a second unload is harmless


async def test_groups_get_catalog_scenes_only_and_a_failing_save_never_breaks_a_fetch():
    api = _api(0)
    cache = SceneCacheManager(api)
    store = FakeStore()
    store.async_delay_save = MagicMock(side_effect=RuntimeError("stopping"))
    cache.attach_store(store)
    # A GeneralGroup lists lightScene (catalog scenes) and, in this fixture, a DIY
    # capability too: only the catalog list is fetched for it.
    group = _device("group", "GeneralGroup", "devices.types.light", _POWER, _SCENES, _DIY, is_group=True)
    # A plain group (SameModeGroup) lists neither and is never asked.
    plain = _device("plain", "SameModeGroup", "devices.types.light", _POWER, is_group=True)

    assert await cache.async_prefetch([group, plain, *_lights(1)], True, True, timeout=1) == 0
    assert api.get_dynamic_scenes.await_count == 2  # the group and dev0
    assert api.get_diy_scenes.await_count == 1  # dev0 only
    assert await cache.async_get_scenes("dev0", MagicMock()) == SCENES
    assert await cache.async_get_scenes("group", MagicMock()) == SCENES


# --- Through Home Assistant -----------------------------------------------------


def _hung_scene_patches(device, state):
    """Entry patches whose cloud never answers scene calls."""
    from .test_request_counts_persist import _counting_client_factory, _patches

    hung_client = _counting_client_factory(device, state)

    class _HungScenes(hung_client):  # type: ignore[misc, valid-type]
        async def get_dynamic_scenes(self, *args, **kwargs):  # type: ignore[override]
            await asyncio.sleep(3600)

        async def get_diy_scenes(self, *args, **kwargs):  # type: ignore[override]
            await asyncio.sleep(3600)

    patches = list(_patches(device, state))
    patches[0] = patch("custom_components.govee.GoveeApiClient", _HungScenes)
    patches.append(patch("custom_components.govee.SCENE_PREFETCH_TIMEOUT", 0.1))
    return patches


@pytest.fixture
def _integration(hass: HomeAssistant, enable_custom_integrations: None) -> None:
    hass.config.components.add("bluetooth_adapters")
    hass.config.components.add("network")


@pytest.mark.usefixtures("_integration")
async def test_hung_cloud_does_not_block_setup_and_unload_stops_the_fetches(
    hass: HomeAssistant, hass_storage: dict[str, Any], mock_light_device, mock_device_state
) -> None:
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_API_KEY: API_KEY}, options={}, version=2)
    entry.add_to_hass(hass)
    key = f"{DOMAIN}.scene_cache.{entry.entry_id}"
    hass_storage[key] = {
        "version": 1,
        "minor_version": 1,
        "key": key,
        "data": {"scenes": {mock_light_device.device_id: SCENES}, "diy": {}},
    }
    patches = _hung_scene_patches(mock_light_device, mock_device_state)
    for p in patches:
        p.start()
    try:
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=False)
        cache = entry.runtime_data._scene_cache
        assert cache._scene_inflight  # still hung on the cloud
        assert await entry.runtime_data.async_get_scenes(mock_light_device.device_id) == SCENES

        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
        assert not cache._scene_inflight and not cache._diy_scene_inflight
    finally:
        for p in patches:
            p.stop()


@pytest.mark.usefixtures("_integration")
async def test_removing_the_entry_deletes_the_saved_scene_lists(
    hass: HomeAssistant, hass_storage: dict[str, Any], mock_light_device, mock_device_state
) -> None:
    from .test_request_counts_persist import _patches

    entry = MockConfigEntry(domain=DOMAIN, data={CONF_API_KEY: API_KEY}, options={}, version=2)
    entry.add_to_hass(hass)
    key = f"{DOMAIN}.scene_cache.{entry.entry_id}"
    hass_storage[key] = {"version": 1, "minor_version": 1, "key": key, "data": {"scenes": {}, "diy": {}}}
    patches = _patches(mock_light_device, mock_device_state)
    for p in patches:
        p.start()
    try:
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert await hass.config_entries.async_remove(entry.entry_id)
        await hass.async_block_till_done()
    finally:
        for p in patches:
            p.stop()

    assert key not in hass_storage


@pytest.mark.usefixtures("_integration")
async def test_a_failing_prefetch_never_blocks_setup(
    hass: HomeAssistant, mock_light_device, mock_device_state, caplog: pytest.LogCaptureFixture
) -> None:
    from .test_request_counts_persist import _patches

    entry = MockConfigEntry(domain=DOMAIN, data={CONF_API_KEY: API_KEY}, options={}, version=2)
    entry.add_to_hass(hass)
    patches = [
        *_patches(mock_light_device, mock_device_state),
        patch(
            "custom_components.govee.coordinator.GoveeCoordinator.async_prepare_scene_cache",
            AsyncMock(side_effect=RuntimeError("boom")),
        ),
    ]
    for p in patches:
        p.start()
    try:
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert "Scene list prefetch skipped: boom" in caplog.text
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
    finally:
        for p in patches:
            p.stop()
