"""Govee authentication API for AWS IoT MQTT credentials.

Authenticates with Govee's account API to obtain certificates for AWS IoT MQTT
which provides real-time device state updates.

Reference: homebridge-govee, govee2mqtt implementations
"""

from __future__ import annotations

import base64
import json
import logging
import re
import time
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import aiohttp
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
    pkcs12,
)
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from ..models.device import (
    LEAK_HUB_SKUS,
    LEAK_SENSOR_SKUS,
    PROBE_THERMOMETER_BFF_SKUS,
    THERMO_HYGRO_BFF_READ_SKUS,
    THERMO_HYGRO_BFF_SKUS,
)
from ..models.one_click import OneClickParseResult, parse_one_clicks
from .exceptions import (
    Govee2FACodeInvalidError,
    Govee2FARequiredError,
    GoveeApiError,
    GoveeAuthError,
    GoveeLoginRejectedError,
)

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)

# Fields that should be redacted in debug logs (contain credentials/secrets)
_SENSITIVE_FIELDS = frozenset(
    {
        "token",
        "refreshToken",
        "password",
        "p12",
        "p12Pass",
        "p12_pass",
        "privateKey",
        "certificatePem",
        "caCertificate",
    }
)


def _safe_int(value: Any) -> int | None:
    """int(value) or None — Govee numeric fields occasionally arrive as strings.

    Guards the water-detector ``lastTime``/``battery`` parse so a stray string
    can't raise during the coordinator's ``last_time > prev_time`` comparison
    and silently kill polling (issue #62).
    """
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _sanitize_response_for_logging(data: Any) -> Any:
    """Mask sensitive fields in API response for safe logging.

    Args:
        data: API response (typically a dictionary).

    Returns:
        Copy of dict with sensitive values replaced by [REDACTED],
        or original value if not a dict.
    """
    if not isinstance(data, dict):
        return data

    sanitized: dict[str, Any] = {}
    for key, value in data.items():
        if key in _SENSITIVE_FIELDS:
            sanitized[key] = "[REDACTED]"
        elif isinstance(value, dict):
            sanitized[key] = _sanitize_response_for_logging(value)
        elif isinstance(value, str) and len(value) > 100:
            # Truncate long strings (likely base64 data)
            sanitized[key] = f"{value[:50]}...[truncated, {len(value)} chars]"
        else:
            sanitized[key] = value
    return sanitized


# 12+ hex chars (with or without separators) — catches MAC-derived ids used as
# dict keys, which must not appear in the PII-free skeleton.
_HEXKEY_RE = re.compile(r"^[0-9A-Fa-f]{2}([:_-]?[0-9A-Fa-f]{2}){5,}$")


def _shape_skeleton(obj: Any, _depth: int = 0) -> Any:
    """Summarize a JSON value as field-names + types + lengths (no scalar values).

    Recurses into dicts, the first element of lists, and JSON-encoded string
    fields. Drops MAC-shaped dict keys. Used for the BFF response skeleton (#87)
    so diagnostics reveal response *shape* without leaking any values.
    """
    if _depth > 12:
        return "..."
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for key, value in obj.items():
            if isinstance(key, str) and _HEXKEY_RE.match(key):
                continue
            out[key] = _shape_skeleton(value, _depth + 1)
        return out
    if isinstance(obj, list):
        shape: list[Any] = [f"list[{len(obj)}]"]
        if obj:
            shape.append(_shape_skeleton(obj[0], _depth + 1))
        return shape
    if isinstance(obj, str):
        stripped = obj.strip()
        if stripped[:1] in ("{", "[") and len(stripped) < 100_000:
            try:
                return {"_json_str": _shape_skeleton(json.loads(stripped), _depth + 1)}
            except (json.JSONDecodeError, ValueError):
                pass
        return "str"
    if isinstance(obj, bool):
        return "bool"
    if obj is None:
        return "null"
    return type(obj).__name__


# Value-level identity patterns masked in the redacted BFF value dump (#114).
_IP_RE = re.compile(r"^\d{1,3}(\.\d{1,3}){3}$")
_MACVAL_RE = re.compile(r"^[0-9A-Fa-f]{2}([:_-][0-9A-Fa-f]{2}){3,}$")
# Dict keys whose *values* are identity/PII regardless of shape — dropped from
# the redacted dump. Matched case-insensitively as a substring, so "deviceName",
# "wifiSsid", "bleName", "latitude" etc. are all covered (#114).
_BFF_PII_KEY_SUBSTRINGS = (
    "name",
    "mac",
    "address",
    "ssid",
    "bssid",
    "uuid",
    "token",
    "secret",
    "topic",
    "latitude",
    "longitude",
    "email",
)


def _redact_bff_values(obj: Any, _depth: int = 0) -> Any:
    """Recursively redact identity values from a BFF settings/data subtree (#114).

    Companion to ``_shape_skeleton`` but *preserves* the diagnostic-useful
    scalars (numbers, bools, short non-identity strings) so a diagnostics
    download can reveal which fields the BFF actually carries per device
    (battery, signal, current temp/humidity, air-quality, …). Masks MAC/IP-
    shaped values, drops MAC-shaped or identity-named keys, truncates long
    strings (certs/base64), and parses nested JSON-encoded string fields.
    """
    if _depth > 8:
        return "..."
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for key, value in obj.items():
            if not isinstance(key, str) or _HEXKEY_RE.match(key):
                continue
            if any(s in key.lower() for s in _BFF_PII_KEY_SUBSTRINGS):
                out[key] = "[REDACTED]"
                continue
            out[key] = _redact_bff_values(value, _depth + 1)
        return out
    if isinstance(obj, list):
        return [_redact_bff_values(v, _depth + 1) for v in obj[:20]]
    if isinstance(obj, str):
        stripped = obj.strip()
        if stripped[:1] in ("{", "[") and len(stripped) < 100_000:
            try:
                return _redact_bff_values(json.loads(stripped), _depth + 1)
            except (json.JSONDecodeError, ValueError):
                pass
        if _MACVAL_RE.match(stripped) or _IP_RE.match(stripped):
            return "[REDACTED]"
        if len(obj) > 40:
            return f"[truncated, {len(obj)} chars]"
        return obj
    # int / float / bool / None pass through — these are the readings we want.
    return obj


# Govee Account API endpoints
GOVEE_LOGIN_URL = "https://app2.govee.com/account/rest/account/v2/login"
GOVEE_VERIFICATION_URL = "https://app2.govee.com/account/rest/account/v1/verification"
GOVEE_IOT_KEY_URL = "https://app2.govee.com/app/v1/account/iot/key"
GOVEE_DEVICE_LIST_URL = "https://app2.govee.com/device/rest/devices/v1/list"
GOVEE_BFF_DEVICE_LIST_URL = "https://app2.govee.com/bff-app/v1/device/list"
# Standalone water-detector leak alerts (H5054 via H5040 gateway, issue #62).
# These RF-only sensors never reach the developer API / AWS IoT; their trip is
# only retrievable from the account "warning message" history, matching the
# homebridge-govee `http` path.
GOVEE_LEAK_WARN_URL = "https://app2.govee.com/leak/rest/device/v1/warnMessage"
# Marks every leak alert of a standalone detector read — the call behind the
# Govee app's "Read" button on the H5054 detail screen (Govee Home 7.6.21:
# INet.leakWarnLifted, GateWayLeakWarnLiftedRequest). Once read, warnMessage
# has no unread LeakageAlert left, so the detector polls dry again.
GOVEE_LEAK_WARN_LIFTED_URL = "https://app2.govee.com/leak/rest/device/v1/warnLifted"
GOVEE_BFF_ONE_CLICK_URL = "https://app2.govee.com/bff-app/v1/exec-plat/home"
GOVEE_DIY_GROUPS_URL = "https://app2.govee.com/appsku/v1/diys/groups-diys"
# The per-SKU scene library the Govee app draws its scene tab from. Each light
# effect carries the ``sceneCode`` the light reports in its ``aa 05 04`` mode
# frame, next to the ``sceneId``/``scenceParamId`` pair the Developer API uses
# as a scene option's value, so it links a reported code back to a scene.
GOVEE_LIGHT_EFFECT_LIBRARY_URL = "https://app2.govee.com/appsku/v1/light-effect-libraries"
GOVEE_CLIENT_TYPE = "1"
GOVEE_APP_VERSION = "7.4.10"
GOVEE_IOT_VERSION = "0"
GOVEE_USER_AGENT = f"GoveeHome/{GOVEE_APP_VERSION} " "(com.ihoment.GoVeeSensor; build:2; iOS 18.4.0) Alamofire/5.10.2"

