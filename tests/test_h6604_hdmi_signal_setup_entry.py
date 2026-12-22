"""H6604 HDMI signal option through a real config entry: setup, poll, reload and unload.

Reuses the H6104 harness: a real ``MockConfigEntry`` with the real coordinator,
advertisement handler and platforms; only transport boundaries are replaced.
"""

from __future__ import annotations

from contextlib import ExitStack
from unittest.mock import patch

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.govee.api.ble import GoveeBLEDevice
from custom_components.govee.const import CONF_ENABLE_H6604_HDMI_SIGNAL
from tests.test_h6104_setup_entry import (  # noqa: F401  (fixtures)
    DEVICE_ID,
    _boot,
    _custom_integrations,
    _setup,
    transports,
)

UNIQUE_ID = f"{DEVICE_ID}_hdmi_signal"


def _hdmi_entities(hass: HomeAssistant, entry) -> list[er.RegistryEntry]:  # type: ignore[no-untyped-def]
    registry = er.async_get(hass)
    return [e for e in er.async_entries_for_config_entry(registry, entry.entry_id) if e.unique_id == UNIQUE_ID]


async def test_option_on_creates_sensor_reads_on_poll_and_cleans_up(
    hass: HomeAssistant, transports: ExitStack, light_capabilities, mock_device_state  # noqa: F811
) -> None:
    """A cloud-listed H6604 with the option gets the sensor; polls read it; reload/unload drop callbacks."""
    entry, _api, _bleak = _boot(
        hass, transports, light_capabilities, mock_device_state, "H6604", {CONF_ENABLE_H6604_HDMI_SIGNAL: True}
    )
    reads = transports.enter_context(
        patch.object(
            GoveeBLEDevice,
            "async_read_hdmi_signal",
            autospec=True,
            side_effect=lambda self: self._emit_hdmi_signal(True),
        )
    )
    coordinator = await _setup(hass, entry)
    assert len(_hdmi_entities(hass, entry)) == 1
    ble = coordinator._ble_devices[DEVICE_ID]
    assert ble._hdmi_signal_callbacks

    with patch.object(coordinator, "_ble_write_eligible", return_value=True):
        await coordinator.async_refresh()
        await hass.async_block_till_done()
    reads.assert_awaited()
    assert coordinator.hdmi_signal(DEVICE_ID) is True
    entity_id = _hdmi_entities(hass, entry)[0].entity_id
    assert hass.states.get(entity_id).state == "on"

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert ble._hdmi_signal_callbacks == []
    assert entry.runtime_data is not coordinator
    new_ble = entry.runtime_data._ble_devices[DEVICE_ID]
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert new_ble._hdmi_signal_callbacks == []


async def test_option_off_adds_no_sensor_and_no_reads(
    hass: HomeAssistant, transports: ExitStack, light_capabilities, mock_device_state  # noqa: F811
) -> None:
    """Without the option an H6604 keeps today's behaviour: no sensor, no Bluetooth read."""
    entry, _api, _bleak = _boot(hass, transports, light_capabilities, mock_device_state, "H6604", {})
    reads = transports.enter_context(patch.object(GoveeBLEDevice, "async_read_hdmi_signal", autospec=True))
    coordinator = await _setup(hass, entry)
    with patch.object(coordinator, "_ble_write_eligible", return_value=True):
        await coordinator.async_refresh()
        await hass.async_block_till_done()
    assert _hdmi_entities(hass, entry) == []
    reads.assert_not_awaited()
    assert await hass.config_entries.async_unload(entry.entry_id)
