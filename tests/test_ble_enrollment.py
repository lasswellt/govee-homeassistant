"""Tests for BLE enrolment from Home Assistant's advertisement cache.

Bluetooth proxies register their scanners after this integration sets up, so
the advertisement callbacks are refused at setup time. Without the cache
sweep a BLE-capable device stays cloud-only until a manual reload — which is
exactly what happened on real hardware before ``enroll_from_cache`` existed.

``homeassistant.components.bluetooth`` is not installed in the test
environment, so ``HAS_BLUETOOTH`` is False and the module never binds its
Bluetooth symbols. The helper below injects them.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest

from custom_components.govee.ble_advertisement import (
    BleAdvertisementHandler,
    ble_address_from_device_id,
)
from custom_components.govee.api.ble import BLE_COMMAND_SUPPORTED_MODELS
from custom_components.govee.const import CONF_ENABLE_H6104_BLE

_MODULE = "custom_components.govee.ble_advertisement"


class TestBleAddressFromDeviceId:
    """Cloud device IDs carry the BLE MAC with two extra leading octets."""

    def test_strips_the_two_leading_octets(self):
        assert ble_address_from_device_id("11:66:C0:EB:32:C1:19:FC", "H1270") == "C0:EB:32:C1:19:FC"

    def test_uppercases_the_address(self):
        assert ble_address_from_device_id("11:66:c0:eb:32:c1:19:fc", "H1270") == "C0:EB:32:C1:19:FC"

    def test_plain_mac_is_returned_unchanged(self):
        assert ble_address_from_device_id("C0:EB:32:C1:19:FC", "H1270") == "C0:EB:32:C1:19:FC"

    def test_too_short_returns_none(self):
        assert ble_address_from_device_id("C0:EB:32", "H1270") is None

    def test_h6008_advertises_one_above_the_cloud_mac(self):
        assert ble_address_from_device_id("11:66:C0:EB:32:C1:19:0C", "H6008") == "C0:EB:32:C1:19:0D"

    def test_h6008_increment_carries_into_the_next_octet(self):
        assert ble_address_from_device_id("11:66:c0:eb:32:c1:19:ff", "H6008") == "C0:EB:32:C1:1A:00"


def _coordinator(sku: str = "H1270", device_id: str = "11:66:C0:EB:32:C1:19:FC"):
    device = MagicMock()
    device.sku = sku
    device.is_group = False
    coord = MagicMock()
    coord._devices = {device_id: device}
    coord._ble_devices = {}
    coord.hass = MagicMock()
    return coord


@contextmanager
def _bluetooth(handler, *, found=None, side_effect=None):
    """Make the module behave as if HA's Bluetooth component were present."""
    bt = MagicMock()
    if side_effect is not None:
        bt.async_last_service_info.side_effect = side_effect
    else:
        bt.async_last_service_info.return_value = found
    with (
        patch(f"{_MODULE}.HAS_BLUETOOTH", True),
        patch(f"{_MODULE}.bt_component", bt, create=True),
        patch(f"{_MODULE}.BLE_COMMAND_SUPPORTED_MODELS", frozenset({"H1270"}), create=True),
        patch.object(handler, "handle_advertisement") as handle,
    ):
        yield bt, handle


