"""Account (groups-diys) DIY probe: diagnostics only, once per load, never blocks the Developer fetch."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

import custom_components.govee.coordinator as coord_mod
from custom_components.govee.api.auth import GoveeIotCredentials
from custom_components.govee.api.exceptions import GoveeApiError
from custom_components.govee.coordinator import GoveeCoordinator
from custom_components.govee.models.device import GoveeCapability, GoveeDevice
from custom_components.govee.scene_cache import SceneCacheManager

DEV_ID = "AA:BB:CC:DD:EE:FF:00:11"
DIY_CAP = GoveeCapability(type="devices.capabilities.dynamic_scene", instance="diyScene")
SCENES = [{"name": "a", "value": 1}, {"name": "b", "value": "2"}, {"name": "c", "value": 3}]


def _device(*, diy: bool = True, group: bool = False, device_id: str = DEV_ID) -> GoveeDevice:
    return GoveeDevice(
        device_id=device_id,
        sku="H6072",
        name="Light",
        device_type="devices.types.light",
        capabilities=(DIY_CAP,) if diy else (),
        is_group=group,
    )


class _Runner:
    """Collects scheduled probe coroutines so tests run them deterministically."""

    def __init__(self) -> None:
        self.pending: list[Any] = []

    def __call__(self, coro: Any) -> None:
        self.pending.append(coro)

    async def run(self) -> None:
        while self.pending:
            await self.pending.pop(0)


def _manager(probe: Any, scenes: Any = SCENES) -> tuple[SceneCacheManager, AsyncMock, _Runner]:
    api = AsyncMock()
    api.get_diy_scenes = (
        AsyncMock(side_effect=scenes) if isinstance(scenes, BaseException) else AsyncMock(return_value=scenes)
    )
    runner = _Runner()
    return SceneCacheManager(api, diy_probe=probe, schedule=runner), api, runner


class TestProbeResult:
    async def test_overlap_with_numeric_string_coercion(self) -> None:
        probe = AsyncMock(return_value=[1, 2, 9, 10])
        mgr, _, runner = _manager(probe)
        await mgr.async_get_diy_scenes(DEV_ID, _device())
        assert mgr.diy_fetch_result(DEV_ID) == {"count": 3}  # probe not awaited by the fetch
        await runner.run()
        assert mgr.diy_fetch_result(DEV_ID) == {"count": 3, "account_count": 4, "overlap_with_developer": 2}

    async def test_error_recorded_by_class_name(self) -> None:
        mgr, _, runner = _manager(AsyncMock(side_effect=GoveeApiError("boom")))
        await mgr.async_get_diy_scenes(DEV_ID, _device())
        await runner.run()
        assert mgr.diy_fetch_result(DEV_ID) == {"count": 3, "account_error": "GoveeApiError"}

    async def test_skipped_probe_records_nothing(self) -> None:
        mgr, _, runner = _manager(AsyncMock(return_value=None))
        await mgr.async_get_diy_scenes(DEV_ID, _device())
        await runner.run()
        assert mgr.diy_fetch_result(DEV_ID) == {"count": 3}

    async def test_results_survive_developer_refetch(self) -> None:
        mgr, _, runner = _manager(AsyncMock(return_value=[1]))
        await mgr.async_get_diy_scenes(DEV_ID, _device())
        await runner.run()
        await mgr.async_get_diy_scenes(DEV_ID, _device(), refresh=True)
        assert mgr.diy_fetch_result(DEV_ID) == {"count": 3, "account_count": 1, "overlap_with_developer": 1}

    async def test_cleanup_drops_results_but_not_probed_ids(self) -> None:
        probe = AsyncMock(return_value=[1])
        mgr, _, runner = _manager(probe)
        await mgr.async_get_diy_scenes(DEV_ID, _device())
        await runner.run()
        mgr.cleanup_stale(set())
        assert mgr.diy_fetch_result(DEV_ID) is None
        await mgr.async_get_diy_scenes(DEV_ID, _device())
        await runner.run()
        assert probe.await_count == 1

    async def test_select_options_identical_with_and_without_probe(self) -> None:
        with_probe, _, runner = _manager(AsyncMock(return_value=[7]))
        without, _, _ = _manager(None)
        a = await with_probe.async_get_diy_scenes(DEV_ID, _device())
        await runner.run()
        b = await without.async_get_diy_scenes(DEV_ID, _device())
        assert a == b == SCENES


class TestFrequencyCap:
    @pytest.mark.parametrize("failing", [False, True])
    async def test_once_per_load(self, failing: bool) -> None:
        probe = AsyncMock(side_effect=GoveeApiError("x")) if failing else AsyncMock(return_value=[1])
        mgr, _, runner = _manager(probe)
        device = _device()
        await mgr.async_get_diy_scenes(DEV_ID, device)
        await runner.run()
        mgr._diy_scene_cache.clear()  # TTL refetch
        await mgr.async_get_diy_scenes(DEV_ID, device)
        await mgr.async_get_diy_scenes(DEV_ID, device, refresh=True)
        await runner.run()
        assert probe.await_count == 1

    async def test_non_diy_and_group_never_probed(self) -> None:
        probe = AsyncMock(return_value=[1])
        mgr, _, runner = _manager(probe)
        await mgr.async_get_diy_scenes("n", _device(diy=False, device_id="n"))
        await mgr.async_get_diy_scenes("g", _device(group=True, device_id="g"))
        await runner.run()
        probe.assert_not_awaited()

    async def test_developer_error_does_not_probe(self) -> None:
        probe = AsyncMock(return_value=[1])
        mgr, _, runner = _manager(probe, scenes=GoveeApiError("down"))
        await mgr.async_get_diy_scenes(DEV_ID, _device())
        await runner.run()
        probe.assert_not_awaited()
        assert mgr.diy_fetch_result(DEV_ID) == {"error": "GoveeApiError"}


CREDS = GoveeIotCredentials(
    token="tok",
    refresh_token="r",
    account_topic="GA/x",
    iot_cert="c",
    iot_key="k",
    iot_ca=None,
    client_id="cid",
    endpoint="ep",
)


class _FakeAuth:
    def __init__(self, goods: dict[str, int]) -> None:
        self.goods = goods
        self.group_calls: list[tuple[Any, ...]] = []

    async def __aenter__(self) -> "_FakeAuth":
        return self

    async def __aexit__(self, *exc: Any) -> None:
        return None

    async def fetch_device_topics(self, token: str) -> dict[str, str]:
        return {}

    def gateway_routes(self) -> dict[str, dict[str, str]]:
        return {}

    def goods_types(self) -> dict[str, int]:
        return dict(self.goods)

    async def fetch_diy_groups(self, token: str, sku: str, goods_type: int, device: str) -> list[int]:
        self.group_calls.append((sku, goods_type, device))
        return [1, 5]


def _coordinator(iot: GoveeIotCredentials | None) -> tuple[GoveeCoordinator, AsyncMock, list[Any]]:
    entry = MagicMock()
    entry.entry_id = "e1"
    entry.title = "Govee"
    entry.options = {}
    entry.data = {}
    api = AsyncMock()
    api.get_diy_scenes = AsyncMock(return_value=SCENES)
    coord = GoveeCoordinator(
        hass=MagicMock(),
        config_entry=entry,
        api_client=api,
        iot_credentials=iot,
        poll_interval=60,
        enable_groups=False,
    )
    coord._devices[DEV_ID] = _device()
    pending: list[Any] = []
    entry.async_create_background_task = lambda hass, coro, name=None, **kw: pending.append(coro)
    return coord, api, pending


async def _drain(pending: list[Any]) -> None:
    while pending:
        await pending.pop(0)


class TestCoordinatorWiring:
    async def _run(
        self, monkeypatch: pytest.MonkeyPatch, iot: GoveeIotCredentials | None, goods: dict[str, int]
    ) -> tuple[GoveeCoordinator, _FakeAuth]:
        fake = _FakeAuth(goods)
        monkeypatch.setattr(coord_mod, "GoveeAuthClient", lambda **kw: fake)
        coord, _, pending = _coordinator(iot)
        await coord._fetch_device_topics()
        assert coord._goods_types == (goods if iot else {})
        await coord.async_get_diy_scenes(DEV_ID)
        await _drain(pending)
        return coord, fake

    async def test_eligible_device_one_call(self, monkeypatch: pytest.MonkeyPatch) -> None:
        coord, fake = await self._run(monkeypatch, CREDS, {DEV_ID: 42})
        assert fake.group_calls == [("H6072", 42, DEV_ID)]
        assert coord._scene_cache.diy_fetch_result(DEV_ID) == {
            "count": 3,
            "account_count": 2,
            "overlap_with_developer": 1,
        }
        await coord.async_get_diy_scenes(DEV_ID, refresh=True)
        assert len(fake.group_calls) == 1

    async def test_missing_goods_type_no_call(self, monkeypatch: pytest.MonkeyPatch) -> None:
        coord, fake = await self._run(monkeypatch, CREDS, {})
        assert fake.group_calls == []
        assert coord._scene_cache.diy_fetch_result(DEV_ID) == {"count": 3}

    async def test_no_credentials_no_call(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fake = _FakeAuth({DEV_ID: 42})
        monkeypatch.setattr(coord_mod, "GoveeAuthClient", lambda **kw: fake)
        coord, _, pending = _coordinator(None)
        coord._goods_types = {DEV_ID: 42}
        await coord.async_get_diy_scenes(DEV_ID)
        await _drain(pending)
        assert fake.group_calls == []

    async def test_shutdown_drops_probe(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fake = _FakeAuth({DEV_ID: 42})
        monkeypatch.setattr(coord_mod, "GoveeAuthClient", lambda **kw: fake)
        coord, _, pending = _coordinator(CREDS)
        coord._goods_types = {DEV_ID: 42}
        coord._shut_down = True
        await coord.async_get_diy_scenes(DEV_ID)
        assert pending == []
        assert fake.group_calls == []
