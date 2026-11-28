"""The Tap-to-Run option in the options flow."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.const import CONF_API_KEY
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.govee.const import CONF_ENABLE_ONE_CLICKS, DOMAIN


@pytest.fixture(autouse=True)
def _custom_integrations(hass: HomeAssistant, enable_custom_integrations: None) -> None:
    hass.config.components.add("bluetooth_adapters")
    hass.config.components.add("network")


@pytest.fixture(autouse=True)
def _no_setup():
    with patch("custom_components.govee.async_setup_entry", AsyncMock(return_value=True)):
        yield


def _entry(hass: HomeAssistant, **options) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_API_KEY: "k" * 32}, options=options, version=2)
    entry.add_to_hass(hass)
    return entry


def _default(result) -> object:
    marker = next(k for k in result["data_schema"].schema if k == CONF_ENABLE_ONE_CLICKS)
    return marker.default()


async def test_toggle_defaults_to_off(hass: HomeAssistant) -> None:
    entry = _entry(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    assert _default(result) is False


async def test_submitting_true_is_stored(hass: HomeAssistant) -> None:
    entry = _entry(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {CONF_ENABLE_ONE_CLICKS: True})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_ENABLE_ONE_CLICKS] is True


async def test_stored_true_is_the_default(hass: HomeAssistant) -> None:
    entry = _entry(hass, **{CONF_ENABLE_ONE_CLICKS: True})
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert _default(result) is True
