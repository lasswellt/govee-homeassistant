"""The scene select follows the scene a light reports in its ``aa 05 04`` mode frame.

The light reports the running scene's library ``sceneCode`` in its AWS IoT
status, also for a scene started in the Govee app. The SKU's scene library
(``appsku/v1/light-effect-libraries``) links that code to the Developer API
scene id and paramId. Golden frames below are from an H1AB1 (COB Strip Light 2).
"""

from __future__ import annotations

import asyncio
import math
import time
from contextlib import asynccontextmanager
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import pytest

from custom_components.govee.api.auth import (
    GOVEE_LIGHT_EFFECT_LIBRARY_URL,
    GoveeAuthClient,
    GoveeIotCredentials,
    _parse_light_effect_codes,
)
from custom_components.govee.api.exceptions import GoveeApiError, GoveeAuthError
from custom_components.govee import coordinator as coordinator_module
from custom_components.govee.coordinator import GoveeCoordinator
from custom_components.govee.models import GoveeCapability, GoveeDevice, GoveeDeviceState
from custom_components.govee.models import RGBColor
from custom_components.govee.models.commands import (
    BrightnessCommand,
    ColorCommand,
    DeviceCommand,
    PowerCommand,
    SceneCommand,
    create_dreamview_command,
    create_night_light_command,
)
from custom_components.govee.models.device import (
    CAPABILITY_COLOR_SETTING,
    CAPABILITY_DYNAMIC_SCENE,
    INSTANCE_COLOR_RGB,
    INSTANCE_SCENE,
)
from custom_components.govee.scene_cache import SceneCacheManager

DEV = "AA:BB:CC:DD:EE:FF:00:11"
OTHER = "AA:BB:CC:DD:EE:FF:00:22"
SKU = "H1AB1"
TOKEN = "secret-token-abc123"

# H1AB1 reports, captured after picking the scene in the Govee app.
AURORA_FRAME = "aa05044c400000000000000000000000000000a7"  # sceneCode 16460
# H1AB1 report while Forest runs after a Developer API scene command: code 100,
# not Forest's library code 16461, so it must leave the state alone.
API_STARTED_FRAME = "aa050464000000000000000000000000000000cf"
# H1AB1 after a solid colour (red) in the app, and after music mode on the
# light's own microphone.
COLOR_FRAME = "aa051500000000000000000000000000000000ba"
MUSIC_FRAME = "aa051305630500ff000000000000000000000020"

LIBRARY = {
    16460: ((30493, 42613),),  # Aurora
    16461: ((30494, 42614),),  # Forest
    1: ((30522, 42642),),  # Sunset (built in)
}
SCENES = [
    {"name": "Aurora", "value": {"id": 30493, "paramId": 42613}},
    {"name": "Forest", "value": {"id": 30494, "paramId": 42614}},
    {"name": "Sunset", "value": {"id": 30522, "paramId": 42642}},
]

_POWER = GoveeCapability(type="devices.capabilities.on_off", instance="powerSwitch", parameters={})
_SCENE = GoveeCapability(type=CAPABILITY_DYNAMIC_SCENE, instance=INSTANCE_SCENE, parameters={})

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


def _frame(code: int, *, mode: int = 0x04) -> bytes:
    body = bytes([0xAA, 0x05, mode, code & 0xFF, code >> 8]).ljust(19, b"\x00")
    checksum = 0
    for byte in body:
        checksum ^= byte
    return body + bytes([checksum])


# --- library parsing and request -------------------------------------------------


def _library_body(*scenes: dict[str, Any]) -> dict[str, Any]:
    return {"status": 200, "data": {"categories": [{"scenes": list(scenes)}]}}


def test_parse_codes_per_variant() -> None:
    """should map every variant's sceneCode to its (sceneId, scenceParamId) candidates."""
    body = _library_body(
        {"sceneId": 30493, "lightEffects": [{"sceneCode": 16460, "scenceParamId": 42613}]},
        {"sceneId": "7", "lightEffects": [{"sceneCode": "8", "scenceParamId": None}, {"sceneCode": 9}]},
    )
    assert _parse_light_effect_codes(body) == {16460: ((30493, 42613),), 8: ((7, None),), 9: ((7, None),)}


def test_parse_skips_junk_and_keeps_every_claim() -> None:
    """should skip malformed entries and code 0, and keep each scene that shares a code, in order."""
    body = {
        "data": {
            "categories": [
                "junk",
                {"scenes": "bad"},
                {
                    "scenes": [
                        None,
                        {"sceneId": None, "lightEffects": [{"sceneCode": 1}]},
                        {"sceneId": 5, "lightEffects": "bad"},
                        {
                            "sceneId": 6,
                            "lightEffects": [
                                None,
                                {"sceneCode": 0},
                                {"sceneCode": True},
                                {"sceneCode": 2},
                                {"sceneCode": 2},
                            ],
                        },
                        {"sceneId": 7, "lightEffects": [{"sceneCode": 2}]},
                    ]
                },
            ]
        }
    }
    assert _parse_light_effect_codes(body) == {2: ((6, None), (7, None))}


def test_parse_scene_level_code_as_fallback() -> None:
    """should use a scene's own sceneCode only when no variant anywhere claimed it."""
    body = _library_body(
        {"sceneId": 1, "sceneCode": 11, "lightEffects": [{"sceneCode": 11, "scenceParamId": 101}]},
        {"sceneId": 2, "sceneCode": 22, "lightEffects": [{"sceneCode": 0, "scenceParamId": 202}]},
        {"sceneId": 3, "sceneCode": 33},
        {"sceneId": 4, "sceneCode": 0, "lightEffects": [{"sceneCode": 0}]},
        {"sceneId": 5, "sceneCode": 44},
        {"sceneId": 6, "lightEffects": [{"sceneCode": 44, "scenceParamId": 606}]},
        {"sceneId": 7, "sceneCode": 33},
        {"sceneId": 3, "sceneCode": 33},
    )
    assert _parse_light_effect_codes(body) == {
        11: ((1, 101),),
        22: ((2, 202),),
        33: ((3, None), (7, None)),
        44: ((6, 606),),
    }


@pytest.mark.parametrize("data", [None, [], {"data": None}, {"data": {}}, {"data": {"categories": "x"}}])
def test_parse_bad_shapes(data: Any) -> None:
    """should return {} for bodies of the wrong shape."""
    assert _parse_light_effect_codes(data) == {}


@asynccontextmanager
async def _cm(value: Any):  # type: ignore[no-untyped-def]
    yield value


def _response(status: int, body: Any = None, *, json_error: bool = False) -> MagicMock:
    response = MagicMock()
    response.status = status
    if json_error:
        response.json = AsyncMock(side_effect=ValueError("not json"))
    else:
        response.json = AsyncMock(return_value=body)
    return response


