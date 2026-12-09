"""DIYs only the Govee app lists (#314 H61D3, #298 H7087): parsing, frames and how they start."""

from __future__ import annotations

import base64
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.govee.api.auth import _parse_account_diys
from custom_components.govee.api.ble_packet import build_diy_effect_packets, build_diy_scene_packet, build_packet
from custom_components.govee.ble_passthrough import BlePassthroughManager
from custom_components.govee.models import DIYSceneCommand
from custom_components.govee.models.account_diy import AccountDiy
from custom_components.govee.models.device import CAPABILITY_DYNAMIC_SCENE, DEVICE_TYPE_LIGHT
from tests.test_cov_coordinator_control import _add, _ble_manager, _coordinator, _sent
from tests.test_cov_switch import _cap, _device

DEV = "AA:BB:CC:DD:EE:FF:61:D3"
EFFECT = base64.b64encode(bytes([0x99, *range(1, 21)])).decode()  # 20 effect bytes after the dropped one


class TestParser:
    def test_real_and_fallback_field_names(self) -> None:
        data = {
            "data": {
                "diys": [
                    {
                        "groupName": "g",
                        "diys": [
                            {"diyCode": 7, "diyName": " Fire ", "effectStr": "AQID", "effectType": 2},
                            {"code": "8", "name": "Snow", "diyOpCodeBase64": "BAU="},
                            {"code": 9, "name": "", "effectStr": ""},
                            {"code": 7, "name": "duplicate"},
                            {"name": "no code"},
                            "junk",
                        ],
                    }
                ]
            }
        }
        assert _parse_account_diys(data) == [
            AccountDiy(code=7, name="Fire", effect="AQID", effect_type=2),
            AccountDiy(code=8, name="Snow", effect="BAU="),
            AccountDiy(code=9, name="DIY 9"),
        ]


class TestFrames:
    def test_layout(self) -> None:
        frames = build_diy_effect_packets(0x1234, EFFECT)
        payload = [0x01, 0x02, 0x04, *range(1, 21)]  # 23 bytes: two chunks
        assert frames == [
            build_packet([0xA3, 0x00, *payload[:17]]),
            build_packet([0xA3, 0xFF, *payload[17:]]),
            build_diy_scene_packet(0x1234),
            build_packet([0xAA, 0x05, 0x01]),
        ]
        assert all(len(f) == 20 for f in frames)
        assert frames[2][:5] == bytes([0x33, 0x05, 0x0A, 0x34, 0x12])

    def test_single_chunk_is_marked_last(self) -> None:
        frames = build_diy_effect_packets(1, base64.b64encode(b"\x00\x0a\x0b").decode())
        assert frames[0] == build_packet([0xA3, 0xFF, 0x01, 0x02, 0x04, 0x0A, 0x0B])
        assert len(frames) == 3

    @pytest.mark.parametrize("effect", ["", "not base64!", "===="])
    def test_unusable_effect(self, effect: str) -> None:
        assert build_diy_effect_packets(1, effect) == []

    @pytest.mark.asyncio
    async def test_passthrough_sends_all_frames_in_one_message(self) -> None:
        manager = BlePassthroughManager.__new__(BlePassthroughManager)
        manager.async_send_ble_packet = AsyncMock(return_value=True)  # type: ignore[method-assign]
        assert await manager.async_send_diy_effect(DEV, "H61D3", 5, EFFECT) is True
        call = manager.async_send_ble_packet.await_args
        assert call is not None
        assert [base64.b64decode(p) for p in call.args[2]] == build_diy_effect_packets(5, EFFECT)

        manager.async_send_ble_packet.reset_mock()
        assert await manager.async_send_diy_effect(DEV, "H61D3", 5, "") is False
        manager.async_send_ble_packet.assert_not_awaited()


def _setup(*, mqtt: bool = True, effect_ok: bool = True, rest_ok: bool = True, packet_ok: bool = True) -> Any:
    coord = _coordinator()
    state = _add(coord, _device(DEV, "H61D3", "Strip", DEVICE_TYPE_LIGHT, _cap(CAPABILITY_DYNAMIC_SCENE, "diyScene")))
    manager = _ble_manager(available=mqtt, result=packet_ok)
    manager.async_send_diy_effect = AsyncMock(return_value=effect_ok)
    coord._ble_manager = manager
    coord._api_client.control_device = AsyncMock(return_value=rest_ok)
    coord._scene_cache._account_diys[DEV] = {
        41: AccountDiy(code=41, name="Fire", effect=EFFECT),
        42: AccountDiy(code=42, name="Plain"),
    }
    return coord, state, manager


