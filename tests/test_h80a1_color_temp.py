"""H80A1: white temperature the Platform API omits, sent over LAN / AWS IoT."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.components.light import ColorMode

from custom_components.govee.api.lan_control import command_to_lan
from custom_components.govee.api.mqtt_control import command_to_mqtt
from custom_components.govee.const import CONF_LAN_TARGETS
from custom_components.govee.light import GoveeLightEntity
from custom_components.govee.models import ColorTempCommand, GoveeDevice
from tests.test_cov_coordinator_control import CREDS, DEV, _add, _coordinator, _mqtt

H80A1_API = {
    "device": DEV,
    "sku": "H80A1",
    "deviceName": "Ceiling",
    "type": "devices.types.light",
    "capabilities": [
        {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {}},
        {
            "type": "devices.capabilities.color_setting",
            "instance": "colorRgb",
            "parameters": {"dataType": "INTEGER", "range": {"min": 0, "max": 16777215}},
        },
    ],
}


async def _discover(data=H80A1_API, *, iot=CREDS, options=None):
    coord = _coordinator(iot=iot, options=options)
    coord._api_client.get_devices = AsyncMock(return_value=[GoveeDevice.from_api_response(data)])
    await coord._discover_devices()
    return coord


@pytest.mark.parametrize("iot", [CREDS, None])
async def test_h80a1_gets_color_temp_with_its_range(iot):
    device = (await _discover(iot=iot)).devices[DEV]
    entity = GoveeLightEntity(MagicMock(), device, enable_scenes=False)

    assert entity._determine_color_modes() == {ColorMode.RGB, ColorMode.COLOR_TEMP}
    assert (device.color_temp_range.min_kelvin, device.color_temp_range.max_kelvin) == (2700, 6500)


async def test_no_local_path_no_color_temp():
    coord = await _discover(iot=None, options={CONF_LAN_TARGETS: "off"})

    assert not coord.devices[DEV].supports_color_temp


async def test_other_sku_gets_no_synthetic_color_temp():
    coord = await _discover({**H80A1_API, "sku": "H6072"})

    assert not coord.devices[DEV].supports_color_temp


async def test_api_listed_range_is_kept():
    listed = {
        "type": "devices.capabilities.color_setting",
        "instance": "colorTemperatureK",
        "parameters": {"range": {"min": 2000, "max": 9000}},
    }
    device = (await _discover({**H80A1_API, "capabilities": [listed]})).devices[DEV]

    assert device.color_temp_range.min_kelvin == 2000
    assert len(device.capabilities) == 1


def test_lan_and_mqtt_payloads():
    data = {"color": {"r": 0, "g": 0, "b": 0}, "colorTemInKelvin": 4000}
    command = ColorTempCommand(kelvin=4000)

    assert command_to_lan(command, "H80A1", (0, 100)) == ("colorwc", data)
    assert command_to_mqtt(command, "H80A1") == ("colorwc", data, 0)
    assert command_to_mqtt(command, "H6072") is None


async def test_color_temp_goes_over_mqtt_with_control_option_off():
    coord = await _discover()
    _add(coord, coord.devices[DEV])
    coord._mqtt_client = _mqtt()
    coord._device_topics[DEV] = "GD/dev"
    coord._transport.record_success(DEV, "mqtt")

    assert await coord.async_control_device(DEV, ColorTempCommand(kelvin=4000)) is True

    coord._mqtt_client.async_publish_command.assert_awaited_once()
    coord._api_client.control_device.assert_not_awaited()