def _auth(response: MagicMock, captured: dict[str, Any] | None = None) -> GoveeAuthClient:
    session = MagicMock(spec=aiohttp.ClientSession)

    def _get(url: str, *, headers: dict[str, str] | None = None, params: Any = None, **_kw: Any):  # type: ignore[no-untyped-def]
        if captured is not None:
            captured.update(url=url, headers=headers, params=params)
        return _cm(response)

    session.get = _get
    return GoveeAuthClient(session=session)


async def test_request_shape() -> None:
    """should GET the library URL for the SKU with Bearer headers."""
    captured: dict[str, Any] = {}
    body = _library_body({"sceneId": 30493, "lightEffects": [{"sceneCode": 16460, "scenceParamId": 42613}]})
    client = _auth(_response(200, body), captured)

    assert await client.fetch_light_effect_library(TOKEN, SKU) == {16460: ((30493, 42613),)}

    assert captured["url"] == GOVEE_LIGHT_EFFECT_LIBRARY_URL
    assert captured["params"] == {"sku": SKU}
    assert captured["headers"]["Authorization"] == f"Bearer {TOKEN}"


async def test_http_401_raises_auth_error() -> None:
    """should raise GoveeAuthError on HTTP 401 so the BFF call can log in again."""
    with pytest.raises(GoveeAuthError):
        await _auth(_response(401, {"message": "expired"})).fetch_light_effect_library(TOKEN, SKU)


async def test_http_500_raises_api_error_with_code() -> None:
    """should raise GoveeApiError carrying the HTTP status."""
    with pytest.raises(GoveeApiError) as err:
        await _auth(_response(500, {"message": "down"})).fetch_light_effect_library(TOKEN, SKU)
    assert err.value.code == 500


async def test_non_json_body_raises_api_error() -> None:
    """should raise GoveeApiError for a 200 body that is not JSON."""
    with pytest.raises(GoveeApiError):
        await _auth(_response(200, json_error=True)).fetch_light_effect_library(TOKEN, SKU)


async def test_in_body_error_raises_api_error() -> None:
    """should raise GoveeApiError for an error envelope under HTTP 200."""
    with pytest.raises(GoveeApiError):
        await _auth(_response(200, {"status": 500, "message": "boom"})).fetch_light_effect_library(TOKEN, SKU)


# --- frame decoder and state ------------------------------------------------------


class TestDecoder:
    def test_golden_frames(self) -> None:
        decode = GoveeDeviceState.mode_report_from_frames
        assert decode([bytes.fromhex(AURORA_FRAME)]) == (0x04, 16460)
        assert decode([bytes.fromhex(API_STARTED_FRAME)]) == (0x04, 100)
        assert decode([bytes.fromhex(COLOR_FRAME)]) == (0x15, 0)
        assert decode([bytes.fromhex(MUSIC_FRAME)]) == (0x13, 0x6305)

    def test_first_mode_frame_wins_after_other_frames(self) -> None:
        other = bytes.fromhex("aa11001e0f0f00ff320000000000000000000068")
        assert GoveeDeviceState.mode_report_from_frames([other, _frame(1), _frame(2)]) == (0x04, 1)

    def test_invalid_frames_ignored(self) -> None:
        bad_sum = bytearray(_frame(5))
        bad_sum[19] ^= 0xFF
        frames = [bytes(bad_sum), _frame(5)[:19], _frame(5) + b"\x00", b"\xab" + _frame(5)[1:], b""]
        assert GoveeDeviceState.mode_report_from_frames(frames) is None


class TestClearReportedScene:
    def test_clears_active_and_keeps_last(self) -> None:
        state = GoveeDeviceState.create_empty(DEV)
        state.apply_reported_scene("30493", "Aurora", 42613)
        assert state.clear_reported_scene() is True
        assert (state.active_scene, state.active_scene_name, state.active_scene_param_id) == (None, None, None)
        assert (state.last_scene_id, state.last_scene_name) == ("30493", "Aurora")

    def test_nothing_to_clear(self) -> None:
        assert GoveeDeviceState.create_empty(DEV).clear_reported_scene() is False

    @pytest.mark.parametrize(
        "field, value",
        [("active_scene", "1"), ("active_scene_name", "x"), ("active_scene_param_id", 2), ("active_diy_scene", "9")],
    )
    def test_any_leftover_field_is_cleared(self, field: str, value: Any) -> None:
        state = GoveeDeviceState.create_empty(DEV)
        setattr(state, field, value)
        assert state.clear_reported_scene() is True
        assert getattr(state, field) is None

    def test_colour_report_ends_music_mode(self) -> None:
        state = GoveeDeviceState.create_empty(DEV)
        state.music_mode_enabled, state.music_mode_value, state.music_mode_name = True, 3, "Energic"
        assert state.clear_reported_scene() is True
        assert (state.music_mode_enabled, state.music_mode_value, state.music_mode_name) == (False, None, None)

    @pytest.mark.parametrize("field, value", [("music_mode_value", 3), ("music_mode_name", "Energic")])
    def test_leftover_music_field_is_cleared(self, field: str, value: Any) -> None:
        state = GoveeDeviceState.create_empty(DEV)
        setattr(state, field, value)
        assert state.clear_reported_scene() is True
        assert getattr(state, field) is None

    def test_music_report_keeps_music_mode(self) -> None:
        state = GoveeDeviceState.create_empty(DEV)
        state.music_mode_enabled, state.music_mode_value = True, 3
        state.active_diy_scene = "9"
        assert state.clear_reported_scene(music=True) is True
        assert (state.music_mode_enabled, state.music_mode_value) == (True, 3)
        assert state.active_diy_scene is None
        assert state.clear_reported_scene(music=True) is False


