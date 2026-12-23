"""A scene or DIY started outside Home Assistant shows up from the light's ``aa 05`` mode report.

Frames are real pushes: an H16B0 floor lamp in the app's "Gradient" and
"Firefly" scenes, and an H6022 table lamp in a DIY. The scene libraries in
``tests/fixtures/scene_library`` are real ``light-effect-libraries`` answers
for both SKUs, with the effect data emptied.
"""

from __future__ import annotations

import asyncio
import json
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import aiohttp
import pytest

from custom_components.govee.api.auth import (
    GOVEE_SCENE_LIBRARY_APP_VERSION,
    GOVEE_SCENE_LIBRARY_URL,
    GoveeAuthClient,
)
from custom_components.govee.api.exceptions import GoveeApiError
from custom_components.govee.const import CONF_ENABLE_SCENES, SCENE_STATE_FROM_FRAMES_SKUS
from custom_components.govee.light import GoveeLightEntity
from custom_components.govee.models import GoveeCapability, GoveeDevice, GoveeDeviceState, RGBColor
from custom_components.govee.models.device import (
    CAPABILITY_DYNAMIC_SCENE,
    CAPABILITY_TOGGLE,
    INSTANCE_DIY,
    INSTANCE_DREAMVIEW,
    INSTANCE_SCENE,
)
from custom_components.govee.models.scene_library import (
    LibraryScene,
    ReportedScene,
    match_developer_scene,
    parse_scene_library,
)
from custom_components.govee.models.state import MODE_REPORT_LEGACY_PLAIN_COLOUR
from custom_components.govee.scene_cache import SceneCacheManager
from custom_components.govee.scene_library_cache import SCENE_LIBRARY_TTL, SceneLibraryCache
from tests.test_cov_coordinator_control import _POWER, _RGB, _add, _coordinator

FIXTURES = Path(__file__).parent / "fixtures" / "scene_library"
DEV = "AA:BB:CC:DD:EE:FF:00:22"

# Captured op.command frames (base64-decoded).
GRADIENT = bytes.fromhex("aa050403000000000000000000000000000000a8")
FIREFLY = bytes.fromhex("aa05047e3e0000000000000000000000000000eb")
H6022_DIY = bytes.fromhex("aa050ab500000000000000000000000000000010")
# An H6008 bulb: the app's "Dusk" (scene code 123), then a plain cyan, which
# this model reports as mode 0d.
H6008_DUSK = bytes.fromhex("aa05047b000000000000000000000000000000d0")
H6008_CYAN = bytes.fromhex("aa050d00ffff00000000000000000000000000a2")
# Other frames of the same pushes, which carry no mode.
OTHER_FRAMES = [
    bytes.fromhex(frame)
    for frame in (
        "aa11001e0f0f00ff320000000000000000000068",
        "aa12ff640000800a00ffae5400000000000000ac",
        "aa23ff0000008000000080000000800000008076",
        "aa410200000000000000000000000000000000e9",
        "aaa400000000000000000000000000000000000e",
        "aa07081b070000000000000000000000000000b9",
    )
]

_SCENES = GoveeCapability(type=CAPABILITY_DYNAMIC_SCENE, instance=INSTANCE_SCENE, parameters={})
_DIY = GoveeCapability(type=CAPABILITY_DYNAMIC_SCENE, instance=INSTANCE_DIY, parameters={})
_DREAMVIEW = GoveeCapability(type=CAPABILITY_TOGGLE, instance=INSTANCE_DREAMVIEW, parameters={})

# Developer API lightScene options as the integration loads them: the same
# id/paramId numbering as the library's sceneId/scenceParamId.
DEVELOPER_SCENES = [
    {"name": "Firefly", "value": {"id": 28495, "paramId": 40201}},
    {"name": "Gradient", "value": {"id": 28548, "paramId": 40254}},
    {"name": "Aurora", "value": {"id": 1, "paramId": 2}},
]