# Candidate keys a BFF ``lastDeviceData`` reading may hide behind, each tagged
# centi (True) or plain (False). Govee's gateway-bridged thermo-hygrometers
# (H5310 P2 via H5044, confirmed from #86 diagnostics) report ``tem``/``hum`` as
# centi-units (2350 == 23.50, including negatives: -500 == -5.0). The plain
# fallbacks cover any SKU that reports a already-scaled float. Same defensive
# spirit as models.state.
_BFF_TEMP_KEYS = (
    ("tem", True),
    ("temperature", False),
    ("sensorTemperature", False),
    ("currentTemperature", False),
)
_BFF_HUMIDITY_KEYS = (
    ("hum", True),
    ("humidity", False),
    ("sensorHumidity", False),
    ("currentHumidity", False),
)
# Second temperature probe. Dual-probe SKUs (the H5112 fridge/freezer
# thermometer, issue #150) report each probe separately: ``tem`` is probe 1 and
# ``tem2`` is probe 2, and the settings carry a matching second set of
# ``probeName2`` / ``temMin2`` / ``temMax2`` / ``temCali2`` fields.
#
# Either probe can be absent independently — an unplugged probe 1 reports the
# ``-1`` sentinel while probe 2 reads normally. Reporter diagnostics on #150
# showed exactly that on two of three units, which is why they surfaced no
# temperature at all despite a working probe.
_BFF_TEMP2_KEYS = (
    ("tem2", True),
    ("temperature2", False),
)

# u16 "no reading / no sensor" sentinels Govee reports for a missing centi value
# (e.g. the H5310 pool thermometer has no hygrometer and reports hum == 0xFFFF,
# which would otherwise de-scale to 655.35 — issue #97). 0x7FFF covers a signed
# variant for the temperature key.
_BFF_NO_VALUE_SENTINELS = frozenset({65535, 32767, -1})


def _bff_reading(last_device_data: dict[str, Any], keys: tuple[tuple[str, bool], ...]) -> float | None:
    """Extract a temperature/humidity reading from BFF ``lastDeviceData``.

    Tries each ``(key, is_centi)`` candidate in order; returns the first numeric
    value found. Centi-tagged keys are always divided by 100 when integer (so
    2350 -> 23.5, -500 -> -5.0, 50 -> 0.5 — no magnitude guess, which would mis-
    handle near-0 readings). Plain keys pass through unscaled. Returns None when
    no candidate key holds a usable number.
    """
    for key, is_centi in keys:
        if key not in last_device_data:
            continue
        raw = last_device_data[key]
        if raw is None or raw == "":
            continue
        try:
            value = float(raw)
        except (TypeError, ValueError):
            continue
        if is_centi and isinstance(raw, int):
            # 0xFFFF (and signed variants) mean "no reading / no sensor", not a
            # real centi value — treat as absent so we don't surface 655.35 (#97).
            if raw in _BFF_NO_VALUE_SENTINELS:
                continue
            value /= 100.0
        return value
    return None


def _raise_for_bff_status(data: Any, context: str) -> None:
    """Raise when a BFF response carries an error in its *body* (issue #132).

    Govee's BFF answers an expired or rejected token with **HTTP 200** and an
    error envelope — ``{"status": 401, "message": "..."}`` with no ``data`` key
    at all. Every device-list caller then reads ``data["data"]["devices"]``,
    gets ``[]`` from the missing key, and carries on as though the account
    genuinely owns no devices.

    Nothing about that is visible to the user. Battery levels and
    gateway-bridged readings simply stop, MQTT keeps working (it authenticates
    with long-lived certificates rather than this token), and the integration
    reports itself healthy. Two accounts on #132 sat in exactly that state,
    both showing a ``{"status": "int", "message": "str"}`` response skeleton
    with no ``devices`` anywhere in it.

    The login path has always checked the in-body status; the BFF paths never
    did. This is that check, shared by all of them.

    Args:
        data: Parsed JSON body.
        context: Short description of the call, used in the error message.

    Raises:
        GoveeAuthError: Body status is 401 — the token is no longer accepted.
        GoveeApiError: Body status is any other non-success value.
    """
    if not isinstance(data, dict):
        return
    status = data.get("status")
    # A missing status is fine: not every BFF endpoint sets one on success.
    if status is None or status == 200:
        return
    message = data.get("message") or f"status {status}"
    _LOGGER.debug(
        "BFF %s returned an in-body error: status=%s message=%r",
        context,
        status,
        message,
    )
    if status == 401:
        raise GoveeAuthError(f"BFF {context} rejected the token: {message}", code=401)
    raise GoveeApiError(f"BFF {context} failed: {message}", code=status)


async def _read_json(response: aiohttp.ClientResponse, context: str) -> Any:
    """Parse a response body, turning undecodable JSON into GoveeApiError.

    Args:
        response: The HTTP response to decode.
        context: Short description of the call, used in the error message.

    Returns:
        The parsed JSON body.

    Raises:
        GoveeApiError: The body was not valid JSON.
    """
    try:
        return await response.json()
    except ValueError as err:  # json.JSONDecodeError
        raise GoveeApiError(f"{context} returned invalid JSON", code=response.status) from err


async def _read_json_lenient(response: aiohttp.ClientResponse) -> Any:
    """The body as JSON, or None when it is not JSON (an HTML/plain-text error page)."""
    try:
        return await response.json()
    except (ValueError, aiohttp.ContentTypeError):
        return None


async def _raise_if_unauthorized(response: aiohttp.ClientResponse, context: str) -> None:
    """Raise GoveeAuthError for HTTP 401, before the body is decoded.

    An expired token must reach the caller as GoveeAuthError so the #132
    re-login runs; decoding first turned a non-JSON 401 body into a generic
    connection error, and some callers mapped any non-200 to GoveeApiError.
    """
    if response.status != 401:
        return
    message = _error_message(await _read_json_lenient(response), 401)
    raise GoveeAuthError(f"{context} auth failed (401): {message}", code=401)


def is_connection_error(err: BaseException) -> bool:
    """Whether ``err`` is a network-level failure (DNS, refused, reset, timeout).

    Those are worth retrying later. Anything else raised by a login (a
    rejection, a malformed answer after Govee accepted the password) would
    fail the same way again, and repeated password logins trip Govee's 2FA
    hardening, so callers must not retry them on a timer.
    """
    return _is_net(err) or _is_net(err.__cause__)


def _is_net(err: BaseException | None) -> bool:
    """Whether ``err`` is a transport failure, not an HTTP answer (403/429/5xx pages)."""
    return isinstance(err, (aiohttp.ClientError, TimeoutError)) and not isinstance(err, aiohttp.ClientResponseError)


def _error_message(data: Any, status: int) -> str:
    """Body ``message`` when the body is a dict carrying one, else ``HTTP <status>``."""
    if isinstance(data, dict) and data.get("message"):
        return str(data["message"])
    return f"HTTP {status}"


def _as_dict(value: Any) -> dict[str, Any]:
    """A BFF sub-object (``deviceExt``, ``deviceSettings`` ...) as a dict.

    Govee sends these as objects or as JSON text; anything else (``null``, the
    string ``"null"``, a number, a list, broken JSON) becomes ``{}`` so one odd
    device can never raise out of a whole account's device list.
    """
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (json.JSONDecodeError, TypeError):
            return {}
    return value if isinstance(value, dict) else {}


def _bff_devices(data: Any) -> list[dict[str, Any]]:
    """The ``data.devices`` list of a BFF device-list body, dict entries only."""
    inner = data.get("data") if isinstance(data, dict) else None
    devices = inner.get("devices") if isinstance(inner, dict) else None
    if not isinstance(devices, list):
        return []
    return [device for device in devices if isinstance(device, dict)]