class TestApplyReportedScene:
    def test_sets_scene_and_clears_other_modes(self) -> None:
        state = GoveeDeviceState.create_empty(DEV)
        state.active_diy_scene = "9"
        state.music_mode_enabled = True
        state.music_mode_value = 3
        state.music_mode_name = "Rolling"

        assert state.apply_reported_scene("30493", "Aurora", 42613) is True

        assert (state.active_scene, state.active_scene_name, state.active_scene_param_id) == ("30493", "Aurora", 42613)
        assert (state.last_scene_id, state.last_scene_name, state.last_scene_param_id) == ("30493", "Aurora", 42613)
        assert state.active_diy_scene is None
        assert state.music_mode_enabled is False
        assert state.music_mode_value is None
        assert state.music_mode_name is None
        assert state.last_optimistic_update is None

    def test_unchanged_returns_false(self) -> None:
        state = GoveeDeviceState.create_empty(DEV)
        state.apply_reported_scene("30493", "Aurora", 42613)
        assert state.apply_reported_scene("30493", "Aurora", 42613) is False
        assert state.apply_reported_scene("30493", None, 42613) is False
        assert state.active_scene_name == "Aurora"

    def test_name_learned_later_is_picked_up(self) -> None:
        state = GoveeDeviceState.create_empty(DEV)
        state.apply_reported_scene("30493", None, 42613)
        assert state.apply_reported_scene("30493", "Aurora", 42613) is True
        assert state.active_scene_name == state.last_scene_name == "Aurora"

    def test_new_scene_without_name_drops_old_name(self) -> None:
        state = GoveeDeviceState.create_empty(DEV)
        state.apply_reported_scene("30493", "Aurora", 42613)
        assert state.apply_reported_scene("7", None, None) is True
        assert state.active_scene_name is None

    def test_ends_dreamview(self) -> None:
        state = GoveeDeviceState.create_empty(DEV)
        state.apply_reported_scene("30493", "Aurora", 42613)
        state.dreamview_enabled = True
        assert state.apply_reported_scene("30493", "Aurora", 42613) is True
        assert state.dreamview_enabled is False

    def test_other_variant_or_lingering_mode_is_a_change(self) -> None:
        state = GoveeDeviceState.create_empty(DEV)
        state.apply_reported_scene("30493", "Aurora", 42613)
        assert state.apply_reported_scene("30493", "Aurora", 1) is True
        state.music_mode_enabled = True
        assert state.apply_reported_scene("30493", "Aurora", 1) is True
        state.active_diy_scene = "4"
        assert state.apply_reported_scene("30493", "Aurora", 1) is True


def test_cached_scenes_never_fetches() -> None:
    cache = SceneCacheManager(MagicMock())
    assert cache.cached_scenes(DEV) == []
    cache._scene_cache[DEV] = (0.0, SCENES)
    assert cache.cached_scenes(DEV) == SCENES


# --- coordinator ------------------------------------------------------------------


def _coordinator(iot: GoveeIotCredentials | None = CREDS) -> tuple[GoveeCoordinator, list[Any]]:
    entry = MagicMock()
    entry.entry_id = "scene_frames_entry"
    entry.options = {}
    entry.data = {}
    pending: list[Any] = []
    entry.async_create_background_task = lambda hass, coro, name=None, **kw: pending.append(coro)
    coord = GoveeCoordinator(
        hass=MagicMock(), config_entry=entry, api_client=MagicMock(), iot_credentials=iot, poll_interval=60
    )
    coord.async_set_updated_data = MagicMock()  # type: ignore[method-assign]
    return coord, pending


def _add(
    coord: GoveeCoordinator,
    device_id: str = DEV,
    *,
    sku: str = SKU,
    caps: tuple[GoveeCapability, ...] = (_POWER, _SCENE),
    is_group: bool = False,
) -> GoveeDeviceState:
    device = GoveeDevice(
        device_id=device_id,
        sku=sku,
        name="Strip",
        device_type="devices.types.light",
        capabilities=caps,
        is_group=is_group,
    )
    coord._devices[device_id] = device
    state = GoveeDeviceState.create_empty(device_id)
    state.power_state = True
    coord._states[device_id] = state
    coord._ensure_transport_health(device_id)
    return state


def _push(coord: GoveeCoordinator, frame: bytes | str, device_id: str = DEV) -> None:
    hex_frame = frame if isinstance(frame, str) else frame.hex()
    coord._on_mqtt_state_update(device_id, {"onOff": 1, "_op_frames": [hex_frame]})


async def _drain(pending: list[Any]) -> None:
    while pending:
        await pending.pop(0)