class TestEnrollFromCache:
    """The sweep must enrol exactly the devices that are eligible."""

    def test_enrolls_a_supported_device_found_in_cache(self):
        handler = BleAdvertisementHandler(_coordinator())
        info = MagicMock()

        with _bluetooth(handler, found=info) as (bt, handle):
            handler.enroll_from_cache()

        handle.assert_called_once_with(info)
        # Commands can only ride a connectable scanner.
        assert bt.async_last_service_info.call_args.kwargs["connectable"] is True
        # And it must look up the BLE MAC, not the cloud device ID.
        assert bt.async_last_service_info.call_args[0][1] == "C0:EB:32:C1:19:FC"

    def test_skips_a_device_already_enrolled(self):
        coord = _coordinator()
        coord._ble_devices = {"11:66:C0:EB:32:C1:19:FC": MagicMock()}
        handler = BleAdvertisementHandler(coord)

        with _bluetooth(handler, found=MagicMock()) as (bt, handle):
            handler.enroll_from_cache()

        handle.assert_not_called()
        bt.async_last_service_info.assert_not_called()

    def test_skips_a_sku_not_on_the_allowlist(self):
        handler = BleAdvertisementHandler(_coordinator(sku="H9999"))

        with _bluetooth(handler, found=MagicMock()) as (bt, handle):
            handler.enroll_from_cache()

        handle.assert_not_called()
        bt.async_last_service_info.assert_not_called()

    def test_skips_group_devices(self):
        coord = _coordinator()
        next(iter(coord._devices.values())).is_group = True
        handler = BleAdvertisementHandler(coord)

        with _bluetooth(handler, found=MagicMock()) as (_bt, handle):
            handler.enroll_from_cache()

        handle.assert_not_called()

    def test_does_nothing_when_the_device_is_not_in_cache(self):
        handler = BleAdvertisementHandler(_coordinator())

        with _bluetooth(handler, found=None) as (_bt, handle):
            handler.enroll_from_cache()

        handle.assert_not_called()

    def test_a_cache_lookup_error_never_breaks_the_refresh(self):
        """This runs inside the coordinator poll, so it must not raise."""
        handler = BleAdvertisementHandler(_coordinator())

        with _bluetooth(handler, side_effect=RuntimeError("bluetooth is down")) as (
            _bt,
            handle,
        ):
            handler.enroll_from_cache()  # must not raise

        handle.assert_not_called()

    def test_is_a_noop_without_the_bluetooth_component(self):
        """Installs without HA Bluetooth must be unaffected."""
        handler = BleAdvertisementHandler(_coordinator())

        with patch(f"{_MODULE}.HAS_BLUETOOTH", False), patch.object(handler, "handle_advertisement") as handle:
            handler.enroll_from_cache()  # must not raise

        handle.assert_not_called()


class TestH6104OptIn:
    """Exercise the same gate for fresh and cached H6104 advertisements."""

    @pytest.mark.parametrize("enabled", [False, True])
    def test_cached_h6104_requires_opt_in(self, enabled):
        coord = _coordinator(sku="H6104")
        coord.h6104_ble_enabled = enabled
        handler = BleAdvertisementHandler(coord)
        info = MagicMock()
        with _bluetooth(handler, found=info) as (bt, handle):
            handler.enroll_from_cache()
        if enabled:
            handle.assert_called_once_with(info)
        else:
            bt.async_last_service_info.assert_not_called()
            handle.assert_not_called()

    @pytest.mark.parametrize("options", [{}, {CONF_ENABLE_H6104_BLE: False}, {CONF_ENABLE_H6104_BLE: True}])
    def test_fresh_h6104_requires_opt_in(self, options):
        coord = _coordinator(sku="H6104")
        coord.h6104_ble_enabled = options.get(CONF_ENABLE_H6104_BLE, False) is True
        coord._states = {}
        coord._ble_ignored_skus_logged = set()
        info = MagicMock(name="service_info")
        info.name = "ihoment_H6104_B99E"
        info.address = "C0:EB:32:C1:19:FC"
        bt = MagicMock()
        bt.async_scanner_count.return_value = 1
        with (
            patch(f"{_MODULE}.bt_component", bt, create=True),
            patch(f"{_MODULE}.BLE_COMMAND_SUPPORTED_MODELS", frozenset({"H1270"}), create=True),
            patch(f"{_MODULE}.SEGMENTED_MODELS", frozenset(), create=True),
            patch(f"{_MODULE}.GoveeBLEDevice", create=True) as client,
        ):
            BleAdvertisementHandler(coord).handle_advertisement(info)
        if options.get(CONF_ENABLE_H6104_BLE):
            client.assert_called_once_with(info.device, segmented=False, legacy_uart=True, sku="H6104")
            assert list(coord._ble_devices.values()) == [client.return_value]
        else:
            client.assert_not_called()
            assert coord._ble_devices == {}

    def test_opt_in_does_not_enable_another_unverified_model(self):
        coord = _coordinator(sku="H6072")
        coord.h6104_ble_enabled = True
        handler = BleAdvertisementHandler(coord)
        with _bluetooth(handler, found=MagicMock()) as (bt, handle):
            handler.enroll_from_cache()
        bt.async_last_service_info.assert_not_called()
        handle.assert_not_called()


