"""A DIY scene made in the Govee app shows up after a refresh, without a reload.

Drives the real config entry, button and service action; only the network
boundaries are stubbed.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.govee.const import CONF_API_KEY, CONF_ENABLE_DIY_SCENES, DOMAIN
from custom_components.govee.models import GoveeDevice
from custom_components.govee.models.device import GoveeCapability

from .test_setup_entry import API_KEY, _api_client, _custom_integrations, _stub_transports  # noqa: F401

DEVICE_ID = "AA:BB:CC:DD:EE:FF:00:21"
SUNSET = {"name": "Sunset", "value": 101}
NEW_LOOK = {"name": "New look", "value": 102}


def _device(*scene_instances: str) -> GoveeDevice:
    return GoveeDevice(
        device_id=DEVICE_ID,
        sku="H6072",
        name="Lamp",
        device_type="devices.types.light",
        capabilities=(
            GoveeCapability(type="devices.capabilities.on_off", instance="powerSwitch", parameters={}),
            *(
                GoveeCapability(type="devices.capabilities.dynamic_scene", instance=name, parameters={})
                for name in scene_instances
            ),
        ),
    )


async def _setup(hass: HomeAssistant, device: GoveeDevice, state, diys: list, **options) -> MagicMock:
    client = _api_client(device, state)
    client.get_dynamic_scenes = AsyncMock(return_value=[{"name": "Aurora", "value": {"id": 9}}])
    client.get_diy_scenes = AsyncMock(return_value=diys)
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_API_KEY: API_KEY}, options=options, version=2)
    entry.add_to_hass(hass)
    patches = _stub_transports(hass, client)
    for p in patches:
        p.start()
    try:
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    finally:
        for p in patches:
            p.stop()
    return client


def _entity_id(hass: HomeAssistant, platform: str, suffix: str) -> str | None:
    return er.async_get(hass).async_get_entity_id(platform, DOMAIN, f"{DEVICE_ID}{suffix}")


def _diy_options(hass: HomeAssistant) -> list[str] | None:
    entity_id = _entity_id(hass, "select", "_diy_scene_select")
    state = hass.states.get(entity_id) if entity_id else None
    return state.attributes["options"] if state else None


async def _refresh(hass: HomeAssistant, how: str) -> None:
    if how == "button":
        entity_id = _entity_id(hass, "button", "_refresh_scenes")
        assert entity_id, "no Refresh scenes button"
        await hass.services.async_call("button", "press", {"entity_id": entity_id}, blocking=True)
    else:
        await hass.services.async_call(DOMAIN, "refresh_scenes", {}, blocking=True)
    await hass.async_block_till_done()


@pytest.mark.parametrize("how", ["button", "service"])
async def test_refresh_adds_a_new_diy_to_the_dropdown(hass: HomeAssistant, mock_device_state, how: str) -> None:
    client = await _setup(hass, _device("lightScene", "diyScene"), mock_device_state, [SUNSET])
    assert _diy_options(hass) == ["None", "Sunset"]

    client.get_diy_scenes.return_value = [SUNSET, NEW_LOOK]
    await _refresh(hass, how)

    assert _diy_options(hass) == ["None", "Sunset", "New look"]


@pytest.mark.parametrize("how", ["button", "service"])
async def test_refresh_creates_the_dropdown_for_the_first_diy(
    hass: HomeAssistant, mock_device_state, how: str
) -> None:
    client = await _setup(hass, _device("lightScene", "diyScene"), mock_device_state, [])
    assert _diy_options(hass) is None

    client.get_diy_scenes.return_value = [NEW_LOOK]
    await _refresh(hass, how)
    assert _diy_options(hass) == ["None", "New look"]

    client.get_diy_scenes.return_value = [NEW_LOOK, SUNSET]
    await _refresh(hass, how)
    assert _diy_options(hass) == ["None", "New look", "Sunset"]


async def test_diy_only_device_has_a_refresh_button(hass: HomeAssistant, mock_device_state) -> None:
    client = await _setup(hass, _device("diyScene"), mock_device_state, [SUNSET])

    client.get_diy_scenes.return_value = [SUNSET, NEW_LOOK]
    await _refresh(hass, "button")

    assert _diy_options(hass) == ["None", "Sunset", "New look"]


async def test_refresh_respects_the_diy_option(hass: HomeAssistant, mock_device_state) -> None:
    client = await _setup(
        hass, _device("lightScene", "diyScene"), mock_device_state, [], **{CONF_ENABLE_DIY_SCENES: False}
    )

    client.get_diy_scenes.return_value = [NEW_LOOK]
    await _refresh(hass, "service")

    assert _diy_options(hass) is None
