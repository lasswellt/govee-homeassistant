"""Catalog scenes sent over LAN as ptReal frames (``LAN_SCENE_SKUS``).

``FALL_FRAMES`` is the message an H6022 table lamp was sent over LAN: it showed
the scene and then reported it back (``aa 05 04 2e 21``). ``FALL_DATA`` is that
scene's ``scenceParam`` in the app's library.
"""

from __future__ import annotations

import asyncio
import base64
import json
from dataclasses import asdict, replace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.govee.api.ble_packet import build_scene_packets
from custom_components.govee.api.lan_client import LanDevStatus
from custom_components.govee.const import CONF_ENABLE_LAN_SCENES, LAN_SCENE_MAX_FRAMES, LAN_SCENE_SKUS
from custom_components.govee.coordinator import GoveeCoordinator
from custom_components.govee.models import BrightnessCommand, GoveeDeviceState, PowerCommand, RGBColor, SceneCommand
from custom_components.govee.models.scene_library import LibraryScene, find_library_scene, parse_scene_library
from custom_components.govee.scene_cache import SceneCacheManager
from custom_components.govee.scene_library_cache import SceneLibraryCache
from tests.test_cov_coordinator_control import DEV, IP, _add, _coordinator, _device, _FakeWriteClient, _lan_ready

FALL_DATA = (
    "QQEBAS8AAxYAAwgAAQP/fwAcaGxWZAIAAv//AAAAACUAAxcAARL/fwAAAQIDBAUGBwgJCgsNDxETFRcyZAMAAf//AAAAABgAAwoAAQX/hgAK"
    "JkVlgkJEBwAB//8AAAAA"
)
FALL_FRAMES = [
    "a3000106585a0101012f00031600030800010394",
    "a301ff7f001c686c5664020002ffff0000000008",
    "a30225000317000112ff7f000001020304050604",
    "a3030708090a0b0d0f111315173264030001ff0e",
    "a304ff000000001800030a000105ff86000a2618",
    "a3ff4565824244070001ffff00000000000000fe",
    "3305042e2100000000000000000000000000003d",
]
ON = LanDevStatus(on=True, brightness_0_100=50, color=None, color_temp_kelvin=None)
FALL = SceneCommand(scene_id=11295, scene_name="Fall", param_id=18615)
LIBRARY = {8494: LibraryScene(scene_id=11295, param_id=18615, name="Fall", effect_data=FALL_DATA, scene_type=5)}


def _b64(*data: int) -> str:
    return base64.b64encode(bytes(data)).decode()


class TestBuildScenePackets:
    def test_fall_matches_the_frames_the_lamp_played(self) -> None:
        assert [frame.hex() for frame in build_scene_packets(8494, FALL_DATA, 5)] == FALL_FRAMES

    def test_scene_without_data_is_the_mode_frame_alone(self) -> None:
        assert [frame.hex() for frame in build_scene_packets(42, "", 0)] == [
            "3305042a00000000000000000000000000000018"
        ]

    @pytest.mark.parametrize(
        ("scene_type", "data", "payload"),
        [
            (1, (0x50, 0x07), "015007"),
            (2, (0x50, 0x07), "025007"),
            (5, (0x00, 0x07), "0407"),
            (5, (0x41, 0x07), "585a07"),
            (5, (0x50, 0x07), "5807"),
        ],
    )
    def test_header_per_scene_type(self, scene_type: int, data: tuple[int, ...], payload: str) -> None:
        first, last, _activation = build_scene_packets(1, _b64(*data), scene_type)
        assert first[:-1].hex() == ("a3000102" + payload).ljust(38, "0")
        assert last[:-1].hex() == "a3ff".ljust(38, "0")

    @pytest.mark.parametrize("prefix", [(0x43, 0x5E), (0x45, 0x5D), (0x50, 0x5F)])
    def test_picture_uses_a4_frames(self, prefix: tuple[int, int]) -> None:
        """An H6810 draws something else from a picture sent in ``a3`` frames."""
        data = bytes([*prefix, *range(1, 31)])
        assert [frame[:-1].hex() for frame in build_scene_packets(19172, _b64(*data), 5)] == [
            f"a4000001030058{prefix[1]:02x}0102030405060708090a0b",
            "a401000c0d0e0f101112131415161718191a1b",
            "a4ffff1c1d1e".ljust(38, "0"),
            "330504e44a".ljust(38, "0"),
        ]

    def test_short_picture_ends_with_an_empty_frame(self) -> None:
        first, last, _activation = build_scene_packets(1, _b64(0x43, 0x5E, 0x07), 5)
        assert first[:-1].hex() == "a40000010200585e07".ljust(38, "0")
        assert last[:-1].hex() == "a4ffff".ljust(38, "0")

    @pytest.mark.parametrize(
        ("code", "data", "scene_type"),
        [(0, "", 0), (0x10000, "", 0), (1, "not base64!", 5), (1, "====", 5), (1, _b64(1), 4)],
    )
    def test_nothing_for_what_cannot_be_encoded(self, code: int, data: str, scene_type: int) -> None:
        assert build_scene_packets(code, data, scene_type) == []


