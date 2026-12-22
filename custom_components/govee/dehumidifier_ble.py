"""Local Bluetooth LE status reads and power, setpoint and mode writes for the H7150.

The H7150 answers status queries on its Govee GATT service in plaintext (no
session handshake) with the very frames its AWS IoT push carries: ``aa 10 01``
temperature/humidity, ``aa 17 01`` bucket switch, ``aa 05 00/01/03`` work
mode, gear and Auto setpoint, ``aa 01`` power. Field-tested on firmware 1.00.15
through a BlueZ adapter, then run through an ESPHome Bluetooth proxy.

Reads. Every ``POLL_INTERVAL`` the unit is connected, queried and released
at once, so a Bluetooth proxy slot is held for a few seconds per minute and
the Govee app can still connect in between. The frames go through the same
decoders as the AWS IoT push, which keeps running unchanged as the fallback.

Writes. ``33 05 03 <flag> <setpoint x100, 3 bytes>`` selects Auto with that
setpoint and ``33 05 01 <level>`` selects the manual gear; the unit answers
``33 05 00``. A write counts as done only when the unit reads back the new
mode and value in the same connection; anything else returns False and the
command goes to the cloud as before. Field test: the cloud's setpoint
commands were accepted but never moved this unit's setpoint, while the local
write did. ``33 01 01``/``33 01 00`` switch the power (read back as byte 2 of
``aa 01``; tested with an empty bucket). Dryer is not tested locally and stays
on the cloud.

After ``FAILURES_BEFORE_PAUSE`` failed sessions in a row, Bluetooth is paused for
``BACKOFF_INITIAL`` seconds, doubling up to ``BACKOFF_MAX``. Power and gear go
straight to the cloud meanwhile; the Auto setpoint still tries Bluetooth, since
the cloud accepts that write without moving the unit. When commands overlap, the
later choice wins and an unwritten older one is dropped. Reads and pauses are
recorded as the device's ``ble`` transport health, so the connection mode and
per-transport connectivity sensors show Bluetooth while the unit answers.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.util import dt as dt_util

from .api.ble_packet import build_packet
from .ble_advertisement import ble_address_from_device_id, sku_from_ble_name
from .models import DeviceCommand, PowerCommand, WorkModeCommand

try:
    from bleak_retry_connector import (
        BleakClientWithServiceCache,
        establish_connection,
    )
    from homeassistant.components import bluetooth

    HAS_BLUETOOTH = True
except ImportError:  # pragma: no cover — HA installs without Bluetooth
    HAS_BLUETOOTH = False

if TYPE_CHECKING:
    from .coordinator import GoveeCoordinator

_LOGGER = logging.getLogger(__name__)

WRITE_UUID = "00010203-0405-0607-0809-0a0b0c0d2b11"
NOTIFY_UUID = "00010203-0405-0607-0809-0a0b0c0d2b10"

POLL_INTERVAL = timedelta(seconds=60)
REPLY_TIMEOUT = 2.0
SESSION_TIMEOUT = 30.0
# A command waits this long for a read in progress, then gets a shorter session,
# so a stuck read or connect delays the cloud fallback by seconds, not a minute.
COMMAND_LOCK_WAIT = 5.0
COMMAND_SESSION_TIMEOUT = 15.0
# The Auto setpoint has no working cloud fallback, so it outlasts a slow connect
# (up to ~20 s seen through a proxy at -80 dBm).
SETPOINT_SESSION_TIMEOUT = 25.0
DISCONNECT_TIMEOUT = 5.0
# Long enough for the slowest session ahead of it to end and let go of the link.
SETPOINT_LOCK_WAIT = SESSION_TIMEOUT + DISCONNECT_TIMEOUT + 1.0
# Two read intervals and a session: one missed read does not end "live".
LIVE_SECONDS = 2 * POLL_INTERVAL.total_seconds() + SESSION_TIMEOUT
CONNECT_ATTEMPTS = 2
# One missed session is retried at the next read; only a run of them is an outage.
FAILURES_BEFORE_PAUSE = 3
BACKOFF_INITIAL = 300.0
BACKOFF_MAX = 1800.0
# The unit advertises Bluetooth at its Wi-Fi MAC (the one in the cloud device
# ID) plus one (Wi-Fi ...:2A advertises as ...:2B). No other offset is tried:
# units with sequential MACs would answer for each other.
ADDRESS_OFFSET = 1
# Bleak errors name the device: its address (with :, - or _ as in BlueZ paths,
# or bare hex) and its advertised name, whose suffix is the end of the address.
_ADDRESS_RE = re.compile(r"(?i)(?<![0-9a-f])(?:(?:[0-9a-f]{2}[:_-]){5}[0-9a-f]{2}|[0-9a-f]{12})(?![0-9a-f])")
_NAME_SUFFIX_RE = re.compile(r"(?i)\b((?:ihoment|govee|gbk)_[a-z0-9]+)_[0-9a-f]{4}\b")


def redact(text: str) -> str:
    """``text`` without Bluetooth addresses or advertised-name suffixes."""
    return _NAME_SUFFIX_RE.sub(r"\1_<id>", _ADDRESS_RE.sub("<address>", text))


# Work modes, the same numbers on the unit (``aa 05 00`` byte 3) and in the
# cloud API: gearMode 1 (``aa 05 01`` = level), Auto 3 (``aa 05 03`` = setpoint).
WORK_MODE_GEAR = 1
WORK_MODE_AUTO = 3
# The cloud's gearMode options, Low and High. Low was written in the field test;
# High rests on the read-back, which sends an unconfirmed write to the cloud.
GEAR_LEVELS = (1, 3)
# Byte 3 of ``aa 05 03`` as the unit reported it before any write.
DEFAULT_TARGET_FLAG = 0x01

QUERY_POWER = build_packet([0xAA, 0x01])
QUERY_MODE = build_packet([0xAA, 0x05, 0x00])
QUERY_GEAR = build_packet([0xAA, 0x05, 0x01])
QUERY_TARGET = build_packet([0xAA, 0x05, 0x03])
QUERY_CLIMATE = build_packet([0xAA, 0x10, 0x01])
QUERY_TANK = build_packet([0xAA, 0x17])
# Mode and gear are read only to confirm a write; the poll reads what is applied.
POLL_QUERIES = (QUERY_POWER, QUERY_TARGET, QUERY_CLIMATE, QUERY_TANK)


def candidate_addresses(device_id: str) -> list[str]:
    """The Bluetooth address the unit advertises at (empty if it cannot have one)."""
    base = ble_address_from_device_id(device_id)
    if base is None:
        return []
    candidate = int(base.replace(":", ""), 16) + ADDRESS_OFFSET
    if candidate > 0xFFFFFFFFFFFF:
        return []
    raw = f"{candidate:012X}"
    return [":".join(raw[i : i + 2] for i in range(0, 12, 2))]


def reply_matches(query: bytes, reply: bytes) -> bool:
    """Whether ``reply`` answers ``query``.

    A status query ``aa <cmd> [sub]`` is answered with the same head (and, for
    the ``aa 05`` family, the same sub-command); a write ``33 <cmd> ...`` is
    acknowledged with ``33 <cmd>``.
    """
    if len(reply) != 20 or reply[0] != query[0] or reply[1] != query[1]:
        return False
    if query[0] == 0xAA and query[1] == 0x05:
        return reply[2] == query[2]
    return True


def target_frame(setpoint: int, flag: int | None) -> bytes:
    """``33 05 03``: switch to Auto with ``setpoint`` percent."""
    hundredths = int(setpoint) * 100
    return build_packet(
        [0x33, 0x05, 0x03, DEFAULT_TARGET_FLAG if flag is None else flag, *hundredths.to_bytes(3, "big")]
    )


def power_frame(on: bool) -> bytes:
    """``33 01``: power on or off."""
    return build_packet([0x33, 0x01, 0x01 if on else 0x00])


def decode_power(frames: list[bytes]) -> bool | None:
    """Power from an ``aa 01`` reply (byte 2: 1 on, 0 off)."""
    for raw in frames:
        if len(raw) >= 3 and raw[0] == 0xAA and raw[1] == 0x01 and raw[2] in (0x00, 0x01):
            return raw[2] == 0x01
    return None


def gear_frame(level: int) -> bytes:
    """``33 05 01``: switch to the manual gear ``level``."""
    return build_packet([0x33, 0x05, 0x01, int(level)])


def decode_mode(frames: list[bytes]) -> tuple[int | None, int | None, int | None]:
    """Work mode, gear level and Auto setpoint from ``aa 05`` replies."""
    mode = gear = target = None
    for raw in frames:
        if len(raw) < 4 or raw[0] != 0xAA or raw[1] != 0x05:
            continue
        if raw[2] == 0x00:
            mode = raw[3]
        elif raw[2] == 0x01:
            gear = raw[3]
        elif raw[2] == 0x03 and len(raw) >= 7:
            target = round(int.from_bytes(raw[4:7], "big") / 100)
    return mode, gear, target


def _command_kind(command: DeviceCommand) -> str | None:
    """What a command chooses, for "the later choice wins"; None if it is not tracked."""
    if isinstance(command, PowerCommand):
        return "power"
    return "mode" if isinstance(command, WorkModeCommand) else None


class _Superseded(Exception):
    """A newer command replaced this one before it was written."""


class DehumidifierBleManager:
    """Coordinator-owned local Bluetooth path for ``supports_ble_local`` devices."""

    def __init__(self, coordinator: GoveeCoordinator) -> None:
        self._coord = coordinator
        self._locks: dict[str, asyncio.Lock] = {}
        self._addresses: dict[str, str] = {}
        self._failures: dict[str, int] = {}
        self._backoff_until: dict[str, float] = {}
        self._last_read: dict[str, datetime] = {}
        self._last_error: dict[str, str] = {}
        self._last_write: dict[str, str] = {}
        self._carried: dict[str, DeviceCommand] = {}
        self._command_gen: dict[str, int] = {}
        # The newest command per device and kind: "mode" (mode and target) or "power".
        self._latest: dict[tuple[str, str], DeviceCommand] = {}
        self._poll_task: asyncio.Task[None] | None = None
        self._unsub: Callable[[], None] | None = None

    # ------------------------------------------------------------------ #
    # Lifecycle
    # ------------------------------------------------------------------ #

    def device_ids(self) -> list[str]:
        """Devices this manager serves."""
        return [
            device_id
            for device_id, device in self._coord._devices.items()
            if device.supports_ble_local and not device.is_group
        ]

    @callback
    def async_start(self) -> Callable[[], None]:
        """Start the read timer; returns the stop callable for ``async_on_unload``."""
        if not HAS_BLUETOOTH or not self.device_ids():
            return lambda: None
        self._unsub = async_track_time_interval(self._coord.hass, self._async_tick, POLL_INTERVAL)
        return self.async_shutdown

    @callback
    def async_shutdown(self) -> None:
        """Stop the timer and any read in flight."""
        if self._unsub is not None:
            self._unsub()
            self._unsub = None
        if self._poll_task is not None and not self._poll_task.done():
            self._poll_task.cancel()
        self._poll_task = None

    @callback
    def _async_tick(self, _now: Any = None) -> None:
        if self._poll_task is not None and not self._poll_task.done():
            return
        self._poll_task = self._coord._config_entry.async_create_background_task(
            self._coord.hass, self.async_poll_all(), name="govee_dehumidifier_ble_poll"
        )

    async def async_poll_all(self) -> None:
        """Read every served device once.

        One unit after another on purpose, not ``asyncio.gather``: each read
        takes a proxy connection slot, and the slots are shared with every
        other Bluetooth device.
        """
        for device_id in self.device_ids():
            await self.async_poll(device_id)

    # ------------------------------------------------------------------ #
    # State
    # ------------------------------------------------------------------ #

    def carried(self, device_id: str, command: DeviceCommand) -> bool:
        """Whether ``command`` was the device's last command and was confirmed over Bluetooth."""
        return self._carried.get(device_id) == command

    def last_read(self, device_id: str) -> datetime | None:
        """When the unit last answered a local read."""
        return self._last_read.get(device_id)

    def heard(self, device_id: str) -> bool:
        """Whether the unit was ever found or read over Bluetooth this run."""
        return device_id in self._addresses or device_id in self._last_read

    def is_live(self, device_id: str) -> bool:
        """Whether the unit answered recently and is not backed off.

        Feeds the coordinator's BLE transport health, so the connection mode
        and per-transport connectivity sensors show Bluetooth while it delivers.
        """
        last = self._last_read.get(device_id)
        if last is None or self._backed_off(device_id):
            return False
        return (dt_util.utcnow() - last).total_seconds() <= LIVE_SECONDS

    def is_current(self, device_id: str) -> bool:
        """Whether the latest session succeeded, so its values beat a cloud poll's."""
        return self.is_live(device_id) and not self._failures.get(device_id)

    def superseded(self, device_id: str, command: DeviceCommand) -> bool:
        """Whether a later command of its kind (or, for a mode, a power-off) replaced this one.

        A slow Bluetooth session must not write, or hand to the cloud, a choice
        the user has since changed. Repeating the same choice replaces nothing.
        """
        kind = _command_kind(command)
        latest = self._latest.get((device_id, kind)) if kind is not None else None
        return latest is not None and latest != command

    def diagnostics(self, device_id: str) -> dict[str, Any]:
        """Local Bluetooth state for the diagnostics download (no address)."""
        last = self._last_read.get(device_id)
        return {
            "address_found": device_id in self._addresses,
            "last_read": last.isoformat() if last else None,
            "consecutive_failures": self._failures.get(device_id, 0),
            "backoff_remaining_s": max(0, round(self._backoff_until.get(device_id, 0) - time.monotonic())),
            "last_error": self._last_error.get(device_id),
            "last_write": self._last_write.get(device_id),
        }

    def _lock(self, device_id: str) -> asyncio.Lock:
        return self._locks.setdefault(device_id, asyncio.Lock())

    def _backed_off(self, device_id: str) -> bool:
        return time.monotonic() < self._backoff_until.get(device_id, 0)

    def _note_failure(self, device_id: str, err: BaseException | str, *, paused: bool = False) -> None:
        """Count a failed session; pause Bluetooth once several fail in a row."""
        # Bleak's messages name the device's address; diagnostics carry none.
        reason = err if isinstance(err, str) else redact(f"{type(err).__name__}: {err}")
        self._last_error[device_id] = reason
        if paused or self._backed_off(device_id):
            # A setpoint tried during a pause must not lengthen it.
            _LOGGER.debug("Dehumidifier BLE failed for %s (%s); already paused", device_id, reason)
            return
        failures = self._failures.get(device_id, 0) + 1
        self._failures[device_id] = failures
        if failures < FAILURES_BEFORE_PAUSE:
            # Transport health ages out by itself if no read follows.
            _LOGGER.debug("Dehumidifier BLE failed for %s (%s); retrying at the next read", device_id, reason)
            return
        delay = min(BACKOFF_INITIAL * 2 ** min(failures - FAILURES_BEFORE_PAUSE, 8), BACKOFF_MAX)
        self._backoff_until[device_id] = time.monotonic() + delay
        self._coord._record_transport_failure(device_id, "ble", reason)
        _LOGGER.debug("Dehumidifier BLE failed for %s (%s); off for %.0f s", device_id, reason, delay)

    def _note_success(self, device_id: str, replies: list[bytes]) -> None:
        self._failures.pop(device_id, None)
        self._backoff_until.pop(device_id, None)
        # Only a status frame is a reading; a bare write acknowledgement is not.
        if any(reply[0] == 0xAA for reply in replies):
            self._last_read[device_id] = dt_util.utcnow()
            self._coord._record_transport_success(device_id, "ble")

    def _resolve_address(self, device_id: str) -> str | None:
        """The address a connectable scanner currently sees this unit at.

        Only an advert whose name carries this device's SKU is accepted, at
        one of the addresses next to its Wi-Fi MAC (``candidate_addresses``).
        """
        if not HAS_BLUETOOTH:
            return None
        device = self._coord._devices.get(device_id)
        if device is None:
            return None
        hass: HomeAssistant = self._coord.hass
        known = self._addresses.get(device_id)
        candidates = [known] if known else candidate_addresses(device_id)
        for address in candidates:
            try:
                info = bluetooth.async_last_service_info(hass, address, connectable=True)
                if info is None or sku_from_ble_name(info.name) != device.sku.upper():
                    continue
                if not bluetooth.async_address_present(hass, address, connectable=True):
                    continue
            except Exception:  # noqa: BLE001 — Bluetooth is an after-dependency and may not be set up
                return None
            self._addresses[device_id] = address
            return address
        return None

    # ------------------------------------------------------------------ #
    # GATT session
    # ------------------------------------------------------------------ #

    async def _async_session(
        self, address: str, frames: list[bytes], superseded: Callable[[], bool] = lambda: False
    ) -> list[bytes]:
        """Connect, send ``frames`` one at a time, collect the replies, disconnect.

        Returns the replies in order; a frame the unit did not answer within
        ``REPLY_TIMEOUT`` adds nothing. Raises ``_Superseded`` instead of
        writing when ``superseded()`` is true once connected.
        """
        hass: HomeAssistant = self._coord.hass
        ble_device = bluetooth.async_ble_device_from_address(hass, address, connectable=True)
        if ble_device is None:
            raise ConnectionError("no connectable scanner sees the unit")

        def _fresh_device() -> Any:
            return bluetooth.async_ble_device_from_address(hass, address, connectable=True) or ble_device

        client = await establish_connection(
            BleakClientWithServiceCache,
            ble_device,
            ble_device.name or address,
            max_attempts=CONNECT_ATTEMPTS,
            ble_device_callback=_fresh_device,
            use_services_cache=True,
        )
        replies: asyncio.Queue[bytes] = asyncio.Queue()
        try:
            await client.start_notify(NOTIFY_UUID, lambda _sender, data: replies.put_nowait(bytes(data)))
            answers: list[bytes] = []
            if superseded():
                raise _Superseded
            for frame in frames:
                while not replies.empty():
                    replies.get_nowait()
                await client.write_gatt_char(WRITE_UUID, frame, response=False)
                deadline = time.monotonic() + REPLY_TIMEOUT
                while (remaining := deadline - time.monotonic()) > 0:
                    try:
                        reply = await asyncio.wait_for(replies.get(), remaining)
                    except TimeoutError:
                        break
                    if reply_matches(frame, reply):
                        answers.append(reply)
                        break
            return answers
        finally:
            with contextlib.suppress(Exception):
                async with asyncio.timeout(DISCONNECT_TIMEOUT):
                    await client.disconnect()

    async def _async_run(
        self,
        device_id: str,
        frames: list[bytes],
        *,
        lock_wait: float | None = None,
        session_timeout: float = SESSION_TIMEOUT,
        during_pause: bool = False,
        superseded: Callable[[], bool] = lambda: False,
    ) -> list[bytes] | None:
        """One session under the device lock; None when Bluetooth is unusable.

        With ``lock_wait`` a session already running (the minute read) is
        waited for that long at most; a busy link then counts as unusable
        without a failure, so the caller goes to the cloud. ``during_pause``
        tries even while Bluetooth is paused after repeated failures.
        """
        if self._backed_off(device_id) and not during_pause:
            return None
        address = self._resolve_address(device_id)
        if address is None:
            return None
        lock = self._lock(device_id)
        try:
            async with asyncio.timeout(lock_wait):
                await lock.acquire()
        except TimeoutError:
            _LOGGER.debug("Dehumidifier BLE busy for %s; not waiting", device_id)
            return None
        # The session this one waited for may have failed and started a pause.
        paused = self._backed_off(device_id)
        try:
            if (paused and not during_pause) or superseded():
                return None
            async with asyncio.timeout(session_timeout):
                replies = await self._async_session(address, frames, superseded)
        except _Superseded:
            _LOGGER.debug("Dehumidifier BLE write for %s dropped; a newer command replaced it", device_id)
            return None
        except Exception as err:  # noqa: BLE001 — any failure falls back to the cloud
            self._note_failure(device_id, err, paused=paused)
            return None
        finally:
            lock.release()
        if not replies:
            self._note_failure(device_id, "no reply", paused=paused)
            return None
        self._note_success(device_id, replies)
        return replies

    # ------------------------------------------------------------------ #
    # Reads and writes
    # ------------------------------------------------------------------ #

    async def async_poll(self, device_id: str) -> bool:
        """Read the unit once and apply what it reported. True if it answered.

        A read that overlapped a command (which may have gone to the cloud while
        this read held the link) is dropped: it can predate the change. A read
        never queues behind a command, where it would hold up the next one.
        """
        if self._lock(device_id).locked():
            return False
        generation = self._command_gen.get(device_id, 0)
        replies = await self._async_run(device_id, list(POLL_QUERIES))
        if replies is None:
            return False
        if self._command_gen.get(device_id, 0) != generation:
            _LOGGER.debug("Dehumidifier BLE read for %s overlapped a command; dropped", device_id)
            return True
        self._coord.apply_local_frames(device_id, replies, read=True)
        return True

    def _command_plan(
        self, device_id: str, command: DeviceCommand
    ) -> tuple[bytes, tuple[bytes, ...], Callable[[list[bytes]], str]] | None:
        """The write for ``command`` and a read-back check, if it goes local.

        The check returns what the unit reported, ending in ``ok`` when it
        matches the command.
        """
        if isinstance(command, PowerCommand):
            want_power = command.power_on

            def _power(replies: list[bytes]) -> str:
                power = decode_power(replies)
                return f"power={power} {'ok' if power is want_power else 'not confirmed'}"

            return power_frame(want_power), (QUERY_POWER,), _power
        if not isinstance(command, WorkModeCommand):
            return None
        want_mode, want_value = command.work_mode, command.mode_value
        if want_mode == WORK_MODE_AUTO and 1 <= want_value <= 100:
            state = self._coord._states.get(device_id)
            frame = target_frame(want_value, state.frame_target_flag if state is not None else None)
            readback = (QUERY_MODE, QUERY_TARGET)
        elif want_mode == WORK_MODE_GEAR and want_value in GEAR_LEVELS:
            frame = gear_frame(want_value)
            readback = (QUERY_MODE, QUERY_GEAR)
        else:
            return None

        def _mode(replies: list[bytes]) -> str:
            mode, gear, target = decode_mode(replies)
            value = target if want_mode == WORK_MODE_AUTO else gear
            return f"mode={mode} value={value} {'ok' if (mode, value) == (want_mode, want_value) else 'not confirmed'}"

        return frame, readback, _mode

    async def async_try_command(self, device_id: str, command: DeviceCommand) -> bool:
        """Send ``command`` locally and confirm it by reading back. False = use the cloud.

        The carried marker is set or cleared only once the outcome is known, so a
        command started meanwhile cannot clear another's marker before its caller
        reads it.
        """
        if (kind := _command_kind(command)) is not None:
            self._latest[device_id, kind] = command
        if isinstance(command, PowerCommand) and not command.power_on:
            # Not known whether a target written after "off" would start the unit.
            self._latest[device_id, "mode"] = command
        self._command_gen[device_id] = self._command_gen.get(device_id, 0) + 1
        confirmed = await self._async_try_command(device_id, command)
        if confirmed:
            self._carried[device_id] = command
        else:
            self._carried.pop(device_id, None)
        return confirmed

    async def _async_try_command(self, device_id: str, command: DeviceCommand) -> bool:
        device = self._coord._devices.get(device_id)
        if device is None or not device.supports_ble_local:
            return False
        planned = self._command_plan(device_id, command)
        if planned is None:
            return False
        frame, readback, check = planned
        # Auto always carries a setpoint, which the cloud accepts but never moves
        # on the unit, so it waits for the link and tries even during a pause.
        # Whether the value is new cannot be told: the last one read may be old.
        is_setpoint = isinstance(command, WorkModeCommand) and command.work_mode == WORK_MODE_AUTO
        replies = await self._async_run(
            device_id,
            [frame, *readback],
            lock_wait=SETPOINT_LOCK_WAIT if is_setpoint else COMMAND_LOCK_WAIT,
            session_timeout=SETPOINT_SESSION_TIMEOUT if is_setpoint else COMMAND_SESSION_TIMEOUT,
            during_pause=is_setpoint,
            superseded=lambda: self.superseded(device_id, command),
        )
        if replies is None:
            return False
        acked = any(reply[0] == 0x33 for reply in replies)
        result = check(replies)
        confirmed = acked and result.endswith(" ok")
        self._last_write[device_id] = f"{frame[:7].hex()} ack={acked} {result if acked else 'not confirmed'}"
        if not self.superseded(device_id, command):
            # Else the read-back can predate what the later choice already set.
            self._coord.apply_local_frames(device_id, [reply for reply in replies if reply[0] == 0xAA])
        if not confirmed:
            _LOGGER.debug("Dehumidifier BLE write not confirmed for %s: %s", device_id, self._last_write[device_id])
            return False
        _LOGGER.debug("Dehumidifier BLE write confirmed for %s: %s", device_id, self._last_write[device_id])
        return True
