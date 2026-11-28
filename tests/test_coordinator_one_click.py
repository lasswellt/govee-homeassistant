"""Coordinator Tap-to-Run fetch, 24 h refresh and activation."""

from __future__ import annotations

import asyncio
import time
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

import custom_components.govee.coordinator as coord_mod
from custom_components.govee.api.auth import GoveeIotCredentials
from custom_components.govee.api.exceptions import GoveeApiError
from custom_components.govee.const import CONF_ENABLE_ONE_CLICKS
from custom_components.govee.coordinator import (
    ONE_CLICK_REFRESH_INTERVAL,
    GoveeCoordinator,
    one_clicks_updated_signal,
)
from custom_components.govee.models.one_click import OneClick, OneClickParseResult, OneClickStep

CREDS = GoveeIotCredentials(
    token="tok",
    refresh_token="r",
    account_topic="GA/x",
    iot_cert="c",
    iot_key="k",
    iot_ca=None,
    client_id="cid",
    endpoint="ep",
)


def _oc(oc_id: str = "1", name: str = "Movie", payloads: tuple[str, ...] = ('{"a":1}', '{"b":2}')) -> OneClick:
    steps = tuple(OneClickStep(topic=f"GD/{i}", payload=p) for i, p in enumerate(payloads))
    return OneClick(id=oc_id, name=name, group_name=None, steps=steps)


class _FakeAuth:
    """Stand-in for the GoveeAuthClient HTTP client."""

    def __init__(self, outcome: Any) -> None:
        self.outcome = outcome
        self.calls = 0

    async def __aenter__(self) -> "_FakeAuth":
        return self

    async def __aexit__(self, *exc: Any) -> None:
        return None

    async def fetch_one_clicks(self, token: str, client_id: str | None = None) -> Any:
        self.calls += 1
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        return self.outcome


class _Tasks:
    """Captures background-task coroutines so the test runs them."""

    def __init__(self) -> None:
        self.pending: list[Any] = []

    def __call__(self, hass: Any, coro: Any, name: str | None = None, **kw: Any) -> Any:
        self.pending.append(coro)
        task = MagicMock()
        task.done.return_value = False
        return task

    async def run(self) -> None:
        while self.pending:
            await self.pending.pop(0)


def _coordinator(*, enabled: bool = True, iot: GoveeIotCredentials | None = CREDS) -> GoveeCoordinator:
    entry = MagicMock()
    entry.entry_id = "e1"
    entry.title = "Govee"
    entry.options = {CONF_ENABLE_ONE_CLICKS: True} if enabled else {}
    entry.data = {}
    coord = GoveeCoordinator(
        hass=MagicMock(),
        config_entry=entry,
        api_client=MagicMock(),
        iot_credentials=iot,
        poll_interval=60,
        enable_groups=False,
    )
    return coord


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    calls: list[Any] = []
    monkeypatch.setattr(coord_mod, "async_dispatcher_send", lambda hass, sig, *a: calls.append(sig))
    return calls


def _auth(monkeypatch: pytest.MonkeyPatch, outcome: Any) -> _FakeAuth:
    fake = _FakeAuth(outcome)
    monkeypatch.setattr(coord_mod, "GoveeAuthClient", lambda **kw: fake)
    return fake


def _stub_setup(coord: GoveeCoordinator) -> None:
    for name in (
        "_discover_devices",
        "_start_mqtt",
        "_fetch_device_topics",
        "_start_openapi_events",
        "_discover_leak_sensors",
        "_discover_bff_thermometers",
        "_async_setup_lan",
        "_poll_water_detectors",
    ):
        setattr(coord, name, AsyncMock())
    coord._schedule_status_poll = MagicMock()
    coord._schedule_water_detector_poll = MagicMock()


class TestSetupFetch:
    @pytest.mark.asyncio
    async def test_option_off_no_fetch(self, monkeypatch, sent):
        fake = _auth(monkeypatch, OneClickParseResult((_oc(),), 0))
        coord = _coordinator(enabled=False)
        _stub_setup(coord)
        await coord._async_setup()
        assert fake.calls == 0
        assert coord.one_clicks == {}
        assert coord.one_clicks_enabled is False

    @pytest.mark.asyncio
    async def test_no_credentials_no_fetch(self, monkeypatch, sent):
        fake = _auth(monkeypatch, OneClickParseResult((_oc(),), 0))
        coord = _coordinator(iot=None)
        _stub_setup(coord)
        await coord._async_setup()
        assert fake.calls == 0

    @pytest.mark.asyncio
    async def test_loaded_at_setup_and_signal_sent(self, monkeypatch, sent):
        fake = _auth(monkeypatch, OneClickParseResult((_oc("1"), _oc("2", "Party")), 3))
        coord = _coordinator()
        _stub_setup(coord)
        await coord._async_setup()
        assert fake.calls == 1
        assert list(coord.one_clicks) == ["1", "2"]
        assert coord.one_click_skipped == 3
        assert sent == [one_clicks_updated_signal("e1")]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("outcome", [GoveeApiError("boom"), RuntimeError("x"), None])
    async def test_failure_keeps_previous_list(self, monkeypatch, sent, outcome):
        coord = _coordinator()
        _stub_setup(coord)
        _auth(monkeypatch, OneClickParseResult((_oc(),), 1))
        await coord._fetch_one_clicks()
        sent.clear()
        fake = _auth(monkeypatch, outcome)
        await coord._fetch_one_clicks()
        assert fake.calls == 1
        assert list(coord.one_clicks) == ["1"]
        assert coord.one_click_skipped == 1
        assert sent == []
        _auth(monkeypatch, outcome)
        await coord._async_setup()  # setup completes despite the failing fetch