class TestCoordinatorWithLibrary:
    def _ready(self) -> tuple[GoveeCoordinator, GoveeDeviceState]:
        coord, _ = _coordinator()
        state = _add(coord)
        coord._scene_codes[SKU] = dict(LIBRARY)
        coord._scene_cache._scene_cache[DEV] = (time.monotonic(), SCENES)
        return coord, state

    def test_app_started_scene_is_adopted(self) -> None:
        coord, state = self._ready()
        _push(coord, AURORA_FRAME)
        assert (state.active_scene, state.active_scene_name, state.active_scene_param_id) == ("30493", "Aurora", 42613)
        coord.async_set_updated_data.assert_called()

    def test_api_started_code_leaves_scene_alone(self) -> None:
        coord, state = self._ready()
        state.active_scene, state.active_scene_name, state.active_scene_param_id = "30494", "Forest", 42614
        _push(coord, API_STARTED_FRAME)
        assert (state.active_scene, state.active_scene_name) == ("30494", "Forest")

    @pytest.mark.parametrize("frame", [AURORA_FRAME, COLOR_FRAME])
    def test_report_inside_optimistic_grace_is_ignored(self, frame: str) -> None:
        coord, state = self._ready()
        state.apply_optimistic_scene("30494", "Forest", 42614)
        _push(coord, frame)
        assert state.active_scene == "30494"

    @pytest.mark.parametrize("frame", [COLOR_FRAME, MUSIC_FRAME])
    def test_colour_or_music_report_clears_scene(self, frame: str) -> None:
        coord, state = self._ready()
        _push(coord, AURORA_FRAME)
        coord.async_set_updated_data.reset_mock()
        _push(coord, frame)
        assert state.active_scene is None
        assert state.last_scene_name == "Aurora"
        coord.async_set_updated_data.assert_called()

    @pytest.mark.parametrize("frame, music_stays", [(COLOR_FRAME, False), (MUSIC_FRAME, True)])
    def test_mode_report_ends_diy_and_music_only_on_colour(self, frame: str, music_stays: bool) -> None:
        coord, state = self._ready()
        state.active_diy_scene = "9"
        state.music_mode_enabled = True
        _push(coord, frame)
        assert state.active_diy_scene is None
        assert state.music_mode_enabled is music_stays

    def test_push_without_mode_report_changes_nothing(self) -> None:
        coord, state = self._ready()
        _push(coord, AURORA_FRAME)
        coord._on_mqtt_state_update(DEV, {"onOff": 1})
        _push(coord, "aa11001e0f0f00ff320000000000000000000068")
        assert state.active_scene == "30493"

    def test_unseen_mode_and_zero_scene_code_change_nothing(self) -> None:
        coord, state = self._ready()
        _push(coord, AURORA_FRAME)
        _push(coord, _frame(0, mode=0x02))
        _push(coord, _frame(0))
        assert state.active_scene == "30493"

    def test_colour_report_without_scene_is_quiet(self) -> None:
        coord, state = self._ready()
        state.power_state = True
        _push(coord, COLOR_FRAME)
        coord.async_set_updated_data.reset_mock()
        _push(coord, COLOR_FRAME)
        coord.async_set_updated_data.assert_not_called()

    def test_lowercase_sku_uses_same_library(self) -> None:
        coord, _ = _coordinator()
        state = _add(coord, sku=SKU.lower())
        coord._scene_codes[SKU] = dict(LIBRARY)
        _push(coord, _frame(1))
        assert state.active_scene == "30522"

    def test_group_and_sceneless_devices_ignored(self) -> None:
        coord, _ = _coordinator()
        group = _add(coord, "1234", is_group=True)
        plain = _add(coord, OTHER, caps=(_POWER,))
        coord._scene_codes[SKU] = dict(LIBRARY)
        _push(coord, AURORA_FRAME, "1234")
        _push(coord, AURORA_FRAME, OTHER)
        assert group.active_scene is None
        assert plain.active_scene is None
        assert coord._pending_scene_codes == {}

    @pytest.mark.parametrize("frame", [AURORA_FRAME, COLOR_FRAME, MUSIC_FRAME])
    def test_unverified_model_is_left_alone(self, frame: str) -> None:
        """should neither adopt nor clear a scene on a model whose report no capture confirmed."""
        coord, pending = _coordinator()
        state = _add(coord, OTHER, sku="H6199")
        state.active_scene, state.active_scene_name, state.active_scene_param_id = "30494", "Forest", 42614
        coord._scene_codes["H6199"] = dict(LIBRARY)
        _push(coord, frame, OTHER)
        assert (state.active_scene, state.active_scene_name) == ("30494", "Forest")
        assert coord._pending_scene_codes == {}
        assert pending == []

    def test_shared_code_keeps_the_active_candidate(self) -> None:
        """should keep the active scene when it is one of the scenes sharing the reported code."""
        coord, state = self._ready()
        coord._scene_codes[SKU] = {16460: ((30493, 42613), (30494, 42614))}
        state.active_scene, state.active_scene_name, state.active_scene_param_id = "30494", "Forest", 42614
        state.last_scene_id, state.last_scene_name, state.last_scene_param_id = "30494", "Forest", 42614
        _push(coord, AURORA_FRAME)
        assert (state.active_scene, state.active_scene_name, state.active_scene_param_id) == ("30494", "Forest", 42614)
        assert state.last_scene_name == "Forest"

    def test_shared_code_ends_other_modes_without_switching_scene(self) -> None:
        """should end music mode yet keep the matching active scene."""
        coord, state = self._ready()
        coord._scene_codes[SKU] = {16460: ((30493, 42613), (30494, 42614))}
        state.active_scene, state.active_scene_name, state.active_scene_param_id = "30494", "Forest", 42614
        state.music_mode_enabled = True
        _push(coord, AURORA_FRAME)
        assert state.active_scene == "30494"
        assert state.music_mode_enabled is False

    def test_shared_code_adopts_first_when_active_is_not_a_candidate(self) -> None:
        """should adopt the first scene in library order when the active scene does not share the code."""
        coord, state = self._ready()
        coord._scene_codes[SKU] = {16460: ((30493, 42613), (30494, 42614))}
        state.active_scene, state.active_scene_name, state.active_scene_param_id = "30522", "Sunset", 42642
        _push(coord, AURORA_FRAME)
        assert (state.active_scene, state.active_scene_name) == ("30493", "Aurora")

    def test_shared_code_guess_is_not_kept_to_restore(self) -> None:
        """should show a guessed scene but keep the user's last scene as the one to restore."""
        coord, state = self._ready()
        coord._scene_codes[SKU] = {16460: ((30493, 42613), (30494, 42614))}
        state.last_scene_id, state.last_scene_name, state.last_scene_param_id = "30522", "Sunset", 42642
        _push(coord, AURORA_FRAME)
        assert state.active_scene == "30493"
        assert (state.last_scene_id, state.last_scene_name, state.last_scene_param_id) == ("30522", "Sunset", 42642)

        # The name loads later; the same report must not promote the guess.
        state.active_scene_name = None
        _push(coord, AURORA_FRAME)
        assert state.active_scene_name == "Aurora"
        assert (state.last_scene_id, state.last_scene_name) == ("30522", "Sunset")

    def test_compatible_guess_stays_shown_for_another_shared_code(self) -> None:
        """should keep a displayed guess that a later code also allows, still not remembering it."""
        coord, state = self._ready()
        coord._scene_codes[SKU] = {
            16460: ((30493, 42613), (30494, 42614)),
            1: ((30522, 42642), (30493, 42613)),
        }
        state.last_scene_id = "30522"
        _push(coord, AURORA_FRAME)
        _push(coord, _frame(1))
        assert state.active_scene == "30493"
        assert state.last_scene_id == "30522"
        assert coord._guessed_scenes == {DEV: (30493, 42613)}

    async def test_ha_selection_confirms_a_guessed_scene(self) -> None:
        coord, state = self._ready()
        coord._scene_codes[SKU] = {16460: ((30493, 42613), (30494, 42614))}
        coord._command_confirmer = None
        coord._async_control_tracking_segments = AsyncMock(return_value=True)  # type: ignore[method-assign]
        _push(coord, AURORA_FRAME)
        assert coord._guessed_scenes == {DEV: (30493, 42613)}
        assert await coord.async_control_device(DEV, SceneCommand(scene_id=30493, scene_name="Aurora", param_id=42613))
        assert coord._guessed_scenes == {}

    def test_colour_report_forgets_a_guess(self) -> None:
        coord, state = self._ready()
        coord._scene_codes[SKU] = {16460: ((30493, 42613), (30494, 42614))}
        _push(coord, AURORA_FRAME)
        _push(coord, COLOR_FRAME)
        assert coord._guessed_scenes == {}

    def test_shared_code_other_variant_of_active_scene_is_not_a_match(self) -> None:
        """should match on id and paramId, so a different variant of the active scene is a change."""
        coord, state = self._ready()
        coord._scene_codes[SKU] = {16460: ((30493, 42613), (30494, 42614))}
        state.active_scene, state.active_scene_name, state.active_scene_param_id = "30494", "Forest", 99
        _push(coord, AURORA_FRAME)
        assert state.active_scene == "30493"

    def test_code_matching_active_diy_scene_is_left_alone(self) -> None:
        """should not turn an active DIY scene into a library scene that happens to share its code."""
        coord, state = self._ready()
        state.active_diy_scene = "16460"
        _push(coord, AURORA_FRAME)
        assert state.active_diy_scene == "16460"
        assert state.active_scene is None

    def test_library_scene_still_ends_an_unrelated_diy_scene(self) -> None:
        """should adopt a reported library scene over an active DIY scene with another code."""
        coord, state = self._ready()
        state.active_diy_scene = "777"
        _push(coord, AURORA_FRAME)
        assert state.active_scene == "30493"
        assert state.active_diy_scene is None


