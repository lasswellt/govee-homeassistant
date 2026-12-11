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


@pytest.mark.parametrize("current_client", [True, False])
async def test_v1_pending_ack_fails_promptly_only_on_own_disconnect(current_client) -> None:
    """A dropped link fails its pending write immediately; stale callbacks do not."""
    import asyncio
    from custom_components.govee.api.ble_crypto_v1 import GoveeBLEV1Session
    from custom_components.govee.api.ble_packet import build_packet

    ble = GoveeBLEDevice(BLEDevice("test", "Govee_H6604_1A2B", {}), sku="H6604")
    client = MagicMock(is_connected=True)
    client.disconnect = AsyncMock()
    started = asyncio.Event()
    client.write_gatt_char = AsyncMock(side_effect=lambda *args, **kwargs: started.set())
    ble._client = client
    session = GoveeBLEV1Session(bytes(16))
    ble._session = session
    command = asyncio.create_task(ble.set_video_mode())
    try:
        await started.wait()
        ble._on_disconnected(client if current_client else MagicMock())
        if current_client:
            ble._on_disconnected(client)  # Duplicate callbacks are harmless.
            with pytest.raises(BleakError, match="Disconnected"):
                await asyncio.wait_for(command, 0.1)
            assert ble._client is None
            assert ble._session is None
        else:
            assert not command.done()
            session.on_frame(build_packet([0x33, 0x05, 0]))
            await asyncio.wait_for(command, 0.1)
            assert ble._client is client
    finally:
        if not command.done():
            command.cancel()
        await ble.stop()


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


async def test_ble_only_dreamview_off_uses_colour_without_cloud() -> None:
    """The Bluetooth-only switch can leave video using its verified colour path."""
    from custom_components.govee.const import CONF_BLE_ONLY_DEVICES

    coord = _coordinator(options={CONF_BLE_ONLY_DEVICES: DEV})
    coord._add_ble_only_devices()
    ble = MagicMock(spec=GoveeBLEDevice)
    ble.is_connected = True
    coord._ble_devices[DEV] = ble
    coord._states[DEV].dreamview_enabled = True
    assert await coord.async_send_dreamview(DEV, False)
    ble.set_rgb.assert_awaited_once_with(255, 255, 255)
    coord._api_client.control_device.assert_not_awaited()
    assert coord._states[DEV].dreamview_enabled is False


@pytest.mark.parametrize("clear_scene", [False, True])
async def test_attempted_video_failure_preserves_both_scenes(clear_scene) -> None:
    """Neither public video entry point masks a failed ack with cloud success."""
    from custom_components.govee.models import GoveeCapability

    coord = _coordinator()
    state = _add(
        coord,
        _device(sku="H6604", caps=(GoveeCapability("devices.capabilities.mode", "hdmiSource", {}),)),
    )
    state.active_scene = "7"
    state.active_diy_scene = "9"
    ble = MagicMock(spec=GoveeBLEDevice)
    ble.is_connected = True
    ble.set_video_mode.side_effect = BleakError("no ack")
    coord._ble_devices[DEV] = ble
    if clear_scene:
        assert not await coord.async_clear_scene(DEV)
    else:
        assert not await coord.async_send_dreamview(DEV, True)
    assert state.active_scene == "7"
    assert state.active_diy_scene == "9"
    coord._api_client.control_device.assert_not_awaited()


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


