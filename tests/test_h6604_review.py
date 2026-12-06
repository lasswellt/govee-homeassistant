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
