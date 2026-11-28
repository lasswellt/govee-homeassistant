"""Tests for GoveeAuthClient.fetch_diy_groups (appsku groups-diys) and goods_types()."""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import pytest

from custom_components.govee.api.auth import (
    GOVEE_DIY_GROUPS_URL,
    GoveeAuthClient,
    _parse_diy_group_codes,
)
from custom_components.govee.api.exceptions import GoveeApiError, GoveeAuthError

TOKEN = "secret-token-abc123"


@asynccontextmanager
async def _cm(value: Any):
    yield value


def _response(status: int, body: Any = None) -> MagicMock:
    response = MagicMock()
    response.status = status
    response.json = AsyncMock(return_value=body)
    return response


def _client(response: MagicMock, captured: dict[str, Any] | None = None) -> GoveeAuthClient:
    session = MagicMock(spec=aiohttp.ClientSession)

    def _get(url: str, *, headers: dict[str, str] | None = None, params: Any = None, **_kw: Any):
        if captured is not None:
            captured.update(url=url, headers=headers, params=params, method="GET")
        return _cm(response)

    session.get = _get
    return GoveeAuthClient(session=session)


async def test_request_shape() -> None:
    """should GET the groups-diys URL with params and Bearer headers."""
    captured: dict[str, Any] = {}
    client = _client(_response(200, {"status": 200, "data": {"diys": []}}), captured)

    assert await client.fetch_diy_groups(TOKEN, "H6008", 7, "AA:BB") == []

    assert captured["method"] == "GET"
    assert captured["url"] == GOVEE_DIY_GROUPS_URL
    assert captured["params"] == {"sku": "H6008", "goodsType": "7", "device": "AA:BB"}
    assert captured["headers"]["Authorization"] == f"Bearer {TOKEN}"
    assert captured["headers"]["clientType"] == "1"


def test_parse_group_list() -> None:
    """should read codes from a list of groups."""
    data = {"data": {"diys": [{"diys": [{"code": 1}, {"code": 2}]}, {"diys": [{"code": 3}]}]}}
    assert _parse_diy_group_codes(data) == [1, 2, 3]


def test_parse_diy_groups_dict() -> None:
    """should read codes from data.diys.diyGroups."""
    data = {"data": {"diys": {"diyGroups": [{"diys": [{"diyCode": 5}, {"code": 6}]}]}}}
    assert _parse_diy_group_codes(data) == [5, 6]


def test_parse_flat_list_and_numeric_strings() -> None:
    """should read a flat diy list and coerce numeric strings."""
    data = {"data": {"diys": [{"code": "10"}, {"diyCode": " 11 "}]}}
    assert _parse_diy_group_codes(data) == [10, 11]


def test_parse_skips_junk_and_dedupes() -> None:
    """should skip malformed entries and drop duplicates, keeping order."""
    data = {
        "data": {
            "diys": [
                "junk",
                None,
                {"diys": [{"code": 4}, {"code": "x"}, {"code": True}, {"name": "n"}, 5, {"code": 4}, {"code": 3}]},
                {"diys": "bad"},
            ]
        }
    }
    assert _parse_diy_group_codes(data) == [4, 3]


@pytest.mark.parametrize(
    "data",
    [None, [], {"data": None}, {"data": {}}, {"data": {"diys": "x"}}, {"data": {"diys": {"diyGroups": 3}}}],
)
def test_parse_bad_shapes(data: Any) -> None:
    """should return [] for bodies of the wrong shape."""
    assert _parse_diy_group_codes(data) == []


async def test_http_401_raises_auth_error() -> None:
    """should raise GoveeAuthError on HTTP 401."""
    client = _client(_response(401, {"message": "expired"}))
    with pytest.raises(GoveeAuthError):
        await client.fetch_diy_groups(TOKEN, "H6008", 7, "AA:BB")


async def test_http_500_raises_api_error_with_code() -> None:
    """should raise GoveeApiError carrying the HTTP status."""
    client = _client(_response(500, {"message": "down"}))
    with pytest.raises(GoveeApiError) as err:
        await client.fetch_diy_groups(TOKEN, "H6008", 7, "AA:BB")
    assert err.value.code == 500


async def test_in_body_error_raises_api_error() -> None:
    """should raise GoveeApiError for an error envelope under HTTP 200."""
    client = _client(_response(200, {"status": 500, "message": "boom"}))
    with pytest.raises(GoveeApiError):
        await client.fetch_diy_groups(TOKEN, "H6008", 7, "AA:BB")


async def test_goods_types_from_both_lists() -> None:
    """should record goodsType from the legacy and BFF lists, coercing strings."""
    legacy = _response(
        200,
        {"status": 200, "devices": [{"device": "L1", "goodsType": 3}, {"device": "B1", "goodsType": 1}]},
    )
    bff = _response(
        200,
        {
            "status": 200,
            "data": {
                "devices": [
                    {"device": "B1", "goodsType": "9"},
                    {"device": "B2", "goodsType": "x"},
                    {"device": "B3"},
                    {"device": "B4", "goodsType": True},
                    {"goodsType": 5},
                ]
            },
        },
    )
    session = MagicMock(spec=aiohttp.ClientSession)
    session.post = lambda *a, **k: _cm(legacy)
    session.get = lambda *a, **k: _cm(bff)
    client = GoveeAuthClient(session=session)
    assert client.goods_types() == {}

    await client.fetch_device_topics(TOKEN)

    assert client.goods_types() == {"L1": 3, "B1": 9}
    client.goods_types()["Z"] = 1
    assert "Z" not in client.goods_types()
