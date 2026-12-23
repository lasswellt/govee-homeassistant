"""Direct BLE client for Govee BLE lights.

Implements the Govee BLE wire protocol for local control of Govee BLE-only
light devices (Govee_*, ihoment_*, GBK_* advertising name prefixes), bypassing
the cloud REST API. This is the foundation module for the hacs-govee BLE
direct-control feature.

Protocol reference
------------------
The wire protocol is validated against two independent sources:

* ``Beshelmek/govee_ble_lights`` — the de-facto reference HACS component with
  76 SKU profiles (GitHub 122 stars). This module matches Beshelmek's frame
  layout, XOR checksum algorithm, characteristic UUID, and command byte values
  exactly. Notably it sends brightness as ``0-255`` unchanged for all SKUs
  (including segmented models) and ends the segmented-color frame with the
  ``0xFF 0x7F`` tail — both differ from PR #52's original ``api/ble_direct.py``.

* The existing ``api/ble_packet.py`` module in this codebase, which already
  builds the same 20-byte framing + XOR checksum shape for cloud MQTT
  passthrough commands (Music Mode, DreamView, DIY scene). This module reuses
  ``build_packet()`` from there to avoid duplicating the packet primitive.

Characteristic UUIDs
--------------------
Both primary Govee BLE light variants (segmented and single-zone) use the same
vendor-specific characteristic for writes:

* Write: ``00010203-0405-0607-0809-0a0b0c0d2b11``
* Read (notifications): ``00010203-0405-0607-0809-0a0b0c0d2b10``

HA integration pattern
----------------------
``GoveeBLEDevice`` is structured as a self-contained device library so the HA
wiring code mirrors ``led_ble`` — the canonical HA core BLE light integration.
The class exposes the same API surface as ``led-ble``'s ``LEDBLE`` so that if
we later extract it to a ``govee-ble-lights`` PyPI package for an upstream HA
core contribution the refactor is mechanical.

See ``docs/_research/2026-04-08_ble-direct-support.md`` and
``docs/_research/2026-04-08_ha-ble-integration-patterns.md`` for full context.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from enum import IntEnum
from typing import TYPE_CHECKING

from bleak import BleakClient
from bleak_retry_connector import (  # type: ignore[attr-defined]
    BleakClientWithServiceCache,
    BleakError,
    close_stale_connections_by_address,
    establish_connection,
)

from ..const import BLE_COLOR_VIDEO_ONLY_SKUS, BLE_LEGACY_COLOR_SKUS

from .ble_crypto import (
    GoveeBLESession,
    async_establish_session,
    async_supports_encryption,
)
from .ble_crypto_v1 import GoveeBLEV1Session, async_establish_v1_session
from .ble_packet import build_dreamview_packet, build_packet
from .ble_status import H6104Report, H6604_HDMI_SIGNAL_QUERY, decode_h6104_status, decode_h6604_hdmi_signal

if TYPE_CHECKING:
    from bleak.backends.device import BLEDevice
    from bleak.backends.scanner import AdvertisementData

_LOGGER = logging.getLogger(__name__)

# GATT characteristic UUIDs (same as Beshelmek/govee_ble_lights)
WRITE_CHARACTERISTIC_UUID = "00010203-0405-0607-0809-0a0b0c0d2b11"
READ_CHARACTERISTIC_UUID = "00010203-0405-0607-0809-0a0b0c0d2b10"
# App-derived H6104/H6101 UART endpoint, also present in the H6104 field GATT dump.
# https://github.com/Brady-Woods/govee-ble-local/blob/535104e8e107b35757e6f90d8bbb2cadf599985c/spec/docs/GOVEE_BLE_GATT_PROTOCOL.md#23-alternate-uart-service-a-few-devices
LEGACY_UART_CHARACTERISTIC_UUID = "0000ffe1-0000-1000-8000-00805f9b34fb"

# Advertising name prefixes used for Bluetooth discovery (manifest.json matchers)
BLE_DISCOVERY_NAMES: tuple[str, ...] = ("Govee_", "ihoment_", "GBK_")

# SKUs that use the segmented color encoding. Lifted directly from
# Beshelmek/govee_ble_lights `SEGMENTED_MODELS` (light.py:35).
#
# H1270 is not in that reference list but requires the segmented encoding:
# field testing showed it silently discards the single-zone frame (the colour
# read-back stays black) and only acts on mode 0x15.
# The H6076 ignores the single-zone frame too (field-tested, #385).
SEGMENTED_MODELS: frozenset[str] = frozenset({"H6053", "H6072", "H6076", "H6102", "H6199", "H1270"})

# SKUs with verified BLE command support. BLE command dispatch is only
# attempted for devices on this list — advertising over BLE is not
# sufficient proof that the device will accept our command frames.
# Issue #59: multiple RGBIC SKUs (H6072, H61E1, H60B0, H612A) advertise
# BLE but silently drop our writes, leaving commands unacknowledged and
# the UI flipflopping. Until we can programmatically probe a device for
# real BLE command capability, this allowlist is the correctness floor.
#
# How to extend: confirm via field testing that BLE commands (power,
# brightness, RGB) actually change device state, then add the SKU here
# and note the test result in the PR.
BLE_COMMAND_SUPPORTED_MODELS: frozenset[str] = frozenset(
    {
        "H6199",  # RGBIC — confirmed working per issue #59 (at-9 report, ~10s lag).
        # H1270 accepts commands only over the encrypted protocol; plaintext
        # frames are dropped without any error, which is why it read as
        # "advertises BLE but ignores writes" before ble_crypto existed.
        # Field-tested on hardware: power, brightness and colour all confirmed.
        "H1270",
        # Plaintext. Field-tested on hardware with state read-back: power,
        # brightness (0-100) and colour (mode 0x0D only) all confirmed.
        "H6008",
        # Plaintext. Field-tested on hardware (#385): power and brightness (1-100)
        # confirmed by read-back, segmented colour by eye.
        "H6076",
    }
)

# Packet head byte used for all command frames.
_PACKET_HEAD_COMMAND = 0x33

# Connection management
_MAX_CONNECT_ATTEMPTS = 4
_STATUS_REPLY_TIMEOUT = 0.5

# Seconds of inactivity after the last write before the GATT link is released,
# matching Home Assistant core's led_ble. Commands in a burst reuse the open
# link; an idle light stops pinning a Bluetooth proxy connection slot and
# lets the Govee phone app connect again.
DISCONNECT_DELAY = 120

# ``async_keep_connected`` holds: a caller may keep the link open ahead of a
# timed command, but one continuous hold never lasts longer than
# KEEP_CONNECTED_MAX_HOLD seconds, and after a hold reaches that cap the device
# refuses new holds for KEEP_CONNECTED_COOLDOWN seconds. So no caller can pin a
# proxy connection slot (or lock out the Govee app) indefinitely.
KEEP_CONNECTED_MAX_HOLD = 300
KEEP_CONNECTED_COOLDOWN = 300


class KeepConnectedCooldownError(Exception):
    """A keep-connected hold was refused: the previous hold hit its cap recently."""

    def __init__(self, retry_after: float) -> None:
        super().__init__(f"keep-connected cooldown, retry in {retry_after:.0f} s")
        self.retry_after = retry_after


class LedPacketCmd(IntEnum):
    """Command byte values (Beshelmek reference, light.py:37-41)."""

    POWER = 0x01
    BRIGHTNESS = 0x04
    COLOR = 0x05


class LedColorMode(IntEnum):
    """Color-encoding mode byte for the COLOR command (Beshelmek, light.py:44-53).

    ``LEGACY`` is not in the Beshelmek reference. It is used only for
    ``BLE_LEGACY_COLOR_SKUS``, on the evidence of an H6008 capture:
    ``33 05 02 ff 00 00`` is answered ``33 05 01`` and changes nothing, while
    ``33 05 0d 00 ff 00`` is answered ``33 05 00`` and reads back as sent.
    """

    SINGLE = 0x02  # Beshelmek calls this "MANUAL"
    SCENES = 0x05
    MICROPHONE = 0x06
    LEGACY = 0x0D
    SEGMENTS = 0x15


@dataclass
class GoveeBLEState:
    """Snapshot of the last-known state of a Govee BLE light.

    This compatibility snapshot is maintained optimistically from commands.
    H6104 device-reported values travel separately through H6104Report callbacks
    and async_read_status(), so a cached desired value cannot masquerade as a
    received status report. Modern models retain the existing optimistic path.
    """

    power: bool | None = None
    brightness: int | None = None  # 0-255 (HA native range, no rescale)
    rgb: tuple[int, int, int] | None = None


def _build_frame(cmd: LedPacketCmd, payload: list[int]) -> bytes:
    """Build a 20-byte command frame with XOR checksum.

    Delegates to ``build_packet`` from ``ble_packet.py`` which already handles
    the padding-to-19-bytes and XOR-checksum-in-byte-19 shape used by every
    Govee BLE command (and by the cloud MQTT passthrough commands).

    Args:
        cmd: The command byte (POWER/BRIGHTNESS/COLOR).
        payload: Command-specific payload bytes (0-17 bytes).

    Returns:
        A 20-byte frame ready to write to the control characteristic.
    """
    return build_packet([_PACKET_HEAD_COMMAND, cmd, *payload])


def _build_power_frame(on: bool) -> bytes:
    """Build a power on/off command frame."""
    return _build_frame(LedPacketCmd.POWER, [0x01 if on else 0x00])


def _build_brightness_frame(brightness: int) -> bytes:
    """Build a brightness command frame.

    Brightness is sent as ``0-255`` unchanged for all SKUs, matching
    Beshelmek's reference behavior. PR #52's rescale-to-0-100 for segmented
    devices was speculative and has been removed.
    """
    value = max(0, min(255, int(brightness)))
    return _build_frame(LedPacketCmd.BRIGHTNESS, [value])


def _build_rgb_single_frame(r: int, g: int, b: int) -> bytes:
    """Build an RGB color command frame for non-segmented devices."""
    return _build_frame(LedPacketCmd.COLOR, [LedColorMode.SINGLE, r, g, b])


def _build_rgb_legacy_frame(r: int, g: int, b: int) -> bytes:
    """Build an RGB color command frame for ``BLE_LEGACY_COLOR_SKUS``."""
    return _build_frame(LedPacketCmd.COLOR, [LedColorMode.LEGACY, r, g, b])


def _build_rgb_segmented_frame(r: int, g: int, b: int, *, mask: tuple[int, int] = (0xFF, 0x7F)) -> bytes:
    """Build an RGB color command frame for segmented RGBIC devices.

    Payload format matches Beshelmek exactly (light.py:271-273) including the
    ``0xFF 0x7F`` default tail — NOT PR #52's speculative ``0xFF 0xFF``.
    The H6604 uses its reference-derived 14-piece ``0xFF 0x3F`` mask.
    """
    return _build_frame(
        LedPacketCmd.COLOR,
        [
            LedColorMode.SEGMENTS,
            0x01,
            r,
            g,
            b,
            0x00,
            0x00,
            0x00,
            0x00,
            0x00,
            *mask,
        ],
    )


class GoveeBLEDevice:
    """Owns the ``BleakClient`` for a single Govee BLE light.

    Lifecycle:
        * Instantiate with a ``BLEDevice`` from
          ``bluetooth.async_ble_device_from_address``.
        * Call ``set_ble_device_and_advertisement_data`` from a PASSIVE HA
          Bluetooth callback so the library always has a fresh ``BLEDevice``
          reference (important for ESPHome proxy handoff).
        * Call command methods (``turn_on``, ``set_rgb``, etc.) to send writes.
        * Call ``update()`` from the coordinator poll — currently a no-op
          because Govee lights don't reliably respond to state-request packets,
          but present for API compatibility with the led_ble device-library
          shape.
        * Call ``stop()`` in ``async_unload_entry`` to cleanly disconnect.

    Thread model:
        All command methods serialize via ``self._lock`` so concurrent HA
        service calls cannot interleave writes on the same device. The HA
        entity can safely set ``PARALLEL_UPDATES = 0`` because this class
        handles its own per-device serialization.
    """

    def __init__(
        self,
        ble_device: BLEDevice,
        refresh_ble_device: Callable[[], BLEDevice | None] | None = None,
        segmented: bool = False,
        legacy_uart: bool = False,
        sku: str = "",
    ) -> None:
        """Initialize the device wrapper.

        Args:
            ble_device: The initial ``BLEDevice`` obtained from
                ``bluetooth.async_ble_device_from_address``.
            refresh_ble_device: Callable returning the current ``BLEDevice``
                for this address. Wired to ``async_ble_device_from_address``
                so retries pick up fresh references during proxy handoff.
                Optional for tests.
            segmented: True if the device uses the segmented color encoding
                (H6053, H6072, H6102, H6199-class RGBIC strips).
            legacy_uart: Use H6104's plaintext FFE1 write/notify endpoint.
            sku: Verified model used to select H6604's v1 encrypted transport
                and the H6008's color mode.
        """
        self._ble_device = ble_device
        self._refresh_ble_device = refresh_ble_device
        self._segmented = segmented
        self._legacy_uart = legacy_uart
        self._sku = sku.upper()
        self._write_uuid = LEGACY_UART_CHARACTERISTIC_UUID if legacy_uart else WRITE_CHARACTERISTIC_UUID
        self._client: BleakClient | None = None
        # Set only for devices speaking the encrypted protocol, and only for
        # as long as the connection that negotiated it lives.
        self._session: GoveeBLESession | GoveeBLEV1Session | None = None
        self._state = GoveeBLEState()
        self._lock = asyncio.Lock()
        self._idle_disconnect_task: asyncio.Task[None] | None = None
        self._idle_disconnected = False
        self._report_callbacks: list[Callable[[H6104Report], None]] = []
        self._hdmi_signal_callbacks: list[Callable[[bool], None]] = []
        self._pending_status: tuple[bytes, asyncio.Future[H6104Report]] | None = None
        self._power_read_validated = False
        self._status_frames: deque[str] = deque(maxlen=12)
        self._status_candidates: deque[str] = deque(maxlen=12)
        self._status_results: dict[str, str] = {}
        self._callbacks: list[Callable[[GoveeBLEState], None]] = []
        # Idle disconnect: armed after every write, cancelled by the next one.
        self._disconnect_timer: asyncio.TimerHandle | None = None
        # Keep-connected hold (monotonic seconds); see KEEP_CONNECTED_MAX_HOLD.
        # ``_hold_started`` belongs to the connection: it is cleared only when
        # the link is released, so a run of short holds on one link shares a cap.
        self._hold_started: float | None = None
        self._hold_until: float = 0.0
        self._hold_cooldown_until: float = 0.0

    # ------------------------------------------------------------------ #
    # Properties
    # ------------------------------------------------------------------ #

    @property
    def address(self) -> str:
        """Bluetooth MAC address (canonical form with colons)."""
        return self._ble_device.address

    @property
    def name(self) -> str:
        """Advertising name or a sensible default."""
        return self._ble_device.name or "Govee BLE Light"

    @property
    def state(self) -> GoveeBLEState:
        """Last-known optimistic state."""
        return self._state

    @property
    def is_connected(self) -> bool:
        """Whether the current GATT connection is still live."""
        return self._client is not None and bool(self._client.is_connected)

    @property
    def idle_disconnected(self) -> bool:
        """The last link was deliberately released, rather than lost or failed."""
        return self._idle_disconnected

    @property
    def supports_readback(self) -> bool:
        """Whether this device supports legacy UART status queries."""
        return self._legacy_uart

    @property
    def readback_diagnostics(self) -> dict[str, object]:
        """Known status frames only; never device-info or pairing payloads."""
        return {
            "power_read_validated": self._power_read_validated,
            "last_queries": dict(self._status_results),
            "recent_status_frames": list(self._status_frames),
            "recent_status_candidates": list(self._status_candidates),
        }

    def register_report_callback(self, callback: Callable[[H6104Report], None]) -> None:
        """Receive device reports separately from optimistic state callbacks."""
        self._report_callbacks.append(callback)

    def register_hdmi_signal_callback(self, callback: Callable[[bool], None]) -> None:
        """Receive the H6604 HDMI signal flag from reads and device notifications."""
        self._hdmi_signal_callbacks.append(callback)

    def _on_v1_report(self, frame: bytes) -> None:
        """A read reply or device notification on a live v1 link, in receive order."""
        signal = decode_h6604_hdmi_signal(frame)
        if signal is not None:
            self._emit_hdmi_signal(signal)

    def _emit_hdmi_signal(self, signal: bool) -> None:
        for callback in self._hdmi_signal_callbacks:
            try:
                callback(signal)
            except Exception:
                _LOGGER.exception("Error applying H6604 HDMI signal")

    async def async_read_hdmi_signal(self) -> bool | None:
        """Read whether the H6604's selected HDMI input has a picture, without changing the box.

        A link this read opens is released straight away instead of being held
        for ``DISCONNECT_DELAY``, so a periodic read never keeps the box's only
        Bluetooth connection from the Govee app or a proxy slot. A link that is
        already open (a recent command) keeps its own idle timer untouched. The
        reply reaches listeners through the session's report callback, in
        receive order with any notification. A missing reply is ``None``,
        never "no signal".
        """
        if self._sku != "H6604":
            return None
        async with self._lock:
            opened = not self.is_connected
            try:
                client = await self._ensure_connected()
                session = self._session
                if not isinstance(session, GoveeBLEV1Session):
                    return None
                try:
                    reply = await session.async_query(
                        client,
                        self._write_uuid,
                        H6604_HDMI_SIGNAL_QUERY,
                        accept=lambda frame: decode_h6604_hdmi_signal(frame) is not None,
                    )
                except BaseException:
                    # A late reply must not settle a later read on this link.
                    await self._release_link()
                    raise
            finally:
                if opened and self._client is not None:
                    self._cancel_disconnect_timer()
                    self._idle_disconnected = True
                    await self._release_link()
        return decode_h6604_hdmi_signal(reply)

    async def _release_link(self) -> None:
        """Disconnect under the caller's lock and finish even if the caller is cancelled.

        A cancelled caller (e.g. a timeout around a read) would otherwise
        abandon a client that is still connected while forgetting it, leaving
        the box's only connection held with no owner to release it.
        """
        task = asyncio.get_running_loop().create_task(self._disconnect_client())
        cancelled = False
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                # Keep owning the cleanup through repeated cancellations
                # (a read deadline, then an unload); re-raise once it's done.
                cancelled = True
            except Exception:  # surfaced by task.result() below
                pass
        if cancelled:
            raise asyncio.CancelledError
        task.result()

    def _emit_report(self, report: H6104Report) -> None:
        for callback in self._report_callbacks:
            try:
                callback(report)
            except Exception:
                _LOGGER.exception("Error applying H6104 status report")

    def _on_uart_notification(self, client: BleakClient, data: bytearray) -> None:
        """Ignore late connections, echoes, bad checksums and unrelated frames."""
        if client is not self._client:
            return
        frame = bytes(data)
        if len(frame) != 20:
            return
        if (frame[0] == 0xAA and frame[1] in (1, 4, 5)) or frame[:2] == bytes([0xEE, 0x20]):
            # Keep bounded evidence even for echoes/unknown layouts, while
            # excluding device-info, Wi-Fi/pairing and arbitrary notifications.
            # A candidate is diagnostic evidence, not decoded/accepted state.
            self._status_candidates.append(frame.hex())
        pending = self._pending_status
        if frame[0] == 0xAA:
            if pending is None or pending[1].done() or frame[1] != pending[0][1]:
                return
            query = pending[0]
        elif frame[:2] == bytes([0xEE, 0x20]):
            query = None
        else:
            return
        report = decode_h6104_status(frame, query=query, power_read_validated=self._power_read_validated)
        if report is None:
            return
        self._status_frames.append(frame.hex())
        if report.power is True:
            self._power_read_validated = True
        if frame[0] == 0xAA and pending is not None:
            pending[1].set_result(report)
        else:
            self._emit_report(report)

    async def async_read_status(self) -> list[H6104Report]:
        """Read power, raw brightness and mode without changing the light.

        A timeout is missing data, never a negative state or a failed control
        command. Each reply is bounded; unsupported reads do not hold a slot.
        """
        if not self._legacy_uart:
            return []
        reports: list[H6104Report] = []
        async with self._lock:
            self._cancel_disconnect_timer()
            try:
                client = await self._ensure_connected()
                self._idle_disconnected = False
                for command, payload in ((1, []), (4, []), (5, [1])):
                    query = build_packet([0xAA, command, *payload])
                    future: asyncio.Future[H6104Report] = asyncio.get_running_loop().create_future()
                    self._pending_status = (query, future)
                    try:
                        await client.write_gatt_char(self._write_uuid, query, response=False)
                        report = await asyncio.wait_for(future, _STATUS_REPLY_TIMEOUT)
                        reports.append(report)
                        self._status_results[f"aa{command:02x}"] = "reply"
                        self._emit_report(report)
                    except TimeoutError:
                        self._status_results[f"aa{command:02x}"] = "timeout_or_echo"
                    finally:
                        if not future.done():
                            future.cancel()
                        elif not future.cancelled():
                            future.exception()  # retrieve if disconnect and write both failed
                        self._pending_status = None
            finally:
                self._reset_disconnect_timer()
        return reports

    @property
    def segmented(self) -> bool:
        """Whether the device uses segmented color encoding."""
        return self._segmented

    # ------------------------------------------------------------------ #
    # Push update plumbing
    # ------------------------------------------------------------------ #

    def set_ble_device_and_advertisement_data(
        self,
        ble_device: BLEDevice,
        advertisement: AdvertisementData,  # noqa: ARG002 — kept for led_ble API parity
    ) -> None:
        """Refresh the cached ``BLEDevice`` reference from a new advertisement.

        Called from a PASSIVE ``bluetooth.async_register_callback`` in the HA
        integration's ``async_setup_entry``. Keeping this reference fresh is
        how the device library picks up proxy/adapter changes — for example
        when an ESPHome Bluetooth proxy takes over from the local adapter.
        """
        self._ble_device = ble_device

    def register_callback(self, callback: Callable[[GoveeBLEState], None]) -> Callable[[], None]:
        """Register a state-change callback.

        Returns an unsubscribe callable (idempotent). The HA entity subscribes
        in ``async_added_to_hass`` so it receives push updates in addition to
        the coordinator's polling cycle (the led_ble dual-path pattern).
        """
        self._callbacks.append(callback)

        def _unsubscribe() -> None:
            if callback in self._callbacks:
                self._callbacks.remove(callback)

        return _unsubscribe

    def _emit(self) -> None:
        """Fire all registered state-change callbacks."""
        for cb in self._callbacks:
            try:
                cb(self._state)
            except Exception:  # pragma: no cover — defensive
                _LOGGER.exception("Error in GoveeBLEDevice state callback")

    # ------------------------------------------------------------------ #
    # Connection management
    # ------------------------------------------------------------------ #

    def _on_disconnected(self, client: BleakClient) -> None:
        """Callback fired by bleak when the GATT link drops.

        A late callback from a superseded client must not wipe the connection
        that replaced it, so only the current client's drop is honoured.
        """
        if client is not self._client:
            return
        self._cancel_disconnect_timer()
        self._idle_disconnected = False
        if self._pending_status is not None and not self._pending_status[1].done():
            self._pending_status[1].set_exception(BleakError("Disconnected during status read"))
        if isinstance(self._session, GoveeBLEV1Session):
            self._session.on_disconnected()
        self._client = None
        self._end_hold()
        # Frame counters restart at 1 on the next connection, so reusing this
        # session would encrypt with nonces the device has already seen.
        self._session = None

    async def _disconnect_client(self) -> None:
        """Disconnect under the caller's lock without changing light power/mode."""
        client = self._client
        try:
            if client is not None and client.is_connected:
                await client.disconnect()
        except BleakError:
            _LOGGER.debug("Error disconnecting Govee BLE client %s (ignored)", self.address)
        finally:
            self._client = None
            self._session = None
            self._end_hold()

    async def _ensure_connected(self) -> BleakClient:
        """Open or return the cached ``BleakClient`` for this device.

        Critical defensive calls:

        1. ``close_stale_connections_by_address`` — frees any dangling GATT
           handle that a crashed HA process left behind on BlueZ. Without this,
           ``establish_connection`` can fail until the next reboot. This is
           the single highest-impact pattern learned from the yalexs_ble /
           switchbot integrations.
        2. ``ble_device_callback`` — called by bleak_retry_connector on every
           retry attempt. Wired to the caller-provided refresh callable so
           proxy handoff Just Works during retry storms.
        """
        if self._client is not None and self._client.is_connected:
            return self._client

        await close_stale_connections_by_address(self.address)

        def _ble_device_callback() -> BLEDevice:
            if self._refresh_ble_device is not None:
                fresh = self._refresh_ble_device()
                if fresh is not None:
                    self._ble_device = fresh
            return self._ble_device

        self._client = await establish_connection(
            BleakClientWithServiceCache,
            device=self._ble_device,
            name=self.name,
            disconnected_callback=self._on_disconnected,
            ble_device_callback=_ble_device_callback,
            max_attempts=_MAX_CONNECT_ATTEMPTS,
            use_services_cache=True,
        )

        try:
            if self._legacy_uart:
                # On H6104 the 2b12 characteristic belongs to OTA service 1912,
                # not control service 1910: it is not encryption-version data.
                # Subscribe on the UART as the app does. Only validated status
                # replies/known notifications reach the separate report path.
                if self._client.services.get_characteristic(self._write_uuid) is not None:
                    client = self._client
                    await client.start_notify(
                        self._write_uuid, lambda _sender, data: self._on_uart_notification(client, data)
                    )
            elif self._sku == "H6604":
                # This verified v1 SKU has no 2b12 version characteristic. An
                # encrypted advertisement alone cannot distinguish v1 from v2.
                self._session = await async_establish_v1_session(
                    self._client, WRITE_CHARACTERISTIC_UUID, READ_CHARACTERISTIC_UUID, on_report=self._on_v1_report
                )
            elif await async_supports_encryption(self._client):
                self._session = await async_establish_session(
                    self._client, WRITE_CHARACTERISTIC_UUID, READ_CHARACTERISTIC_UUID
                )
                _LOGGER.debug("Negotiated encrypted BLE session with %s", self.address)
        except BaseException:
            # Drop the link rather than caching a connected-but-unnegotiated
            # client. Keeping it would send the next command as plaintext,
            # which an encrypted device discards without raising — so the
            # caller would record a success and skip the cloud fallback. A
            # dropped link just fails this one command and renegotiates next
            # time.
            client, self._client, self._session = self._client, None, None
            with contextlib.suppress(Exception):
                await client.disconnect()
            raise

        return self._client

    async def _write(self, frame: bytes) -> None:
        """Send a single 20-byte frame to the control characteristic.

        Devices on the encrypted protocol take the identical frame wrapped in
        the session cipher, so every command encoding above is shared.
        """
        async with self._lock:
            self._cancel_disconnect_timer()
            self._idle_disconnected = False
            try:
                client = await self._ensure_connected()
                if client.services.get_characteristic(self._write_uuid) is None:
                    # Expose structure only, never characteristic values. Older
                    # H6104 firmware can connect without exposing our control UUID;
                    # its actual GATT layout is needed before selecting a protocol.
                    services = [
                        f"{service.uuid}: "
                        + ", ".join(f"{char.uuid} ({'/'.join(char.properties)})" for char in service.characteristics)
                        for service in client.services
                    ]
                    _LOGGER.debug("Discovered GATT services for %s: %s", self.address, services)
                    raise BleakError(f"Control characteristic {self._write_uuid} was not found")
                if isinstance(self._session, GoveeBLEV1Session):
                    try:
                        await self._session.async_write(client, self._write_uuid, frame)
                    except BaseException:
                        # No retry: after a timeout/cancel a late ack could
                        # settle the next command with the same opcode.
                        await self._disconnect_client()
                        raise
                else:
                    if self._session is not None:
                        frame = self._session.wrap(frame)
                    await client.write_gatt_char(self._write_uuid, frame, response=False)
            finally:
                self._reset_disconnect_timer()

    async def async_keep_connected(self, duration: float = DISCONNECT_DELAY) -> None:
        """Open the link, or keep it open, for at least ``duration`` seconds, without sending a frame.

        Lets a caller skip the multi-second connect and handshake on a later,
        timed command. Bounded on purpose: calls while a hold is running extend
        it, but never past ``KEEP_CONNECTED_MAX_HOLD`` seconds after the hold
        began; a hold that reaches that cap starts a ``KEEP_CONNECTED_COOLDOWN``
        during which new holds raise ``KeepConnectedCooldownError``. The cap
        belongs to the connection: a new hold starts only after the link has
        been released, so short holds repeated on one link share it. Once the
        hold ends the normal idle disconnect applies.
        """
        loop = asyncio.get_running_loop()
        now = loop.time()
        duration = max(0.0, min(float(duration), float(KEEP_CONNECTED_MAX_HOLD)))
        async with self._lock:
            cooldown_before = self._hold_cooldown_until
            if self._hold_started is not None and now >= self._hold_started + KEEP_CONNECTED_MAX_HOLD:
                # This connection has used its hold allowance, even if the last
                # hold ended early: the cap counts from the first hold on the link.
                self._hold_cooldown_until = max(
                    self._hold_cooldown_until,
                    self._hold_started + KEEP_CONNECTED_MAX_HOLD + KEEP_CONNECTED_COOLDOWN,
                )
                if now < self._hold_cooldown_until:
                    raise KeepConnectedCooldownError(self._hold_cooldown_until - now)
                self._hold_started = None
            if self._hold_started is None:
                if now < self._hold_cooldown_until:
                    raise KeepConnectedCooldownError(self._hold_cooldown_until - now)
                self._hold_started = now
            cap = self._hold_started + KEEP_CONNECTED_MAX_HOLD
            if now + duration >= cap:
                self._hold_cooldown_until = cap + KEEP_CONNECTED_COOLDOWN
            self._hold_until = min(now + duration, cap)
            self._cancel_disconnect_timer()
            self._idle_disconnected = False
            try:
                await self._ensure_connected()
            except BaseException:
                # No link is up (a connected client is returned as is), so this
                # call holds nothing and must not start a cooldown.
                self._hold_cooldown_until = cooldown_before
                self._end_hold()
                raise
            finally:
                self._reset_disconnect_timer()

    def _end_hold(self) -> None:
        """Forget the keep-connected hold once the link is released (the cooldown stays)."""
        self._hold_started = None
        self._hold_until = 0.0

    def _cancel_disconnect_timer(self) -> None:
        """Cancel a pending idle disconnect, if one is armed."""
        if self._disconnect_timer is not None:
            self._disconnect_timer.cancel()
            self._disconnect_timer = None

    def _reset_disconnect_timer(self) -> None:
        """(Re)arm the idle disconnect: ``DISCONNECT_DELAY`` from now, or the end of a keep-connected hold if later."""
        self._cancel_disconnect_timer()
        loop = asyncio.get_running_loop()
        delay = max(float(DISCONNECT_DELAY), self._hold_until - loop.time())
        self._disconnect_timer = loop.call_later(delay, self._on_idle_timeout)

    def _on_idle_timeout(self) -> None:
        """Timer callback: release the link from a task (it needs the lock)."""
        self._disconnect_timer = None
        self._idle_disconnect_task = asyncio.get_running_loop().create_task(self._async_idle_disconnect())

    async def _async_idle_disconnect(self) -> None:
        """Disconnect after the idle delay unless a newer write re-armed it."""
        async with self._lock:
            if self._disconnect_timer is not None:
                # A write ran while this task waited for the lock; keep the link.
                return
            client, self._client, self._session = self._client, None, None
            self._end_hold()
            if client is None or not client.is_connected:
                return
            self._idle_disconnected = True
            _LOGGER.debug("Releasing idle BLE connection to %s", self.address)
            try:
                await client.disconnect()
            except BleakError:
                _LOGGER.debug("Error disconnecting idle Govee BLE client %s (ignored)", self.address)

    # ------------------------------------------------------------------ #
    # High-level command API
    # ------------------------------------------------------------------ #

    async def turn_on(self) -> None:
        """Power the device on."""
        if self._sku in BLE_COLOR_VIDEO_ONLY_SKUS:
            raise BleakError("BLE power is not verified for this SKU")
        await self._write(_build_power_frame(True))
        self._state.power = True
        self._emit()

    async def turn_off(self) -> None:
        """Power the device off."""
        if self._sku in BLE_COLOR_VIDEO_ONLY_SKUS:
            raise BleakError("BLE power is not verified for this SKU")
        await self._write(_build_power_frame(False))
        self._state.power = False
        self._emit()

    async def set_brightness(self, brightness: int) -> None:
        """Set brightness (0-255, HA native range).

        Sends the value unchanged — no rescale to 0-100 for segmented models.
        This matches Beshelmek's reference which uses 0-255 for every SKU it
        supports.
        """
        if self._sku in BLE_COLOR_VIDEO_ONLY_SKUS:
            raise BleakError("BLE brightness is not verified for this SKU")
        value = max(0, min(255, int(brightness)))
        await self._write(_build_brightness_frame(value))
        self._state.brightness = value
        self._emit()

    async def set_video_mode(self) -> None:
        """Return the verified H6604 to HDMI video sync, without changing input."""
        if self._sku != "H6604":
            raise BleakError("Direct video mode is only verified for H6604")
        await self._write(build_dreamview_packet(self._sku))

    async def set_tv_mode(self, area: int = 1, sensitivity: int = 50) -> None:
        """Select H6104 video mode with screen area and sensitivity.

        App-derived SubModeVideo layout: 33 05 00 00 area sensitivity.
        https://github.com/Brady-Woods/govee-ble-local/blob/535104e8e107b35757e6f90d8bbb2cadf599985c/spec/docs/OPCODE_COVERAGE.md
        """
        if not self._legacy_uart:
            raise BleakError("TV mode is only implemented for the H6104 UART profile")
        if area not in (0, 1) or not 0 <= sensitivity <= 100:
            raise ValueError("TV area must be 0/1 and sensitivity must be 0-100")
        await self._write(_build_frame(LedPacketCmd.COLOR, [0x00, 0x00, area, sensitivity]))

    async def set_music_mode(
        self, mode: int, sensitivity: int = 50, rgb: tuple[int, int, int] = (255, 255, 255)
    ) -> None:
        """Select a legacy BLE music code, not a Developer API effect ID.

        H6104 SubModeMusic: 33 05 01 code sensitivity. Codes 1/2 additionally
        require RGB. Legacy codes are Energic=0, Spectrum=1, Rolling=2,
        Rhythm=3 (softgrass/govee-api-ble; still needs H6104 field validation).
        https://github.com/Brady-Woods/govee-ble-local/blob/535104e8e107b35757e6f90d8bbb2cadf599985c/spec/docs/OPCODE_COVERAGE.md
        """
        if not self._legacy_uart:
            raise BleakError("Music mode is only implemented for the H6104 UART profile")
        if mode not in (0, 1, 2, 3) or not 0 <= sensitivity <= 100:
            raise ValueError("Unsupported H6104 music mode or sensitivity")
        payload = [0x01, mode, sensitivity]
        if mode in (1, 2):
            payload.extend(max(0, min(255, int(value))) for value in rgb)
        await self._write(_build_frame(LedPacketCmd.COLOR, payload))

    async def set_rgb(self, red: int, green: int, blue: int) -> None:
        """Set RGB color.

        Picks the segmented, legacy or single-zone encoding based on
        ``self._segmented`` and ``self._sku``, which are set when the device
        is enrolled.
        """
        r, g, b = (max(0, min(255, int(v))) for v in (red, green, blue))
        if self._sku == "H6604":
            # Reference h60a6 whole-device RGB: 14 pieces, mask ff 3f.
            frame = _build_rgb_segmented_frame(r, g, b, mask=(0xFF, 0x3F))
        elif self._segmented:
            frame = _build_rgb_segmented_frame(r, g, b)
        elif self._sku in BLE_LEGACY_COLOR_SKUS:
            frame = _build_rgb_legacy_frame(r, g, b)
        else:
            frame = _build_rgb_single_frame(r, g, b)
        await self._write(frame)
        self._state.rgb = (r, g, b)
        self._emit()

    async def update(self) -> GoveeBLEState:
        """Poll hook for the coordinator.

        Govee BLE lights do not reliably respond to state-request packets (the
        Beshelmek reference never polls for state), so this method currently
        returns the cached optimistic state without a GATT round-trip. The
        coordinator polling cycle exists to surface connection failures
        through ``UpdateFailed`` / entity availability rather than to refresh
        state.

        Present for API parity with the ``led-ble`` device-library shape so
        future state-polling work is a drop-in replacement.
        """
        return self._state

    async def stop(self) -> None:
        """Cleanly disconnect the ``BleakClient`` (idempotent)."""
        self._cancel_disconnect_timer()
        task, self._idle_disconnect_task = self._idle_disconnect_task, None
        if task is not None:
            # Let an idle disconnect that already started finish: cancelling it
            # mid-disconnect could leave the link half closed.
            await asyncio.wait([task])
            if not task.cancelled() and task.exception() is not None:
                _LOGGER.debug("Idle BLE disconnect for %s failed: %s", self.address, task.exception())
        async with self._lock:
            # A write that was in flight when stop() began re-armed the timer
            # in its finally; clear it so nothing outlives the unload.
            self._cancel_disconnect_timer()
            self._idle_disconnected = False
            await self._disconnect_client()
            self._report_callbacks.clear()
            self._hdmi_signal_callbacks.clear()
