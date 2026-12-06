"""H6604 direct encrypted BLE routing; no radio or cloud I/O."""

from typing import cast
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from bleak.backends.device import BLEDevice
from bleak.exc import BleakError

from custom_components.govee.api.ble import BLE_COMMAND_SUPPORTED_MODELS, GoveeBLEDevice
from custom_components.govee.api.ble_crypto_v1 import GoveeBLEV1Session
from custom_components.govee.api.ble_packet import build_dreamview_packet
from custom_components.govee.const import CONF_BLE_ONLY_DEVICES
from custom_components.govee.models.commands import create_dreamview_command


async def test_h6604_routes_v1_and_reuses_link() -> None:
    """Only the verified SKU opts into v1; writes share its negotiated session."""
    assert "H6604" not in BLE_COMMAND_SUPPORTED_MODELS
    device = GoveeBLEDevice(BLEDevice("test", "Govee_H6604_1A2B", {}), sku="H6604")
    client = MagicMock()
    client.is_connected = True
    client.disconnect = AsyncMock()
    session = GoveeBLEV1Session(bytes(range(16)))
    send = AsyncMock()
    with (
        patch.object(session, "async_write", send),
        patch("custom_components.govee.api.ble.close_stale_connections_by_address", AsyncMock()),
        patch("custom_components.govee.api.ble.establish_connection", AsyncMock(return_value=client)) as connect,
        patch("custom_components.govee.api.ble.async_establish_v1_session", AsyncMock(return_value=session)) as setup,
        patch("custom_components.govee.api.ble.async_supports_encryption", AsyncMock()) as v2,
    ):
        try:
            await device.set_rgb(255, 0, 0)
            assert send.await_args is not None
            assert send.await_args.args[2].hex() == "33051501ff00000000000000ff3f00000000001d"
            await device.set_video_mode()
            connect.assert_awaited_once()
            setup.assert_awaited_once()
            v2.assert_not_awaited()
            assert send.await_args.args[2] == bytes.fromhex("3305000164000000000000000000000000000053")
            assert device._disconnect_timer is not None
        finally:
            await device.stop()
    assert device._session is None
    client.disconnect.assert_awaited_once()


def test_h6604_video_frame() -> None:
    """The confirmed H6604 frame has no extra style byte before saturation."""
    assert build_dreamview_packet("H6604").hex() == "3305000164000000000000000000000000000053"


async def test_dreamview_on_and_clear_scene_use_direct_ble() -> None:
    """The existing switch and scene reset share acked video mode, not HDMI select."""
    from tests.test_cov_coordinator_control import DEV, _add, _coordinator, _device
    from custom_components.govee.models import GoveeCapability
    from custom_components.govee.models.device import INSTANCE_HDMI_SOURCE

    coord = _coordinator()
    state = _add(
        coord,
        _device(
            sku="H6604",
            caps=(GoveeCapability(type="devices.capabilities.mode", instance=INSTANCE_HDMI_SOURCE, parameters={}),),
        ),
    )
    ble = MagicMock(spec=GoveeBLEDevice)
    ble.set_video_mode = AsyncMock()
    coord._ble_devices[DEV] = ble
    coord._record_transport_success(DEV, "ble")
    assert await coord.async_send_dreamview(DEV, True)
    ble.set_video_mode.assert_awaited_once()
    assert state.dreamview_enabled is True
    state.active_scene = "7"
    state.active_diy_scene = "9"
    assert await coord.async_clear_scene(DEV)
    assert ble.set_video_mode.await_count == 2
    assert getattr(state, "active_scene") is None
    assert getattr(state, "active_diy_scene") is None
    cast(AsyncMock, coord._api_client.control_device).assert_not_awaited()