class TestRefresh:
    def _poll_ready(self, coord: GoveeCoordinator) -> _Tasks:
        coord._async_maybe_rediscover_devices = AsyncMock()
        tasks = _Tasks()
        coord._config_entry.async_create_background_task = tasks
        return tasks

    @pytest.mark.asyncio
    async def test_ttl(self, monkeypatch, sent):
        _auth(monkeypatch, OneClickParseResult((_oc(),), 0))
        coord = _coordinator()
        tasks = self._poll_ready(coord)
        await coord._fetch_one_clicks()

        await coord._async_poll_all()
        assert tasks.pending == []

        coord._one_clicks_fetched_at = time.monotonic() - ONE_CLICK_REFRESH_INTERVAL.total_seconds() - 1
        await coord._async_poll_all()
        await coord._async_poll_all()
        assert len(tasks.pending) == 1
        for coro in tasks.pending:
            coro.close()

    @pytest.mark.asyncio
    async def test_never_fetched_is_due(self, monkeypatch, sent):
        # The bounded startup step timed out (or the login arrived after setup):
        # the first poll starts the fetch instead of waiting for a reload.
        _auth(monkeypatch, OneClickParseResult((_oc(),), 0))
        coord = _coordinator()
        tasks = self._poll_ready(coord)
        assert coord._one_clicks_fetched_at is None
        await coord._async_poll_all()
        assert len(tasks.pending) == 1
        await tasks.run()
        assert list(coord.one_clicks) == ["1"]

    @pytest.mark.asyncio
    async def test_cancelled_fetch_leaves_no_stamp(self, monkeypatch, sent):
        # The bounded startup step cancels a hanging fetch: no stamp is left, so
        # the next poll retries instead of waiting out the 24 h interval.
        _auth(monkeypatch, asyncio.CancelledError())
        coord = _coordinator()
        tasks = self._poll_ready(coord)
        with pytest.raises(asyncio.CancelledError):
            await coord._fetch_one_clicks()
        assert coord._one_clicks_fetched_at is None
        await coord._async_poll_all()
        assert len(tasks.pending) == 1
        for coro in tasks.pending:
            coro.close()

    @pytest.mark.asyncio
    async def test_failed_fetch_is_stamped(self, monkeypatch, sent):
        _auth(monkeypatch, GoveeApiError("boom"))
        coord = _coordinator()
        await coord._fetch_one_clicks()
        assert coord._one_clicks_fetched_at is not None

    @pytest.mark.asyncio
    async def test_failed_refresh_retries_after_interval_not_each_poll(self, monkeypatch, sent):
        _auth(monkeypatch, GoveeApiError("boom"))
        coord = _coordinator()
        tasks = self._poll_ready(coord)
        coord._one_clicks_fetched_at = time.monotonic() - ONE_CLICK_REFRESH_INTERVAL.total_seconds() - 1
        await coord._async_poll_all()
        await tasks.run()
        coord._one_click_refresh_task = None
        await coord._async_poll_all()
        assert tasks.pending == []

    @pytest.mark.asyncio
    async def test_unchanged_no_signal_changed_signal(self, monkeypatch, sent):
        _auth(monkeypatch, OneClickParseResult((_oc(),), 0))
        coord = _coordinator()
        await coord._fetch_one_clicks()
        assert len(sent) == 1
        await coord._fetch_one_clicks()
        assert len(sent) == 1
        _auth(monkeypatch, OneClickParseResult((_oc(payloads=("{}",)),), 0))
        await coord._fetch_one_clicks()
        assert len(sent) == 2


class TestActivate:
    def _client(self, results: list[bool], connected: bool = True) -> MagicMock:
        client = MagicMock()
        client.connected = connected
        client.async_publish_raw = AsyncMock(side_effect=results)
        return client

    async def _loaded(self, monkeypatch) -> GoveeCoordinator:
        _auth(monkeypatch, OneClickParseResult((_oc("1", payloads=("p0", "p1", "p2")),), 0))
        coord = _coordinator()
        await coord._fetch_one_clicks()
        return coord

    @pytest.mark.asyncio
    async def test_publishes_in_order(self, monkeypatch, sent):
        coord = await self._loaded(monkeypatch)
        coord._mqtt_client = self._client([True, True, True])
        assert await coord.async_activate_one_click("1") is True
        assert [c.args for c in coord._mqtt_client.async_publish_raw.await_args_list] == [
            ("GD/0", "p0"),
            ("GD/1", "p1"),
            ("GD/2", "p2"),
        ]

    @pytest.mark.asyncio
    async def test_failure_stops_run(self, monkeypatch, sent):
        coord = await self._loaded(monkeypatch)
        coord._mqtt_client = self._client([True, False, True])
        assert await coord.async_activate_one_click("1") is False
        assert coord._mqtt_client.async_publish_raw.await_count == 2

    @pytest.mark.asyncio
    async def test_mqtt_down(self, monkeypatch, sent):
        coord = await self._loaded(monkeypatch)
        coord._mqtt_client = self._client([], connected=False)
        assert await coord.async_activate_one_click("1") is False
        coord._mqtt_client.async_publish_raw.assert_not_awaited()
        coord._mqtt_client = None
        assert await coord.async_activate_one_click("1") is False

    @pytest.mark.asyncio
    async def test_unknown_id(self, monkeypatch, sent):
        coord = await self._loaded(monkeypatch)
        coord._mqtt_client = self._client([True])
        assert await coord.async_activate_one_click("nope") is False
        coord._mqtt_client.async_publish_raw.assert_not_awaited()