class TestSceneName:
    def _coord(self, scenes: list[dict[str, Any]]) -> GoveeCoordinator:
        coord, _ = _coordinator()
        coord._scene_cache._scene_cache[DEV] = (time.monotonic(), scenes)
        return coord

    def test_exact_param_match_beats_first_with_id(self) -> None:
        coord = self._coord(
            [{"name": "A1", "value": {"id": 1, "paramId": 10}}, {"name": "A2", "value": {"id": 1, "paramId": 11}}]
        )
        assert coord._scene_name(DEV, 1, 11) == "A2"

    def test_falls_back_to_first_with_id(self) -> None:
        coord = self._coord(
            [{"name": "A1", "value": {"id": 1, "paramId": 10}}, {"name": "A2", "value": {"id": 1, "paramId": 11}}]
        )
        assert coord._scene_name(DEV, 1, 99) == "A1"

    def test_skips_malformed_and_unknown(self) -> None:
        coord = self._coord(
            [{"name": "x", "value": 5}, {"name": None, "value": {"id": 1, "paramId": 10}}, {"value": {"id": 2}}]
        )
        assert coord._scene_name(DEV, 1, 10) is None
        assert coord._scene_name(DEV, 3, None) is None
        assert coord._scene_name(OTHER, 1, 10) is None