async def test_failed_video_does_not_clear_scene_or_claim_rest_success() -> None:
    """No-op REST cannot mask a missing BLE ack; backoff avoids a reconnect storm."""
    from tests.test_cov_coordinator_control import DEV, _add, _coordinator, _device
    from custom_components.govee.models import GoveeCapability
    from bleak.exc import BleakError

    coord = _coordinator()
    state = _add(
        coord,
        _device(
            sku="H6604",
            caps=(GoveeCapability(type="devices.capabilities.mode", instance="hdmiSource", parameters={}),),
        ),
    )
    state.active_diy_scene = "9"
    ble = MagicMock(spec=GoveeBLEDevice)
    ble.set_video_mode = AsyncMock(side_effect=BleakError("no ack"))
    coord._ble_devices[DEV] = ble
    coord._record_transport_success(DEV, "ble")
    assert not await coord.async_clear_scene(DEV)
    assert state.active_diy_scene == "9"
    assert not await coord.async_send_dreamview(DEV, True)  # Backoff, no second write.
    ble.set_video_mode.assert_awaited_once()
    cast(AsyncMock, coord._api_client.control_device).assert_not_awaited()


async def test_v1_write_failure_drops_link_and_session() -> None:
    """A late ack must not be able to settle a later command on the old link."""
    import pytest

    device = GoveeBLEDevice(BLEDevice("test", "Govee_H6604_1A2B", {}), sku="H6604")
    client = MagicMock()
    client.is_connected = True
    client.disconnect = AsyncMock()
    device._client = client
    session = GoveeBLEV1Session(bytes(16))
    device._session = session
    try:
        with patch.object(session, "async_write", AsyncMock(side_effect=TimeoutError)):
            with pytest.raises(TimeoutError):
                await device.set_rgb(255, 0, 0)
        assert getattr(device, "_client") is None
        assert getattr(device, "_session") is None
        assert device.state.rgb is None
        client.disconnect.assert_awaited_once()
    finally:
        await device.stop()


async def test_video_mode_is_sku_gated() -> None:
    """Unknown devices never get a speculative H6604 mode write."""
    import pytest
    from bleak.exc import BleakError

    device = GoveeBLEDevice(BLEDevice("test", "Govee_unknown", {}))
    with pytest.raises(BleakError, match="only verified"):
        await device.set_video_mode()


def test_h6604_advertisement_enrolls_with_v1_sku() -> None:
    """Enrollment passes the verified SKU, without inferring a cipher from a flag."""
    from tests.test_cov_coordinator_control import _add, _coordinator, _device
    from custom_components.govee.ble_advertisement import BleAdvertisementHandler

    coord = _coordinator()
    device_id = "11:22:A4:C1:38:5D:1A:2B"
    _add(coord, _device(device_id, sku="H6604"))
    info = MagicMock()
    info.name = "Govee_H6604_1A2B"
    info.address = "A4:C1:38:5D:1A:2B"
    bt = MagicMock()
    bt.async_scanner_count.return_value = 1
    with (
        patch("custom_components.govee.ble_advertisement.bt_component", bt, create=True),
        patch(
            "custom_components.govee.ble_advertisement.BLE_COMMAND_SUPPORTED_MODELS",
            BLE_COMMAND_SUPPORTED_MODELS,
            create=True,
        ),
        patch("custom_components.govee.ble_advertisement.SEGMENTED_MODELS", frozenset(), create=True),
        patch("custom_components.govee.ble_advertisement.GoveeBLEDevice", create=True) as factory,
    ):
        BleAdvertisementHandler(coord).handle_advertisement(info)
    factory.assert_called_once_with(info.device, segmented=False, legacy_uart=False, sku="H6604")
    assert device_id in coord._ble_devices


async def test_video_uses_ble_when_unchanged_adverts_aged_out_but_address_present() -> None:
    """H6604 adverts never change, so HA stops calling back; presence keeps BLE writable."""
    from datetime import datetime, timedelta, timezone

    from tests.test_cov_coordinator_control import DEV, _add, _coordinator, _device

    coord = _coordinator()
    state = _add(coord, _device(sku="H6604"))
    state.online = False  # Matter-paired: the cloud reports the box offline
    ble = MagicMock(spec=GoveeBLEDevice)
    ble.address = "A4:C1:38:5D:1A:2B"
    ble.supports_readback = False
    ble.is_connected = False
    ble.set_video_mode = AsyncMock()
    coord._ble_devices[DEV] = ble
    coord._record_transport_success(DEV, "ble")
    health = coord._transport._health[DEV]["ble"]
    health.last_success_ts = datetime.now(timezone.utc) - timedelta(hours=2)

    with patch("custom_components.govee.coordinator._ble_address_present", return_value=False):
        coord._refresh_ble_staleness()
        assert health.last_failure_reason == "stale_advertisement"
        assert coord._ble_write_eligible(DEV) is False

    with patch("custom_components.govee.coordinator._ble_address_present", return_value=True) as present:
        assert coord._ble_write_eligible(DEV) is True
        coord._refresh_ble_staleness()
        assert health.is_available is True
        assert health.last_failure_reason is None
        assert await coord.async_send_dreamview(DEV, True)
        present.assert_called_with(coord.hass, "A4:C1:38:5D:1A:2B")
    ble.set_video_mode.assert_awaited_once()
    cast(AsyncMock, coord._api_client.control_device).assert_not_awaited()


