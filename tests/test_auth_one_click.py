"""Tests for GoveeAuthClient.fetch_one_clicks (exec-plat/home)."""

from __future__ import annotations

import json
import logging
from contextlib import asynccontextmanager
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import pytest

from custom_components.govee.api.auth import GOVEE_BFF_ONE_CLICK_URL, GoveeAuthClient
from custom_components.govee.api.exceptions import GoveeApiError, GoveeAuthError

TOKEN = "secret-token-abc123"
IOT_MSG = json.dumps({"msg": {"cmd": "turn", "data": {"val": 1}}})


@asynccontextmanager
async def _cm(value: Any):
    yield value


def _response(status: int, body: Any = None, *, json_error: Exception | None = None) -> MagicMock:
    response = MagicMock()
    response.status = status
    response.json = AsyncMock(return_value=body, side_effect=json_error)
    return response


def _client(response: MagicMock, captured: dict[str, Any] | None = None) -> GoveeAuthClient:
    session = MagicMock(spec=aiohttp.ClientSession)

    def _get(url: str, *, headers: dict[str, str] | None = None, **_kw: Any):
        if captured is not None:
            captured["url"] = url
            captured["headers"] = headers
            captured["method"] = "GET"
        return _cm(response)

    session.get = _get
    return GoveeAuthClient(session=session)


def _body() -> dict[str, Any]:
    return {
        "status": 200,
        "data": {
            "components": [
                {
                    "oneClicks": [
                        {
                            "name": "Movie night",
                            "iotRules": [
                                {
                                    "deviceObj": {"topic": "GD/abc", "sku": "H6008", "device": "AA:BB"},
                                    "rule": [{"iotMsg": IOT_MSG}],
                                }
                            ],
                        },
                        {"name": "Empty", "iotRules": []},
                    ]
                }
            ]
        },
    }


async def test_success_parses_and_sends_headers() -> None:
    """should GET the exact URL with Bearer, clientId, clientType and iotVersion headers."""
    captured: dict[str, Any] = {}
    client = _client(_response(200, _body()), captured)

    result = await client.fetch_one_clicks(TOKEN, client_id="cid-123")

    assert captured["method"] == "GET"
    assert captured["url"] == GOVEE_BFF_ONE_CLICK_URL
    headers = captured["headers"]
    assert headers["Authorization"] == f"Bearer {TOKEN}"
    assert headers["clientId"] == "cid-123"
    assert headers["clientType"] == "1"
    assert headers["iotVersion"] == "0"
    assert [oc.name for oc in result.one_clicks] == ["Movie night"]
    assert result.one_clicks[0].steps[0].payload == IOT_MSG
    assert result.skipped == 1


async def test_default_client_id_is_the_login_one() -> None:
    """should fall back to the client id stored on the client."""
    captured: dict[str, Any] = {}
    client = _client(_response(200, _body()), captured)
    client._client_id = "login-cid"

    await client.fetch_one_clicks(TOKEN)

    assert captured["headers"]["clientId"] == "login-cid"


async def test_http_401_raises_auth_error() -> None:
    """should raise GoveeAuthError on HTTP 401."""
    client = _client(_response(401, {"message": "expired"}))

    with pytest.raises(GoveeAuthError):
        await client.fetch_one_clicks(TOKEN)


async def test_in_body_401_with_http_200_raises_auth_error() -> None:
    """should raise GoveeAuthError for an error envelope under HTTP 200."""
    client = _client(_response(200, {"status": 401, "message": "token rejected"}))

    with pytest.raises(GoveeAuthError):
        await client.fetch_one_clicks(TOKEN)


async def test_in_body_error_with_http_200_raises_api_error() -> None:
    """should raise GoveeApiError for a non-auth in-body error status."""
    client = _client(_response(200, {"status": 500, "message": "boom"}))

    with pytest.raises(GoveeApiError) as err:
        await client.fetch_one_clicks(TOKEN)

    assert not isinstance(err.value, GoveeAuthError)


async def test_http_500_raises_api_error_with_code() -> None:
    """should raise GoveeApiError carrying the HTTP status."""
    client = _client(_response(500, {"message": "server down"}))

    with pytest.raises(GoveeApiError) as err:
        await client.fetch_one_clicks(TOKEN)

    assert err.value.code == 500


async def test_http_500_non_json_body_raises_api_error() -> None:
    """should raise GoveeApiError, not a raw decode error, for an HTML error page."""
    client = _client(_response(502, json_error=ValueError("not json")))

    with pytest.raises(GoveeApiError) as err:
        await client.fetch_one_clicks(TOKEN)

    assert err.value.code == 502


@pytest.mark.parametrize("failure", [ValueError("bad json"), aiohttp.ContentTypeError(MagicMock(), ())])
async def test_malformed_200_body_raises_api_error(failure: Exception) -> None:
    """should raise GoveeApiError when a 200 body is not JSON."""
    client = _client(_response(200, json_error=failure))

    with pytest.raises(GoveeApiError, match="invalid JSON"):
        await client.fetch_one_clicks(TOKEN)


@pytest.mark.parametrize(
    "body",
    [
        {"status": 200, "message": "success"},
        {"status": 200, "data": None},
        {"status": 200, "data": {"components": None}},
    ],
)
async def test_200_without_components_raises_api_error(body: dict[str, Any]) -> None:
    """should treat a 200 reply with no components list as a failure, never as an empty account."""
    client = _client(_response(200, body))

    with pytest.raises(GoveeApiError, match="no components"):
        await client.fetch_one_clicks(TOKEN)


async def test_200_with_empty_components_is_an_empty_account() -> None:
    """should return no Tap-to-Runs when Govee sends an empty components list."""
    client = _client(_response(200, {"status": 200, "data": {"components": []}}))

    result = await client.fetch_one_clicks(TOKEN)

    assert result.one_clicks == () and result.skipped == 0


async def test_logs_contain_no_token_or_iot_message(caplog: pytest.LogCaptureFixture) -> None:
    """should log counts only, never the token or iotMsg contents."""
    client = _client(_response(200, _body()))

    with caplog.at_level(logging.DEBUG):
        await client.fetch_one_clicks(TOKEN)

    assert TOKEN not in caplog.text
    assert "turn" not in caplog.text
    assert IOT_MSG not in caplog.text
    assert "1 parsed, 1 skipped" in caplog.text