class TestLibrary:
    def test_effect_data_prefers_the_entry_for_the_sku(self) -> None:
        effect = {
            "sceneCode": 9,
            "scenceParamId": 2,
            "scenceParam": "AA==",
            "sceneType": 2,
            "specialEffect": [None, {"supportSku": ["H70C4"], "scenceParam": "AQ=="}],
        }
        scene = {"sceneId": 1, "sceneName": "Wave", "lightEffects": [effect]}
        data = {"data": {"categories": [{"scenes": [scene]}]}}
        assert parse_scene_library(data, "h70c4")[9].effect_data == "AQ=="
        other = parse_scene_library(data, "H6022")[9]
        assert (other.effect_data, other.scene_type) == ("AA==", 2)

    def test_find_needs_one_certain_match(self) -> None:
        library = {
            1: LibraryScene(scene_id=5, param_id=10, name="A"),
            2: LibraryScene(scene_id=5, param_id=11, name="B"),
            3: LibraryScene(scene_id=6, param_id=12, name="C"),
        }
        assert find_library_scene(library, 5, 11) == (2, library[2])
        assert find_library_scene(library, 6, None) == (3, library[3])
        assert find_library_scene(library, 5, None) is None
        assert find_library_scene(library, 6, 99) is None


def _ready(sku: str = "H6022", *, client: Any = None, on: bool = True) -> tuple[GoveeCoordinator, GoveeDeviceState]:
    coord = _coordinator()
    state = _add(coord, _device(sku=sku))
    state.power_state = on
    _lan_ready(coord, client or _FakeWriteClient(read_reply=ON))
    coord._scene_library = MagicMock()
    coord._scene_library.get.return_value = LIBRARY
    return coord, state