async def test_video_retries_after_write_failure_once_backoff_expires() -> None:
    """A failed write (phone app held the link) must not disable an H6604's BLE until reload."""
    import time

    from tests.test_cov_coordinator_control import DEV, _add, _coordinator, _device

    coord = _coordinator()
    _add(coord, _device(sku="H6604"))
    ble = MagicMock(spec=GoveeBLEDevice)
    ble.address = "A4:C1:38:5D:1A:2B"
    ble.supports_readback = False
    ble.is_connected = False
    ble.set_video_mode = AsyncMock(side_effect=[BleakError("connect timeout"), None])
    coord._ble_devices[DEV] = ble
    coord._record_transport_success(DEV, "ble")

    with patch("custom_components.govee.coordinator._ble_address_present", return_value=True):
        assert await coord._try_ble_command(DEV, create_dreamview_command(True)) is False
        assert coord._transport._health[DEV]["ble"].last_failure_reason == "connect timeout"
        assert coord._ble_write_eligible(DEV) is False  # still backing off
        coord._ble_connect_backoff_until[DEV] = time.monotonic() - 1
        assert coord._ble_write_eligible(DEV) is True
        assert await coord._try_ble_command(DEV, create_dreamview_command(True)) is True
    assert ble.set_video_mode.await_count == 2

    with patch("custom_components.govee.coordinator._ble_address_present", return_value=False):
        coord._record_transport_failure(DEV, "ble", "connect timeout")
        assert coord._ble_write_eligible(DEV) is False  # not heard: no blind write


def test_ble_address_present_asks_ha_bluetooth_manager() -> None:
    """The helper delegates to HA's connectable presence check."""
    from custom_components.govee import ble_advertisement

    bt = MagicMock()
    bt.async_address_present.return_value = True
    with (
        patch.object(ble_advertisement, "bt_component", bt, create=True),
        patch.object(ble_advertisement, "HAS_BLUETOOTH", True),
    ):
        assert ble_advertisement.ble_address_present("hass", "AA:BB") is True
    bt.async_address_present.assert_called_once_with("hass", "AA:BB", connectable=True)


def test_presence_override_is_h6604_only() -> None:
    """Other SKUs keep callback-age staleness even if the scanner still hears them."""
    from tests.test_cov_coordinator_control import DEV, _add, _coordinator, _device

    coord = _coordinator()
    _add(coord, _device(sku="H6199"))
    ble = MagicMock(spec=GoveeBLEDevice)
    ble.address = "AA:BB:CC:DD:EE:FF"
    coord._ble_devices[DEV] = ble
    with patch("custom_components.govee.coordinator._ble_address_present", return_value=True) as present:
        assert coord._ble_address_present(DEV) is False
    present.assert_not_called()


BOX_ID = "11:22:A4:C1:38:5D:1A:2B"
BOX_MAC = "A4:C1:38:5D:1A:2B"


def test_parse_ble_only_devices() -> None:
    """IDs and MACs are normalised and de-duplicated; blanks are ignored."""
    from custom_components.govee.ble_advertisement import parse_ble_only_devices

    assert parse_ble_only_devices("") == []
    raw = f" {BOX_ID.lower()} , ,{BOX_MAC},{BOX_ID}"
    assert parse_ble_only_devices(raw) == [BOX_ID, BOX_MAC]
    for bad in ("A4:C1:38:5D:1A", "ZZ:C1:38:5D:1A:2B", "A4C1385D1A2B", "A4:C1:38:5D:1A:2B:00"):
        with pytest.raises(ValueError):
            parse_ble_only_devices(bad)


