"""Regression coverage for H6604 review; all transports are mocked."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from bleak.backends.device import BLEDevice
from bleak.exc import BleakError

from custom_components.govee.api.ble import GoveeBLEDevice
from custom_components.govee.models import BrightnessCommand, PowerCommand
from tests.test_cov_coordinator_control import DEV, _add, _coordinator, _device


@pytest.mark.parametrize("command", [PowerCommand(True), PowerCommand(False), BrightnessCommand(50)])
async def test_unverified_commands_keep_non_ble_path(command) -> None:
    """Enrolling an H6604 must not redirect power or brightness to Bluetooth."""
    coord = _coordinator()
    _add(coord, _device(sku="H6604"))
    ble = MagicMock(spec=GoveeBLEDevice)
    coord._ble_devices[DEV] = ble
    coord._record_transport_success(DEV, "ble")
    assert await coord.async_control_device(DEV, command)
    ble.turn_on.assert_not_called()
    ble.turn_off.assert_not_called()
    ble.set_brightness.assert_not_called()
    coord._api_client.control_device.assert_awaited_once_with(DEV, "H6604", command)


@pytest.mark.parametrize("method,args", [("turn_on", ()), ("turn_off", ()), ("set_brightness", (50,))])
async def test_direct_ble_rejects_unverified_commands(method, args) -> None:
    """Library callers cannot accidentally write unverified H6604 frames either."""
    ble = GoveeBLEDevice(BLEDevice("test", "Govee_H6604_1A2B", {}), sku="H6604")
    with patch.object(ble, "_write", AsyncMock()) as write:
        with pytest.raises(BleakError, match="not verified"):
            await getattr(ble, method)(*args)
    write.assert_not_awaited()


@pytest.mark.parametrize("reason", ["backoff", "absent"])
@pytest.mark.parametrize("rest_success", [True, False])
async def test_ineligible_video_uses_legacy_fallback(reason, rest_success) -> None:
    """An enrolled but ineligible radio must not cut off REST / AWS IoT."""
    coord = _coordinator()
    state = _add(coord, _device(sku="H6604"))
    state.active_scene = "7"
    ble = MagicMock(spec=GoveeBLEDevice)
    coord._ble_devices[DEV] = ble
    coord._api_client.control_device.return_value = rest_success
    coord._ble_manager = MagicMock()
    coord._ble_manager.available = True
    coord._ble_manager.async_send_dreamview = AsyncMock(return_value=True)
    if reason == "backoff":
        coord._record_transport_success(DEV, "ble")
        coord._ble_connect_backoff_until[DEV] = float("inf")
    else:
        coord._record_transport_failure(DEV, "ble", "stale_advertisement")
    with patch("custom_components.govee.coordinator._ble_address_present", return_value=False):
        assert await coord.async_send_dreamview(DEV, True)
    ble.set_video_mode.assert_not_called()
    coord._api_client.control_device.assert_awaited_once()
    assert coord._ble_manager.async_send_dreamview.await_count == int(not rest_success)
    assert state.dreamview_enabled is True
    assert state.active_scene is None


@pytest.mark.parametrize("fallback_success", [True, False])
async def test_ineligible_scene_clear_uses_old_hdmi_path(fallback_success) -> None:
    """Only successful HDMI fallback may clear scene state while BLE is backed off."""
    from custom_components.govee.models import GoveeCapability, ModeCommand

    coord = _coordinator()
    state = _add(
        coord,
        _device(sku="H6604", caps=(GoveeCapability("devices.capabilities.mode", "hdmiSource", {}),)),
    )
    state.active_scene = "7"
    state.active_diy_scene = "9"
    state.hdmi_source = 2
    ble = MagicMock(spec=GoveeBLEDevice)
    coord._ble_devices[DEV] = ble
    coord._record_transport_success(DEV, "ble")
    coord._ble_connect_backoff_until[DEV] = float("inf")
    coord._api_client.control_device.return_value = fallback_success
    assert await coord.async_clear_scene(DEV) is fallback_success
    ble.set_video_mode.assert_not_called()
    coord._api_client.control_device.assert_awaited_once_with(DEV, "H6604", ModeCommand("hdmiSource", 2))
    assert state.active_scene == (None if fallback_success else "7")
    assert state.active_diy_scene == (None if fallback_success else "9")
