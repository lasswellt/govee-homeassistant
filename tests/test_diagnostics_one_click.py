"""Diagnostics carry Tap-to-Run counts only, never names, topics or payloads (#288)."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock

import pytest

from custom_components.govee.diagnostics import async_get_config_entry_diagnostics
from custom_components.govee.models.one_click import OneClick, OneClickStep

from .test_diagnostics import _coordinator_stub, _entry_stub


@pytest.fixture(autouse=True)
def _stub_lan_scan(monkeypatch):
    """Keep the entry dump offline."""
    monkeypatch.setattr("custom_components.govee.diagnostics.async_scan_lan_devices", AsyncMock(return_value=[]))
    monkeypatch.setattr("custom_components.govee.diagnostics.async_probe_lan_raw", AsyncMock(return_value={}))
    monkeypatch.setattr(
        "custom_components.govee.diagnostics.network.async_get_enabled_source_ips", AsyncMock(return_value=[])
    )


def _one_click(idx: int) -> OneClick:
    return OneClick(
        id=f"7_{idx}" if idx == 1 else f"oc_{idx}",
        name=f"Bedtime-Marker{idx}",
        group_name=None,
        steps=(OneClickStep(topic=f"GD/abc123topic{idx}", payload=f'{{"msg":"PAYLOAD-MARKER{idx}"}}'),),
    )


async def test_counts_only_when_enabled() -> None:
    clicks = {c.id: c for c in (_one_click(1), _one_click(2))}
    coordinator = _coordinator_stub(one_clicks_enabled=True, one_clicks=clicks, one_click_skipped=3)
    dump = await async_get_config_entry_diagnostics(None, _entry_stub(coordinator))
    assert dump["one_clicks"] == {
        "enabled": True,
        "one_click_count": 2,
        "one_click_skipped": 3,
        "id_from_preset": 1,
        "id_fallback": 1,
    }
    text = json.dumps(dump, default=str)
    for needle in ("abc123topic", "PAYLOAD-MARKER", "Bedtime-Marker"):
        assert needle not in text


async def test_disabled_reports_zero() -> None:
    coordinator = _coordinator_stub(one_clicks_enabled=False, one_clicks={}, one_click_skipped=0)
    dump = await async_get_config_entry_diagnostics(None, _entry_stub(coordinator))
    assert dump["one_clicks"] == {
        "enabled": False,
        "one_click_count": 0,
        "one_click_skipped": 0,
        "id_from_preset": 0,
        "id_fallback": 0,
    }