class TestLibraryFetch:
    async def test_first_report_fetches_once_then_applies(self) -> None:
        coord, pending = _coordinator()
        state = _add(coord)
        coord._scene_cache._scene_cache[DEV] = (time.monotonic(), SCENES)
        coord._async_bff_call = AsyncMock(return_value=dict(LIBRARY))  # type: ignore[method-assign]

        _push(coord, AURORA_FRAME)
        _push(coord, _frame(1))
        assert state.active_scene is None
        assert len(pending) == 1

        await _drain(pending)

        assert coord._async_bff_call.await_count == 1
        assert (state.active_scene, state.active_scene_name) == ("30522", "Sunset")
        assert coord._pending_scene_codes == {}
        coord.async_set_updated_data.assert_called()

        _push(coord, AURORA_FRAME)
        assert pending == []
        assert state.active_scene_name == "Aurora"

    async def test_later_colour_report_drops_waiting_code(self) -> None:
        coord, pending = _coordinator()
        state = _add(coord)
        coord._async_bff_call = AsyncMock(return_value=dict(LIBRARY))  # type: ignore[method-assign]
        _push(coord, AURORA_FRAME)
        _push(coord, COLOR_FRAME)
        assert coord._pending_scene_codes == {}
        await _drain(pending)
        assert state.active_scene is None

    async def test_fetch_operation_calls_library_endpoint(self) -> None:
        coord, pending = _coordinator()
        _add(coord)
        coord._async_bff_call = AsyncMock(return_value={})  # type: ignore[method-assign]
        _push(coord, AURORA_FRAME)
        await _drain(pending)

        operation = coord._async_bff_call.await_args.args[0]
        auth = MagicMock()
        auth.fetch_light_effect_library = AsyncMock(return_value={1: ((2, 3),)})
        assert await operation(auth, "tok") == {1: ((2, 3),)}
        auth.fetch_light_effect_library.assert_awaited_once_with("tok", SKU)

    async def test_pending_code_of_other_sku_or_removed_device_kept_or_dropped(self) -> None:
        coord, pending = _coordinator()
        state = _add(coord)
        other = _add(coord, OTHER, sku="H6199")
        coord._pending_scene_codes = {OTHER: 7, "GONE": 1, DEV: 16460}
        coord._scene_code_fetches.add(SKU)
        coord._async_bff_call = AsyncMock(return_value=dict(LIBRARY))  # type: ignore[method-assign]

        await coord._async_fetch_scene_codes(SKU)

        assert state.active_scene == "30493"
        assert other.active_scene is None
        assert coord._pending_scene_codes == {OTHER: 7, "GONE": 1}
        assert pending == []

    async def test_pending_code_inside_hold_or_without_state_not_applied(self) -> None:
        coord, _ = _coordinator()
        state = _add(coord)
        _add(coord, OTHER)
        del coord._states[OTHER]
        state.apply_optimistic_scene("30494", "Forest", 42614)
        coord._scene_report_hold_until[DEV] = time.monotonic() + 60
        coord._pending_scene_codes = {DEV: 16460, OTHER: 1}
        coord._async_bff_call = AsyncMock(return_value=dict(LIBRARY))  # type: ignore[method-assign]

        await coord._async_fetch_scene_codes(SKU)

        assert state.active_scene == "30494"
        assert coord._pending_scene_codes == {}
        coord.async_set_updated_data.assert_not_called()

    async def test_unknown_pending_code_changes_nothing(self) -> None:
        coord, _ = _coordinator()
        state = _add(coord)
        coord._pending_scene_codes = {DEV: 100}
        coord._async_bff_call = AsyncMock(return_value=dict(LIBRARY))  # type: ignore[method-assign]

        await coord._async_fetch_scene_codes(SKU)

        assert state.active_scene is None
        coord.async_set_updated_data.assert_not_called()

    async def test_rejected_token_waits_for_the_retry_delay(self) -> None:
        """should not fetch again on every report while the account login is unavailable."""
        coord, pending = _coordinator()
        state = _add(coord)
        coord._async_bff_call = AsyncMock(return_value=None)  # type: ignore[method-assign]
        _push(coord, AURORA_FRAME)
        await _drain(pending)
        assert SKU not in coord._scene_codes
        assert coord._scene_code_retry_at[SKU] > time.monotonic() + 500

        _push(coord, AURORA_FRAME)
        _push(coord, AURORA_FRAME)
        assert pending == []
        assert coord._async_bff_call.await_count == 1

        coord._scene_code_retry_at[SKU] = time.monotonic() - 1
        coord._async_bff_call = AsyncMock(return_value=dict(LIBRARY))  # type: ignore[method-assign]
        _push(coord, AURORA_FRAME)
        assert len(pending) == 1
        await _drain(pending)
        assert state.active_scene == "30493"

    async def test_failure_is_swallowed_and_retried_after_delay(self) -> None:
        coord, pending = _coordinator()
        state = _add(coord)
        coord._async_bff_call = AsyncMock(side_effect=GoveeApiError("down"))  # type: ignore[method-assign]
        _push(coord, AURORA_FRAME)
        await _drain(pending)
        assert SKU not in coord._scene_codes
        assert coord._scene_code_retry_at[SKU] > time.monotonic() + 500

        _push(coord, AURORA_FRAME)
        assert pending == []

        coord._scene_code_retry_at[SKU] = time.monotonic() - 1
        coord._async_bff_call = AsyncMock(return_value=dict(LIBRARY))  # type: ignore[method-assign]
        _push(coord, AURORA_FRAME)
        await _drain(pending)
        assert state.active_scene == "30493"

    @pytest.mark.parametrize(
        "command",
        [
            ColorCommand(color=RGBColor(0, 255, 0)),
            SceneCommand(scene_id=30494, scene_name="Forest", param_id=42614),
            create_dreamview_command(True),
        ],
    )
    async def test_mode_changing_command_drops_waiting_report(self, command: DeviceCommand) -> None:
        coord, pending = _coordinator()
        state = _add(coord)
        coord._command_confirmer = None
        coord._async_control_tracking_segments = AsyncMock(return_value=True)  # type: ignore[method-assign]
        coord._async_bff_call = AsyncMock(return_value=dict(LIBRARY))  # type: ignore[method-assign]
        _push(coord, AURORA_FRAME)
        assert coord._pending_scene_codes == {DEV: 16460}

        assert await coord.async_control_device(DEV, command) is True

        assert coord._pending_scene_codes == {}
        await _drain(pending)
        assert state.active_scene != "30493"

    @pytest.mark.parametrize(
        "command, success",
        [
            (PowerCommand(power_on=True), True),
            (BrightnessCommand(brightness=40), True),
            (create_night_light_command(True), True),
            (ColorCommand(color=RGBColor(0, 255, 0)), False),
        ],
    )
    async def test_unrelated_or_failed_command_keeps_waiting_report(
        self, command: DeviceCommand, success: bool
    ) -> None:
        """should keep a waiting scene report through a command that leaves the mode alone or fails."""
        coord, pending = _coordinator()
        state = _add(coord)
        coord._command_confirmer = None
        coord._async_control_tracking_segments = AsyncMock(return_value=success)  # type: ignore[method-assign]
        coord._async_bff_call = AsyncMock(return_value=dict(LIBRARY))  # type: ignore[method-assign]
        _push(coord, AURORA_FRAME)

        assert await coord.async_control_device(DEV, command) is success

        assert coord._pending_scene_codes == {DEV: 16460}
        await _drain(pending)
        assert state.active_scene == "30493"

    async def test_pending_code_applied_through_unrelated_optimistic_grace(self) -> None:
        """should adopt a waiting code when only a power/brightness grace is open, not a scene hold."""
        coord, _ = _coordinator()
        state = _add(coord)
        state.apply_optimistic_brightness(40)
        coord._pending_scene_codes = {DEV: 16460}
        coord._async_bff_call = AsyncMock(return_value=dict(LIBRARY))  # type: ignore[method-assign]
        await coord._async_fetch_scene_codes(SKU)
        assert state.active_scene == "30493"

    async def test_scene_reports_held_while_mode_change_in_flight(self) -> None:
        """should ignore a report that arrives while a mode-changing command is still being sent."""
        coord, _ = _coordinator()
        state = _add(coord)
        coord._scene_codes[SKU] = dict(LIBRARY)
        coord._command_confirmer = None
        seen: list[str | None] = []

        async def dispatch(*_args: Any, **_kw: Any) -> bool:
            _push(coord, AURORA_FRAME)
            seen.append(state.active_scene)
            return True

        coord._async_control_tracking_segments = dispatch  # type: ignore[method-assign]
        assert await coord.async_control_device(DEV, ColorCommand(color=RGBColor(0, 255, 0)))
        assert seen == [None]
        assert time.monotonic() < coord._scene_report_hold_until[DEV] < math.inf

    @pytest.mark.parametrize("success", [False, True])
    async def test_library_arriving_during_in_flight_command(self, success: bool) -> None:
        """should keep a waiting report through an in-flight mode change; apply it if the command fails."""
        coord, _ = _coordinator()
        state = _add(coord)
        coord._command_confirmer = None
        coord._pending_scene_codes = {DEV: 16460}
        coord._async_bff_call = AsyncMock(return_value=dict(LIBRARY))  # type: ignore[method-assign]

        async def dispatch(*_args: Any, **_kw: Any) -> bool:
            await coord._async_fetch_scene_codes(SKU)
            assert coord._pending_scene_codes == {DEV: 16460}
            return success

        coord._async_control_tracking_segments = dispatch  # type: ignore[method-assign]
        assert await coord.async_control_device(DEV, ColorCommand(color=RGBColor(0, 255, 0))) is success
        assert coord._pending_scene_codes == {}
        assert state.active_scene == (None if success else "30493")

    @pytest.mark.parametrize("results", [(True, False), (False, True), (False, False), (True, True)])
    async def test_overlapping_mode_changes_settle_after_the_last(self, results: tuple[bool, bool]) -> None:
        """should hold reports until both overlapping commands end; any success starts the timed hold."""
        coord, _ = _coordinator()
        state = _add(coord)
        coord._scene_codes[SKU] = dict(LIBRARY)
        coord._command_confirmer = None
        release = [asyncio.Event(), asyncio.Event()]
        calls = iter(range(2))

        async def dispatch(*_args: Any, **_kw: Any) -> bool:
            index = next(calls)
            await release[index].wait()
            return results[index]

        coord._async_control_tracking_segments = dispatch  # type: ignore[method-assign]
        command = ColorCommand(color=RGBColor(0, 255, 0))
        first = asyncio.ensure_future(coord.async_control_device(DEV, command))
        second = asyncio.ensure_future(coord.async_control_device(DEV, command))
        await asyncio.sleep(0)
        release[0].set()
        assert await first is results[0]
        assert coord._scene_report_hold_until[DEV] == math.inf
        release[1].set()
        assert await second is results[1]

        assert coord._mode_changes_in_flight == {}
        if any(results):
            assert time.monotonic() < coord._scene_report_hold_until[DEV] < math.inf
        else:
            assert DEV not in coord._scene_report_hold_until
            _push(coord, AURORA_FRAME)
            assert state.active_scene == "30493"

    @pytest.mark.parametrize("frame, kept", [(COLOR_FRAME, None), (AURORA_FRAME, 16460), (_frame(0), None)])
    async def test_newest_report_in_flight_decides_the_replay(self, frame: bytes | str, kept: int | None) -> None:
        """should let a report that arrives during an in-flight command replace or drop the waiting one."""
        coord, pending = _coordinator()
        state = _add(coord)
        coord._command_confirmer = None
        coord._pending_scene_codes = {DEV: 1}
        coord._async_bff_call = AsyncMock(return_value=dict(LIBRARY))  # type: ignore[method-assign]

        async def dispatch(*_args: Any, **_kw: Any) -> bool:
            _push(coord, frame)
            assert coord._pending_scene_codes.get(DEV) == kept
            await coord._async_fetch_scene_codes(SKU)
            return False

        coord._async_control_tracking_segments = dispatch  # type: ignore[method-assign]
        assert await coord.async_control_device(DEV, ColorCommand(color=RGBColor(0, 255, 0))) is False
        assert state.active_scene == ("30493" if kept else None)
        for coro in pending:
            coro.close()

    @pytest.mark.parametrize("frame, music_stays", [(COLOR_FRAME, False), (MUSIC_FRAME, True)])
    async def test_failed_change_replays_a_colour_or_music_report(self, frame: str, music_stays: bool) -> None:
        """should clear a displayed scene after a failed command when the light reported colour or music meanwhile."""
        coord, state = TestCoordinatorWithLibrary()._ready()
        coord._command_confirmer = None
        _push(coord, AURORA_FRAME)
        state.music_mode_enabled = True

        async def dispatch(*_args: Any, **_kw: Any) -> bool:
            _push(coord, frame)
            return False

        coord._async_control_tracking_segments = dispatch  # type: ignore[method-assign]
        assert await coord.async_control_device(DEV, ColorCommand(color=RGBColor(0, 255, 0))) is False
        assert state.active_scene is None
        assert state.music_mode_enabled is music_stays
        assert coord._pending_scene_clears == {}

    async def test_newer_scene_report_replaces_a_waiting_clear(self) -> None:
        coord, state = TestCoordinatorWithLibrary()._ready()
        coord._command_confirmer = None

        async def dispatch(*_args: Any, **_kw: Any) -> bool:
            _push(coord, COLOR_FRAME)
            _push(coord, AURORA_FRAME)
            return False

        coord._async_control_tracking_segments = dispatch  # type: ignore[method-assign]
        assert await coord.async_control_device(DEV, ColorCommand(color=RGBColor(0, 255, 0))) is False
        assert state.active_scene == "30493"

    async def test_successful_change_discards_a_waiting_clear(self) -> None:
        coord, state = TestCoordinatorWithLibrary()._ready()
        coord._command_confirmer = None
        _push(coord, AURORA_FRAME)

        async def dispatch(*_args: Any, **_kw: Any) -> bool:
            _push(coord, COLOR_FRAME)
            return True

        coord._async_control_tracking_segments = dispatch  # type: ignore[method-assign]
        assert await coord.async_control_device(DEV, SceneCommand(scene_id=30493, scene_name="Aurora", param_id=42613))
        assert coord._pending_scene_clears == {}
        assert state.active_scene == "30493"

    def test_replay_of_a_clear_waits_for_the_hold_and_needs_state(self) -> None:
        coord, state = TestCoordinatorWithLibrary()._ready()
        _push(coord, AURORA_FRAME)
        coord._pending_scene_clears[DEV] = 0x15
        coord._scene_report_hold_until[DEV] = time.monotonic() + 60
        coord._replay_pending_scene(DEV)
        assert state.active_scene == "30493"
        del coord._scene_report_hold_until[DEV]
        coord._replay_pending_scene("missing")
        coord._replay_pending_scene(DEV)
        assert state.active_scene is None
        coord._pending_scene_clears[DEV] = 0x15
        coord._replay_pending_scene(DEV)
        assert coord._pending_scene_clears == {}

    @pytest.mark.parametrize("frame, kept", [(COLOR_FRAME, None), (AURORA_FRAME, 16460), (_frame(0), None)])
    def test_report_in_unrelated_grace_keeps_the_waiting_report_current(
        self, frame: bytes | str, kept: int | None
    ) -> None:
        """should update a waiting report during a power/brightness grace without changing what HA shows."""
        coord, pending = _coordinator()
        state = _add(coord)
        coord._pending_scene_codes = {DEV: 1}
        state.apply_optimistic_brightness(40)
        _push(coord, frame)
        assert coord._pending_scene_codes.get(DEV) == kept
        assert state.active_scene is None
        for coro in pending:
            coro.close()

    def test_push_without_mode_report_in_unrelated_grace_keeps_the_waiting_report(self) -> None:
        coord, _ = _coordinator()
        state = _add(coord)
        coord._pending_scene_codes = {DEV: 1}
        state.apply_optimistic_brightness(40)
        _push(coord, "aa11001e0f0f00ff320000000000000000000068")
        assert coord._pending_scene_codes == {DEV: 1}

    def test_report_in_unrelated_grace_with_library_loaded_is_not_kept(self) -> None:
        coord, state = TestCoordinatorWithLibrary()._ready()
        coord._pending_scene_codes = {DEV: 1}
        state.apply_optimistic_brightness(40)
        _push(coord, AURORA_FRAME)
        assert coord._pending_scene_codes == {}
        assert state.active_scene is None

    def test_report_in_flight_without_library_schedules_fetch_and_ignores_other_frames(self) -> None:
        coord, pending = _coordinator()
        _add(coord)
        coord._mode_changes_in_flight[DEV] = coordinator_module._ModeChangeFlight(previous_hold=None, count=1)
        coord._on_mqtt_state_update(DEV, {"onOff": 1})
        assert coord._pending_scene_codes == {}
        _push(coord, AURORA_FRAME)
        assert coord._pending_scene_codes == {DEV: 16460}
        assert len(pending) == 1
        pending.pop().close()

    async def test_passthrough_success_during_another_in_flight_change_keeps_the_hold_open(self) -> None:
        coord, _ = _coordinator()
        _add(coord)
        flight = coordinator_module._ModeChangeFlight(previous_hold=None, count=1)
        coord._mode_changes_in_flight[DEV] = flight
        coord._scene_report_hold_until[DEV] = math.inf
        coord._note_scene_superseded(DEV)
        assert flight.succeeded is True
        assert coord._scene_report_hold_until[DEV] == math.inf

    def test_replay_waits_for_library_and_hold(self) -> None:
        """should leave a kept report alone without a loaded library or while a hold runs."""
        coord, _ = _coordinator()
        state = _add(coord)
        coord._replay_pending_scene(DEV)
        coord._pending_scene_codes = {DEV: 16460}
        coord._replay_pending_scene(DEV)
        assert coord._pending_scene_codes == {DEV: 16460}
        coord._scene_codes[SKU] = dict(LIBRARY)
        coord._scene_report_hold_until[DEV] = time.monotonic() + 60
        coord._replay_pending_scene(DEV)
        assert coord._pending_scene_codes == {DEV: 16460}
        assert state.active_scene is None
        del coord._scene_report_hold_until[DEV]
        coord._replay_pending_scene(DEV)
        assert state.active_scene == "30493"

    @pytest.mark.parametrize("previous", [None, 123.0])
    async def test_failed_or_raising_mode_change_restores_previous_hold(self, previous: float | None) -> None:
        coord, _ = _coordinator()
        _add(coord)
        coord._command_confirmer = None
        if previous is not None:
            coord._scene_report_hold_until[DEV] = previous
        coord._async_control_tracking_segments = AsyncMock(return_value=False)  # type: ignore[method-assign]
        assert await coord.async_control_device(DEV, ColorCommand(color=RGBColor(0, 255, 0))) is False
        assert coord._scene_report_hold_until.get(DEV) == previous

        coord._async_control_tracking_segments = AsyncMock(side_effect=RuntimeError("boom"))  # type: ignore[method-assign]
        with pytest.raises(RuntimeError):
            await coord.async_control_device(DEV, ColorCommand(color=RGBColor(0, 255, 0)))
        assert coord._scene_report_hold_until.get(DEV) == previous

    @pytest.mark.parametrize("path", ["diy", "music", "dreamview"])
    async def test_passthrough_fallback_supersedes_waiting_report(self, path: str) -> None:
        """should drop a waiting code and hold reports after a successful BLE passthrough mode change."""
        coord, _ = _coordinator()
        _add(coord)
        coord._pending_scene_codes = {DEV: 16460}
        ble = MagicMock()
        ble.available = True
        ble.async_send_diy_scene = AsyncMock(return_value=True)
        ble.async_send_music_mode = AsyncMock(return_value=True)
        ble.async_send_dreamview = AsyncMock(return_value=True)
        coord._ble_manager = ble
        coord.async_control_device = AsyncMock(return_value=False)  # type: ignore[method-assign]
        coord._rest_disable_music_mode = AsyncMock(return_value=False)  # type: ignore[method-assign]
        if path == "diy":
            assert await coord.async_send_diy_scene(DEV, 9, "Mine") is True
        elif path == "music":
            assert await coord.async_send_music_mode(DEV, True) is True
        else:
            assert await coord.async_send_dreamview(DEV, True) is True
        assert coord._pending_scene_codes == {}
        assert coord._scene_reports_held(DEV)

    async def test_scene_reports_held_after_ha_mode_change_despite_unrelated_push(self) -> None:
        """should ignore reported scenes for the grace window after an HA mode change, even past other pushes."""
        coord, _ = _coordinator()
        state = _add(coord)
        coord._scene_codes[SKU] = dict(LIBRARY)
        coord._command_confirmer = None
        coord._async_control_tracking_segments = AsyncMock(return_value=True)  # type: ignore[method-assign]
        state.active_scene, state.active_scene_name, state.active_scene_param_id = "30494", "Forest", 42614

        assert await coord.async_control_device(DEV, SceneCommand(scene_id=30494, scene_name="Forest", param_id=42614))
        coord._on_mqtt_state_update(DEV, {"onOff": 1})
        _push(coord, AURORA_FRAME)
        assert state.active_scene == "30494"

        coord._scene_report_hold_until[DEV] = time.monotonic() - 1
        _push(coord, AURORA_FRAME)
        assert state.active_scene == "30493"

    async def test_unrelated_command_sets_no_hold(self) -> None:
        coord, _ = _coordinator()
        _add(coord)
        coord._command_confirmer = None
        coord._async_control_tracking_segments = AsyncMock(return_value=True)  # type: ignore[method-assign]
        assert await coord.async_control_device(DEV, BrightnessCommand(brightness=40))
        assert coord._scene_report_hold_until == {}

    async def test_waiting_code_not_applied_during_hold(self) -> None:
        coord, _ = _coordinator()
        state = _add(coord)
        coord._pending_scene_codes = {DEV: 16460}
        coord._scene_report_hold_until[DEV] = time.monotonic() + 60
        coord._async_bff_call = AsyncMock(return_value=dict(LIBRARY))  # type: ignore[method-assign]
        await coord._async_fetch_scene_codes(SKU)
        assert state.active_scene is None
        assert coord._pending_scene_codes == {}

    @pytest.mark.parametrize("waiting, sends", [(True, True), (False, False)])
    async def test_clear_scene_exits_a_scene_still_waiting_for_its_library(self, waiting: bool, sends: bool) -> None:
        """should send the exit command for "None" when a reported scene is still waiting for its library."""
        coord, _ = _coordinator()
        rgb = GoveeCapability(type=CAPABILITY_COLOR_SETTING, instance=INSTANCE_COLOR_RGB, parameters={})
        state = _add(coord, caps=(_POWER, _SCENE, rgb))
        state.color = RGBColor(0, 255, 0)
        if waiting:
            coord._pending_scene_codes = {DEV: 16460}
        coord.async_control_device = AsyncMock(return_value=True)  # type: ignore[method-assign]
        assert await coord.async_clear_scene(DEV) is True
        assert coord.async_control_device.await_count == (1 if sends else 0)

    @pytest.mark.parametrize("frame", [_frame(0), _frame(0, mode=0x02)])
    async def test_newer_report_without_a_scene_drops_waiting_code(self, frame: bytes) -> None:
        """should drop a waiting code when a newer report has no applicable scene, without clearing state."""
        coord, pending = _coordinator()
        state = _add(coord)
        state.active_scene, state.active_scene_name, state.active_scene_param_id = "30522", "Sunset", 42642
        coord._async_bff_call = AsyncMock(return_value=dict(LIBRARY))  # type: ignore[method-assign]
        _push(coord, AURORA_FRAME)
        assert coord._pending_scene_codes == {DEV: 16460}

        _push(coord, frame)

        assert coord._pending_scene_codes == {}
        await _drain(pending)
        assert state.active_scene == "30522"

    @pytest.mark.parametrize("library", [{}, None])
    async def test_empty_library_is_not_cached(self, library: dict[int, Any] | None) -> None:
        """should retry an empty library after the delay instead of caching it for the whole load."""
        coord, pending = _coordinator()
        state = _add(coord)
        coord._async_bff_call = AsyncMock(return_value=library)  # type: ignore[method-assign]
        _push(coord, AURORA_FRAME)
        await _drain(pending)
        assert SKU not in coord._scene_codes
        assert SKU not in coord._scene_code_fetches
        assert coord._scene_code_retry_at[SKU] > time.monotonic() + 500
        assert state.active_scene is None

    def test_no_credentials_or_shutdown_schedules_nothing(self) -> None:
        coord, pending = _coordinator(None)
        _add(coord)
        _push(coord, AURORA_FRAME)
        assert pending == []
        assert coord._pending_scene_codes == {DEV: 16460}

        coord, pending = _coordinator()
        _add(coord)
        coord._shut_down = True
        _push(coord, AURORA_FRAME)
        assert pending == []
