"""Tap-to-Run scene platform, driven through a real config entry setup."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import asdict
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.govee.const import (
    CONF_API_KEY,
    CONF_EMAIL,
    CONF_ENABLE_ONE_CLICKS,
    CONF_PASSWORD,
    DOMAIN,
    KEY_IOT_CREDENTIALS,
    hub_device_identifier,
)
from custom_components.govee.models.one_click import OneClick, OneClickParseResult, OneClickStep
from tests.test_setup_entry_account import (  # noqa: F401
    API_KEY,
    CREDS,
    EMAIL,
    PASSWORD,
    _api_client,
    _auth_client,
    _events_client,
    _mqtt_client,
    _custom_integrations,
)


def _click(one_click_id: str, name: str, *payloads: str) -> OneClick:
    steps = tuple(OneClickStep(topic=f"GD/{one_click_id}/{i}", payload=p) for i, p in enumerate(payloads or ("{}",)))
    return OneClick(id=one_click_id, name=name, group_name=None, steps=steps)


@asynccontextmanager
async def _setup(
    hass: HomeAssistant,
    device,
    state,
    clicks: list[OneClick],
    *,
    options: dict | None = None,
    account: bool = True,
    publish_ok: bool = True,
) -> AsyncIterator[tuple[MockConfigEntry, list[OneClick], AsyncMock]]:
    """Set up an entry; yields (entry, mutable click list, publish mock)."""
    data = {CONF_API_KEY: API_KEY}
    if account:
        data.update({CONF_EMAIL: EMAIL, CONF_PASSWORD: PASSWORD, KEY_IOT_CREDENTIALS: asdict(CREDS)})
    entry = MockConfigEntry(domain=DOMAIN, data=data, options=options or {}, version=2)
    entry.add_to_hass(hass)

    current = list(clicks)
    auth = _auth_client(login=CREDS)
    auth.fetch_one_clicks = AsyncMock(side_effect=lambda *a, **k: OneClickParseResult(one_clicks=tuple(current)))
    mqtt = _mqtt_client()
    mqtt.connected = True
    publish = AsyncMock(return_value=publish_ok)
    mqtt.async_publish_raw = publish
    patches = [
        patch("custom_components.govee.GoveeApiClient", return_value=_api_client(device, state)),
        patch("custom_components.govee.GoveeAuthClient", return_value=auth),
        patch("custom_components.govee.coordinator.GoveeAuthClient", return_value=auth),
        patch("custom_components.govee.coordinator.GoveeAwsIotClient", return_value=mqtt),
        patch("custom_components.govee.coordinator.GoveeOpenApiEventClient", return_value=_events_client()),
        patch("custom_components.govee.coordinator.GoveeCoordinator._async_setup_lan", AsyncMock()),
        patch("custom_components.govee.coordinator.GoveeCoordinator.setup_ble_subscriptions", return_value=[]),
    ]
    for p in patches:
        p.start()
    try:
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        yield entry, current, publish
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
    finally:
        for p in patches:
            p.stop()


def _scene_ids(hass: HomeAssistant, entry: MockConfigEntry) -> set[str]:
    registry = er.async_get(hass)
    return {e.unique_id for e in er.async_entries_for_config_entry(registry, entry.entry_id) if e.domain == "scene"}


async def _refresh(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await entry.runtime_data._fetch_one_clicks()
    await hass.async_block_till_done()


ON = {CONF_ENABLE_ONE_CLICKS: True}


async def test_scenes_created_on_hub_device(hass, mock_light_device, mock_device_state) -> None:
    clicks = [_click("1", "Movie"), _click("2", "Bed")]
    async with _setup(hass, mock_light_device, mock_device_state, clicks, options=ON) as (entry, _, _):
        assert _scene_ids(hass, entry) == {f"{entry.entry_id}_one_click_1", f"{entry.entry_id}_one_click_2"}
        registry = er.async_get(hass)
        reg = registry.async_get(registry.async_get_entity_id("scene", DOMAIN, f"{entry.entry_id}_one_click_1"))
        device = dr.async_get(hass).async_get(reg.device_id)
        assert (DOMAIN, hub_device_identifier(entry.entry_id)) in device.identifiers
        assert device.name == "Govee Integration"
        assert hass.states.get(reg.entity_id).attributes["friendly_name"].endswith("Tap-to-Run Movie")


async def test_activate_publishes_steps_in_order(hass, mock_light_device, mock_device_state) -> None:
    clicks = [_click("1", "Movie", "a", "b", "c")]
    async with _setup(hass, mock_light_device, mock_device_state, clicks, options=ON) as (entry, _, publish):
        entity_id = er.async_get(hass).async_get_entity_id("scene", DOMAIN, f"{entry.entry_id}_one_click_1")
        await hass.services.async_call("scene", "turn_on", {"entity_id": entity_id}, blocking=True)
        assert [c.args for c in publish.await_args_list] == [("GD/1/0", "a"), ("GD/1/1", "b"), ("GD/1/2", "c")]


async def test_failed_publish_raises_translated_error(hass, mock_light_device, mock_device_state) -> None:
    clicks = [_click("1", "Movie")]
    async with _setup(hass, mock_light_device, mock_device_state, clicks, options=ON, publish_ok=False) as (
        entry,
        _,
        _,
    ):
        entity_id = er.async_get(hass).async_get_entity_id("scene", DOMAIN, f"{entry.entry_id}_one_click_1")
        with pytest.raises(HomeAssistantError) as err:
            await hass.services.async_call("scene", "turn_on", {"entity_id": entity_id}, blocking=True)
        assert err.value.translation_key == "one_click_failed"
        assert err.value.translation_placeholders == {"name": "Movie"}


async def test_refresh_adds_removes_and_renames(hass, mock_light_device, mock_device_state) -> None:
    clicks = [_click("1", "Movie"), _click("2", "Bed")]
    async with _setup(hass, mock_light_device, mock_device_state, clicks, options=ON) as (entry, current, _):
        registry = er.async_get(hass)
        uid = lambda i: f"{entry.entry_id}_one_click_{i}"  # noqa: E731
        gone = registry.async_get_entity_id("scene", DOMAIN, uid("2"))

        current[:] = [_click("1", "Cinema"), _click("3", "Party")]
        await _refresh(hass, entry)

        assert _scene_ids(hass, entry) == {uid("1"), uid("3")}
        assert hass.states.get(gone) is None
        assert registry.async_get(gone) is None
        renamed = hass.states.get(registry.async_get_entity_id("scene", DOMAIN, uid("1")))
        assert renamed.attributes["friendly_name"].endswith("Tap-to-Run Cinema")
        assert hass.states.get(registry.async_get_entity_id("scene", DOMAIN, uid("3"))) is not None


async def test_option_off_removes_leftover_scenes(hass, mock_light_device, mock_device_state) -> None:
    clicks = [_click("1", "Movie")]
    async with _setup(hass, mock_light_device, mock_device_state, clicks, options=ON) as (entry, _, _):
        assert len(_scene_ids(hass, entry)) == 1
    await hass.config_entries.async_unload(entry.entry_id)
    hass.config_entries.async_update_entry(entry, options={})
    async with _setup_existing(hass, entry, mock_light_device, mock_device_state):
        assert _scene_ids(hass, entry) == set()
        assert hass.states.async_entity_ids("scene") == []


@asynccontextmanager
async def _setup_existing(hass, entry, device, state) -> AsyncIterator[None]:
    auth = _auth_client(login=CREDS)
    auth.fetch_one_clicks = AsyncMock(return_value=OneClickParseResult())
    with (
        patch("custom_components.govee.GoveeApiClient", return_value=_api_client(device, state)),
        patch("custom_components.govee.GoveeAuthClient", return_value=auth),
        patch("custom_components.govee.coordinator.GoveeAuthClient", return_value=auth),
        patch("custom_components.govee.coordinator.GoveeAwsIotClient", return_value=_mqtt_client()),
        patch("custom_components.govee.coordinator.GoveeOpenApiEventClient", return_value=_events_client()),
        patch("custom_components.govee.coordinator.GoveeCoordinator._async_setup_lan", AsyncMock()),
        patch("custom_components.govee.coordinator.GoveeCoordinator.setup_ble_subscriptions", return_value=[]),
    ):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        yield
        await hass.config_entries.async_unload(entry.entry_id)


async def test_api_key_only_entry_has_no_scenes(hass, mock_light_device, mock_device_state) -> None:
    async with _setup(
        hass, mock_light_device, mock_device_state, [_click("1", "Movie")], options=ON, account=False
    ) as (
        entry,
        _,
        _,
    ):
        assert _scene_ids(hass, entry) == set()
        assert hass.states.async_entity_ids("scene") == []