class TestStartingAnAppDiy:
    @pytest.mark.asyncio
    async def test_effect_frames_first(self) -> None:
        coord, state, manager = _setup()
        assert await coord.async_send_diy_scene(DEV, 41, "Fire") is True
        manager.async_send_diy_effect.assert_awaited_once_with(DEV, "H61D3", 41, EFFECT)
        assert _sent(coord) == []
        assert coord.app_diy_activation(DEV) == "effect"
        assert state.active_diy_scene == "41"

    @pytest.mark.asyncio
    async def test_rest_when_the_effect_is_not_accepted(self) -> None:
        coord, _, manager = _setup(effect_ok=False)
        assert await coord.async_send_diy_scene(DEV, 41, "Fire") is True
        assert _sent(coord) == [DIYSceneCommand(scene_id=41, scene_name="Fire")]
        manager.async_send_diy_scene.assert_not_awaited()
        assert coord.app_diy_activation(DEV) == "rest"

    @pytest.mark.asyncio
    async def test_short_frame_last(self) -> None:
        coord, _, manager = _setup(rest_ok=False)
        assert await coord.async_send_diy_scene(DEV, 42, "Plain") is True
        manager.async_send_diy_effect.assert_not_awaited()  # no effect data
        manager.async_send_diy_scene.assert_awaited_once_with(DEV, "H61D3", 42)
        assert coord.app_diy_activation(DEV) == "packet"

    @pytest.mark.asyncio
    async def test_without_mqtt_only_rest_is_tried(self) -> None:
        coord, _, manager = _setup(mqtt=False, rest_ok=False)
        assert await coord.async_send_diy_scene(DEV, 41, "Fire") is False
        manager.async_send_diy_effect.assert_not_awaited()
        manager.async_send_diy_scene.assert_not_awaited()
        assert len(_sent(coord)) == 1
        assert coord.app_diy_activation(DEV) is None

    @pytest.mark.asyncio
    async def test_rest_error_moves_on(self) -> None:
        coord, _, manager = _setup(effect_ok=False)
        coord.async_control_device = AsyncMock(side_effect=RuntimeError("boom"))  # type: ignore[method-assign]
        assert await coord.async_send_diy_scene(DEV, 41, "Fire") is True
        assert coord.app_diy_activation(DEV) == "packet"
        manager.async_send_diy_scene.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_auth_failure_propagates(self) -> None:
        from homeassistant.exceptions import ConfigEntryAuthFailed

        coord, _, _ = _setup(effect_ok=False)
        coord.async_control_device = AsyncMock(side_effect=ConfigEntryAuthFailed)  # type: ignore[method-assign]
        with pytest.raises(ConfigEntryAuthFailed):
            await coord.async_send_diy_scene(DEV, 41, "Fire")

    @pytest.mark.asyncio
    async def test_developer_diys_keep_the_old_path(self) -> None:
        coord, _, manager = _setup()
        assert await coord.async_send_diy_scene(DEV, 7, "Listed") is True
        assert _sent(coord) == [DIYSceneCommand(scene_id=7, scene_name="Listed")]
        manager.async_send_diy_effect.assert_not_awaited()
        assert coord.app_diy_activation(DEV) is None


@pytest.mark.asyncio
async def test_probe_passes_the_account_list_through() -> None:
    coord = _coordinator()
    device = _device(DEV, "H61D3", "Strip", DEVICE_TYPE_LIGHT, _cap(CAPABILITY_DYNAMIC_SCENE, "diyScene"))
    _add(coord, device)
    coord._iot_credentials = MagicMock()
    coord._goods_types = {DEV: 7}
    diys = [AccountDiy(code=1, name="x")]
    coord._async_bff_call = AsyncMock(return_value=diys)  # type: ignore[method-assign]
    assert await coord._probe_account_diys(DEV, device) == diys