def _library(sku: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((FIXTURES / f"{sku}.json").read_text())
    return data


def _frame(mode: int, payload: bytes = b"") -> bytes:
    body = (bytes([0xAA, 0x05, mode]) + payload).ljust(19, b"\x00")
    checksum = 0
    for byte in body:
        checksum ^= byte
    return body + bytes([checksum])


def _never(_code: int) -> ReportedScene | None:
    raise AssertionError("no scene code should be resolved")


def _no_diy(_diy_id: str) -> bool:
    return False


# --------------------------------------------------------------------------- #
# The library
# --------------------------------------------------------------------------- #


class TestParseLibrary:
    def test_h16b0_codes_name_the_captured_scenes(self) -> None:
        library = parse_scene_library(_library("H16B0"))
        assert len(library) == 116
        assert library[3] == LibraryScene(scene_id=28548, param_id=40254, name="Gradient")
        assert library[15998] == LibraryScene(scene_id=28495, param_id=40201, name="Firefly")

    def test_h6022_lists_no_scene_under_its_diy_code(self) -> None:
        library = parse_scene_library(_library("H6022"))
        assert len(library) == 96
        assert 181 not in library

    @pytest.mark.parametrize(
        "data",
        [None, [], {"data": None}, {"data": {"categories": {}}}, {"data": {"categories": [None, {"scenes": {}}]}}],
    )
    def test_odd_shapes_give_nothing(self, data: Any) -> None:
        assert parse_scene_library(data) == {}

    def test_scene_level_code_numeric_strings_and_junk(self) -> None:
        data = {
            "data": {
                "categories": [
                    {
                        "scenes": [
                            None,
                            {"sceneId": 1, "sceneName": "Only scene code", "sceneCode": 11, "lightEffects": None},
                            {"sceneId": "2", "sceneName": " Strings ", "lightEffects": [{"sceneCode": "12"}]},
                            {"sceneId": 3, "sceneName": "Zero", "lightEffects": [{"sceneCode": 0}, "junk"]},
                            {"sceneId": True, "sceneName": "Bool id", "lightEffects": [{"sceneCode": 13}]},
                            {"sceneId": 4, "sceneName": "", "lightEffects": [{"sceneCode": 14}]},
                            {"sceneId": 5, "sceneName": "Bad", "lightEffects": [{"sceneCode": "x"}]},
                            {"sceneId": 6, "sceneName": "Odd id", "lightEffects": [{"sceneCode": 1.5}]},
                        ]
                    }
                ]
            }
        }
        assert parse_scene_library(data) == {
            11: LibraryScene(scene_id=1, param_id=None, name="Only scene code"),
            12: LibraryScene(scene_id=2, param_id=None, name="Strings"),
        }

    def test_a_code_two_scenes_share_names_neither(self) -> None:
        effect = {"sceneCode": 7, "scenceParamId": 70}
        data = {
            "data": {
                "categories": [
                    {"scenes": [{"sceneId": 1, "sceneName": "A", "lightEffects": [effect]}]},
                    {"scenes": [{"sceneId": 1, "sceneName": "A", "lightEffects": [effect]}]},
                    {"scenes": [{"sceneId": 2, "sceneName": "B", "lightEffects": [effect, {"sceneCode": 8}]}]},
                ]
            }
        }
        assert parse_scene_library(data) == {8: LibraryScene(scene_id=2, param_id=None, name="B")}


class TestMatchDeveloperScene:
    FIREFLY = LibraryScene(scene_id=28495, param_id=40201, name="Firefly")

    def test_same_id_and_param_id(self) -> None:
        options = [
            {"name": "Firefly-A", "value": {"id": 28495, "paramId": 1}},
            {"name": "Firefly-B", "value": {"id": 28495, "paramId": 40201}},
        ]
        assert match_developer_scene(self.FIREFLY, options) == ReportedScene("28495", 40201, "Firefly-B")

    def test_same_id_other_param_id(self) -> None:
        options = [{"name": "Fireflies", "value": {"id": 28495, "paramId": 9}}]
        assert match_developer_scene(self.FIREFLY, options) == ReportedScene("28495", 9, "Fireflies")

    def test_same_name_other_numbers(self) -> None:
        options = [{"name": "Gradient", "value": {"id": 1}}, {"name": " firefly ", "value": {"id": 77}}]
        assert match_developer_scene(self.FIREFLY, options) == ReportedScene("77", None, " firefly ")

    def test_no_match_uses_the_library(self) -> None:
        options = [{"name": "Aurora", "value": {"id": 1, "paramId": 2}}]
        assert match_developer_scene(self.FIREFLY, options) == ReportedScene("28495", 40201, "Firefly")
        assert match_developer_scene(self.FIREFLY, []) == ReportedScene("28495", 40201, "Firefly")

    def test_junk_options_are_skipped(self) -> None:
        options: list[Any] = [
            "junk",
            {"name": "Firefly", "value": 28495},
            {"name": "Firefly", "value": {"paramId": 40201}},
            {"value": {"id": 28495, "paramId": True}},
        ]
        # The last one matches by id; its bool paramId reads as none, and with no name the library's is kept.
        assert match_developer_scene(self.FIREFLY, options) == ReportedScene("28495", None, "Firefly")


# --------------------------------------------------------------------------- #
# The state method
# --------------------------------------------------------------------------- #


def _state() -> GoveeDeviceState:
    state = GoveeDeviceState.create_empty(DEV)
    state.power_state = True
    state.color = RGBColor(0, 255, 255)
    return state


def _resolver(library: dict[int, LibraryScene], seen: list[int] | None = None):
    def resolve(code: int) -> ReportedScene | None:
        if seen is not None:
            seen.append(code)
        scene = library.get(code)
        return match_developer_scene(scene, DEVELOPER_SCENES) if scene else None

    return resolve


class TestStateSceneReport:
    def test_scene_codes_are_read_little_endian(self) -> None:
        seen: list[int] = []
        library = parse_scene_library(_library("H16B0"))
        state = _state()
        assert state.update_scene_from_frames([GRADIENT], _resolver(library, seen), _no_diy) is True
        assert (state.active_scene, state.active_scene_param_id, state.active_scene_name) == (
            "28548",
            40254,
            "Gradient",
        )
        assert state.update_scene_from_frames([*OTHER_FRAMES, FIREFLY], _resolver(library, seen), _no_diy) is True
        assert (state.active_scene, state.active_scene_param_id, state.active_scene_name) == (
            "28495",
            40201,
            "Firefly",
        )
        assert seen == [3, 15998]

    def test_same_report_again_changes_nothing(self) -> None:
        library = parse_scene_library(_library("H16B0"))
        state = _state()
        state.update_scene_from_frames([FIREFLY], _resolver(library), _no_diy)
        assert state.update_scene_from_frames([FIREFLY], _resolver(library), _no_diy) is False

    def test_scene_ends_diy_and_music_but_not_colour_or_dreamview(self) -> None:
        state = _state()
        state.active_diy_scene = "123"
        state.music_mode_enabled = True
        state.music_mode_value = 3
        state.music_mode_name = "Rhythm"
        state.dreamview_enabled = False
        assert state.update_scene_from_frames([GRADIENT], _resolver(parse_scene_library(_library("H16B0"))), _no_diy)
        assert state.active_diy_scene is None
        assert (state.music_mode_enabled, state.music_mode_value, state.music_mode_name) == (False, None, None)
        assert state.color == RGBColor(0, 255, 255)
        assert state.dreamview_enabled is False

    def test_unresolved_code_keeps_the_scene_shown(self) -> None:
        state = _state()
        state.apply_optimistic_scene("28495", "Firefly", 40201)
        state.active_diy_scene = None
        assert state.update_scene_from_frames([GRADIENT], lambda _code: None, _no_diy) is False
        assert (state.active_scene, state.active_scene_name) == ("28495", "Firefly")

    def test_unresolved_code_still_ends_a_diy(self) -> None:
        state = _state()
        state.active_diy_scene = "5"
        assert state.update_scene_from_frames([GRADIENT], lambda _code: None, _no_diy) is True
        assert state.active_diy_scene is None
        assert state.active_scene is None

    def test_bad_frames_are_ignored(self) -> None:
        bad_sum = bytearray(FIREFLY)
        bad_sum[19] ^= 0xFF
        frames = [bytes(bad_sum), FIREFLY[:19], FIREFLY + b"\x00", b"", *OTHER_FRAMES]
        state = _state()
        state.active_diy_scene = "5"
        assert state.update_scene_from_frames(frames, _never, _no_diy) is False
        assert state.active_diy_scene == "5"

    def test_diy_code_is_stored_when_no_diy_shows(self) -> None:
        state = _state()
        state.apply_optimistic_scene("28495", "Firefly", 40201)
        state.music_mode_enabled = True
        assert state.update_scene_from_frames([H6022_DIY], _never, _no_diy) is True
        assert state.active_diy_scene == "181"
        assert state.active_scene is None and state.active_scene_name is None
        assert state.active_scene_param_id is None
        assert state.music_mode_enabled is False

    def test_diy_code_uses_four_bytes(self) -> None:
        state = _state()
        state.update_scene_from_frames([_frame(0x0A, (21104832).to_bytes(4, "little"))], _never, _no_diy)
        assert state.active_diy_scene == "21104832"

    def test_unknown_diy_code_keeps_the_diy_shown(self) -> None:
        state = _state()
        state.apply_optimistic_diy_scene("21104832")
        assert state.update_scene_from_frames([H6022_DIY], _never, _no_diy) is False
        assert state.active_diy_scene == "21104832"

    def test_known_diy_code_replaces_the_diy_shown(self) -> None:
        state = _state()
        state.apply_optimistic_diy_scene("21104832")
        assert state.update_scene_from_frames([H6022_DIY], _never, lambda diy_id: diy_id == "181") is True
        assert state.active_diy_scene == "181"

    @pytest.mark.parametrize("mode", [0x02, 0x15])
    def test_colour_modes_end_scene_and_diy(self, mode: int) -> None:
        state = _state()
        state.apply_optimistic_scene("28495", "Firefly", 40201)
        state.active_diy_scene = "181"
        state.music_mode_enabled = True
        assert state.update_scene_from_frames([_frame(mode, b"\x01\xff\x00\x00")], _never, _no_diy) is True
        assert state.active_scene is None and state.active_scene_name is None
        assert state.active_scene_param_id is None and state.active_diy_scene is None
        # Music is not this report's to end.
        assert state.music_mode_enabled is True
        assert state.update_scene_from_frames([_frame(mode)], _never, _no_diy) is False

    def test_mode_0d_is_a_colour_only_where_the_caller_says_so(self) -> None:
        state = _state()
        state.apply_optimistic_scene("28495", "Firefly", 40201)
        assert state.update_scene_from_frames([H6008_CYAN], _never, _no_diy) is False
        assert state.active_scene == "28495"
        assert state.update_scene_from_frames([H6008_CYAN], _never, _no_diy, MODE_REPORT_LEGACY_PLAIN_COLOUR) is True
        assert state.active_scene is None

    @pytest.mark.parametrize("mode", [0x00, 0x01, 0x13, 0x05, 0x06])
    def test_video_and_music_modes_are_left_alone(self, mode: int) -> None:
        state = _state()
        state.apply_optimistic_scene("28495", "Firefly", 40201)
        state.dreamview_enabled = False
        assert state.update_scene_from_frames([_frame(mode, b"\x03\x19")], _never, _no_diy) is False
        assert state.active_scene == "28495"
        assert state.dreamview_enabled is False


# --------------------------------------------------------------------------- #
# The cache
# --------------------------------------------------------------------------- #


class _Starter:
    """Runs started tasks on the loop and keeps them to await."""

    def __init__(self) -> None:
        self.tasks: list[asyncio.Task[None]] = []
        self.names: list[str] = []

    def __call__(self, coro: Any, name: str) -> asyncio.Task[None]:
        self.names.append(name)
        task = asyncio.get_running_loop().create_task(coro)
        self.tasks.append(task)
        return task

    async def drain(self) -> None:
        await asyncio.gather(*self.tasks)
        self.tasks.clear()


GRADIENT_SCENE = LibraryScene(scene_id=28548, param_id=40254, name="Gradient")


class TestSceneLibraryCache:
    async def test_fetches_once_a_day_per_sku(self) -> None:
        fetch = AsyncMock(return_value={3: GRADIENT_SCENE})
        starter = _Starter()
        cache = SceneLibraryCache(fetch, starter)
        assert cache.get("h16b0") is None
        assert cache.get("H16B0") is None  # in flight: not fetched twice
        await starter.drain()
        assert cache.get("H16B0") == {3: GRADIENT_SCENE}
        assert fetch.await_count == 1
        assert starter.names == ["govee_scene_library_H16B0"]
        cache._attempted["H16B0"] -= SCENE_LIBRARY_TTL
        cache.get("H16B0")
        await starter.drain()
        assert fetch.await_count == 2

    async def test_failure_keeps_the_old_library_and_waits_a_day(self) -> None:
        fetch = AsyncMock(return_value={3: GRADIENT_SCENE})
        starter = _Starter()
        cache = SceneLibraryCache(fetch, starter)
        cache.get("H16B0")
        await starter.drain()
        fetch.side_effect = aiohttp.ClientError("down")
        cache._attempted["H16B0"] -= SCENE_LIBRARY_TTL
        assert cache.get("H16B0") == {3: GRADIENT_SCENE}
        await starter.drain()
        assert cache.get("H16B0") == {3: GRADIENT_SCENE}
        assert cache.get("H16B0") == {3: GRADIENT_SCENE}
        await starter.drain()
        assert fetch.await_count == 2

    async def test_first_failure_leaves_nothing(self) -> None:
        fetch = AsyncMock(side_effect=GoveeApiError("Scene library failed: HTTP 500", code=500))
        starter = _Starter()
        cache = SceneLibraryCache(fetch, starter)
        cache.get("H16B0")
        await starter.drain()
        assert cache.get("H16B0") is None
        assert fetch.await_count == 1

    async def test_empty_answer_keeps_the_old_library(self) -> None:
        fetch = AsyncMock(return_value={3: GRADIENT_SCENE})
        starter = _Starter()
        cache = SceneLibraryCache(fetch, starter)
        cache.get("H16B0")
        await starter.drain()
        fetch.return_value = {}
        cache._attempted["H16B0"] -= SCENE_LIBRARY_TTL
        cache.get("H16B0")
        await starter.drain()
        assert cache.get("H16B0") == {3: GRADIENT_SCENE}

    def test_a_task_that_cannot_start_raises_nothing(self) -> None:
        fetch = AsyncMock()

        def _refuse(coro: Any, name: str) -> None:
            raise RuntimeError("not now")

        cache = SceneLibraryCache(fetch, _refuse)
        assert cache.get("H16B0") is None
        assert cache.get("H16B0") is None
        fetch.assert_not_called()
        assert cache._inflight == set()


class TestSceneCacheAccessors:
    def test_cached_scenes_and_known_diys(self) -> None:
        cache = SceneCacheManager(MagicMock())
        assert cache.cached_scenes(DEV) == []
        assert cache.knows_diy(DEV, "181") is False
        cache._scene_cache[DEV] = (0.0, DEVELOPER_SCENES)
        cache._diy_scene_cache[DEV] = (0.0, [{"name": "Glow", "value": 181}])
        assert cache.cached_scenes(DEV) == DEVELOPER_SCENES
        assert cache.knows_diy(DEV, "181") is True
        assert cache.knows_diy(DEV, "182") is False


# --------------------------------------------------------------------------- #
# The fetch
# --------------------------------------------------------------------------- #


@asynccontextmanager
async def _cm(value: Any):
    yield value


def _auth_client(status: int, body: Any, captured: dict[str, Any]) -> GoveeAuthClient:
    response = MagicMock()
    response.status = status
    response.json = AsyncMock(return_value=body)
    session = MagicMock(spec=aiohttp.ClientSession)

    def _get(url: str, **kwargs: Any):
        captured.update(url=url, **kwargs)
        return _cm(response)

    session.get = _get
    return GoveeAuthClient(session=session)


class TestFetchSceneLibrary:
    async def test_public_request_and_parse(self) -> None:
        captured: dict[str, Any] = {}
        client = _auth_client(200, _library("H16B0"), captured)
        library = await client.fetch_scene_library("H16B0")
        assert library[15998].name == "Firefly"
        assert captured["url"] == GOVEE_SCENE_LIBRARY_URL
        assert captured["params"] == {"sku": "H16B0"}
        assert captured["headers"] == {"Accept": "application/json", "AppVersion": GOVEE_SCENE_LIBRARY_APP_VERSION}
        assert captured["timeout"].total == 30

    @pytest.mark.parametrize(
        ("status", "body"),
        [(500, {"message": "busy"}), (200, None), (200, {"status": 400, "message": "bad sku"})],
    )
    async def test_errors_raise_api_errors(self, status: int, body: Any) -> None:
        client = _auth_client(status, body, {})
        with pytest.raises(GoveeApiError):
            await client.fetch_scene_library("H16B0")


# --------------------------------------------------------------------------- #
# The coordinator
# --------------------------------------------------------------------------- #


def _light(sku: str = "H16B0", caps: tuple[GoveeCapability, ...] = (_POWER, _RGB, _SCENES, _DIY)) -> GoveeDevice:
    return GoveeDevice(device_id=DEV, sku=sku, name="Lamp", device_type="devices.types.light", capabilities=caps)


def _ready(coord: Any, sku: str = "H16B0") -> None:
    """The SKU's library loaded today and the device's Developer scenes cached."""
    coord._scene_library._libraries[sku] = parse_scene_library(_library(sku))
    coord._scene_library._attempted[sku] = time.monotonic()
    coord._scene_cache._scene_cache[DEV] = (time.monotonic(), DEVELOPER_SCENES)


def _background(coord: Any) -> _Starter:
    """Run the coordinator's background tasks on this test's loop."""
    starter = _Starter()
    coord._config_entry.async_create_background_task.side_effect = lambda _hass, coro, name: starter(coro, name)
    return starter


def _push(coord: Any, *frames: bytes, color: dict[str, int] | None = None) -> None:
    coord._on_mqtt_state_update(
        DEV,
        {
            "onOff": 1,
            "brightness": 100,
            "color": color or {"r": 0, "g": 255, "b": 255},
            "_op_frames": [frame.hex() for frame in (*OTHER_FRAMES, *frames)],
        },
    )


class TestCoordinatorPush:
    def test_app_scene_shows_by_its_developer_name(self) -> None:
        coord = _coordinator()
        state = _add(coord, _light())
        _ready(coord)
        _push(coord, FIREFLY)
        assert (state.active_scene, state.active_scene_param_id, state.active_scene_name) == (
            "28495",
            40201,
            "Firefly",
        )
        coord.async_set_updated_data.assert_called()
        _push(coord, GRADIENT)
        assert state.active_scene_name == "Gradient"

    def test_the_push_colour_lands_as_before(self) -> None:
        coord = _coordinator()
        state = _add(coord, _light())
        _ready(coord)
        _push(coord, FIREFLY, color={"r": 0, "g": 0, "b": 0})
        assert state.color == RGBColor(0, 0, 0)
        _push(coord, GRADIENT, color={"r": 0, "g": 255, "b": 255})
        assert state.color == RGBColor(0, 255, 255)

    def test_light_effect_is_in_its_effect_list(self) -> None:
        coord = _coordinator()
        state = _add(coord, _light())
        _ready(coord)
        _push(coord, FIREFLY)
        entity = GoveeLightEntity(coord, coord._devices[DEV], enable_scenes=True)
        entity._build_effect_mapping(DEVELOPER_SCENES)
        assert entity.effect == "Firefly"
        assert entity.effect in (entity.effect_list or [])
        assert state.active_scene == "28495"

    def test_scene_from_the_library_alone_when_the_developer_list_lacks_it(self) -> None:
        coord = _coordinator()
        state = _add(coord, _light())
        _ready(coord)
        coord._scene_cache._scene_cache[DEV] = (time.monotonic(), [])
        _push(coord, FIREFLY)
        assert (state.active_scene, state.active_scene_param_id, state.active_scene_name) == (
            "28495",
            40201,
            "Firefly",
        )

    def test_code_missing_from_the_library_names_nothing(self) -> None:
        coord = _coordinator()
        state = _add(coord, _light())
        _ready(coord)
        _push(coord, _frame(0x04, (65000).to_bytes(2, "little")))
        assert state.active_scene is None

    def test_diy_from_the_app(self) -> None:
        coord = _coordinator()
        state = _add(coord, _light("H6022", caps=(_POWER, _RGB, _DIY)))
        state.apply_optimistic_scene("28495", "Firefly", 40201)
        state.clear_optimistic_window()
        _push(coord, H6022_DIY)
        assert state.active_diy_scene == "181"
        assert state.active_scene is None

    def test_known_diy_replaces_the_one_shown(self) -> None:
        coord = _coordinator()
        state = _add(coord, _light("H6022", caps=(_POWER, _RGB, _DIY)))
        state.active_diy_scene = "99"
        coord._scene_cache._diy_scene_cache[DEV] = (time.monotonic(), [{"name": "Glow", "value": 181}])
        _push(coord, H6022_DIY)
        assert state.active_diy_scene == "181"

    def test_colour_mode_ends_an_app_scene(self) -> None:
        coord = _coordinator()
        state = _add(coord, _light())
        _ready(coord)
        _push(coord, FIREFLY)
        _push(coord, _frame(0x15, b"\x01\xff\x00\x00"))
        assert state.active_scene is None

    def test_push_inside_the_grace_window_does_not_undo_a_scene_just_sent(self) -> None:
        coord = _coordinator()
        state = _add(coord, _light())
        _ready(coord)
        state.apply_optimistic_scene("28495", "Firefly", 40201)
        _push(coord, _frame(0x02, b"\xff\x00\x00"))
        assert state.active_scene == "28495"
        # That push ended the window, so the next report counts.
        _push(coord, GRADIENT)
        assert state.active_scene_name == "Gradient"

    def test_scenes_turned_off_resolve_nothing_and_fetch_nothing(self) -> None:
        coord = _coordinator(options={CONF_ENABLE_SCENES: False})
        state = _add(coord, _light())
        _push(coord, FIREFLY)
        assert state.active_scene is None
        assert coord._scene_library._attempted == {}
        coord._config_entry.async_create_background_task.assert_not_called()

    def test_device_without_scenes_is_left_alone(self) -> None:
        coord = _coordinator()
        state = _add(coord, _light(caps=(_POWER, _RGB)))
        state.active_diy_scene = "5"
        _push(coord, GRADIENT)
        assert state.active_diy_scene == "5"

    async def test_library_is_fetched_in_the_background_and_used_on_the_next_push(self) -> None:
        coord = _coordinator()
        starter = _background(coord)
        state = _add(coord, _light())
        coord._scene_cache._scene_cache[DEV] = (time.monotonic(), DEVELOPER_SCENES)
        client = MagicMock()
        client.fetch_scene_library = AsyncMock(return_value=parse_scene_library(_library("H16B0")))
        with patch("custom_components.govee.coordinator.GoveeAuthClient", return_value=_cm(client)) as auth:
            _push(coord, FIREFLY)
            assert state.active_scene is None
            await starter.drain()
        auth.assert_called_once_with(hass=coord.hass)
        client.fetch_scene_library.assert_awaited_once_with("H16B0")
        _push(coord, FIREFLY)
        assert state.active_scene_name == "Firefly"

    async def test_library_fetch_failure_is_harmless(self) -> None:
        coord = _coordinator()
        starter = _background(coord)
        state = _add(coord, _light())
        state.apply_optimistic_scene("1", "Aurora", 2)
        state.clear_optimistic_window()
        client = MagicMock()
        client.fetch_scene_library = AsyncMock(side_effect=aiohttp.ClientError("offline"))
        with patch("custom_components.govee.coordinator.GoveeAuthClient", return_value=_cm(client)):
            _push(coord, FIREFLY)
            await starter.drain()
            _push(coord, FIREFLY)
        assert client.fetch_scene_library.await_count == 1
        assert (state.active_scene, state.active_scene_name) == ("1", "Aurora")
        assert state.online is True


class TestSceneStateSkuGate:
    """Only models with captured ``aa 05`` frames follow the mode report (#337)."""

    def test_uncaptured_model_ignores_the_mode_report(self) -> None:
        coord = _coordinator()
        state = _add(coord, _light("H6072"))
        coord._scene_library._libraries["H6072"] = parse_scene_library(_library("H16B0"))
        coord._scene_library._attempted["H6072"] = time.monotonic()
        coord._scene_cache._scene_cache[DEV] = (time.monotonic(), DEVELOPER_SCENES)
        _push(coord, FIREFLY)
        assert state.active_scene is None

    def test_allow_list_names_the_captured_models(self) -> None:
        assert {"H16B0", "H6022", "H1AB1", "H60A1", "H1A43", "H6093", "H6008"} <= SCENE_STATE_FROM_FRAMES_SKUS

    def test_mode_0d_is_no_colour_on_other_models(self) -> None:
        coord = _coordinator()
        state = _add(coord, _light())
        state.apply_optimistic_scene("28495", "Firefly", 40201)
        state.clear_optimistic_window()
        _push(coord, H6008_CYAN)
        assert state.active_scene == "28495"


class TestH6008:
    """Frames captured on an H6008 bulb, which reports a plain colour as mode 0d."""

    def _bulb(self) -> tuple[Any, GoveeDeviceState]:
        coord = _coordinator()
        state = _add(coord, _light("H6008"))
        # Its real library entry for Dusk, and the Developer list's numbering.
        coord._scene_library._libraries["H6008"] = {123: LibraryScene(1172, 1234, "Dusk")}
        coord._scene_library._attempted["H6008"] = time.monotonic()
        scenes = [{"name": "Dusk", "value": {"id": 1172, "paramId": 1234}}]
        coord._scene_cache._scene_cache[DEV] = (time.monotonic(), scenes)
        return coord, state

    def test_scene_started_in_the_app_is_shown(self) -> None:
        coord, state = self._bulb()
        _push(coord, H6008_DUSK)
        assert (state.active_scene, state.active_scene_name, state.active_scene_param_id) == ("1172", "Dusk", 1234)

    def test_colour_set_in_the_app_ends_the_scene(self) -> None:
        coord, state = self._bulb()
        _push(coord, H6008_DUSK)
        state.clear_optimistic_window()
        _push(coord, H6008_CYAN)
        assert state.active_scene is None and state.active_scene_name is None
        assert state.color == RGBColor(0, 255, 255)


class TestH6093:
    """Frames captured on a Star Light Projector (#377)."""

    OCEAN_FROM_APP = bytes.fromhex("aa0504cf2108000000000000000000000000004d")
    FOREST_FROM_HA = bytes.fromhex("aa050464000500000000000000000000000000ca")

    def _projector(self) -> tuple[Any, GoveeDeviceState]:
        coord = _coordinator()
        state = _add(coord, _light("H6093"))
        # Its real library entry for Ocean; code 100 is not in the library.
        coord._scene_library._libraries["H6093"] = {8655: LibraryScene(12020, 19850, "Ocean")}
        coord._scene_library._attempted["H6093"] = time.monotonic()
        scenes = [{"name": "Ocean", "value": {"id": 12020, "paramId": 19850}}]
        coord._scene_cache._scene_cache[DEV] = (time.monotonic(), scenes)
        return coord, state

    def test_scene_started_in_the_app_is_shown(self) -> None:
        coord, state = self._projector()
        state.apply_optimistic_scene("1", "Forest", 2)
        state.clear_optimistic_window()
        _push(coord, self.OCEAN_FROM_APP)
        assert (state.active_scene, state.active_scene_name) == ("12020", "Ocean")

    def test_scene_started_from_home_assistant_is_kept(self) -> None:
        """The Developer API's scenes all report code 100, which names none of them."""
        coord, state = self._projector()
        state.apply_optimistic_scene("1", "Forest", 2)
        state.clear_optimistic_window()
        _push(coord, self.FOREST_FROM_HA)
        assert (state.active_scene, state.active_scene_name) == ("1", "Forest")


class TestDreamViewLampsUnaffected:
    def _h66a0(self) -> tuple[Any, GoveeDeviceState]:
        coord = _coordinator()
        state = _add(coord, _light("H66A0", caps=(_POWER, _RGB, _SCENES, _DREAMVIEW)))
        coord._scene_library._libraries["H66A0"] = {3: GRADIENT_SCENE}
        coord._scene_library._attempted["H66A0"] = time.monotonic()
        return coord, state

    def test_video_mode_still_turns_dreamview_on(self) -> None:
        coord, state = self._h66a0()
        state.apply_optimistic_scene("28548", "Gradient", 40254)
        state.clear_optimistic_window()
        state.dreamview_enabled = False
        _push(coord, _frame(0x00, b"\x00\x08\x64\x00\x02"))
        assert state.dreamview_enabled is True
        assert state.active_scene == "28548"

    def test_scene_mode_turns_dreamview_off_and_names_the_scene(self) -> None:
        coord, state = self._h66a0()
        state.dreamview_enabled = True
        _push(coord, GRADIENT)
        assert state.dreamview_enabled is False
        assert state.active_scene_name == "Gradient"