class TestSendOverLan:
    @pytest.fixture(autouse=True)
    def _fast(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("custom_components.govee.coordinator.LAN_SCENE_MESSAGE_INTERVAL", 0)

    async def test_scene_goes_over_lan_and_not_the_cloud(self) -> None:
        client = _FakeWriteClient(read_reply=ON)
        coord, state = _ready(client=client)
        assert await coord.async_control_device(DEV, FALL) is True
        encoded = [base64.b64encode(bytes.fromhex(frame)).decode() for frame in FALL_FRAMES]
        assert client.send_calls == [(IP, "ptReal", {"command": encoded})]
        coord._api_client.control_device.assert_not_awaited()
        assert (state.active_scene, state.active_scene_name) == ("11295", "Fall")

    async def test_a_big_picture_is_split_over_messages(self) -> None:
        client = _FakeWriteClient(read_reply=ON)
        coord, _state = _ready("H6810", client=client)
        big = _b64(0x43, 0x5E, *[1] * (LAN_SCENE_MAX_FRAMES * 16))
        coord._scene_library.get.return_value = {8494: replace(LIBRARY[8494], effect_data=big)}
        assert await coord.async_control_device(DEV, FALL) is True
        parts = [call[2]["command"] for call in client.send_calls]
        assert len(parts) == 2 and max(map(len, parts)) <= LAN_SCENE_MAX_FRAMES
        frames = [base64.b64decode(frame) for part in parts for frame in part]
        assert frames == build_scene_packets(8494, big, 5)
        coord._api_client.control_device.assert_not_awaited()

    async def test_a_newer_command_stops_a_big_picture(self) -> None:
        client = _FakeWriteClient(read_reply=ON)
        coord, state = _ready("H6810", client=client)
        big = _b64(0x43, 0x5E, *[1] * (LAN_SCENE_MAX_FRAMES * 16))
        coord._scene_library.get.return_value = {8494: replace(LIBRARY[8494], effect_data=big)}
        upload = asyncio.create_task(coord.async_control_device(DEV, FALL))
        while not client.send_calls:
            await asyncio.sleep(0)
        client.read_reply = replace(ON, on=False)
        assert await coord.async_control_device(DEV, PowerCommand(power_on=False)) is True
        assert await upload is True
        assert [call[1] for call in client.send_calls] == ["ptReal", "turn"]
        assert (state.power_state, state.active_scene) == (False, None)
        coord._api_client.control_device.assert_not_awaited()

    async def test_failed_send_falls_back_to_the_cloud(self) -> None:
        coord, _state = _ready(client=_FakeWriteClient(send_result=False, read_reply=ON))
        assert await coord.async_control_device(DEV, FALL) is True
        coord._api_client.control_device.assert_awaited_once()

    @pytest.mark.parametrize(
        "case",
        [
            "other_sku",
            "option_off",
            "light_off",
            "no_library",
            "unknown_scene",
            "unknown_layout",
            "too_big",
            "no_lan",
            "silent",
            "off_since_poll",
        ],
    )
    async def test_uses_the_cloud_when_lan_is_not_certain(self, case: str) -> None:
        client = _FakeWriteClient(read_reply=ON)
        coord, _state = _ready("H6072" if case == "other_sku" else "H6022", client=client, on=case != "light_off")
        command = FALL
        if case == "option_off":
            coord._config_entry.options = {CONF_ENABLE_LAN_SCENES: False}
        elif case == "no_library":
            coord._scene_library.get.return_value = None
        elif case == "unknown_scene":
            command = SceneCommand(scene_id=1, scene_name="Other", param_id=2)
        elif case == "unknown_layout":
            coord._scene_library.get.return_value = {
                7: LibraryScene(scene_id=11295, param_id=18615, name="Fall", effect_data="AA==", scene_type=4)
            }
        elif case == "too_big":
            big = _b64(*[1] * (LAN_SCENE_MAX_FRAMES * 17))
            coord._scene_library.get.return_value = {8494: replace(LIBRARY[8494], effect_data=big)}
        elif case == "no_lan":
            coord._lan_devices.clear()
        elif case == "silent":
            client.read_reply = None
        elif case == "off_since_poll":
            client.read_reply = replace(ON, on=False)
        assert await coord.async_control_device(DEV, command) is True
        assert client.send_calls == []
        coord._api_client.control_device.assert_awaited_once()

    @pytest.mark.parametrize(("sku", "loads"), [("H6022", True), ("H6072", False)])
    async def test_lan_poll_loads_the_library_ahead_of_the_first_scene(self, sku: str, loads: bool) -> None:
        client = MagicMock()
        client.async_read_batch = AsyncMock(return_value={})
        coord, _state = _ready(sku, client=client)
        await coord._refresh_lan_reads()
        assert coord._scene_library.get.called is loads


class TestSavedLibrary:
    """The libraries are saved with the scene lists, so a restart without internet keeps scenes on LAN."""

    async def _start(self, saved: Any, fetch: AsyncMock) -> tuple[SceneLibraryCache, list[Any], MagicMock]:
        started: list[Any] = []
        library = SceneLibraryCache(fetch, lambda coro, _name: started.append(coro))
        manager = SceneCacheManager(MagicMock(), library=library)
        store = MagicMock(async_load=AsyncMock(return_value=saved))
        manager.attach_store(store)
        await manager.async_load_persisted()
        return library, started, store

    async def test_saved_copy_serves_until_a_newer_one_is_fetched(self) -> None:
        library, started, store = await self._start({"scenes": {}, "diy": {}}, AsyncMock(return_value=LIBRARY))
        assert library.get("H6022") is None
        await started[0]
        saved = json.loads(json.dumps(store.async_delay_save.call_args[0][0]()))

        newer = {1: LibraryScene(scene_id=1, param_id=2, name="New")}
        library, started, _store = await self._start(saved, AsyncMock(side_effect=[TimeoutError, newer]))
        scenes = library.get("H6022")
        assert scenes is not None
        assert (scenes[8494].effect_data, scenes[8494].scene_type) == (FALL_DATA, 5)
        await started[0]  # no internet: the saved copy stays
        assert library.get("H6022") is scenes
        library._attempted.clear()
        library.get("H6022")
        await started[1]
        assert library.get("H6022") == newer

    @pytest.mark.parametrize("data", [["junk"], {"H6022": {"x": {}}}, {"H6022": {"1": {"other": 1}}}])
    async def test_a_bad_copy_is_ignored(self, data: Any) -> None:
        library, started, _store = await self._start({"library": data}, AsyncMock(return_value=LIBRARY))
        assert library.get("H6022") is None
        await started[0]
        assert library.get("H6022") == LIBRARY

    async def test_the_coordinator_saves_them_together(self) -> None:
        coord = _coordinator()
        coord._scene_library.import_saved({"H6022": {"8494": asdict(LIBRARY[8494])}})
        assert coord._scene_cache._data_to_save()["library"] == {"H6022": {"8494": asdict(LIBRARY[8494])}}


def _report(mode: int, code: int) -> dict[str, Any]:
    body = bytes([0xAA, 0x05, mode]) + code.to_bytes(2, "little") + bytes(14)
    checksum = 0
    for byte in body:
        checksum ^= byte
    return {"_op_frames": [(body + bytes([checksum])).hex()]}


class TestSceneCheck:
    """The light is asked which scene it runs; the cloud takes over when it is not the one sent."""

    @pytest.fixture(autouse=True)
    def _fast(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("custom_components.govee.coordinator.LAN_SCENE_SETTLE_SECONDS", 0)
        monkeypatch.setattr("custom_components.govee.coordinator.LAN_SCENE_REPORT_SECONDS", 0.05)

    async def _send(self, sku: str = "H6022", *, mqtt: bool = True) -> tuple[GoveeCoordinator, _FakeWriteClient]:
        client = _FakeWriteClient(read_reply=ON)
        coord, _state = _ready(sku, client=client)
        coord._mqtt_client = MagicMock(connected=mqtt)
        assert await coord.async_control_device(DEV, FALL) is True
        return coord, client

    async def _asked(self, coord: GoveeCoordinator) -> asyncio.Task[None]:
        task = coord._lan_scene_tasks[DEV]
        while DEV not in coord._lan_scene_answers:
            await asyncio.sleep(0)
        return task

    async def test_the_right_scene_needs_no_cloud(self) -> None:
        coord, client = await self._send()
        task = await self._asked(coord)
        coord._on_mqtt_state_update(DEV, _report(0x04, 8494))
        await task
        request = base64.b64encode(bytes.fromhex("aa050100000000000000000000000000000000ae")).decode()
        assert client.send_calls[1:] == [(IP, "ptReal", {"command": [request]})]
        coord._api_client.control_device.assert_not_awaited()

    @pytest.mark.parametrize("report", [_report(0x04, 402), _report(0x0A, 8494), _report(0x15, 0), None])
    async def test_another_mode_or_silence_uses_the_cloud(self, report: dict[str, Any] | None) -> None:
        coord, _client = await self._send()
        task = await self._asked(coord)
        coord._on_mqtt_state_update(DEV, {"_op_frames": []})  # a push without a mode says nothing
        if report is not None:
            coord._on_mqtt_state_update(DEV, report)
        await task
        coord._api_client.control_device.assert_awaited_once_with(DEV, "H6022", FALL)

    @pytest.mark.parametrize("newer", ["off", "color", "diy"])
    @pytest.mark.parametrize("answers", [True, False])
    async def test_something_newer_is_left_alone(self, newer: str, answers: bool) -> None:
        coord, _client = await self._send()
        task = await self._asked(coord)
        state = coord._states[DEV]
        if newer == "off":
            state.power_state = False
        elif newer == "color":
            state.apply_optimistic_color(RGBColor(1, 2, 3))
        else:
            state.apply_optimistic_diy_scene("5")
        if answers:
            coord._on_mqtt_state_update(DEV, _report(0x15, 0))
        await task
        coord._api_client.control_device.assert_not_awaited()

    async def test_a_newer_command_stops_the_check_before_it_is_sent(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("custom_components.govee.coordinator.LAN_SCENE_REPORT_SECONDS", 30)
        coord, _client = await self._send()
        task = await self._asked(coord)
        assert await coord.async_control_device(DEV, BrightnessCommand(brightness=10)) is True
        assert not task.cancelling()
        assert coord._lan_scene_tasks[DEV] is task
        seen: list[bool] = []

        async def _slow(*_args: Any) -> bool:
            seen.append(bool(task.cancelling()) or task.cancelled())
            return True

        coord._api_client.control_device = AsyncMock(side_effect=_slow)
        assert await coord.async_control_device(DEV, PowerCommand(power_on=False)) is True
        assert seen == [True]

    async def test_a_newer_scene_or_raw_frame_or_unload_stops_the_check(self) -> None:
        coord, _client = await self._send()
        first = await self._asked(coord)
        assert await coord.async_control_device(DEV, FALL) is True
        second = coord._lan_scene_tasks[DEV]
        assert await coord.async_send_raw_ptreal(DEV, bytes([0xAA, 0x05, 0x01])) is True
        await asyncio.gather(first, second, return_exceptions=True)
        assert first.cancelled() and second.cancelled()
        assert coord._lan_scene_tasks == {} and coord._lan_scene_answers == {}
        coord._api_client.control_device.assert_not_awaited()

    async def test_a_missed_request_is_asked_again(self) -> None:
        coord, client = await self._send()
        task = await self._asked(coord)
        while len(client.send_calls) < 3:
            await asyncio.sleep(0.001)
        coord._on_mqtt_state_update(DEV, _report(0x04, 8494))
        await task
        assert len(client.send_calls) == 3
        coord._api_client.control_device.assert_not_awaited()

    async def test_every_model_is_checked(self) -> None:
        for sku in sorted(LAN_SCENE_SKUS):
            coord, _client = await self._send(sku)
            task = await self._asked(coord)
            coord._on_mqtt_state_update(DEV, _report(0x04, 8494))
            await task
            coord._api_client.control_device.assert_not_awaited()

    async def test_no_check_without_aws_iot(self) -> None:
        coord, _client = await self._send(mqtt=False)
        assert coord._lan_scene_tasks == {}