async def test_ble_only_failed_first_write_recovers_switch_availability() -> None:
    """Presence re-enables a BLE-only entity after backoff, without another advert."""
    from custom_components.govee.const import CONF_BLE_ONLY_DEVICES
    from custom_components.govee.switch import GoveeDreamViewSwitchEntity

    coord = _coordinator(options={CONF_BLE_ONLY_DEVICES: DEV})
    coord._add_ble_only_devices()
    switch = GoveeDreamViewSwitchEntity(coord, coord._devices[DEV])
    ble = MagicMock(spec=GoveeBLEDevice)
    ble.address = "CC:DD:EE:FF:00:11"
    ble.is_connected = False
    ble.supports_readback = False
    ble.set_video_mode.side_effect = BleakError("first write failed")
    coord._ble_devices[DEV] = ble
    coord._record_transport_success(DEV, "ble")
    health = coord.get_transport_health(DEV, "ble")
    advert_ts = health.last_success_ts
    with patch("custom_components.govee.coordinator._ble_address_present", return_value=True):
        assert switch.available
        assert not await coord.async_send_dreamview(DEV, True)
        coord._refresh_ble_staleness()
        assert not switch.available  # Still in backoff: no reconnect storm.
        assert health.last_failure_reason == "first write failed"
        coord._ble_connect_backoff_until[DEV] = 0
        coord._refresh_ble_staleness()
        assert switch.available
        assert health.last_failure_reason is None
        assert health.last_success_ts == advert_ts  # Presence is not a write/packet.
        ble.set_video_mode.side_effect = None
        assert await coord.async_send_dreamview(DEV, True)
    coord._api_client.control_device.assert_not_awaited()


@pytest.mark.parametrize("enrolled", [False, True])
@pytest.mark.parametrize("enabled", [False, True])
async def test_unavailable_bluetooth_only_video_never_tries_cloud(enrolled, enabled) -> None:
    """Before first advert (or in backoff), a cloud-less ID gets a translated error."""
    from homeassistant.exceptions import HomeAssistantError
    from custom_components.govee.const import CONF_BLE_ONLY_DEVICES

    coord = _coordinator(options={CONF_BLE_ONLY_DEVICES: DEV})
    coord._add_ble_only_devices()
    if enrolled:
        coord._ble_devices[DEV] = MagicMock(spec=GoveeBLEDevice)
        coord._ble_connect_backoff_until[DEV] = float("inf")
    with pytest.raises(HomeAssistantError) as exc:
        await coord.async_send_dreamview(DEV, enabled)
    assert exc.value.translation_key == "bluetooth_only_unavailable"
    coord._api_client.control_device.assert_not_awaited()


async def test_bluetooth_only_colour_failure_never_tries_cloud() -> None:
    """Other command entry points cannot leak a Bluetooth-only ID into REST."""
    from homeassistant.exceptions import HomeAssistantError
    from custom_components.govee.const import CONF_BLE_ONLY_DEVICES
    from custom_components.govee.models import ColorCommand, RGBColor

    coord = _coordinator(options={CONF_BLE_ONLY_DEVICES: DEV})
    coord._add_ble_only_devices()
    with pytest.raises(HomeAssistantError) as exc:
        await coord.async_control_device(DEV, ColorCommand(RGBColor(255, 0, 0)))
    assert exc.value.translation_key == "bluetooth_only_unavailable"
    coord._api_client.control_device.assert_not_awaited()


@pytest.mark.parametrize("connected", [False, True])
async def test_ble_only_box_loses_availability_when_absent(connected) -> None:
    """An optimistic online flag cannot mask unplugging a Bluetooth-only box."""
    from custom_components.govee.const import CONF_BLE_ONLY_DEVICES
    from custom_components.govee.switch import GoveeDreamViewSwitchEntity

    coord = _coordinator(options={CONF_BLE_ONLY_DEVICES: DEV})
    coord._add_ble_only_devices()
    switch = GoveeDreamViewSwitchEntity(coord, coord._devices[DEV])
    ble = MagicMock(spec=GoveeBLEDevice)
    ble.address = "CC:DD:EE:FF:00:11"
    ble.is_connected = False
    ble.supports_readback = False
    coord._ble_devices[DEV] = ble
    coord._record_transport_success(DEV, "ble")
    with patch("custom_components.govee.coordinator._ble_address_present", return_value=True):
        assert await coord.async_send_dreamview(DEV, True)
    assert coord._states[DEV].online is True
    ble.is_connected = connected
    with patch("custom_components.govee.coordinator._ble_address_present", return_value=False):
        coord._refresh_ble_staleness()
        assert switch.available is connected
        assert coord._ble_write_eligible(DEV) is connected
    ble.is_connected = False
    with patch("custom_components.govee.coordinator._ble_address_present", return_value=True):
        coord._refresh_ble_staleness()
        assert switch.available