def _as_code(value: Any) -> int | None:
    """An int, or a numeric string, as an int; anything else (incl. bool) is None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            return None
    return None


def _parse_diy_group_codes(data: Any) -> list[int]:
    """DIY codes from a ``groups-diys`` body, de-duplicated, order preserved.

    ``data.diys`` is a list of groups (each with ``diys``), a dict with
    ``diyGroups``, or a flat list of diys. Each diy carries ``code`` or
    ``diyCode``. Malformed entries are skipped; this never raises on shape.
    """
    inner = data.get("data") if isinstance(data, dict) else None
    diys = inner.get("diys") if isinstance(inner, dict) else None
    if isinstance(diys, dict):
        diys = diys.get("diyGroups")
    if not isinstance(diys, list):
        return []

    entries: list[Any] = []
    for item in diys:
        if not isinstance(item, dict):
            continue
        group = item.get("diys")
        if isinstance(group, list):
            entries.extend(group)
        else:
            entries.append(item)

    codes: list[int] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        code = _as_code(entry.get("code"))
        if code is None:
            code = _as_code(entry.get("diyCode"))
        if code is not None and code not in codes:
            codes.append(code)
    return codes


def _parse_light_effect_codes(data: Any) -> dict[int, tuple[tuple[int, int | None], ...]]:
    """Scene codes from a ``light-effect-libraries`` body: ``{sceneCode: ((sceneId, scenceParamId), ...)}``.

    ``data.categories[].scenes[]`` each carry a ``sceneId`` and a list of
    ``lightEffects``, one per variant, with the ``sceneCode`` the light
    reports and the ``scenceParamId`` (Govee's spelling) that pairs with the
    ``sceneId`` in the Developer API's scene option value. Every variant that
    reports a code is kept, in library order, since two scenes may share one.
    A scene also has its own ``sceneCode``; in the libraries seen so far it is
    0 or repeats a variant's code, so it only counts when no variant anywhere
    claimed it, paired with the first variant's paramId. A code 0 or a missing
    id means no usable link and is skipped, as is any malformed entry. Never
    raises on shape.
    """
    inner = data.get("data") if isinstance(data, dict) else None
    categories = inner.get("categories") if isinstance(inner, dict) else None
    if not isinstance(categories, list):
        return {}

    codes: dict[int, list[tuple[int, int | None]]] = {}
    fallbacks: list[tuple[int, tuple[int, int | None]]] = []
    for category in categories:
        scenes = category.get("scenes") if isinstance(category, dict) else None
        if not isinstance(scenes, list):
            continue
        for scene in scenes:
            if not isinstance(scene, dict):
                continue
            scene_id = _as_code(scene.get("sceneId"))
            if scene_id is None:
                continue
            effects = scene.get("lightEffects")
            variants = [effect for effect in effects if isinstance(effect, dict)] if isinstance(effects, list) else []
            for effect in variants:
                code = _as_code(effect.get("sceneCode"))
                if not code:
                    continue
                candidate = (scene_id, _as_code(effect.get("scenceParamId")))
                claimed = codes.setdefault(code, [])
                if candidate not in claimed:
                    claimed.append(candidate)
            scene_code = _as_code(scene.get("sceneCode"))
            if scene_code:
                first_param = _as_code(variants[0].get("scenceParamId")) if variants else None
                fallbacks.append((scene_code, (scene_id, first_param)))
    variant_codes = set(codes)
    for scene_code, candidate in fallbacks:
        if scene_code in variant_codes:
            continue
        claimed = codes.setdefault(scene_code, [])
        if candidate not in claimed:
            claimed.append(candidate)
    return {code: tuple(candidates) for code, candidates in codes.items()}


def _derive_client_id(email: str) -> str:
    """Derive a stable client_id from the account email.

    Govee's account API caches (email, client_id) pairs after first login.
    Sending a different client_id on subsequent calls or across HA restarts
    looks like a new device to Govee and triggers 2FA hardening or outright
    rejection on newer/stricter accounts.

    All reference implementations derive client_id deterministically from
    the username/email:
    - homebridge-govee: uuid.generate(username)
    - wez/govee2mqtt: Uuid::new_v5(NAMESPACE_DNS, email)
    - TheOneOgre/govee-cloud: uuid.uuid5(NAMESPACE_DNS, email).hex

    We match that pattern, prefixed with "hacs-govee:" to namespace our IDs
    and avoid collisions with other clients using the same derivation scheme.
    """
    normalized = (email or "").strip().lower()
    return uuid.uuid5(uuid.NAMESPACE_DNS, f"hacs-govee:{normalized}").hex


def _extract_p12_credentials(p12_base64: str, password: str | None = None) -> tuple[str, str]:
    """Extract certificate and private key from P12/PFX container.

    Govee API returns AWS IoT credentials as a PKCS#12 (P12/PFX) container
    in base64 encoding. This function extracts the certificate and private
    key and converts them to PEM format for use with SSL/TLS.

    Args:
        p12_base64: Base64-encoded P12/PFX container from Govee API.
        password: Optional password for the P12 container.

    Returns:
        Tuple of (certificate_pem, private_key_pem).

    Raises:
        GoveeApiError: If P12 extraction fails.
    """
    if not p12_base64:
        raise GoveeApiError("Empty P12 data received from Govee API")

    try:
        # Clean base64 string: strip whitespace, newlines
        cleaned = p12_base64.strip().replace("\n", "").replace("\r", "").replace(" ", "")

        # Handle URL-safe base64 (convert - to + and _ to /)
        cleaned = cleaned.replace("-", "+").replace("_", "/")

        # Fix base64 padding if needed
        padding_needed = len(cleaned) % 4
        if padding_needed:
            cleaned += "=" * (4 - padding_needed)

        # Decode base64 to get raw P12 bytes
        try:
            p12_data = base64.b64decode(cleaned)
        except Exception as b64_err:
            raise GoveeApiError(f"Base64 decode failed: {b64_err}") from b64_err

        # Parse PKCS#12 container with optional password
        pwd_bytes = password.encode("utf-8") if password else None
        try:
            private_key, certificate, _ = pkcs12.load_key_and_certificates(p12_data, pwd_bytes)
        except Exception as p12_err:
            raise GoveeApiError(f"P12 container parse failed: {p12_err}") from p12_err

        if private_key is None:
            raise GoveeApiError("No private key found in P12 container")
        if certificate is None:
            raise GoveeApiError("No certificate found in P12 container")

        # Convert private key to PEM format (PKCS8)
        key_pem = private_key.private_bytes(
            encoding=Encoding.PEM,
            format=PrivateFormat.PKCS8,
            encryption_algorithm=NoEncryption(),
        ).decode("utf-8")

        # Convert certificate to PEM format
        cert_pem = certificate.public_bytes(Encoding.PEM).decode("utf-8")

        _LOGGER.debug("Successfully extracted certificate and key from P12 container")
        return cert_pem, key_pem

    except GoveeApiError:
        raise
    except Exception as err:
        raise GoveeApiError(f"Failed to parse P12 certificate: {err}") from err


@dataclass
class GoveeIotCredentials:
    """Credentials for AWS IoT MQTT connection."""

    token: str
    refresh_token: str
    account_topic: str
    iot_cert: str
    iot_key: str
    iot_ca: str | None
    client_id: str
    endpoint: str

    @property
    def is_valid(self) -> bool:
        """Check if credentials appear valid."""
        return bool(self.token and self.iot_cert and self.iot_key and self.account_topic)


class GoveeAuthClient:
    """Client for Govee account authentication.

    Handles login to obtain AWS IoT MQTT certificates for real-time state updates.

    Note: Login is rate-limited to 30 attempts per 24 hours by Govee.
    Credentials should be cached and reused.
    """

    def __init__(
        self,
        session: aiohttp.ClientSession | None = None,
        hass: HomeAssistant | None = None,
    ) -> None:
        """Initialize the auth client.

        Args:
            session: Optional shared aiohttp session. Takes precedence over hass.
            hass: Home Assistant instance — when provided (and no `session`),
                the HA-managed clientsession is used so the client participates
                in HA shutdown/DNS lifecycle (Platinum rule `inject-websession`).
        """
        self._session = session
        self._owns_session = session is None
        # Stored after login() so subsequent calls (get_iot_key,
        # fetch_device_topics) reuse the same client_id. Govee rejects
        # inconsistent client_ids within a single auth session.
        self._client_id: str | None = None
        # Raw device list from the most recent fetch_bff_leak_sensors() call,
        # retained so a PII-free census can be built for diagnostics (#87) to
        # reveal whether the BFF API returns a given leak SKU at all.
        # Untyped (raw JSON); items are validated in bff_device_census().
        self._last_bff_raw_devices: list[Any] = []
        # Full raw BFF response, for the PII-free structural skeleton (#87) —
        # so a diagnostics download reveals whether leak sensors are absent vs.
        # merely under a different path/SKU than discovery expects.
        self._last_bff_raw_response: Any = None
        # device_id -> its gateway's {device, sku, topic}, from the last BFF
        # device-list fetch. Gateway-attached BLE devices can only be commanded
        # through their gateway's topic (issue #135).
        self._gateway_routes: dict[str, dict[str, str]] = {}
        # device_id -> the device list's top-level goodsType (needed by groups-diys).
        self._goods_types: dict[str, int] = {}

        if session is None and hass is not None:
            self._session = async_get_clientsession(hass)
            self._owns_session = False

    async def __aenter__(self) -> GoveeAuthClient:
        """Async context manager entry."""
        self._require_session()
        return self

    def _require_session(self) -> aiohttp.ClientSession:
        """Return the underlying session; raise if not configured."""
        if self._session is None:
            raise RuntimeError(
                "GoveeAuthClient requires either a `session` or `hass` parameter "
                "at construction. Pass `hass=hass` so the HA-managed "
                "clientsession is used (Platinum rule `inject-websession`)."
            )
        return self._session

    async def __aexit__(self, *args: Any) -> None:
        """Async context manager exit."""
        await self.close()

    async def close(self) -> None:
        """Close the session if we own it."""
        if self._owns_session and self._session:
            await self._session.close()
            self._session = None

    @staticmethod
    def _build_govee_headers(client_id: str | None = None) -> dict[str, str]:
        """Build standard Govee app headers for API requests."""
        if client_id is None:
            client_id = uuid.uuid4().hex
        return {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "appVersion": GOVEE_APP_VERSION,
            "clientId": client_id,
            "clientType": GOVEE_CLIENT_TYPE,
            "iotVersion": GOVEE_IOT_VERSION,
            "timestamp": str(int(time.time() * 1000)),
            "User-Agent": GOVEE_USER_AGENT,
        }

    async def get_iot_key(
        self,
        token: str,
        client_id: str | None = None,
    ) -> dict[str, Any]:
        """Fetch IoT credentials from Govee API.

        Args:
            token: Authentication token from login response.
            client_id: Client ID to use in headers. Defaults to the one
                stored during login() (which is what Govee expects —
                the Bearer token is bound to the login's client_id).

        Returns:
            Dict with keys: p12, p12_pass, endpoint, etc.

        Raises:
            GoveeApiError: If the request fails.
        """
        cid = client_id or self._client_id
        headers = self._build_govee_headers(cid)
        headers["Authorization"] = f"Bearer {token}"

        _LOGGER.debug("Fetching IoT credentials from Govee API")

        try:
            async with self._require_session().get(
                GOVEE_IOT_KEY_URL,
                headers=headers,
            ) as response:
                _LOGGER.debug("Govee IoT key HTTP response: status=%d", response.status)
                await _raise_if_unauthorized(response, "IoT key request")
                data = await response.json()

                if response.status != 200:
                    message = _error_message(data, response.status)
                    _LOGGER.warning(
                        "Govee IoT key request failed: status=%d message='%s' response=%s",
                        response.status,
                        message,
                        (_sanitize_response_for_logging(data) if isinstance(data, dict) else data),
                    )
                    raise GoveeApiError(f"Failed to get IoT key: {message}", code=response.status)

                # IoT key response wraps data in a "data" field
                return data.get("data", {}) if isinstance(data, dict) else {}

        except (aiohttp.ClientError, TimeoutError) as err:
            _LOGGER.warning(
                "Connection error fetching IoT key: %s (%s)",
                type(err).__name__,
                str(err),
            )
            raise GoveeApiError(f"Connection error getting IoT key: {str(err) or type(err).__name__}") from err

    @staticmethod
    def _extract_topics_from_devices(devices: list[Any]) -> dict[str, str]:
        """Map device_id -> MQTT topic from a device-list ``devices`` array.

        Shared by the legacy ``/device/rest/devices/v1/list`` and the BFF
        ``/bff-app/v1/device/list`` responses: both carry the topic at
        ``deviceExt.deviceSettings.topic``, and both may deliver ``deviceExt``
        and/or ``deviceSettings`` as JSON strings that need parsing.
        """
        topics: dict[str, str] = {}
        for device in devices:
            if not isinstance(device, dict):
                continue
            device_id = device.get("device")
            if not device_id:
                continue

            device_settings = _as_dict(_as_dict(device.get("deviceExt")).get("deviceSettings"))
            topic = device_settings.get("topic")
            if topic:
                topics[device_id] = topic
        return topics

    @staticmethod
    def _extract_gateway_routes(devices: list[Any]) -> dict[str, dict[str, str]]:
        """Map device_id -> its gateway's ``{device, sku, topic}``.

        Gateway-attached BLE devices (e.g. an H5901 Smart Water Timer behind an
        H5044) carry their own ``GD/`` topic, but publishing there does not
        actuate them: the gateway ignores it. The command has to go to the
        *gateway's* command topic, addressed to the gateway, carrying a BLE
        passthrough packet — so the gateway's own topic has to be known
        (issue #135, confirmed on live hardware by @thephw).

        Returns an entry only for devices whose ``gatewayInfo`` carries a topic.
        """
        routes: dict[str, dict[str, str]] = {}
        for device in devices:
            if not isinstance(device, dict):
                continue
            device_id = device.get("device")
            if not device_id:
                continue

            device_settings = _as_dict(_as_dict(device.get("deviceExt")).get("deviceSettings"))
            gateway_info = device_settings.get("gatewayInfo", {})
            if not isinstance(gateway_info, dict):
                continue

            gateway_topic = gateway_info.get("topic")
            gateway_device = gateway_info.get("device")
            if not gateway_topic or not gateway_device:
                continue

            routes[device_id] = {
                "device": gateway_device,
                "sku": gateway_info.get("sku", ""),
                "topic": gateway_topic,
            }
        return routes

    @staticmethod
    def _extract_goods_types(devices: list[Any]) -> dict[str, int]:
        """Map device_id -> its top-level ``goodsType`` (int or numeric string)."""
        goods: dict[str, int] = {}
        for device in devices:
            if not isinstance(device, dict):
                continue
            device_id = device.get("device")
            goods_type = _as_code(device.get("goodsType"))
            if device_id and goods_type is not None:
                goods[device_id] = goods_type
        return goods

    async def _fetch_bff_device_topics(self, token: str) -> dict[str, str]:
        """Fetch device MQTT topics from the BFF device list.

        The BFF ``/bff-app/v1/device/list`` response carries
        ``deviceExt.deviceSettings.topic`` for gateway-attached (BLE-over-H5044)
        devices — e.g. the H5901 Smart Water Timer — that the legacy device-list
        endpoint omits, leaving them uncontrollable (issue #135).
        """
        headers = {
            "Authorization": f"Bearer {token}",
            "appVersion": GOVEE_APP_VERSION,
            "clientType": GOVEE_CLIENT_TYPE,
            "iotVersion": GOVEE_IOT_VERSION,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        async with self._require_session().get(
            GOVEE_BFF_DEVICE_LIST_URL,
            headers=headers,
        ) as response:
            await _raise_if_unauthorized(response, "BFF device list")
            data = await response.json()
            if response.status != 200:
                message = _error_message(data, response.status)
                raise GoveeApiError(f"BFF device list failed: {message}", code=response.status)
            _raise_for_bff_status(data, "device topics")
            devices = _bff_devices(data)
            self._gateway_routes = self._extract_gateway_routes(devices)
            self._goods_types.update(self._extract_goods_types(devices))
            return self._extract_topics_from_devices(devices)

    async def fetch_one_clicks(self, token: str, client_id: str | None = None) -> OneClickParseResult:
        """Fetch the account's Tap-to-Runs from the BFF ``exec-plat/home`` endpoint.

        Args:
            token: Authentication token from login response.
            client_id: Client ID for the headers. Defaults to the one stored
                during login(); it must match the login's client_id.

        Returns:
            The usable Tap-to-Runs and the number of entries skipped.

        Raises:
            GoveeAuthError: HTTP 401 or an in-body 401 envelope.
            GoveeApiError: Non-200 status, an in-body error, or a non-JSON body.
        """
        headers = self._build_govee_headers(client_id or self._client_id)
        headers["Authorization"] = f"Bearer {token}"
        async with self._require_session().get(GOVEE_BFF_ONE_CLICK_URL, headers=headers) as response:
            await _raise_if_unauthorized(response, "Tap-to-Run list")
            data = await _read_json_lenient(response)
            if response.status != 200:
                message = _error_message(data, response.status)
                raise GoveeApiError(f"Tap-to-Run list failed: {message}", code=response.status)
            if data is None:
                raise GoveeApiError("Tap-to-Run list returned invalid JSON", code=response.status)
            _raise_for_bff_status(data, "Tap-to-Run list")
        # A 200 without the components list is a broken reply, not an account
        # with no Tap-to-Runs: treating it as empty would delete every scene.
        body = data.get("data") if isinstance(data, dict) else None
        if not isinstance(body, dict) or not isinstance(body.get("components"), list):
            raise GoveeApiError("Tap-to-Run list had no components list", code=response.status)
        result = parse_one_clicks(data)
        _LOGGER.debug("Tap-to-Run list: %d parsed, %d skipped", len(result.one_clicks), result.skipped)
        return result

    async def fetch_diy_groups(
        self,
        token: str,
        sku: str,
        goods_type: int,
        device: str,
        client_id: str | None = None,
    ) -> list[int]:
        """Fetch a device's account DIY codes from ``appsku/v1/diys/groups-diys``.

        Args:
            token: Authentication token from login response.
            sku: Device SKU.
            goods_type: The device's BFF ``goodsType``.
            device: Device ID.
            client_id: Client ID for the headers. Defaults to the login's.

        Returns:
            DIY codes, de-duplicated, in response order.

        Raises:
            GoveeAuthError: HTTP 401 or an in-body 401 envelope.
            GoveeApiError: Non-200 status, an in-body error, or a non-JSON body.
        """
        headers = self._build_govee_headers(client_id or self._client_id)
        headers["Authorization"] = f"Bearer {token}"
        params = {"sku": sku, "goodsType": str(goods_type), "device": device}
        async with self._require_session().get(GOVEE_DIY_GROUPS_URL, headers=headers, params=params) as response:
            await _raise_if_unauthorized(response, "DIY groups")
            data = await _read_json_lenient(response)
            if response.status != 200:
                message = _error_message(data, response.status)
                raise GoveeApiError(f"DIY groups failed: {message}", code=response.status)
            if data is None:
                raise GoveeApiError("DIY groups returned invalid JSON", code=response.status)
            _raise_for_bff_status(data, "DIY groups")
        codes = _parse_diy_group_codes(data)
        _LOGGER.debug("DIY groups: %d code(s)", len(codes))
        return codes

    async def fetch_light_effect_library(
        self,
        token: str,
        sku: str,
        client_id: str | None = None,
    ) -> dict[int, tuple[tuple[int, int | None], ...]]:
        """Fetch a SKU's scene codes from ``appsku/v1/light-effect-libraries``.

        Args:
            token: Authentication token from login response.
            sku: Device SKU.
            client_id: Client ID for the headers. Defaults to the login's.

        Returns:
            ``{sceneCode: ((sceneId, scenceParamId), ...)}``: every scene variant
            that reports each code, in library order.

        Raises:
            GoveeAuthError: HTTP 401 or an in-body 401 envelope.
            GoveeApiError: Non-200 status, an in-body error, or a non-JSON body.
        """
        headers = self._build_govee_headers(client_id or self._client_id)
        headers["Authorization"] = f"Bearer {token}"
        params = {"sku": sku}
        async with self._require_session().get(
            GOVEE_LIGHT_EFFECT_LIBRARY_URL, headers=headers, params=params
        ) as response:
            await _raise_if_unauthorized(response, "Scene library")
            data = await _read_json_lenient(response)
            if response.status != 200:
                message = _error_message(data, response.status)
                raise GoveeApiError(f"Scene library failed: {message}", code=response.status)
            if data is None:
                raise GoveeApiError("Scene library returned invalid JSON", code=response.status)
            _raise_for_bff_status(data, "Scene library")
        codes = _parse_light_effect_codes(data)
        _LOGGER.debug("Scene library for %s: %d code(s)", sku, len(codes))
        return codes

    async def fetch_device_topics(
        self,
        token: str,
        client_id: str | None = None,
    ) -> dict[str, str]:
        """Fetch device-specific MQTT topics from undocumented Govee API.

        This API returns device_ext.device_settings.topic for each device,
        which is required for publishing MQTT commands (ptReal, etc).

        Args:
            token: Authentication token from login response.
            client_id: Client ID to use in headers. Defaults to the one
                stored during login() — must match the login's client_id
                or Govee will reject the Bearer token.

        Returns:
            Dict mapping device_id to MQTT topic.

        Raises:
            GoveeApiError: If the request fails.
        """
        cid = client_id or self._client_id
        headers = self._build_govee_headers(cid)
        headers["Authorization"] = f"Bearer {token}"

        try:
            async with self._require_session().post(
                GOVEE_DEVICE_LIST_URL,
                headers=headers,
                json={},  # Empty body required for POST
            ) as response:
                await _raise_if_unauthorized(response, "Device list")
                data = await response.json()

                if response.status != 200:
                    message = _error_message(data, response.status)
                    raise GoveeApiError(f"Failed to get device list: {message}", code=response.status)

                # Same in-body error envelope the BFF paths guard against
                # (#132): this endpoint also answers an expired token with
                # HTTP 200 and no device list, which used to read as "this
                # account has no devices" and silently cache {} topics. Every
                # ptReal / multiSync publish then fails while MQTT stays
                # connected on its certificates and api_key control keeps
                # working, so nothing surfaces — and the re-login recovery
                # never fires, because nothing raised (#178).
                _raise_for_bff_status(data, "device topics (legacy list)")

                # Extract topics from the legacy list (structure:
                # devices[].deviceExt.deviceSettings.topic), then merge in topics
                # from the BFF device list, which additionally carries them for
                # gateway-attached (BLE-over-H5044) devices the legacy endpoint
                # omits — e.g. the H5901 Smart Water Timer (issue #135).
                devices = data.get("devices") if isinstance(data, dict) else None
                device_topics = self._extract_topics_from_devices(devices if isinstance(devices, list) else [])
                legacy_count = len(device_topics)
                self._goods_types.update(self._extract_goods_types(devices if isinstance(devices, list) else []))

                added = 0
                try:
                    bff_topics = await self._fetch_bff_device_topics(token)
                except Exception as err:  # noqa: BLE001
                    # Best-effort supplement: the BFF merge must never regress the
                    # legacy topic set, so any failure is swallowed (non-fatal).
                    _LOGGER.debug("BFF topic fetch failed (non-fatal): %s", err)
                else:
                    for device_id, topic in bff_topics.items():
                        if device_id not in device_topics:
                            device_topics[device_id] = topic
                            added += 1

                _LOGGER.debug(
                    "Fetched MQTT topics for %d device(s) (%d legacy + %d BFF-only)",
                    len(device_topics),
                    legacy_count,
                    added,
                )
                return device_topics

        except (aiohttp.ClientError, TimeoutError) as err:
            raise GoveeApiError(f"Connection error fetching device topics: {str(err) or type(err).__name__}") from err

    async def fetch_bff_thermo_hygrometers(
        self,
        token: str,
    ) -> list[dict[str, Any]]:
        """Fetch thermo-hygrometer devices (e.g. H5301) from the BFF device list.

        These battery WiFi sensors are absent from the Developer API
        ``/user/devices`` list (issue #86), but appear here. Identity comes from
        the top-level fields + ``deviceExt.deviceSettings``; the last temperature
        / humidity reading from ``deviceExt.lastDeviceData``.

        Args:
            token: Authentication token (from app2 login).

        Returns:
            List of dicts, each with keys: device_id, name, sku, sw_version,
            hw_version, battery, online, temperature (°C or None),
            temperature_2 (°C or None — dual-probe SKUs, #150), humidity
            (%RH or None), last_time (epoch ms the device produced the
            reading, or None), hub_device_id, hub_sku, sno.
        """
        session = self._require_session()

        headers = {
            "Authorization": f"Bearer {token}",
            "appVersion": GOVEE_APP_VERSION,
            "clientType": GOVEE_CLIENT_TYPE,
            "iotVersion": GOVEE_IOT_VERSION,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

        try:
            async with session.get(
                GOVEE_BFF_DEVICE_LIST_URL,
                headers=headers,
            ) as response:
                await _raise_if_unauthorized(response, "BFF API")
                data = await response.json()

                if response.status != 200:
                    message = _error_message(data, response.status)
                    raise GoveeApiError(
                        f"BFF device list failed: {message}",
                        code=response.status,
                    )

                _raise_for_bff_status(data, "thermo-hygrometer list")
                devices = _bff_devices(data)
                # Retain for the diagnostics census (#87 / #86 triage).
                self._last_bff_raw_devices = devices
                self._last_bff_raw_response = data

                sensors: list[dict[str, Any]] = []
                for device in devices:
                    sku = device.get("sku", "")
                    # BFF-only SKUs are synthesized; BFF-read SKUs (e.g. H5179)
                    # already exist from Developer-API discovery but read their
                    # live value here (#86, #141).
                    if (
                        sku not in THERMO_HYGRO_BFF_SKUS
                        and sku not in THERMO_HYGRO_BFF_READ_SKUS
                        and sku not in PROBE_THERMOMETER_BFF_SKUS
                    ):
                        continue

                    device_id = device.get("device", "")
                    name = device.get("deviceName", sku)

                    device_ext = _as_dict(device.get("deviceExt"))
                    settings = _as_dict(device_ext.get("deviceSettings"))
                    ld = _as_dict(device_ext.get("lastDeviceData"))
                    gateway_info = _as_dict(settings.get("gatewayInfo"))

                    # fahOpen / temCali / humCali change the *displayed* reading
                    # in the Govee app, but we have no ground-truth confirming
                    # whether BFF `tem`/`hum` are pre- or post-transform. Capture
                    # them (debug + returned dict) WITHOUT altering the value so a
                    # real diagnostic can settle the encoding before we act (#86).
                    fah_open = settings.get("fahOpen")
                    tem_cali = settings.get("temCali")
                    hum_cali = settings.get("humCali")

                    # The exact reading keys/scaling for H5301 are unverified —
                    # log the raw lastDeviceData so a diagnostics download / debug
                    # log from issue #86 reveals the true shape, then refine
                    # _BFF_TEMP_KEYS / _BFF_HUMIDITY_KEYS if needed.
                    _LOGGER.debug(
                        "BFF thermo-hygrometer %s (%s) lastDeviceData keys=%s "
                        "fahOpen=%s temCali=%s humCali=%s gateway=%s",
                        name,
                        sku,
                        sorted(ld.keys()),
                        fah_open,
                        tem_cali,
                        hum_cali,
                        gateway_info.get("sku"),
                    )

                    sensors.append(
                        {
                            "device_id": device_id,
                            "name": name,
                            "sku": sku,
                            "sw_version": settings.get("versionSoft", ""),
                            "hw_version": settings.get("versionHard", ""),
                            "battery": settings.get("battery"),
                            "online": ld.get("online", True),
                            "temperature": _bff_reading(ld, _BFF_TEMP_KEYS),
                            "temperature_2": _bff_reading(ld, _BFF_TEMP2_KEYS),
                            "humidity": _bff_reading(ld, _BFF_HUMIDITY_KEYS),
                            # When the device itself produced this reading
                            # (epoch ms). Lets a caller tell a stale cloud copy
                            # from a fresh one — the gateway's own MQTT frame
                            # can arrive ~8 minutes ahead of it (issue #151).
                            "last_time": _safe_int(ld.get("lastTime")),
                            "hub_device_id": gateway_info.get("device", ""),
                            "hub_sku": gateway_info.get("sku", ""),
                            # Slot on the gateway. Routes the hub's multiSync
                            # thermo frames back to this device (#151) — the
                            # frames identify the sub-device by slot only.
                            "sno": settings.get("sno"),
                            # Instrumentation only — not applied to readings (#86).
                            "fah_open": fah_open,
                            "tem_cali": tem_cali,
                            "hum_cali": hum_cali,
                        }
                    )

                _LOGGER.debug("Discovered %d thermo-hygrometers from BFF API", len(sensors))
                return sensors

        except (aiohttp.ClientError, TimeoutError) as err:
            raise GoveeApiError(
                f"Connection error fetching BFF device list: {str(err) or type(err).__name__}"
            ) from err

    async def fetch_bff_leak_sensors(
        self,
        token: str,
    ) -> tuple[
        list[dict[str, Any]],
        dict[str, dict[str, Any]],
        dict[str, dict[str, Any]],
    ]:
        """Fetch leak sensor sub-devices and their hubs from the BFF device list API.

        The BFF API returns rich device data including sub-devices like
        H5058 leak sensors with their slot number (sno), battery level,
        and gateway information.

        Args:
            token: Authentication token (from app2 login).

        Returns:
            Tuple of (sensors, hubs):
            - sensors: list of dicts, each with keys:
              device_id, name, sku, hub_device_id, sno, battery,
              hw_version, sw_version, online, gateway_online,
              last_wet_time, read
            - hubs: dict mapping hub_device_id -> {sku, name}

        Raises:
            GoveeAuthError: If the server returns 401 (token expired).
            GoveeApiError: If the request fails for other reasons.
        """
        session = self._require_session()

        headers = {
            "Authorization": f"Bearer {token}",
            "appVersion": GOVEE_APP_VERSION,
            "clientType": GOVEE_CLIENT_TYPE,
            "iotVersion": GOVEE_IOT_VERSION,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

        try:
            async with session.get(
                GOVEE_BFF_DEVICE_LIST_URL,
                headers=headers,
            ) as response:
                await _raise_if_unauthorized(response, "BFF API")
                data = await response.json()

                if response.status != 200:
                    message = _error_message(data, response.status)
                    raise GoveeApiError(
                        f"BFF device list failed: {message}",
                        code=response.status,
                    )

                sensors: list[dict[str, Any]] = []
                _raise_for_bff_status(data, "leak-sensor list")
                devices = _bff_devices(data)
                # Retain for the diagnostics census + skeleton (PII-free; #87).
                self._last_bff_raw_devices = devices
                self._last_bff_raw_response = data
                for device in devices:
                    sku = device.get("sku", "")
                    if sku not in LEAK_SENSOR_SKUS:
                        continue

                    device_id = device.get("device", "")
                    name = device.get("deviceName", sku)

                    # Extract settings for sno and gateway info
                    # deviceExt fields may be JSON strings that need parsing
                    device_settings = _as_dict(_as_dict(device.get("deviceExt")).get("deviceSettings"))

                    sno = _safe_int(device_settings.get("sno"))
                    if sno is None:
                        _LOGGER.debug(
                            "Leak sensor %s (%s) has no sno, skipping",
                            name,
                            device_id,
                        )
                        continue

                    # Get gateway (hub) device ID
                    gateway_info = _as_dict(device_settings.get("gatewayInfo"))
                    hub_device_id = gateway_info.get("device", "")

                    sensors.append(
                        {
                            "device_id": device_id,
                            "name": name,
                            "sku": sku,
                            "hub_device_id": hub_device_id,
                            "sno": sno,
                            "battery": device_settings.get("battery"),
                            "hw_version": device_settings.get("versionHard", ""),
                            "sw_version": device_settings.get("versionSoft", ""),
                        }
                    )

                # Second pass: attach lastDeviceData for state
                device_state_map: dict[str, dict[str, Any]] = {}
                for device in devices:
                    sku = device.get("sku", "")
                    if sku not in LEAK_SENSOR_SKUS:
                        continue
                    device_id = device.get("device", "")
                    device_state_map[device_id] = _as_dict(_as_dict(device.get("deviceExt")).get("lastDeviceData"))

                # Attach state to sensor dicts
                for sensor in sensors:
                    ld = device_state_map.get(sensor["device_id"], {})
                    sensor["online"] = ld.get("online", True)
                    sensor["gateway_online"] = ld.get("gwonline", True)
                    sensor["last_wet_time"] = ld.get("lastTime")
                    sensor["read"] = ld.get("read", True)

                # Collect hub metadata (SKU, name) for known leak hubs.
                # Note: in practice the BFF /device/list endpoint does not
                # include the hub itself as a top-level device, only its
                # child leak sensors. We keep this loop for completeness in
                # case Govee changes that behavior.
                hubs: dict[str, dict[str, Any]] = {}
                for device in devices:
                    sku = device.get("sku", "")
                    if sku not in LEAK_HUB_SKUS:
                        continue
                    hub_id = device.get("device", "")
                    if not hub_id:
                        continue
                    hubs[hub_id] = {
                        "sku": sku,
                        "name": device.get("deviceName", sku),
                    }

                # Note which non-leak, Developer-API thermometers (e.g. H5110/
                # H5075 via an H5151/H5044 gateway, H5179) the BFF list carries a
                # reading for. The Developer /device/state endpoint returns a
                # stale cached reading for these BLE-bridged sensors and only
                # refreshes lazily — but calling THIS BFF endpoint tickles Govee's
                # cloud into refreshing it (issue #83, confirmed by @davcamer).
                # We return the raw tem/hum so the coordinator knows which devices
                # to keep the tickle running for, but the values are NOT applied:
                # the BFF scale varies by gateway/firmware (e.g. hum is hundredths
                # for H5110-via-H5044/H5151 and H5179, not the tenths once assumed),
                # and a fixed divisor mis-scaled humidity 10x (issue #102). The
                # correctly scaled, unit-handled value comes from the Developer
                # poll. H5301/H5310 are skipped; the dedicated thermo path owns them.
                thermo_readings: dict[str, dict[str, Any]] = {}
                for device in devices:
                    sku = device.get("sku", "")
                    if sku in LEAK_SENSOR_SKUS or sku in LEAK_HUB_SKUS or sku in THERMO_HYGRO_BFF_SKUS:
                        continue
                    device_id = device.get("device", "")
                    if not device_id:
                        continue
                    device_ext = _as_dict(device.get("deviceExt"))
                    ld = _as_dict(device_ext.get("lastDeviceData"))
                    # Battery lives in deviceSettings (same place the leak +
                    # H5301 paths read it), NOT lastDeviceData. The Developer API
                    # doesn't expose battery for these BLE-bridged thermometers
                    # (H5110 via H5151), so the BFF list is the only source (#83).
                    settings = _as_dict(device_ext.get("deviceSettings"))
                    battery = settings.get("battery")
                    # Dehumidifier (H7150/H7152) ``waterFull`` (0/1). Passed through
                    # but unused: it is the app's "Full Bucket Alert" notification
                    # setting, not live tank state. Tank-full comes from the
                    # OpenAPI ``waterFullEvent`` instead (issue #118).
                    water_full = settings.get("waterFull")
                    tem = ld.get("tem")
                    hum = ld.get("hum")
                    if tem is not None or hum is not None or battery is not None or water_full is not None:
                        thermo_readings[device_id] = {
                            "tem": tem,
                            "hum": hum,
                            "battery": battery,
                            "water_full": water_full,
                        }

                _LOGGER.debug(
                    "Discovered %d leak sensors, %d hubs, %d thermo readings " "from BFF API",
                    len(sensors),
                    len(hubs),
                    len(thermo_readings),
                )
                return sensors, hubs, thermo_readings

        except (aiohttp.ClientError, TimeoutError) as err:
            raise GoveeApiError(
                f"Connection error fetching BFF device list: {str(err) or type(err).__name__}"
            ) from err

    async def fetch_water_detector_states(
        self,
        token: str,
        device_ids: set[str],
    ) -> dict[str, dict[str, Any]]:
        """Fetch online/battery/last-report state for standalone water detectors.

        Standalone H5054 detectors (issue #62) are RF-only leaves bridged to the
        cloud by an H5040 WiFi gateway. They appear in the BFF device list with
        ``lastDeviceData`` carrying ``online``/``gwonline``/``lastTime`` and
        ``deviceSettings`` carrying ``battery`` — but their leak *trip* lives in
        the separate warnMessage history (see ``fetch_leak_warning``).

        Args:
            token: Account token (from app2 login).
            device_ids: Device IDs to return state for (developer-API format).

        Returns:
            ``{device_id: {"online", "gateway_online", "battery", "last_time"}}``
            for each requested device found in the BFF list.
        """
        session = self._require_session()

        # Same minimal header set as fetch_bff_leak_sensors (proven to return
        # 200). Deliberately NO clientId: this client is created fresh per poll
        # and never logged in, so its random client_id would NOT match the one
        # the Bearer token is bound to and Govee would reject it (see
        # fetch_device_topics). The BFF endpoint accepts the token without it.
        headers = {
            "Authorization": f"Bearer {token}",
            "appVersion": GOVEE_APP_VERSION,
            "clientType": GOVEE_CLIENT_TYPE,
            "iotVersion": GOVEE_IOT_VERSION,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

        # The BFF list uses colon-stripped device IDs; map both ways so callers
        # can pass the developer-API (colon) form and get it back.
        wanted = {d.replace(":", "").upper(): d for d in device_ids}
        result: dict[str, dict[str, Any]] = {}

        try:
            async with session.get(
                GOVEE_BFF_DEVICE_LIST_URL,
                headers=headers,
            ) as response:
                await _raise_if_unauthorized(response, "BFF API")
                data = await response.json()
                if response.status != 200:
                    message = _error_message(data, response.status)
                    raise GoveeApiError(f"BFF device list failed: {message}", code=response.status)

                _raise_for_bff_status(data, "device list")
                for device in _bff_devices(data):
                    key = str(device.get("device") or "").replace(":", "").upper()
                    if key not in wanted:
                        continue
                    device_ext = _as_dict(device.get("deviceExt"))
                    settings = _as_dict(device_ext.get("deviceSettings"))
                    ld = _as_dict(device_ext.get("lastDeviceData"))
                    result[wanted[key]] = {
                        "online": bool(ld.get("online", True)),
                        "gateway_online": bool(ld.get("gwonline", True)),
                        "battery": _safe_int(settings.get("battery")),
                        "last_time": _safe_int(ld.get("lastTime")),
                    }
                return result

        except (aiohttp.ClientError, TimeoutError) as err:
            raise GoveeApiError(
                f"Connection error fetching water-detector states: {str(err) or type(err).__name__}"
            ) from err

    async def fetch_leak_warning(
        self,
        token: str,
        device_id: str,
        sku: str,
    ) -> bool:
        """Return True if a standalone water detector has an unread leak alert.

        Mirrors homebridge-govee's H5054 path: POST the device's warnMessage
        history and treat an unread ``LeakageAlert`` entry as wet. The trip
        latches until the user reads the alert in the Govee app (the only
        signal Govee exposes for these gateway-bridged RF sensors, issue #62).

        Args:
            token: Account token (from app2 login).
            device_id: Device ID (developer-API or colon form; stripped here).
            sku: Device SKU (e.g. ``H5054``).

        Returns:
            True if an unread leak alert exists, False otherwise.
        """
        session = self._require_session()

        # Minimal proven header set, no clientId — see fetch_water_detector_states.
        headers = {
            "Authorization": f"Bearer {token}",
            "appVersion": GOVEE_APP_VERSION,
            "clientType": GOVEE_CLIENT_TYPE,
            "iotVersion": GOVEE_IOT_VERSION,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        body = {"device": device_id.replace(":", ""), "limit": 50, "sku": sku}

        try:
            async with session.post(
                GOVEE_LEAK_WARN_URL,
                headers=headers,
                json=body,
            ) as response:
                if response.status == 401:
                    raise GoveeAuthError("warnMessage auth failed (401)")
                data = await _read_json(response, "warnMessage")
                if response.status != 200:
                    message = _error_message(data, response.status)
                    raise GoveeApiError(f"warnMessage failed: {message}", code=response.status)
                if not isinstance(data, dict):
                    raise GoveeApiError("warnMessage returned an unexpected body", code=response.status)

                messages = data.get("data", [])
                if not isinstance(messages, list):
                    return False
                # Log the raw shape once so the reverse-engineered field names
                # can be confirmed against real accounts (issue #62).
                _LOGGER.debug(
                    "warnMessage for %s (%s): %d entries raw=%s",
                    device_id,
                    sku,
                    len(messages),
                    messages[:3],
                )
                return any(
                    isinstance(m, dict)
                    and not m.get("read", True)
                    and re.sub(r"\s+", "", str(m.get("message", "")).lower()).startswith("leakagealert")
                    for m in messages
                )

        except (aiohttp.ClientError, TimeoutError) as err:
            raise GoveeApiError(f"Connection error fetching leak warning: {str(err) or type(err).__name__}") from err

    async def lift_leak_warning(
        self,
        token: str,
        device_id: str,
        sku: str,
    ) -> bool:
        """Mark all of a standalone water detector's leak alerts read.

        The counterpart of :meth:`fetch_leak_warning`: the same request the
        Govee app's "Read" button sends from the H5054 detail screen. With no
        unread ``LeakageAlert`` left, the next ``warnMessage`` poll reads dry.
        It clears every alert of the device, as the app's button does. A
        detector that is still wet raises a new alert, which latches again.

        Args:
            token: Account token (from app2 login).
            device_id: Device ID (developer-API or colon form; stripped here).
            sku: Device SKU (e.g. ``H5054``).

        Returns:
            True once Govee has accepted the request.

        Raises:
            GoveeAuthError: The token was rejected (HTTP or in-body 401).
            GoveeApiError: Any other failure.
        """
        session = self._require_session()

        # Minimal proven header set, no clientId — see fetch_water_detector_states.
        headers = {
            "Authorization": f"Bearer {token}",
            "appVersion": GOVEE_APP_VERSION,
            "clientType": GOVEE_CLIENT_TYPE,
            "iotVersion": GOVEE_IOT_VERSION,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        body = {"device": device_id.replace(":", ""), "sku": sku}

        try:
            async with session.post(
                GOVEE_LEAK_WARN_LIFTED_URL,
                headers=headers,
                json=body,
            ) as response:
                if response.status == 401:
                    raise GoveeAuthError("warnLifted auth failed (401)")
                data = await _read_json(response, "warnLifted")
                if response.status != 200:
                    message = _error_message(data, response.status)
                    raise GoveeApiError(f"warnLifted failed: {message}", code=response.status)
                if not isinstance(data, dict):
                    raise GoveeApiError("warnLifted returned an unexpected body", code=response.status)
                _raise_for_bff_status(data, "leak warning lift")
                _LOGGER.debug("warnLifted accepted for %s (%s)", device_id, sku)
                return True

        except (aiohttp.ClientError, TimeoutError) as err:
            raise GoveeApiError(f"Connection error lifting leak warning: {str(err) or type(err).__name__}") from err

    def gateway_routes(self) -> dict[str, dict[str, str]]:
        """Gateway command routes discovered by the last topic fetch (#135).

        Keyed by device_id, each value carrying the gateway's ``device``, ``sku``
        and ``topic``. Empty until :meth:`fetch_device_topics` has run.
        """
        return dict(self._gateway_routes)

    def goods_types(self) -> dict[str, int]:
        """Per-device ``goodsType`` seen in the last device-list fetch."""
        return dict(self._goods_types)

    def bff_device_census(self) -> list[dict[str, Any]]:
        """PII-free summary of the last BFF device list, for diagnostics (#87).

        Returns one entry per device the BFF API returned — SKU plus whether it
        carries the fields leak-sensor discovery requires (`sno`, `gatewayInfo`)
        — with no MACs or names. Lets a diagnostics download answer "does the
        BFF return this leak SKU, and does our SKU allowlist / parser match it?"
        without exposing identities or needing verbose logging.
        """
        census: list[dict[str, Any]] = []
        for device in self._last_bff_raw_devices:
            if not isinstance(device, dict):
                continue
            sku = device.get("sku", "")
            device_ext = device.get("deviceExt", {})
            if isinstance(device_ext, str):
                try:
                    device_ext = json.loads(device_ext)
                except (json.JSONDecodeError, TypeError):
                    device_ext = {}
            settings = device_ext.get("deviceSettings", {}) if isinstance(device_ext, dict) else {}
            if isinstance(settings, str):
                try:
                    settings = json.loads(settings)
                except (json.JSONDecodeError, TypeError):
                    settings = {}
            settings = settings if isinstance(settings, dict) else {}
            gateway = settings.get("gatewayInfo", {})
            sno = settings.get("sno")
            census.append(
                {
                    "sku": sku,
                    "in_leak_sensor_skus": sku in LEAK_SENSOR_SKUS,
                    "in_leak_hub_skus": sku in LEAK_HUB_SKUS,
                    "in_thermo_hygro_skus": sku in THERMO_HYGRO_BFF_SKUS,
                    "in_probe_thermometer_skus": (sku in PROBE_THERMOMETER_BFF_SKUS),
                    "has_sno": sno is not None,
                    # The slot number itself is a small int (0-7), not PII —
                    # surfacing it lets us confirm slot<->sno alignment against
                    # the recent_multisync events in one capture.
                    "sno": sno,
                    "has_gateway_info": bool(gateway),
                    "gateway_sku": (gateway.get("sku") if isinstance(gateway, dict) else None),
                }
            )
        return census

    def bff_response_skeleton(self) -> Any:
        """PII-free structural skeleton of the last raw BFF response (#87).

        Emits only field names + value *types* + container lengths — never
        scalar values — recursing into JSON-encoded string fields (Govee nests
        JSON as text). MAC-shaped dict keys are dropped. This reveals whether
        leak sensors are returned under an unexpected path/shape (so discovery
        finds 0) versus genuinely absent from the BFF response — the question
        an empty census alone cannot answer.
        """
        if self._last_bff_raw_response is None:
            return None
        return _shape_skeleton(self._last_bff_raw_response)

    def bff_device_values(self) -> list[dict[str, Any]]:
        """Redacted per-device BFF scalar values, for diagnostics (#114).

        The census reports leak-discovery *flags* and the skeleton reports
        *shape* only — neither reveals the actual sensor values the BFF carries
        per device. This emits the scalar fields from each device's
        ``deviceSettings`` and ``lastDeviceData`` with identity values redacted,
        so a diagnostics download can answer "does the BFF expose battery /
        signal / current temp-humidity / air-quality for SKUs beyond leak +
        thermo sensors?" — e.g. H5220 battery, H7152 dehumidifier humidity,
        H5106 air quality — without exposing MACs, names, or IPs.
        """
        out: list[dict[str, Any]] = []
        for device in self._last_bff_raw_devices:
            if not isinstance(device, dict):
                continue
            device_ext = device.get("deviceExt", {})
            if isinstance(device_ext, str):
                try:
                    device_ext = json.loads(device_ext)
                except (json.JSONDecodeError, TypeError):
                    device_ext = {}
            if not isinstance(device_ext, dict):
                device_ext = {}
            entry: dict[str, Any] = {"sku": device.get("sku", "")}
            for section in ("deviceSettings", "lastDeviceData"):
                raw = device_ext.get(section)
                if isinstance(raw, str):
                    try:
                        raw = json.loads(raw)
                    except (json.JSONDecodeError, TypeError):
                        raw = None
                if isinstance(raw, dict):
                    entry[section] = _redact_bff_values(raw)
            out.append(entry)
        return out

    def bff_segment_counts(self) -> dict[str, int]:
        """Positive ``deviceSettings.segmentCount`` per device of the last BFF list (#301).

        Accepts ints and digit strings; zero, negative, boolean and garbage
        values are skipped so the Developer API count stays in force.
        """
        counts: dict[str, int] = {}
        for device in self._last_bff_raw_devices:
            if not isinstance(device, dict):
                continue
            device_id = device.get("device")
            if not isinstance(device_id, str) or not device_id:
                continue
            settings = _as_dict(_as_dict(device.get("deviceExt")).get("deviceSettings"))
            count = _safe_int(settings.get("segmentCount"))
            if count is not None and count > 0:
                counts[device_id] = count
        return counts

    async def request_verification_code(
        self,
        email: str,
        client_id: str,
    ) -> None:
        """Request Govee to send a 2FA verification code to the user's email.

        Args:
            email: Govee account email.
            client_id: Client ID to use in headers (must match login request).

        Raises:
            GoveeApiError: If the request fails.
        """
        headers = self._build_govee_headers(client_id)
        payload = {"type": 8, "email": email}

        _LOGGER.debug("Requesting Govee verification code")

        try:
            async with self._require_session().post(
                GOVEE_VERIFICATION_URL,
                json=payload,
                headers=headers,
            ) as response:
                if response.status != 200:
                    raise GoveeApiError(f"Failed to request verification code: HTTP {response.status}")
                # Govee also answers some failures (rate limit and the like)
                # with HTTP 200 and an error status in the body; treating that
                # as "code sent" leaves the user waiting for an email that
                # never comes. A body that is not JSON keeps the old reading.
                data = await _read_json_lenient(response)
                if isinstance(data, dict) and _safe_int(data.get("status")) not in (None, 200):
                    message = _error_message(data, response.status)
                    # A rejection, not a network fault: the config flow shows
                    # "Govee rejected the request; try again later".
                    raise GoveeLoginRejectedError(f"Failed to request verification code: {message}")
                _LOGGER.debug("Verification code requested")
        except (aiohttp.ClientError, TimeoutError) as err:
            raise GoveeApiError(
                f"Connection error requesting verification code: {str(err) or type(err).__name__}"
            ) from err

    async def login(
        self,
        email: str,
        password: str,
        client_id: str | None = None,
        code: str | None = None,
    ) -> GoveeIotCredentials:
        """Login to Govee account to obtain AWS IoT credentials.

        Args:
            email: Govee account email.
            password: Govee account password.
            client_id: Optional client ID (32-char UUID). Generated if not provided.
            code: Optional 2FA verification code from email.

        Returns:
            GoveeIotCredentials with AWS IoT connection details.

        Raises:
            Govee2FARequiredError: 2FA code needed (status 454, no code provided).
            Govee2FACodeInvalidError: Provided code was invalid (status 454, code provided).
            GoveeAuthError: Invalid credentials or login failed.
            GoveeApiError: API communication error.
        """
        if client_id is None:
            # Derive a stable client_id from the email so every login for
            # the same account uses the same ID. Govee caches
            # (email, client_id) and rejects new IDs on hardened accounts.
            client_id = _derive_client_id(email)

        # Store on instance so get_iot_key() and fetch_device_topics()
        # can reuse the same client_id without a fresh random UUID
        self._client_id = client_id

        payload: dict[str, Any] = {
            "email": email,
            "password": password,
            "client": client_id,
            "clientType": GOVEE_CLIENT_TYPE,
        }
        if code:
            payload["code"] = code

        headers = self._build_govee_headers(client_id)

        _LOGGER.debug("Attempting Govee account login")

        try:
            async with self._require_session().post(
                GOVEE_LOGIN_URL,
                json=payload,
                headers=headers,
            ) as response:
                _LOGGER.debug("Govee login HTTP response: status=%d", response.status)

                if response.status == 401:
                    # Checked before decoding: a non-JSON 401 body is still
                    # bad credentials, not a connection error.
                    data = await _read_json_lenient(response)
                    _LOGGER.debug(
                        "Govee login failed with HTTP 401. Response: %s",
                        (_sanitize_response_for_logging(data) if isinstance(data, dict) else data),
                    )
                    raise GoveeAuthError("Invalid email or password", code=401)

                data = await response.json()
                if response.status != 200:
                    message = _error_message(data, response.status)
                    _LOGGER.warning(
                        "Govee login failed with HTTP %d: %s. Response: %s",
                        response.status,
                        message,
                        (_sanitize_response_for_logging(data) if isinstance(data, dict) else data),
                    )
                    raise GoveeLoginRejectedError(f"Login rejected (HTTP {response.status}): {message}")

                if not isinstance(data, dict):
                    raise GoveeLoginRejectedError("Login rejected: unexpected response body")

                # Check response status code within JSON
                status = data.get("status")
                if status != 200:
                    message = str(data.get("message") or "Login failed")
                    _LOGGER.warning(
                        "Govee login error: status=%s message='%s' response=%s",
                        status,
                        message,
                        (_sanitize_response_for_logging(data) if isinstance(data, dict) else data),
                    )
                    if status == 454:
                        if code:
                            raise Govee2FACodeInvalidError()
                        raise Govee2FARequiredError()
                    if status == 401 or "password" in message.lower():
                        raise GoveeAuthError(message, code=status)
                    raise GoveeLoginRejectedError(f"Login rejected (status {status}): {message}")

                client_data = data.get("client")
                if not isinstance(client_data, dict):
                    client_data = {}

                # Get token from login response
                token = client_data.get("token", "")
                if not token:
                    raise GoveeApiError("No token in login response")

                # Fetch IoT credentials from separate endpoint. A 401 here is
                # on a token issued a moment ago, so it is not bad credentials
                # (the password was just accepted): report it as a rejected
                # login, not as GoveeAuthError ("wrong email or password").
                try:
                    iot_data = await self.get_iot_key(token)
                except GoveeAuthError as err:
                    raise GoveeLoginRejectedError(f"IoT key rejected: {err}") from err

                # Extract AWS IoT credentials (PEM or P12 format)
                iot_endpoint = iot_data.get("endpoint", "aqm3wd1qlc3dy-ats.iot.us-east-1.amazonaws.com")

                # Check for direct PEM format first
                cert_pem = iot_data.get("certificatePem", "")
                key_pem = iot_data.get("privateKey", "")

                if not (cert_pem and key_pem):
                    # Fall back to P12 container format
                    p12_base64 = iot_data.get("p12", "")
                    p12_password = iot_data.get("p12Pass") or iot_data.get("p12_pass", "")

                    if not p12_base64:
                        raise GoveeApiError("No certificate data in IoT key response")

                    cert_pem, key_pem = _extract_p12_credentials(p12_base64, p12_password)

                # Build MQTT client ID: AP/{accountId}/{uuid}
                account_id = str(client_data.get("accountId", ""))
                mqtt_client_id = f"AP/{account_id}/{client_id}" if account_id else client_id

                credentials = GoveeIotCredentials(
                    token=token,
                    refresh_token=client_data.get("refreshToken", ""),
                    account_topic=client_data.get("topic", ""),
                    iot_cert=cert_pem,
                    iot_key=key_pem,
                    iot_ca=client_data.get("caCertificate"),
                    client_id=mqtt_client_id,
                    endpoint=iot_endpoint,
                )

                if not credentials.is_valid:
                    raise GoveeApiError("Missing IoT credentials in response")

                _LOGGER.debug("Successfully authenticated with Govee")
                return credentials

        except (aiohttp.ClientError, TimeoutError) as err:
            _LOGGER.warning(
                "Connection error during Govee login: %s (%s)",
                type(err).__name__,
                str(err),
            )
            raise GoveeApiError(f"Connection error during login: {str(err) or type(err).__name__}") from err


async def validate_govee_credentials(
    email: str,
    password: str,
    code: str | None = None,
    client_id: str | None = None,
    session: aiohttp.ClientSession | None = None,
    hass: HomeAssistant | None = None,
) -> GoveeIotCredentials:
    """Validate Govee account credentials and return IoT credentials.

    Convenience function for config flow validation.

    Args:
        email: Govee account email.
        password: Govee account password.
        code: Optional 2FA verification code.
        client_id: Optional client ID (reuse from code request).
        session: Optional aiohttp session. Takes precedence over hass.
        hass: HA instance — when provided (and no session), the HA-managed
            clientsession is used.

    Returns:
        GoveeIotCredentials if valid.

    Raises:
        Govee2FARequiredError: 2FA verification code needed.
        Govee2FACodeInvalidError: Provided code was invalid.
        GoveeAuthError: Invalid credentials.
        GoveeApiError: API communication error.
    """
    async with GoveeAuthClient(session=session, hass=hass) as client:
        return await client.login(email, password, client_id=client_id, code=code)