class TestH6008:
    """H6008 advertises one above its cloud MAC and needs the 0x0D colour mode."""

    _FIRST = "11:66:C0:EB:32:C1:19:0C"
    _SECOND = "22:77:C0:EB:32:C1:25:10"

    def _advertise(self, address: str, device_ids: list[str]):
        coord = _coordinator(sku="H6008", device_id=device_ids[0])
        for device_id in device_ids[1:]:
            coord._devices[device_id] = coord._devices[device_ids[0]]
        coord._states = {}
        info = MagicMock()
        info.name = "ihoment_H6008_190D"
        info.address = address
        bt = MagicMock()
        bt.async_scanner_count.return_value = 1
        with (
            patch(f"{_MODULE}.bt_component", bt, create=True),
            patch(f"{_MODULE}.BLE_COMMAND_SUPPORTED_MODELS", BLE_COMMAND_SUPPORTED_MODELS, create=True),
            patch(f"{_MODULE}.SEGMENTED_MODELS", frozenset(), create=True),
            patch(f"{_MODULE}.GoveeBLEDevice", create=True) as client,
        ):
            BleAdvertisementHandler(coord).handle_advertisement(info)
        return coord, client, info

    def test_enrolls_a_single_bulb(self):
        coord, client, info = self._advertise("C0:EB:32:C1:19:0D", [self._FIRST])
        client.assert_called_once_with(info.device, segmented=False, legacy_uart=False, sku="H6008")
        assert list(coord._ble_devices) == [self._FIRST]

    def test_picks_the_right_bulb_of_two(self):
        coord, _client, _info = self._advertise("C0:EB:32:C1:25:11", [self._FIRST, self._SECOND])
        assert list(coord._ble_devices) == [self._SECOND]

    @pytest.mark.parametrize("address", ["C0:EB:32:C1:19:0C", "C0:EB:32:C1:19:0E"])
    def test_ignores_any_other_address(self, address):
        coord, client, _info = self._advertise(address, [self._FIRST])
        client.assert_not_called()
        assert coord._ble_devices == {}

    def test_cache_sweep_looks_up_the_advertised_address(self):
        handler = BleAdvertisementHandler(_coordinator(sku="H6008", device_id=self._FIRST))
        with (
            _bluetooth(handler, found=MagicMock()) as (bt, _handle),
            patch(f"{_MODULE}.BLE_COMMAND_SUPPORTED_MODELS", BLE_COMMAND_SUPPORTED_MODELS, create=True),
        ):
            handler.enroll_from_cache()
        assert bt.async_last_service_info.call_args[0][1] == "C0:EB:32:C1:19:0D"

    @pytest.mark.parametrize("sku", ["H6008", "H6076"])
    def test_stays_available_while_the_scanners_still_hear_it(self, sku):
        """Its advert (almost) never changes, so HA stops calling back while it is in range."""
        from tests.test_cov_coordinator_control import DEV, _add, _coordinator, _device

        coord = _coordinator()
        _add(coord, _device(sku=sku))
        coord._ble_devices[DEV] = MagicMock(address="C0:EB:32:C1:19:0D", supports_readback=False, is_connected=False)
        coord._record_transport_success(DEV, "ble")
        health = coord._transport._health[DEV]["ble"]
        health.last_success_ts = datetime.now(timezone.utc) - timedelta(hours=2)
        for present in (True, False):
            with patch("custom_components.govee.coordinator._ble_address_present", return_value=present):
                coord._refresh_ble_staleness()
                assert health.is_available is present
                assert coord._ble_write_eligible(DEV) is present