def test_ble_only_device_is_added_without_cloud() -> None:
    """A configured box the cloud does not list becomes a BLE-only H6604."""
    from tests.test_cov_coordinator_control import _coordinator

    coord = _coordinator(options={CONF_BLE_ONLY_DEVICES: BOX_ID})
    coord._add_ble_only_devices()
    device = coord._devices[BOX_ID]
    assert device.sku == "H6604"
    assert device.name == "Govee H6604 1A2B"
    assert device.supports_dreamview
    # No readback over BLE, so no power/light entity that could show a wrong state.
    assert not device.supports_power
    assert BOX_ID in coord._ble_only_ids
    assert coord._states[BOX_ID].online is False


def test_ble_only_device_defers_to_cloud_device_with_same_mac() -> None:
    """No duplicate when the cloud already lists the same radio."""
    from tests.test_cov_coordinator_control import _add, _coordinator, _device

    coord = _coordinator(options={CONF_BLE_ONLY_DEVICES: BOX_MAC})
    _add(coord, _device(BOX_ID, sku="H6604"))
    coord._add_ble_only_devices()
    assert BOX_MAC not in coord._devices
    assert coord._ble_only_ids == set()


def test_invalid_ble_only_option_is_ignored() -> None:
    """A bad stored value adds nothing rather than failing setup."""
    from tests.test_cov_coordinator_control import _coordinator

    coord = _coordinator(options={CONF_BLE_ONLY_DEVICES: "not-a-mac"})
    coord._add_ble_only_devices()
    assert coord._devices == {}


async def test_ble_only_device_skips_cloud_poll() -> None:
    """The Developer API does not know the device, so it is never polled."""
    from tests.test_cov_coordinator_control import _coordinator

    coord = _coordinator(options={CONF_BLE_ONLY_DEVICES: BOX_ID})
    coord._add_ble_only_devices()
    coord._api_client.get_device_state = AsyncMock()
    state = await coord._fetch_device_state(BOX_ID, coord._devices[BOX_ID])
    assert state is coord._states[BOX_ID]
    coord._api_client.get_device_state.assert_not_awaited()


async def test_ble_only_box_returns_to_video_over_ble() -> None:
    """End to end: a BLE-only box heard by HA sends video mode with no cloud call."""
    from tests.test_cov_coordinator_control import _coordinator

    coord = _coordinator(options={CONF_BLE_ONLY_DEVICES: BOX_ID})
    coord._add_ble_only_devices()
    ble = MagicMock(spec=GoveeBLEDevice)
    ble.address = BOX_MAC
    ble.supports_readback = False
    ble.is_connected = False
    ble.set_video_mode = AsyncMock()
    coord._ble_devices[BOX_ID] = ble
    coord._record_transport_success(BOX_ID, "ble")
    assert coord.device_reachable(BOX_ID)
    with patch("custom_components.govee.coordinator._ble_address_present", return_value=True):
        assert await coord.async_send_dreamview(BOX_ID, True)
    ble.set_video_mode.assert_awaited_once()
    cast(AsyncMock, coord._api_client.control_device).assert_not_awaited()


def test_presence_check_without_enrolled_link() -> None:
    """No enrolled BLE client means nothing to ask the scanners about."""
    from tests.test_cov_coordinator_control import DEV, _add, _coordinator, _device

    coord = _coordinator()
    _add(coord, _device(sku="H6604"))
    with patch("custom_components.govee.coordinator._ble_address_present") as present:
        assert coord._ble_address_present(DEV) is False
    present.assert_not_called()


def test_ble_address_present_without_bluetooth() -> None:
    """Installs without the Bluetooth integration report the address absent."""
    from custom_components.govee import ble_advertisement

    with patch.object(ble_advertisement, "HAS_BLUETOOTH", False):
        assert ble_advertisement.ble_address_present(MagicMock(), "AA:BB:CC:DD:EE:FF") is False
