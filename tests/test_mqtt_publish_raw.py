"""Tests for GoveeAwsIotClient.async_publish_raw."""

from __future__ import annotations

import logging
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.govee.api.auth import GoveeIotCredentials
from custom_components.govee.api.mqtt import ACK_TIMEOUT, GoveeAwsIotClient

TOPIC = "GD/0123456789abcdef0123456789abcdef0123456789"
PAYLOAD = '{"msg": {"type":1,  "cmd":"ptReal",\n "data":{"command":["qgUB"]}}, "b" :1,"a":2}'


def _client(connected: bool = True) -> GoveeAwsIotClient:
    creds = GoveeIotCredentials(
        token="t",
        refresh_token="r",
        account_topic="GA/account",
        iot_cert="cert",
        iot_key="key",
        iot_ca=None,
        client_id="cid",
        endpoint="endpoint",
    )
    client = GoveeAwsIotClient(creds, on_state_update=MagicMock())
    client._client = MagicMock()
    client._client.publish = AsyncMock()
    client._connected = connected
    return client


@pytest.mark.asyncio
async def test_payload_passed_through_unchanged() -> None:
    client = _client()

    assert await client.async_publish_raw(TOPIC, PAYLOAD) is True

    client._client.publish.assert_awaited_once()
    args, kwargs = client._client.publish.await_args
    assert args == (TOPIC, PAYLOAD)
    assert args[1] is PAYLOAD
    assert kwargs == {"qos": 1, "timeout": ACK_TIMEOUT}


@pytest.mark.asyncio
async def test_disconnected_returns_false_without_publish() -> None:
    client = _client(connected=False)

    assert await client.async_publish_raw(TOPIC, PAYLOAD) is False

    client._client.publish.assert_not_called()


@pytest.mark.asyncio
async def test_no_client_returns_false() -> None:
    client = _client()
    client._client = None

    assert await client.async_publish_raw(TOPIC, PAYLOAD) is False


@pytest.mark.asyncio
@pytest.mark.parametrize(("topic", "payload"), [("", PAYLOAD), (TOPIC, "")])
async def test_empty_topic_or_payload_returns_false(topic: str, payload: str) -> None:
    client = _client()

    assert await client.async_publish_raw(topic, payload) is False

    client._client.publish.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [TimeoutError("ack"), OSError("broken pipe")])
async def test_publish_failure_returns_false(error: Exception) -> None:
    client = _client()
    client._client.publish.side_effect = error

    assert await client.async_publish_raw(TOPIC, PAYLOAD) is False


@pytest.mark.asyncio
async def test_logs_never_contain_payload(caplog: pytest.LogCaptureFixture) -> None:
    secret = '{"secret-marker": "do-not-log"}'
    ok = _client()
    bad = _client()
    bad._client.publish.side_effect = TimeoutError("ack")
    off = _client(connected=False)

    with caplog.at_level(logging.DEBUG, logger="custom_components.govee.api.mqtt"):
        await ok.async_publish_raw(TOPIC, secret)
        await bad.async_publish_raw(TOPIC, secret)
        await off.async_publish_raw(TOPIC, secret)
        await ok.async_publish_raw("", secret)

    assert caplog.records
    assert "secret-marker" not in caplog.text
    assert TOPIC not in caplog.text
    assert TOPIC[:30] in caplog.text
