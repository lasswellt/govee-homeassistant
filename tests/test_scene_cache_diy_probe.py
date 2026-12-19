"""Account (groups-diys) DIYs: the ones the Developer list misses join the DIY list (#314, #298)."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

import custom_components.govee.coordinator as coord_mod
from custom_components.govee.api.auth import GoveeIotCredentials
from custom_components.govee.api.exceptions import GoveeApiError
from custom_components.govee.coordinator import GoveeCoordinator
from custom_components.govee.models.account_diy import AccountDiy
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


def _diy(code: int, name: str = "", effect: str | None = None) -> AccountDiy:
    return AccountDiy(code=code, name=name or f"App {code}", effect=effect)


def _manager(probe: Any, scenes: Any = SCENES) -> tuple[SceneCacheManager, AsyncMock]:
    api = AsyncMock()
    api.get_diy_scenes = (
        AsyncMock(side_effect=scenes) if isinstance(scenes, BaseException) else AsyncMock(return_value=scenes)
    )
    return SceneCacheManager(api, diy_probe=probe), api


class TestMerge:
    async def test_app_only_diys_are_added_after_the_developer_list(self) -> None:
        probe = AsyncMock(return_value=[_diy(1), _diy(2), _diy(9, "Nine", "AQID"), _diy(10)])
        mgr, _ = _manager(probe)
        scenes = await mgr.async_get_diy_scenes(DEV_ID, _device())
        assert scenes == SCENES + [{"name": "Nine", "value": 9}, {"name": "App 10", "value": 10}]
        assert mgr.diy_fetch_result(DEV_ID) == {
            "count": 3,
            "account_count": 4,
            "overlap_with_developer": 2,
            "account_added": 2,
            "with_effect": 1,
        }
        assert mgr.account_diy(DEV_ID, 9) == _diy(9, "Nine", "AQID")
        assert mgr.account_diy(DEV_ID, 1) is None  # the Developer list has it

    async def test_same_diy_under_another_code_is_listed_once(self) -> None:
        """Govee numbers a DIY differently in each list (seen on an H6173)."""
        developer = [{"name": "New effect", "value": 101}, {"name": "Moms red/green", "value": 102}]
        probe = AsyncMock(return_value=[_diy(901, "moms red/green "), _diy(902, "New effect"), _diy(903, "Barn")])
        mgr, _ = _manager(probe, scenes=developer)
        scenes = await mgr.async_get_diy_scenes(DEV_ID, _device())
        assert scenes == developer + [{"name": "Barn", "value": 903}]
        assert mgr.account_diy(DEV_ID, 902) is None  # started with the Developer id
        result = mgr.diy_fetch_result(DEV_ID)
        assert result and (result["overlap_with_developer"], result["account_added"]) == (2, 1)

    async def test_second_diy_with_the_same_name_is_kept(self) -> None:
        developer = [{"name": "New effect", "value": 101}]
        probe = AsyncMock(return_value=[_diy(901, "New effect"), _diy(902, "New effect")])
        mgr, _ = _manager(probe, scenes=developer)
        scenes = await mgr.async_get_diy_scenes(DEV_ID, _device())
        assert scenes == developer + [{"name": "New effect", "value": 902}]

    async def test_a_code_match_does_not_also_use_up_the_name(self) -> None:
        developer = [{"name": "New effect", "value": 101}]
        probe = AsyncMock(return_value=[_diy(902, "New effect"), _diy(101, "New effect")])
        mgr, _ = _manager(probe, scenes=developer)
        scenes = await mgr.async_get_diy_scenes(DEV_ID, _device())
        assert scenes == developer + [{"name": "New effect", "value": 902}]

    async def test_empty_developer_list_still_gets_the_app_diys(self) -> None:
        mgr, _ = _manager(AsyncMock(return_value=[_diy(5)]), scenes=[])
        assert await mgr.async_get_diy_scenes(DEV_ID, _device()) == [{"name": "App 5", "value": 5}]

    async def test_failed_account_read_keeps_the_last_good_list(self) -> None:
        probe = AsyncMock(return_value=[_diy(9)])
        mgr, _ = _manager(probe)
        await mgr.async_get_diy_scenes(DEV_ID, _device())
        probe.side_effect = GoveeApiError("boom")
        scenes = await mgr.async_get_diy_scenes(DEV_ID, _device(), refresh=True)
        assert scenes[-1] == {"name": "App 9", "value": 9}
        assert mgr.diy_fetch_result(DEV_ID) == {"count": 3, "account_error": "GoveeApiError"}

    async def test_unavailable_account_list_adds_nothing(self) -> None:
        mgr, _ = _manager(AsyncMock(return_value=None))
        assert await mgr.async_get_diy_scenes(DEV_ID, _device()) == SCENES
        assert mgr.diy_fetch_result(DEV_ID) == {"count": 3}

    async def test_no_probe_keeps_the_developer_list(self) -> None:
        mgr, _ = _manager(None)
        assert await mgr.async_get_diy_scenes(DEV_ID, _device()) == SCENES

    async def test_cleanup_drops_the_account_diys(self) -> None:
        mgr, _ = _manager(AsyncMock(return_value=[_diy(9)]))
        await mgr.async_get_diy_scenes(DEV_ID, _device())
        mgr.cleanup_stale(set())
        assert mgr.diy_fetch_result(DEV_ID) is None
        assert mgr.account_diy(DEV_ID, 9) is None

    async def test_non_diy_and_group_never_asked(self) -> None:
        probe = AsyncMock(return_value=[_diy(1)])
        mgr, _ = _manager(probe)
        await mgr.async_get_diy_scenes("n", _device(diy=False, device_id="n"))
        await mgr.async_get_diy_scenes("g", _device(group=True, device_id="g"))
        probe.assert_not_awaited()

    async def test_developer_error_does_not_ask(self) -> None:
        probe = AsyncMock(return_value=[_diy(1)])
        mgr, _ = _manager(probe, scenes=GoveeApiError("down"))
        assert await mgr.async_get_diy_scenes(DEV_ID, _device()) == []
        probe.assert_not_awaited()
        assert mgr.diy_fetch_result(DEV_ID) == {"error": "GoveeApiError"}

    async def test_cached_list_is_not_reread(self) -> None:
        probe = AsyncMock(return_value=[_diy(9)])
        mgr, _ = _manager(probe)
        await mgr.async_get_diy_scenes(DEV_ID, _device())
        await mgr.async_get_diy_scenes(DEV_ID, _device())
        assert probe.await_count == 1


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

    async def fetch_diy_groups(self, token: str, sku: str, goods_type: int, device: str) -> list[AccountDiy]:
        self.group_calls.append((sku, goods_type, device))
        return [_diy(1), _diy(5)]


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
            "account_added": 1,
            "with_effect": 0,
        }
        await coord.async_get_diy_scenes(DEV_ID, refresh=True)
        assert len(fake.group_calls) == 2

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
