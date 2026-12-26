"""H7150 dehumidifier: local Bluetooth LE reads and writes (dehumidifier_ble.py).

Every frame below is verbatim from a field test on 2026-12-21 (H7150, firmware
1.00.15, BlueZ adapter, plaintext GATT, no handshake):

* The status replies are the same frames the unit's AWS IoT push carries.
* ``33 05 03 00 00 15 e0`` was acknowledged with ``33 05 00`` and read back as
  56.00 %; ``33 05 01 01`` selected manual Low; ``33 05 03 01 00 15 7c``
  restored Auto at 55 %.
* The cloud's setpoint commands were accepted but never moved the unit's
  setpoint (still ``15 7c``, only byte 3 flipped to ``0x00``).
"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timedelta, timezone
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import custom_components.govee.dehumidifier_ble as dble
from custom_components.govee.api.exceptions import GoveeApiError
from custom_components.govee.ble_advertisement import BleAdvertisementHandler
from custom_components.govee.coordinator import GoveeCoordinator
from custom_components.govee.dehumidifier_ble import (
    FAILURES_BEFORE_PAUSE,
    POLL_QUERIES,
    QUERY_GEAR,
    QUERY_MODE,
    QUERY_POWER,
    QUERY_TARGET,
    decode_mode,
    gear_frame,
    reply_matches,
    target_frame,
)
from custom_components.govee.models import (
    GoveeCapability,
    GoveeDevice,
    GoveeDeviceState,
    PowerCommand,
    RangeCommand,
    WorkModeCommand,
)
from custom_components.govee.models.device import (
    CAPABILITY_EVENT,
    CAPABILITY_ON_OFF,
    DEVICE_TYPE_DEHUMIDIFIER,
    INSTANCE_POWER,
)
from custom_components.govee.sensor import _PRIORITY_ORDER, _is_delivering
from custom_components.govee.transport_health import TransportHealthTracker
from homeassistant.util import dt as dt_util

from tests.test_cov_coordinator_control import _add
from tests.test_cov_coordinator_control import _coordinator as _real_coordinator
from tests.test_humidifier import h7150_capabilities, h7152_capabilities, h7152_device  # noqa: F401 — fixtures

H7150_ID = "0A:E8:12:34:56:78:9A:BC"  # Wi-Fi MAC 12:34:56:78:9A:BC (example)
H7150_BLE = "12:34:56:78:9A:BD"  # advertised Bluetooth address (+1)
H7152_ID = "AA:BB:CC:DD:EE:FF:71:52"

TX_TARGET_56 = bytes.fromhex("330503000015e0000000000000000000000000c0")
TX_TARGET_55_ORIGINAL = bytes.fromhex("3305030100157c0000000000000000000000005d")
TX_GEAR_LOW = bytes.fromhex("3305010100000000000000000000000000000036")
ACK = bytes.fromhex("3305000000000000000000000000000000000036")

RX_MODE_AUTO = bytes.fromhex("aa050003000000000000000000000000000000ac")
RX_MODE_AUTO_AFTER_BLE = bytes.fromhex("aa050003ff000000000000000000000000000053")
RX_MODE_GEAR_LOW = bytes.fromhex("aa050001010000000000000000000000000000af")
RX_GEAR_HIGH = bytes.fromhex("aa050103000000000000000000000000000000ad")
RX_GEAR_LOW = bytes.fromhex("aa050101000000000000000000000000000000af")
RX_TARGET_55 = bytes.fromhex("aa05030100157c000000000000000000000000c4")
RX_TARGET_55_AFTER_CLOUD = bytes.fromhex("aa05030000157c000000000000000000000000c5")
RX_TARGET_56 = bytes.fromhex("aa0503000015e000000000000000000000000059")
RX_CLIMATE = bytes.fromhex("aa100103d735000000000000000000000000005a")  # 25.1 degC, 70.1 %
RX_TANK_FULL = bytes.fromhex("aa170100000100000000000000000000000000bd")
# Power test (bucket emptied): off, then on again.
TX_POWER_OFF = bytes.fromhex("3301000000000000000000000000000000000032")
TX_POWER_ON = bytes.fromhex("3301010000000000000000000000000000000033")
ACK_POWER = bytes.fromhex("3301000000000000000000000000000000000032")
RX_POWER_OFF = bytes.fromhex("aa0100010388d8000000000000000000000000f9")
RX_POWER_ON = bytes.fromhex("aa010101038cc7000000000000000000000000e3")

POLL_REPLIES = [RX_POWER_ON, RX_TARGET_55, RX_CLIMATE, RX_TANK_FULL]


def _dehumidifier(device_id: str = H7150_ID, sku: str = "H7150") -> GoveeDevice:
    return GoveeDevice(
        device_id=device_id,
        sku=sku,
        name=f"Dehumidifier {sku}",
        device_type=DEVICE_TYPE_DEHUMIDIFIER,
        capabilities=(
            GoveeCapability(type=CAPABILITY_ON_OFF, instance=INSTANCE_POWER),
            GoveeCapability(type=CAPABILITY_EVENT, instance="waterFullEvent"),
        ),
    )


def _coordinator(*devices: GoveeDevice) -> GoveeCoordinator:
    coordinator = GoveeCoordinator.__new__(GoveeCoordinator)
    devices = devices or (_dehumidifier(),)
    coordinator._devices = {d.device_id: d for d in devices}
    coordinator._states = {d.device_id: GoveeDeviceState.create_empty(d.device_id) for d in devices}
    coordinator._transport = TransportHealthTracker()
    coordinator.async_set_updated_data = MagicMock()
    coordinator.async_update_listeners = MagicMock()
    coordinator._config_entry = MagicMock(options={})
    coordinator._bff_thermometer_ids = set()
    coordinator._display_fahrenheit = {}
    coordinator._water_full_changed_at = {}
    coordinator._tank_frames_seen = set()
    coordinator._tank_stamp_provisional = set()
    coordinator._ble_only_ids = set()
    coordinator.hass = MagicMock()
    return coordinator


class FakeClient:
    """A GATT client that answers each write from a script of replies."""

    def __init__(self, script: dict[bytes, list[bytes]]) -> None:
        self.script = script
        self.written: list[bytes] = []
        self.disconnected = False
        self._notify: Any = None

    async def start_notify(self, uuid: str, callback: Any) -> None:
        assert uuid == dble.NOTIFY_UUID
        self._notify = callback

    async def write_gatt_char(self, uuid: str, data: bytes, response: bool) -> None:
        assert uuid == dble.WRITE_UUID and response is False
        self.written.append(bytes(data))
        for reply in self.script.get(bytes(data), []):
            self._notify(None, bytearray(reply))

    async def disconnect(self) -> None:
        self.disconnected = True


def _named(name: str | None, **attrs: Any) -> MagicMock:
    mock = MagicMock(**attrs)
    mock.name = name  # ``name`` is MagicMock's own argument
    return mock


def _bluetooth(name: str | None = "ihoment_H7150_9ABD", seen: set[str] | None = None) -> MagicMock:
    """A stand-in for HA's bluetooth module that sees the unit at ``seen``."""
    seen = {H7150_BLE} if seen is None else seen
    bt = MagicMock()
    bt.async_last_service_info.side_effect = lambda _h, address, connectable: (
        _named(name) if address in seen else None
    )
    bt.async_address_present.side_effect = lambda _h, address, connectable: address in seen
    bt.async_ble_device_from_address.side_effect = lambda _h, address, connectable: (
        _named(name, address=address) if address in seen else None
    )
    return bt


def _poll_script() -> dict[bytes, list[bytes]]:
    return dict(zip(POLL_QUERIES, ([r] for r in POLL_REPLIES)))


def _patched(client: FakeClient | Exception, bt: MagicMock | None = None):
    connect = AsyncMock(side_effect=client) if isinstance(client, Exception) else AsyncMock(return_value=client)
    return (
        patch.object(dble, "bluetooth", bt or _bluetooth(), create=True),
        patch.object(dble, "establish_connection", connect, create=True),
        patch.object(dble, "BleakClientWithServiceCache", MagicMock(), create=True),
        patch.object(dble, "HAS_BLUETOOTH", True),
    )


class _Patches:
    def __init__(self, client: FakeClient | Exception, bt: MagicMock | None = None) -> None:
        self._patches = _patched(client, bt)

    def __enter__(self) -> None:
        for p in self._patches:
            p.__enter__()

    def __exit__(self, *exc: object) -> None:
        for p in reversed(self._patches):
            p.__exit__(*exc)


# --------------------------------------------------------------------------- #
# Frames and helpers
# --------------------------------------------------------------------------- #


class TestFrames:
    def test_target_frame_matches_capture(self):
        assert target_frame(56, 0x00) == TX_TARGET_56
        assert target_frame(55, 0x01) == TX_TARGET_55_ORIGINAL

    def test_target_frame_defaults_to_the_units_own_flag(self):
        assert target_frame(55, None) == TX_TARGET_55_ORIGINAL

    def test_gear_frame_matches_capture(self):
        assert gear_frame(1) == TX_GEAR_LOW

    def test_queries_are_status_reads_only(self):
        assert all(query[0] == 0xAA for query in (*POLL_QUERIES, QUERY_MODE, QUERY_GEAR, QUERY_TARGET))

    def test_reply_matching(self):
        assert reply_matches(QUERY_TARGET, RX_TARGET_55)
        assert not reply_matches(QUERY_TARGET, RX_MODE_AUTO)  # aa 05 00 does not answer aa 05 03
        assert reply_matches(TX_TARGET_56, ACK)
        assert not reply_matches(QUERY_TARGET, ACK)
        assert not reply_matches(dble.QUERY_TANK, RX_TANK_FULL[:10])  # short frame
        assert reply_matches(dble.QUERY_TANK, RX_TANK_FULL)

    def test_decode_mode(self):
        assert decode_mode([RX_MODE_AUTO, RX_GEAR_HIGH, RX_TARGET_56]) == (3, 3, 56)
        assert decode_mode([ACK, RX_MODE_GEAR_LOW, RX_GEAR_LOW]) == (1, 1, None)
        assert decode_mode([bytes.fromhex("aa05")]) == (None, None, None)

    def test_the_address_is_the_wifi_mac_plus_one_once(self):
        manager = _coordinator().dehumidifier_ble
        with _Patches(FakeClient({})):
            assert manager._resolve_address(H7150_ID) == H7150_BLE

    def test_an_id_without_a_mac_has_no_address(self):
        manager = _coordinator(_dehumidifier("12345")).dehumidifier_ble
        with _Patches(FakeClient({})):
            assert manager._resolve_address("12345") is None

    def test_its_advert_is_not_reported_as_an_unsupported_light(self, caplog):
        """The unit has its own Bluetooth path, so "staying cloud-only" would be wrong."""
        coordinator = _coordinator()
        coordinator._ble_devices = {}
        coordinator._ble_ignored_skus_logged = set()
        with caplog.at_level("DEBUG"):
            BleAdvertisementHandler(coordinator).handle_advertisement(_named("ihoment_H7150_9ABD", address=H7150_BLE))
        assert coordinator._ble_devices == {}
        assert coordinator._ble_ignored_skus_logged == set()
        assert "cloud-only" not in caplog.text and "expects" not in caplog.text


# --------------------------------------------------------------------------- #
# Setpoint decoder (both transports)
# --------------------------------------------------------------------------- #


class TestTargetHumidityFromFrames:
    @pytest.mark.parametrize(
        ("frame", "target", "flag"),
        [(RX_TARGET_55, 55, 0x01), (RX_TARGET_55_AFTER_CLOUD, 55, 0x00), (RX_TARGET_56, 56, 0x00)],
    )
    def test_decodes_captured_frames(self, frame, target, flag):
        state = GoveeDeviceState.create_empty(H7150_ID)
        assert state.update_target_humidity_from_frames([RX_MODE_AUTO, frame]) is True
        assert state.frame_target_humidity == target
        assert state.frame_target_flag == flag

    @pytest.mark.parametrize("value", ["000000", "002711"])  # 0.00 % and 100.01 %
    def test_out_of_range_is_skipped(self, value):
        state = GoveeDeviceState.create_empty(H7150_ID)
        frame = bytes.fromhex(f"aa050301{value}") + bytes(13)
        assert state.update_target_humidity_from_frames([frame]) is False
        assert state.frame_target_humidity is None

    def test_no_frame(self):
        state = GoveeDeviceState.create_empty(H7150_ID)
        assert state.update_target_humidity_from_frames([RX_MODE_AUTO, RX_CLIMATE]) is False

    def test_mqtt_push_carries_the_setpoint_for_the_h7150_only(self):
        coordinator = _coordinator(_dehumidifier(), _dehumidifier(H7152_ID, "H7152"))
        push = {"onOff": 1, "_op_frames": [RX_TARGET_55.hex(), RX_CLIMATE.hex()]}
        coordinator._on_mqtt_state_update(H7150_ID, push)
        coordinator._on_mqtt_state_update(H7152_ID, push)
        assert coordinator._states[H7150_ID].frame_target_humidity == 55
        assert coordinator._states[H7152_ID].frame_target_humidity is None

    def test_supports_ble_local_is_h7150_only(self):
        assert _dehumidifier().supports_ble_local is True
        assert _dehumidifier(H7152_ID, "H7152").supports_ble_local is False


class TestSetpointSurvivesDeveloperPoll:
    @pytest.mark.asyncio
    async def test_frame_setpoint_survives_a_poll(self):
        import custom_components.govee.coordinator as coord_mod

        config_entry = MagicMock()
        config_entry.entry_id = "test_entry"
        coord = coord_mod.GoveeCoordinator(
            hass=MagicMock(), config_entry=config_entry, api_client=MagicMock(), iot_credentials=None, poll_interval=60
        )
        coord._devices[H7150_ID] = _dehumidifier()
        existing = GoveeDeviceState.create_empty(H7150_ID)
        existing.frame_target_humidity = 55
        existing.frame_target_flag = 1
        coord._states[H7150_ID] = existing
        coord._api_client.get_device_state = AsyncMock(return_value=GoveeDeviceState.create_empty(H7150_ID))

        result = await coord._fetch_device_state(H7150_ID, coord._devices[H7150_ID])

        assert result.frame_target_humidity == 55
        assert result.frame_target_flag == 1


# --------------------------------------------------------------------------- #
# Local reads
# --------------------------------------------------------------------------- #


class TestPoll:
    @pytest.mark.asyncio
    async def test_poll_reads_and_applies_like_a_push(self):
        coordinator = _coordinator()
        client = FakeClient(_poll_script())
        with _Patches(client):
            assert await coordinator.dehumidifier_ble.async_poll(H7150_ID) is True

        assert client.written == list(POLL_QUERIES)
        assert client.disconnected is True  # the proxy slot is released at once
        state = coordinator._states[H7150_ID]
        assert state.power_state is True
        assert state.sensor_humidity == 70.1
        assert state.water_full is True
        assert state.frame_target_humidity == 55
        coordinator.async_set_updated_data.assert_called_once()
        assert coordinator.dehumidifier_ble.last_read(H7150_ID) is not None
        diag = coordinator.dehumidifier_ble.diagnostics(H7150_ID)
        assert diag["address_found"] is True and diag["consecutive_failures"] == 0
        assert H7150_BLE not in str(diag)

    @pytest.mark.asyncio
    async def test_unchanged_read_does_not_notify(self):
        coordinator = _coordinator()
        with _Patches(FakeClient(_poll_script())):
            await coordinator.dehumidifier_ble.async_poll(H7150_ID)
            coordinator.async_set_updated_data.reset_mock()
            await coordinator.dehumidifier_ble.async_poll(H7150_ID)
        coordinator.async_set_updated_data.assert_not_called()
        # Only the Bluetooth timestamp and health moved: entities refresh, the poll is not rescheduled.
        coordinator.async_update_listeners.assert_called_once()

    @pytest.mark.asyncio
    async def test_not_in_range_does_not_connect(self):
        coordinator = _coordinator()
        client = FakeClient(_poll_script())
        with _Patches(client, _bluetooth(seen=set())):
            assert await coordinator.dehumidifier_ble.async_poll(H7150_ID) is False
        assert client.written == []

    @pytest.mark.asyncio
    async def test_another_skus_advert_at_the_address_is_ignored(self):
        coordinator = _coordinator()
        client = FakeClient(_poll_script())
        with _Patches(client, _bluetooth(name="ihoment_H7151_9ABD")):
            assert await coordinator.dehumidifier_ble.async_poll(H7150_ID) is False
        assert client.written == []

    @pytest.mark.asyncio
    async def test_advert_cached_but_gone(self):
        coordinator = _coordinator()
        bt = _bluetooth()
        bt.async_address_present.side_effect = None
        bt.async_address_present.return_value = False
        with _Patches(FakeClient(_poll_script()), bt):
            assert await coordinator.dehumidifier_ble.async_poll(H7150_ID) is False

    @pytest.mark.asyncio
    async def test_scanner_lost_the_device_between_lookup_and_connect(self):
        coordinator = _coordinator()
        bt = _bluetooth()
        bt.async_ble_device_from_address.side_effect = None
        bt.async_ble_device_from_address.return_value = None
        with _Patches(FakeClient(_poll_script()), bt):
            assert await coordinator.dehumidifier_ble.async_poll(H7150_ID) is False
        assert "no connectable scanner" in coordinator.dehumidifier_ble.diagnostics(H7150_ID)["last_error"]

    @pytest.mark.asyncio
    async def test_only_repeated_failures_pause_then_double(self):
        coordinator = _coordinator()
        manager = coordinator.dehumidifier_ble
        with _Patches(TimeoutError("connect")), patch.object(dble.time, "monotonic", return_value=1000.0):
            for _ in range(FAILURES_BEFORE_PAUSE - 1):
                assert await manager.async_poll(H7150_ID) is False
                assert manager._backed_off(H7150_ID) is False  # retried at the next read
            assert await manager.async_poll(H7150_ID) is False
            assert manager._backoff_until[H7150_ID] == pytest.approx(1000.0 + 300)
            # Inside the pause nothing is attempted.
            assert await manager.async_poll(H7150_ID) is False
            assert manager._failures[H7150_ID] == FAILURES_BEFORE_PAUSE
        with _Patches(TimeoutError("connect")), patch.object(dble.time, "monotonic", return_value=1301.0):
            assert await manager.async_poll(H7150_ID) is False
            assert manager._backoff_until[H7150_ID] == pytest.approx(1301.0 + 600)
        assert "TimeoutError" in manager.diagnostics(H7150_ID)["last_error"]

    @pytest.mark.asyncio
    async def test_success_clears_the_back_off(self):
        coordinator = _coordinator()
        manager = coordinator.dehumidifier_ble
        manager._failures[H7150_ID] = 3
        with _Patches(FakeClient(_poll_script())):
            assert await manager.async_poll(H7150_ID) is True
        assert manager.diagnostics(H7150_ID)["consecutive_failures"] == 0

    @pytest.mark.asyncio
    async def test_silent_unit_counts_as_a_failure(self):
        coordinator = _coordinator()
        client = FakeClient({})
        with _Patches(client), patch.object(dble, "REPLY_TIMEOUT", 0.01):
            assert await coordinator.dehumidifier_ble.async_poll(H7150_ID) is False
        assert client.disconnected is True
        assert coordinator.dehumidifier_ble.diagnostics(H7150_ID)["last_error"] == "no reply"

    @pytest.mark.asyncio
    async def test_unrelated_notifications_are_skipped(self):
        coordinator = _coordinator()
        script = _poll_script()
        script[QUERY_TARGET] = [RX_CLIMATE, RX_TARGET_55]  # a stray frame first
        client = FakeClient(script)
        with _Patches(client):
            assert await coordinator.dehumidifier_ble.async_poll(H7150_ID) is True
        assert coordinator._states[H7150_ID].frame_target_humidity == 55

    @pytest.mark.asyncio
    async def test_retry_picks_up_a_fresh_device_and_stale_replies_are_dropped(self):
        coordinator = _coordinator()
        bt = _bluetooth()
        script = _poll_script()
        # A late duplicate after the first answer must not answer the next query.
        script[QUERY_POWER] = [RX_POWER_ON, RX_TARGET_56]
        client = FakeClient(script)
        with _Patches(client, bt):
            assert await coordinator.dehumidifier_ble.async_poll(H7150_ID) is True
            callback = dble.establish_connection.call_args.kwargs["ble_device_callback"]
            assert callback().address == H7150_BLE
            bt.async_ble_device_from_address.side_effect = None
            bt.async_ble_device_from_address.return_value = None
            assert callback().address == H7150_BLE  # falls back to the first device
        assert coordinator._states[H7150_ID].frame_target_humidity == 55

    @pytest.mark.asyncio
    async def test_poll_all_reads_only_served_devices(self):
        coordinator = _coordinator(_dehumidifier(), _dehumidifier(H7152_ID, "H7152"))
        manager = coordinator.dehumidifier_ble
        manager.async_poll = AsyncMock(return_value=True)
        await manager.async_poll_all()
        manager.async_poll.assert_awaited_once_with(H7150_ID)

    def test_resolve_without_bluetooth_or_device(self):
        coordinator = _coordinator()
        manager = coordinator.dehumidifier_ble
        with patch.object(dble, "HAS_BLUETOOTH", False):
            assert manager._resolve_address(H7150_ID) is None
        with patch.object(dble, "HAS_BLUETOOTH", True):
            assert manager._resolve_address("unknown") is None

    def test_apply_local_frames_creates_state_and_ignores_unknown(self):
        coordinator = _coordinator()
        coordinator._states.clear()
        coordinator.apply_local_frames(H7150_ID, [RX_TARGET_55])
        assert coordinator._states[H7150_ID].frame_target_humidity == 55
        coordinator.apply_local_frames("unknown", [RX_TARGET_55])
        assert "unknown" not in coordinator._states
        coordinator.async_set_updated_data.reset_mock()
        coordinator.apply_local_frames(H7150_ID, [])
        coordinator.async_set_updated_data.assert_not_called()


class TestTransportHealth:
    """Local reads feed the BLE transport health behind the connection sensors."""

    @staticmethod
    def _delivering(coordinator: GoveeCoordinator) -> list[str]:
        return [
            kind for kind in _PRIORITY_ORDER if _is_delivering(coordinator.get_transport_health(H7150_ID, kind), kind)
        ]

    @pytest.mark.asyncio
    async def test_a_read_marks_bluetooth_delivering(self):
        coordinator = _coordinator()
        coordinator._record_transport_success(H7150_ID, "mqtt")
        with _Patches(FakeClient(_poll_script())):
            await coordinator.dehumidifier_ble.async_poll(H7150_ID)
        health = coordinator.get_transport_health(H7150_ID, "ble")
        assert health is not None and health.is_available is True
        assert health.last_success_ts is not None and health.last_read_ts is not None
        # The connection mode sensor names the first of these; the per-transport
        # connectivity sensors show each one.
        assert self._delivering(coordinator) == ["ble", "mqtt"]

    @pytest.mark.asyncio
    async def test_repeated_failed_reads_mark_bluetooth_down(self):
        coordinator = _coordinator()
        with _Patches(FakeClient(_poll_script())):
            await coordinator.dehumidifier_ble.async_poll(H7150_ID)
        with _Patches(TimeoutError("proxy busy")):
            assert await coordinator.dehumidifier_ble.async_poll(H7150_ID) is False
            health = coordinator.get_transport_health(H7150_ID, "ble")
            assert health is not None and health.is_available is True  # one miss is not an outage
            assert coordinator.dehumidifier_ble.is_live(H7150_ID) is True
            for _ in range(FAILURES_BEFORE_PAUSE - 1):
                await coordinator.dehumidifier_ble.async_poll(H7150_ID)
        assert health.is_available is False
        assert health.last_failure_reason == "TimeoutError: proxy busy"
        assert coordinator.dehumidifier_ble.is_live(H7150_ID) is False  # backed off

    @pytest.mark.asyncio
    async def test_staleness_refresh_keeps_a_live_unit_and_ages_out_a_silent_one(self):
        coordinator = _coordinator()
        coordinator._ble_devices = {}
        manager = coordinator.dehumidifier_ble
        coordinator._refresh_ble_staleness()
        assert coordinator.get_transport_health(H7150_ID, "ble").is_available is False  # never read

        with _Patches(FakeClient(_poll_script())):
            await manager.async_poll(H7150_ID)
        coordinator._refresh_ble_staleness()
        assert coordinator.get_transport_health(H7150_ID, "ble").is_available is True

        # Out of range since: no session runs, so only the age can tell.
        manager._last_read[H7150_ID] -= timedelta(seconds=dble.LIVE_SECONDS + 1)
        assert manager.is_live(H7150_ID) is False
        coordinator._refresh_ble_staleness()
        assert coordinator.get_transport_health(H7150_ID, "ble").is_available is False

    @pytest.mark.asyncio
    async def test_a_unit_that_answers_locally_is_reachable_while_the_cloud_says_offline(self):
        coordinator = _coordinator()
        coordinator._states[H7150_ID].online = False
        coordinator.mqtt_last_receive_for = MagicMock(return_value=None)
        assert coordinator.device_reachable(H7150_ID) is False
        with _Patches(FakeClient(_poll_script())):
            await coordinator.dehumidifier_ble.async_poll(H7150_ID)
        assert coordinator.device_reachable(H7150_ID) is True


class TestReviewEdges:
    """Failure paths that must fall back to the cloud, quickly and quietly."""

    @pytest.mark.asyncio
    async def test_bluetooth_not_set_up_falls_back_without_a_failure(self):
        coordinator = _coordinator()
        bt = _bluetooth()
        bt.async_last_service_info.side_effect = RuntimeError("bluetooth not set up")
        client = FakeClient(_poll_script())
        with _Patches(client, bt):
            assert await coordinator.dehumidifier_ble.async_poll(H7150_ID) is False
            assert await coordinator.dehumidifier_ble.async_try_command(H7150_ID, PowerCommand(power_on=True)) is False
        assert client.written == []
        assert coordinator.dehumidifier_ble.diagnostics(H7150_ID)["consecutive_failures"] == 0

    @pytest.mark.asyncio
    async def test_a_command_does_not_wait_long_for_a_read_in_progress(self):
        coordinator = _coordinator()
        manager = coordinator.dehumidifier_ble
        client = FakeClient(_write_script(TX_POWER_ON, RX_MODE_AUTO, RX_GEAR_HIGH, RX_TARGET_55, ack=ACK_POWER))
        lock = manager._lock(H7150_ID)
        await lock.acquire()  # the minute read holds the link
        try:
            with _Patches(client), patch.object(dble, "COMMAND_LOCK_WAIT", 0.01):
                assert await manager.async_try_command(H7150_ID, PowerCommand(power_on=True)) is False
        finally:
            lock.release()
        assert client.written == []
        assert manager.diagnostics(H7150_ID)["consecutive_failures"] == 0  # busy is not a failure

    @pytest.mark.asyncio
    async def test_a_command_skips_bluetooth_when_the_read_it_waited_for_failed(self):
        coordinator = _coordinator()
        manager = coordinator.dehumidifier_ble
        client = FakeClient(_write_script(TX_POWER_ON, RX_MODE_AUTO, RX_GEAR_HIGH, RX_TARGET_55, ack=ACK_POWER))
        lock = manager._lock(H7150_ID)
        await lock.acquire()
        with _Patches(client):
            task = asyncio.ensure_future(manager.async_try_command(H7150_ID, PowerCommand(power_on=True)))
            await asyncio.sleep(0)
            for _ in range(FAILURES_BEFORE_PAUSE):
                manager._note_failure(H7150_ID, "read timed out")
            lock.release()
            assert await task is False
        assert client.written == []

    @pytest.mark.asyncio
    async def test_a_command_still_goes_local_after_one_failed_read(self):
        coordinator = _coordinator()
        manager = coordinator.dehumidifier_ble
        with _Patches(TimeoutError("one blip")):
            await manager.async_poll(H7150_ID)
        client = FakeClient(_write_script(TX_POWER_ON, RX_MODE_AUTO, RX_GEAR_HIGH, RX_TARGET_55, ack=ACK_POWER))
        with _Patches(client):
            assert await manager.async_try_command(H7150_ID, PowerCommand(power_on=True)) is True
        assert manager.diagnostics(H7150_ID)["consecutive_failures"] == 0

    @pytest.mark.asyncio
    async def test_during_a_pause_only_the_setpoint_tries_bluetooth(self):
        """The cloud can switch power and gear but never moves the setpoint."""
        coordinator = _coordinator()
        manager = coordinator.dehumidifier_ble
        for _ in range(FAILURES_BEFORE_PAUSE):
            manager._note_failure(H7150_ID, "no reply")
        client = FakeClient(_write_script(TX_TARGET_55_ORIGINAL, RX_MODE_AUTO, RX_GEAR_HIGH, RX_TARGET_55))
        with _Patches(client):
            assert await manager.async_try_command(H7150_ID, PowerCommand(power_on=True)) is False
            assert await manager.async_try_command(H7150_ID, WorkModeCommand(work_mode=1, mode_value=1)) is False
            assert client.written == []
            assert await manager.async_try_command(H7150_ID, WorkModeCommand(work_mode=3, mode_value=55)) is True
        assert manager._backed_off(H7150_ID) is False  # it answered: the pause is over

    @pytest.mark.asyncio
    async def test_a_failed_setpoint_does_not_lengthen_the_pause(self):
        coordinator = _coordinator()
        manager = coordinator.dehumidifier_ble
        for _ in range(FAILURES_BEFORE_PAUSE):
            manager._note_failure(H7150_ID, "no reply")
        until = manager._backoff_until[H7150_ID]
        with _Patches(TimeoutError("still down")):
            assert await manager.async_try_command(H7150_ID, WorkModeCommand(work_mode=3, mode_value=55)) is False
        assert manager._backoff_until[H7150_ID] == until
        assert manager._failures[H7150_ID] == FAILURES_BEFORE_PAUSE

    @pytest.mark.asyncio
    async def test_the_setpoint_outlasts_a_slow_connect(self):
        coordinator = _coordinator()
        manager = coordinator.dehumidifier_ble
        session = manager._async_session

        async def _slow(*args: Any) -> list[bytes]:
            await asyncio.sleep(0.05)
            return await session(*args)

        client = FakeClient(_write_script(TX_TARGET_55_ORIGINAL, RX_MODE_AUTO, RX_GEAR_HIGH, RX_TARGET_55))
        with (
            _Patches(client),
            patch.object(dble, "COMMAND_SESSION_TIMEOUT", 0.01),
            patch.object(manager, "_async_session", _slow),
        ):
            assert await manager.async_try_command(H7150_ID, PowerCommand(power_on=True)) is False
            assert await manager.async_try_command(H7150_ID, WorkModeCommand(work_mode=3, mode_value=55)) is True

    @pytest.mark.asyncio
    async def test_a_command_session_has_a_shorter_limit(self):
        coordinator = _coordinator()
        manager = coordinator.dehumidifier_ble

        async def _hang(*_args: Any) -> list[bytes]:
            await asyncio.sleep(1)
            return []

        with (
            _Patches(FakeClient({})),
            patch.object(dble, "COMMAND_SESSION_TIMEOUT", 0.01),
            patch.object(manager, "_async_session", _hang),
        ):
            assert await manager.async_try_command(H7150_ID, PowerCommand(power_on=True)) is False
        assert manager.diagnostics(H7150_ID)["last_error"].startswith("TimeoutError")

    @pytest.mark.asyncio
    async def test_a_neighbouring_units_advert_is_not_taken(self):
        """Units with sequential MACs: this unit's Wi-Fi MAC +2 is the next unit's Bluetooth."""
        coordinator = _coordinator()
        client = FakeClient(_poll_script())
        with _Patches(client, _bluetooth(name="ihoment_H7150_9ABE", seen={"12:34:56:78:9A:BE"})):
            assert await coordinator.dehumidifier_ble.async_poll(H7150_ID) is False
        assert client.written == []

    @pytest.mark.asyncio
    async def test_bleak_errors_lose_the_address(self):
        coordinator = _coordinator()
        err = ConnectionError(f"ihoment_H7150_9ABD - {H7150_BLE}: Failed to connect")
        with _Patches(err):
            for _ in range(FAILURES_BEFORE_PAUSE):
                assert await coordinator.dehumidifier_ble.async_poll(H7150_ID) is False
        last_error = coordinator.dehumidifier_ble.diagnostics(H7150_ID)["last_error"]
        assert H7150_BLE not in last_error and "<address>" in last_error
        assert H7150_BLE not in coordinator.get_transport_health(H7150_ID, "ble").last_failure_reason

    @pytest.mark.asyncio
    async def test_a_later_command_does_not_clear_the_marker_before_it_finishes(self):
        coordinator = _coordinator()
        manager = coordinator.dehumidifier_ble
        first = PowerCommand(power_on=True)
        client = FakeClient(_write_script(TX_POWER_ON, RX_MODE_AUTO, RX_GEAR_HIGH, RX_TARGET_55, ack=ACK_POWER))
        with _Patches(client):
            assert await manager.async_try_command(H7150_ID, first) is True
            lock = manager._lock(H7150_ID)
            await lock.acquire()
            second = asyncio.ensure_future(manager.async_try_command(H7150_ID, PowerCommand(power_on=False)))
            await asyncio.sleep(0)
            assert coordinator.command_carried_locally(H7150_ID, first) is True  # still readable
            lock.release()
            assert await second is False  # the unit still reads on
        assert coordinator.command_carried_locally(H7150_ID, first) is False

    @pytest.mark.asyncio
    @pytest.mark.parametrize("available", [True, False])
    async def test_last_reading_sensor_only_with_bluetooth(self, available):
        from custom_components.govee import sensor as sensor_mod

        device = _dehumidifier()
        coordinator = MagicMock()
        coordinator.devices = {H7150_ID: device}
        coordinator.mqtt_client = None
        coordinator.leak_sensors = {}
        entry = MagicMock()
        entry.runtime_data = coordinator
        added: list = []
        with patch.object(sensor_mod, "BLE_LOCAL_AVAILABLE", available):
            await sensor_mod.async_setup_entry(MagicMock(), entry, lambda e: added.extend(e))
        assert any(type(e).__name__ == "GoveeBleLastReadSensor" for e in added) is available

    def test_back_off_stays_capped_after_many_failures(self):
        manager = _coordinator().dehumidifier_ble
        manager._failures[H7150_ID] = 5000
        manager._note_failure(H7150_ID, "no reply")
        assert 1790 <= manager.diagnostics(H7150_ID)["backoff_remaining_s"] <= dble.BACKOFF_MAX

    def test_a_unit_never_heard_keeps_the_default_ble_health(self):
        coordinator = _coordinator()
        coordinator._ble_devices = {}
        coordinator._refresh_ble_staleness()
        health = coordinator.get_transport_health(H7150_ID, "ble")
        assert health.is_available is False
        assert health.last_failure_reason is None  # not "stale_advertisement"


class TestReadOrdering:
    """An older reading never replaces a newer state."""

    @pytest.mark.asyncio
    async def test_a_read_that_overlapped_a_command_is_dropped(self):
        coordinator = _coordinator()
        manager = coordinator.dehumidifier_ble
        run = manager._async_run

        async def _run_while_a_command_starts(device_id: str, frames: list[bytes], **kwargs: Any) -> Any:
            replies = await run(device_id, frames, **kwargs)
            manager._command_gen[device_id] = manager._command_gen.get(device_id, 0) + 1
            return replies

        with _Patches(FakeClient(_poll_script())), patch.object(manager, "_async_run", _run_while_a_command_starts):
            assert await manager.async_poll(H7150_ID) is True
        assert coordinator._states[H7150_ID].sensor_humidity is None
        coordinator.async_set_updated_data.assert_not_called()

    @pytest.mark.asyncio
    async def test_a_command_bumps_the_generation_even_when_it_goes_to_the_cloud(self):
        manager = _coordinator().dehumidifier_ble
        assert await manager.async_try_command(H7150_ID, RangeCommand(range_instance="humidity", value=50)) is False
        assert manager._command_gen[H7150_ID] == 1

    @pytest.mark.asyncio
    async def test_a_read_inside_the_grace_window_leaves_power_and_target(self):
        coordinator = _coordinator()
        coordinator.update_interval = timedelta(seconds=60)
        state = coordinator._states[H7150_ID]
        state.power_state = False
        state.frame_target_humidity = 60
        state.source = "optimistic"
        state.last_optimistic_update = time.monotonic()
        with _Patches(FakeClient(_poll_script())):
            await coordinator.dehumidifier_ble.async_poll(H7150_ID)
        assert state.power_state is False
        assert state.frame_target_humidity == 60
        assert state.sensor_humidity == 70.1  # the readings themselves still apply

    @pytest.mark.asyncio
    @pytest.mark.parametrize("live", [True, False])
    async def test_a_live_bluetooth_read_keeps_power_over_a_lagging_cloud_poll(self, live):
        coord = _real_coordinator()
        existing = _add(coord, _dehumidifier())
        existing.power_state = False
        poll = GoveeDeviceState.create_empty(H7150_ID)
        poll.power_state = True
        coord._api_client.get_device_state = AsyncMock(return_value=poll)
        if live:
            coord.dehumidifier_ble._last_read[H7150_ID] = dt_util.utcnow()
        result = await coord._fetch_device_state(H7150_ID, coord._devices[H7150_ID])
        assert result.power_state is (not live)

    def test_redact_removes_every_address_form(self):
        text = (
            "BleakNotFoundError: ihoment_H7150_9ABD - 12:34:56:78:9A:BD: Failed; "
            "/org/bluez/hci0/dev_12_34_56_78_9A_BD; 123456789abd; 12-34-56-78-9a-bd"
        )
        cleaned = dble.redact(text)
        assert "9ABD" not in cleaned.upper() and "12" not in cleaned.replace("hci0", "")
        assert cleaned.startswith("BleakNotFoundError: ihoment_H7150_<id> - <address>: Failed")

    @pytest.mark.asyncio
    async def test_a_bare_acknowledgement_is_not_a_reading(self):
        coordinator = _coordinator()
        client = FakeClient({TX_POWER_ON: [ACK_POWER]})  # the read-back never answers
        with _Patches(client):
            assert await coordinator.dehumidifier_ble.async_try_command(H7150_ID, PowerCommand(power_on=True)) is False
        assert coordinator.dehumidifier_ble.last_read(H7150_ID) is None
        health = coordinator.get_transport_health(H7150_ID, "ble")
        assert health is None or health.last_success_ts is None


class TestLatestChoiceWins:
    """A slow Bluetooth session never loses or undoes a later choice."""

    AUTO_55 = WorkModeCommand(work_mode=3, mode_value=55)

    @staticmethod
    def _client() -> FakeClient:
        return FakeClient(_write_script(TX_TARGET_55_ORIGINAL, RX_MODE_AUTO, RX_GEAR_HIGH, RX_TARGET_55))

    @pytest.mark.asyncio
    async def test_a_target_waits_for_the_session_in_progress(self):
        manager = _coordinator().dehumidifier_ble
        client = self._client()
        lock = manager._lock(H7150_ID)
        await lock.acquire()  # a slow minute read
        with _Patches(client), patch.object(dble, "COMMAND_LOCK_WAIT", 0.01):
            task = asyncio.ensure_future(manager.async_try_command(H7150_ID, self.AUTO_55))
            await asyncio.sleep(0.05)
            lock.release()
            assert await task is True
        assert client.written[0] == TX_TARGET_55_ORIGINAL

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "later",
        [
            WorkModeCommand(work_mode=3, mode_value=45),
            WorkModeCommand(work_mode=1, mode_value=1),
            WorkModeCommand(work_mode=8, mode_value=0),  # goes to the cloud, still the later choice
            PowerCommand(power_on=False),
        ],
    )
    async def test_an_unwritten_target_is_dropped_for_a_later_choice(self, later):
        coordinator = _coordinator()
        manager = coordinator.dehumidifier_ble
        client = self._client()

        async def _connect(*_args: Any, **_kwargs: Any) -> FakeClient:
            manager._latest[H7150_ID, "mode"] = later  # chosen while this one connects
            return client

        with _Patches(client), patch.object(dble, "establish_connection", _connect):
            await manager.async_try_command(H7150_ID, self.AUTO_55)
        assert client.written == []
        assert client.disconnected is True
        assert manager.superseded(H7150_ID, self.AUTO_55) is True
        assert manager.diagnostics(H7150_ID)["consecutive_failures"] == 0

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("command", "tracked"),
        [
            (WorkModeCommand(work_mode=8, mode_value=0), True),
            (PowerCommand(power_on=False), True),
            (PowerCommand(power_on=True), False),
            (RangeCommand(range_instance="humidity", value=50), False),
        ],
    )
    async def test_which_commands_replace_a_target(self, command, tracked):
        manager = _coordinator().dehumidifier_ble
        manager._latest[H7150_ID, "mode"] = self.AUTO_55
        with _Patches(FakeClient({}), _bluetooth(seen=set())):
            await manager.async_try_command(H7150_ID, command)
        assert manager.superseded(H7150_ID, self.AUTO_55) is tracked
        assert manager.superseded(H7150_ID, command) is False

    @pytest.mark.asyncio
    async def test_a_failure_that_outlives_the_pause_does_not_restart_it(self):
        manager = _coordinator().dehumidifier_ble
        clock = {"now": 1000.0}

        async def _fail_after_the_pause(*_args: Any) -> list[bytes]:
            clock["now"] = 1301.0
            raise TimeoutError

        with (
            _Patches(FakeClient({})),
            patch.object(dble.time, "monotonic", side_effect=lambda: clock["now"]),
            patch.object(manager, "_async_session", _fail_after_the_pause),
        ):
            for _ in range(FAILURES_BEFORE_PAUSE):
                manager._note_failure(H7150_ID, "no reply")
            clock["now"] = 1290.0
            assert await manager.async_try_command(H7150_ID, self.AUTO_55) is False
            assert manager._failures[H7150_ID] == FAILURES_BEFORE_PAUSE
            assert manager._backed_off(H7150_ID) is False

    @pytest.mark.asyncio
    async def test_the_minute_read_never_queues_behind_a_command(self):
        manager = _coordinator().dehumidifier_ble
        client = FakeClient(_poll_script())
        async with manager._lock(H7150_ID):
            with _Patches(client):
                assert await asyncio.wait_for(manager.async_poll(H7150_ID), 0.5) is False
        assert client.written == []
        assert manager.diagnostics(H7150_ID)["consecutive_failures"] == 0

    @pytest.mark.asyncio
    async def test_power_on_still_connecting_is_dropped_for_power_off(self):
        manager = _coordinator().dehumidifier_ble
        client = FakeClient(_write_script(TX_POWER_ON, RX_MODE_AUTO, RX_GEAR_HIGH, RX_TARGET_55, ack=ACK_POWER))
        later: list[bool] = []

        async def _connect(*_args: Any, **_kwargs: Any) -> FakeClient:
            with patch.object(dble, "COMMAND_LOCK_WAIT", 0.01):  # the link is busy: off goes to the cloud
                later.append(await manager.async_try_command(H7150_ID, PowerCommand(power_on=False)))
            return client

        with _Patches(client), patch.object(dble, "establish_connection", _connect):
            assert await manager.async_try_command(H7150_ID, PowerCommand(power_on=True)) is False
        assert later == [False]
        assert client.written == []

    @pytest.mark.asyncio
    async def test_repeating_a_choice_does_not_cancel_it(self):
        coordinator = _coordinator()
        manager = coordinator.dehumidifier_ble
        client = FakeClient(_write_script(TX_POWER_ON, RX_MODE_AUTO, RX_GEAR_HIGH, RX_TARGET_55, ack=ACK_POWER))

        async def _connect(*_args: Any, **_kwargs: Any) -> FakeClient:
            with patch.object(dble, "COMMAND_LOCK_WAIT", 0.01):
                await manager.async_try_command(H7150_ID, PowerCommand(power_on=True))
            return client

        with _Patches(client), patch.object(dble, "establish_connection", _connect):
            assert await manager.async_try_command(H7150_ID, PowerCommand(power_on=True)) is True
        assert client.written[0] == TX_POWER_ON

    @pytest.mark.asyncio
    async def test_a_replaced_commands_read_back_is_not_applied(self):
        coordinator = _coordinator()
        manager = coordinator.dehumidifier_ble
        client = FakeClient(_write_script(TX_POWER_ON, RX_MODE_AUTO, RX_GEAR_HIGH, RX_TARGET_55, ack=ACK_POWER))

        async def _slow_disconnect() -> None:  # "off" went to the cloud meanwhile
            manager._latest[H7150_ID, "power"] = PowerCommand(power_on=False)
            coordinator._states[H7150_ID].power_state = False

        client.disconnect = _slow_disconnect  # type: ignore[method-assign]
        with _Patches(client):
            await manager.async_try_command(H7150_ID, PowerCommand(power_on=True))
        assert coordinator._states[H7150_ID].power_state is False

    @pytest.mark.asyncio
    async def test_a_stuck_disconnect_lets_go_of_the_link(self):
        manager = _coordinator().dehumidifier_ble
        client = FakeClient(_poll_script())

        async def _stuck() -> None:
            await asyncio.sleep(5)

        client.disconnect = _stuck  # type: ignore[method-assign]
        with _Patches(client), patch.object(dble, "DISCONNECT_TIMEOUT", 0.01):
            assert await asyncio.wait_for(manager.async_poll(H7150_ID), 1) is True
        assert manager._lock(H7150_ID).locked() is False

    def test_live_covers_one_missed_read_but_not_as_current(self):
        manager = _coordinator().dehumidifier_ble
        manager._last_read[H7150_ID] = dt_util.utcnow() - timedelta(seconds=130)
        assert manager.is_live(H7150_ID) is True
        assert manager.is_current(H7150_ID) is True
        manager._note_failure(H7150_ID, "no reply")
        assert manager.is_live(H7150_ID) is True
        assert manager.is_current(H7150_ID) is False  # a newer cloud poll wins


class TestLifecycle:
    def test_start_runs_a_timer_and_stop_cancels_it(self):
        coordinator = _coordinator()
        manager = coordinator.dehumidifier_ble
        unsub = MagicMock()
        with (
            patch.object(dble, "HAS_BLUETOOTH", True),
            patch.object(dble, "async_track_time_interval", return_value=unsub) as track,
        ):
            stop = manager.async_start()
        assert track.call_args[0][2] == dble.POLL_INTERVAL
        stop()
        unsub.assert_called_once()
        manager.async_shutdown()  # idempotent

    def test_no_timer_without_a_served_device(self):
        coordinator = _coordinator(_dehumidifier(H7152_ID, "H7152"))
        with patch.object(dble, "async_track_time_interval") as track:
            coordinator.dehumidifier_ble.async_start()()
        track.assert_not_called()

    @pytest.mark.asyncio
    async def test_tick_runs_one_read_at_a_time_and_shutdown_cancels_it(self):
        coordinator = _coordinator()
        manager = coordinator.dehumidifier_ble
        started = asyncio.Event()

        async def _slow() -> None:
            started.set()
            await asyncio.sleep(10)

        manager.async_poll_all = _slow  # type: ignore[method-assign]
        tasks: list[asyncio.Task[None]] = []

        def _create(_hass: Any, coro: Any, name: str) -> asyncio.Task[None]:
            tasks.append(asyncio.ensure_future(coro))
            return tasks[-1]

        coordinator._config_entry.async_create_background_task.side_effect = _create
        manager._async_tick()
        manager._async_tick()  # still running: no second read
        await started.wait()
        assert len(tasks) == 1
        manager.async_shutdown()
        await asyncio.sleep(0)
        assert tasks[0].cancelled()

    @pytest.mark.asyncio
    async def test_coordinator_shutdown_stops_the_manager(self):
        import custom_components.govee.coordinator as coord_mod

        config_entry = MagicMock()
        config_entry.entry_id = "test_entry"
        coord = coord_mod.GoveeCoordinator(
            hass=MagicMock(), config_entry=config_entry, api_client=MagicMock(), iot_credentials=None, poll_interval=60
        )
        coord._api_client.close = AsyncMock()
        coord.dehumidifier_ble.async_shutdown = MagicMock()  # type: ignore[method-assign]
        await coord.async_shutdown()
        coord.dehumidifier_ble.async_shutdown.assert_called_once()


# --------------------------------------------------------------------------- #
# Local writes
# --------------------------------------------------------------------------- #


def _write_script(
    write: bytes, mode: bytes, gear: bytes, target: bytes, power: bytes = RX_POWER_ON, ack: bytes = ACK
) -> dict[bytes, list[bytes]]:
    return {write: [ack], QUERY_POWER: [power], QUERY_MODE: [mode], QUERY_GEAR: [gear], QUERY_TARGET: [target]}


class TestCommands:
    @pytest.mark.asyncio
    async def test_setpoint_write_confirmed_by_read_back(self):
        coordinator = _coordinator()
        coordinator._states[H7150_ID].frame_target_flag = 0x00
        client = FakeClient(_write_script(TX_TARGET_56, RX_MODE_AUTO_AFTER_BLE, RX_GEAR_HIGH, RX_TARGET_56))
        command = WorkModeCommand(work_mode=3, mode_value=56)
        with _Patches(client):
            ok = await coordinator.dehumidifier_ble.async_try_command(H7150_ID, command)
        assert ok is True
        assert client.written[0] == TX_TARGET_56
        assert coordinator.command_carried_locally(H7150_ID, command) is True
        # Another command (a power change racing the setpoint) is not the one carried.
        assert coordinator.command_carried_locally(H7150_ID, PowerCommand(power_on=True)) is False
        assert coordinator._states[H7150_ID].frame_target_humidity == 56
        assert "ok" in coordinator.dehumidifier_ble.diagnostics(H7150_ID)["last_write"]

    @pytest.mark.asyncio
    async def test_setpoint_write_keeps_the_units_flag_byte(self):
        coordinator = _coordinator()
        coordinator._states[H7150_ID].frame_target_flag = 0x01
        client = FakeClient(_write_script(TX_TARGET_55_ORIGINAL, RX_MODE_AUTO_AFTER_BLE, RX_GEAR_HIGH, RX_TARGET_55))
        with _Patches(client):
            assert await coordinator.dehumidifier_ble.async_try_command(
                H7150_ID, WorkModeCommand(work_mode=3, mode_value=55)
            )
        assert client.written[0] == TX_TARGET_55_ORIGINAL

    @pytest.mark.asyncio
    async def test_gear_write_confirmed_by_read_back(self):
        coordinator = _coordinator()
        client = FakeClient(_write_script(TX_GEAR_LOW, RX_MODE_GEAR_LOW, RX_GEAR_LOW, RX_TARGET_56))
        with _Patches(client):
            ok = await coordinator.dehumidifier_ble.async_try_command(
                H7150_ID, WorkModeCommand(work_mode=1, mode_value=1)
            )
        assert ok is True
        assert client.written == [TX_GEAR_LOW, QUERY_MODE, QUERY_GEAR]  # reads back only what it changed

    @pytest.mark.asyncio
    async def test_unconfirmed_write_goes_to_the_cloud(self):
        """The unit acknowledged but still reads the old setpoint: not done."""
        coordinator = _coordinator()
        coordinator._states[H7150_ID].frame_target_flag = 0x00
        client = FakeClient(_write_script(TX_TARGET_56, RX_MODE_AUTO, RX_GEAR_HIGH, RX_TARGET_55_AFTER_CLOUD))
        command = WorkModeCommand(work_mode=3, mode_value=56)
        with _Patches(client):
            ok = await coordinator.dehumidifier_ble.async_try_command(H7150_ID, command)
        assert ok is False
        assert coordinator.command_carried_locally(H7150_ID, command) is False
        assert "not confirmed" in coordinator.dehumidifier_ble.diagnostics(H7150_ID)["last_write"]
        # What the unit really reports is still applied.
        assert coordinator._states[H7150_ID].frame_target_humidity == 55

    @pytest.mark.asyncio
    async def test_write_without_ack_is_not_confirmed(self):
        coordinator = _coordinator()
        script = _write_script(TX_GEAR_LOW, RX_MODE_GEAR_LOW, RX_GEAR_LOW, RX_TARGET_56)
        script[TX_GEAR_LOW] = []
        with _Patches(FakeClient(script)), patch.object(dble, "REPLY_TIMEOUT", 0.01):
            assert not await coordinator.dehumidifier_ble.async_try_command(
                H7150_ID, WorkModeCommand(work_mode=1, mode_value=1)
            )

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "command",
        [
            WorkModeCommand(work_mode=8, mode_value=0),  # Dryer: not tested locally
            WorkModeCommand(work_mode=3, mode_value=0),  # no setpoint
            WorkModeCommand(work_mode=1, mode_value=7),  # no such gear
            WorkModeCommand(work_mode=1, mode_value=2),  # no Medium on the H7150
            RangeCommand(range_instance="humidity", value=50),
        ],
    )
    async def test_untested_commands_stay_on_the_cloud(self, command):
        coordinator = _coordinator()
        client = FakeClient({})
        with _Patches(client):
            assert await coordinator.dehumidifier_ble.async_try_command(H7150_ID, command) is False
        assert client.written == []

    @pytest.mark.asyncio
    async def test_other_devices_and_unreachable_unit(self):
        coordinator = _coordinator(_dehumidifier(), _dehumidifier(H7152_ID, "H7152"))
        command = WorkModeCommand(work_mode=3, mode_value=50)
        with _Patches(FakeClient({}), _bluetooth(seen=set())):
            assert await coordinator.dehumidifier_ble.async_try_command(H7152_ID, command) is False
            assert await coordinator.dehumidifier_ble.async_try_command("unknown", command) is False
            assert await coordinator.dehumidifier_ble.async_try_command(H7150_ID, command) is False

    def test_command_without_state_uses_the_default_flag(self):
        coordinator = _coordinator()
        coordinator._states.clear()
        planned = coordinator.dehumidifier_ble._command_plan(H7150_ID, WorkModeCommand(work_mode=3, mode_value=55))
        assert planned is not None
        frame, readback, check = planned
        assert frame == TX_TARGET_55_ORIGINAL
        assert readback == (QUERY_MODE, QUERY_TARGET)
        assert check([RX_MODE_AUTO, RX_TARGET_55]).endswith(" ok")


class TestPower:
    def test_frames_match_capture(self):
        assert dble.power_frame(False) == TX_POWER_OFF
        assert dble.power_frame(True) == TX_POWER_ON

    def test_decode_power(self):
        assert dble.decode_power([ACK_POWER, RX_POWER_OFF]) is False
        assert dble.decode_power([RX_POWER_ON]) is True
        assert dble.decode_power([bytes.fromhex("aa0102") + bytes(17)]) is None

    def test_state_power_from_frames(self):
        state = GoveeDeviceState.create_empty(H7150_ID)
        assert state.update_power_from_frames([RX_TARGET_55, RX_POWER_OFF]) is True
        assert state.power_state is False
        assert state.update_power_from_frames([RX_TARGET_55]) is False
        assert state.update_power_from_frames([bytes.fromhex("aa0105") + bytes(17)]) is False
        assert state.power_state is False

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("on", "write", "reply"), [(False, TX_POWER_OFF, RX_POWER_OFF), (True, TX_POWER_ON, RX_POWER_ON)]
    )
    async def test_power_write_confirmed_by_read_back(self, on, write, reply):
        coordinator = _coordinator()
        script = _write_script(write, RX_MODE_AUTO, RX_GEAR_HIGH, RX_TARGET_55, power=reply, ack=ACK_POWER)
        client = FakeClient(script)
        with _Patches(client):
            assert await coordinator.dehumidifier_ble.async_try_command(H7150_ID, PowerCommand(power_on=on)) is True
        assert client.written[0] == write
        assert coordinator._states[H7150_ID].power_state is on
        assert coordinator.command_carried_locally(H7150_ID, PowerCommand(power_on=on)) is True

    @pytest.mark.asyncio
    async def test_power_on_refused_goes_to_the_cloud(self):
        """E.g. a full bucket: the unit acknowledges but stays off."""
        coordinator = _coordinator()
        script = _write_script(
            TX_POWER_ON, RX_MODE_AUTO, RX_GEAR_HIGH, RX_TARGET_55, power=RX_POWER_OFF, ack=ACK_POWER
        )
        with _Patches(FakeClient(script)):
            assert await coordinator.dehumidifier_ble.async_try_command(H7150_ID, PowerCommand(power_on=True)) is False
        assert "power=False not confirmed" in coordinator.dehumidifier_ble.diagnostics(H7150_ID)["last_write"]


class TestControlRouting:
    def _routing_coordinator(self) -> GoveeCoordinator:
        coordinator = _coordinator()
        coordinator._pending_power_off = set()
        coordinator._ble_devices = {}
        coordinator._enable_mqtt_control = False
        coordinator._lan_client = None
        coordinator._command_confirmer = None
        coordinator._api_client = MagicMock()
        coordinator._api_client.control_device = AsyncMock(return_value=True)
        coordinator._apply_optimistic_update = MagicMock()
        # The cloud path schedules a humidity read-back; close it unrun.
        coordinator._config_entry.async_create_background_task.side_effect = lambda _hass, coro, name: coro.close()
        return coordinator

    @pytest.mark.asyncio
    async def test_confirmed_local_write_skips_the_cloud(self):
        coordinator = self._routing_coordinator()
        coordinator.dehumidifier_ble.async_try_command = AsyncMock(return_value=True)  # type: ignore[method-assign]
        command = WorkModeCommand(work_mode=3, mode_value=56)
        assert await coordinator.async_control_device(H7150_ID, command) is True
        coordinator._api_client.control_device.assert_not_called()
        coordinator._apply_optimistic_update.assert_called_once_with(H7150_ID, command)
        assert coordinator.get_transport_health(H7150_ID, "ble").last_send_ts is not None

    @pytest.mark.asyncio
    @pytest.mark.parametrize("carried", [True, False])
    async def test_a_superseded_command_reaches_neither_cloud_nor_state(self, carried):
        coordinator = self._routing_coordinator()
        manager = coordinator.dehumidifier_ble
        manager.async_try_command = AsyncMock(return_value=carried)  # type: ignore[method-assign]
        manager._latest[H7150_ID, "mode"] = WorkModeCommand(work_mode=1, mode_value=1)
        assert await coordinator.async_control_device(H7150_ID, WorkModeCommand(work_mode=3, mode_value=56)) is True
        coordinator._api_client.control_device.assert_not_called()
        coordinator._apply_optimistic_update.assert_not_called()

    @pytest.mark.asyncio
    async def test_a_slow_cloud_reply_does_not_overwrite_a_later_choice(self):
        coordinator = self._routing_coordinator()
        manager = coordinator.dehumidifier_ble
        manager.async_try_command = AsyncMock(return_value=False)  # type: ignore[method-assign]

        async def _slow_reply(*_args: Any) -> bool:
            manager._latest[H7150_ID, "mode"] = WorkModeCommand(work_mode=1, mode_value=3)
            return True

        coordinator._api_client.control_device = AsyncMock(side_effect=_slow_reply)
        assert await coordinator.async_control_device(H7150_ID, WorkModeCommand(work_mode=1, mode_value=1)) is True
        coordinator._apply_optimistic_update.assert_not_called()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("outcome", [False, GoveeApiError("timeout")])
    async def test_a_failed_cloud_command_already_replaced_raises_nothing(self, outcome):
        coordinator = self._routing_coordinator()
        manager = coordinator.dehumidifier_ble
        manager.async_try_command = AsyncMock(return_value=False)  # type: ignore[method-assign]

        async def _fail(*_args: Any) -> bool:
            manager._latest[H7150_ID, "mode"] = WorkModeCommand(work_mode=3, mode_value=50)
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

        coordinator._api_client.control_device = AsyncMock(side_effect=_fail)
        assert await coordinator.async_control_device(H7150_ID, WorkModeCommand(work_mode=1, mode_value=1)) is True

    @pytest.mark.asyncio
    async def test_unconfirmed_local_write_falls_back_to_the_cloud(self):
        coordinator = self._routing_coordinator()
        coordinator.dehumidifier_ble.async_try_command = AsyncMock(return_value=False)  # type: ignore[method-assign]
        assert await coordinator.async_control_device(H7150_ID, WorkModeCommand(work_mode=3, mode_value=56)) is True
        coordinator._api_client.control_device.assert_awaited_once()


# --------------------------------------------------------------------------- #
# Entities
# --------------------------------------------------------------------------- #


class TestEntities:
    def test_last_bluetooth_reading_sensor(self):
        from custom_components.govee.sensor import GoveeBleLastReadSensor

        coordinator = MagicMock()
        stamp = datetime(2026, 12, 21, 18, 0, tzinfo=timezone.utc)
        coordinator.dehumidifier_ble.last_read.return_value = stamp
        sensor = GoveeBleLastReadSensor(coordinator, _dehumidifier())
        assert sensor.native_value == stamp
        assert sensor.unique_id == f"{H7150_ID}_ble_last_read"
        assert sensor.entity_registry_enabled_default is False

    def test_diagnostics_include_the_local_path(self):
        from custom_components.govee.diagnostics import _device_diag

        coordinator = MagicMock()
        coordinator.dehumidifier_ble.diagnostics.return_value = {"last_read": None}
        coordinator._ble_devices = {}
        diag = _device_diag(coordinator, H7150_ID, _dehumidifier(), {}, {})
        assert diag["dehumidifier_ble"] == {"last_read": None}
        other = _device_diag(coordinator, H7152_ID, _dehumidifier(H7152_ID, "H7152"), {}, {})
        assert "dehumidifier_ble" not in other


class TestHumidifierEntity:
    """The entity shows the unit's own setpoint and trusts a confirmed local write."""

    @pytest.fixture(autouse=True)
    def _caps(self, h7150_capabilities):  # noqa: F811 — the imported fixture
        self.caps = h7150_capabilities

    def _entity(self, state: GoveeDeviceState, carried: bool = False):
        from custom_components.govee.humidifier import GoveeHumidifierEntity

        device = GoveeDevice(
            device_id=H7150_ID,
            sku="H7150",
            name="Dehumidifier",
            device_type=DEVICE_TYPE_DEHUMIDIFIER,
            capabilities=self.caps,
        )
        coordinator = MagicMock()
        coordinator.devices = {H7150_ID: device}
        coordinator.get_state = MagicMock(return_value=state)
        coordinator.async_control_device = AsyncMock(return_value=True)
        coordinator.command_carried_locally = MagicMock(return_value=carried)
        coordinator.command_superseded = MagicMock(return_value=False)
        entity = GoveeHumidifierEntity(coordinator, device)
        entity.async_write_ha_state = MagicMock()
        return entity, coordinator

    @staticmethod
    def _state(work_mode: int = 3, mode_value: int = 0, frame_target: int | None = 55) -> GoveeDeviceState:
        state = GoveeDeviceState(device_id=H7150_ID, online=True)
        state.power_state = True
        state.work_mode = work_mode
        state.mode_value = mode_value  # the poll reports 0 in Auto
        state.frame_target_humidity = frame_target
        return state

    def test_target_is_the_units_own_setpoint(self):
        entity, _ = self._entity(self._state())
        entity._optimistic_target = 45  # a cloud write that never reached the unit
        assert entity.target_humidity == 55

    def test_out_of_range_frame_setpoint_falls_back(self):
        entity, _ = self._entity(self._state(frame_target=95))
        entity._optimistic_target = 45
        assert entity.target_humidity == 45

    @pytest.mark.asyncio
    async def test_set_humidity_skips_the_range_write_after_a_local_write(self):
        entity, coordinator = self._entity(self._state(), carried=True)
        await entity.async_set_humidity(56)
        calls = coordinator.async_control_device.call_args_list
        assert len(calls) == 1
        assert calls[0][0][1] == WorkModeCommand(work_mode=3, mode_value=56)

    @pytest.mark.asyncio
    async def test_set_humidity_keeps_the_range_hedge_on_the_cloud(self):
        entity, coordinator = self._entity(self._state(), carried=False)
        await entity.async_set_humidity(56)
        assert len(coordinator.async_control_device.call_args_list) == 2

    @pytest.mark.asyncio
    async def test_a_dropped_target_is_neither_hedged_nor_remembered(self):
        entity, coordinator = self._entity(self._state())
        coordinator.command_superseded = MagicMock(return_value=True)
        entity._optimistic_target = 45
        await entity.async_set_humidity(56)
        assert len(coordinator.async_control_device.call_args_list) == 1
        assert entity._optimistic_target == 45

    @pytest.mark.asyncio
    async def test_a_target_replaced_during_the_range_write_is_not_remembered(self):
        entity, coordinator = self._entity(self._state())
        coordinator.command_superseded = MagicMock(side_effect=[False, True])
        entity._optimistic_target = 45
        await entity.async_set_humidity(50)
        assert len(coordinator.async_control_device.call_args_list) == 2
        assert entity._optimistic_target == 45

    @pytest.mark.asyncio
    async def test_auto_chosen_while_a_target_is_sent_keeps_that_target(self):
        entity, coordinator = self._entity(self._state(), carried=True)

        async def _control(_device_id: str, command: Any) -> bool:
            if command.mode_value == 50 and coordinator.async_control_device.await_count == 1:
                await entity.async_set_mode("auto")
            return True

        coordinator.async_control_device.side_effect = _control
        await entity.async_set_humidity(50)
        sent = [call[0][1].mode_value for call in coordinator.async_control_device.call_args_list]
        assert sent == [50, 50]  # not the unit's old 55
        assert entity._pending_target is None

    @pytest.mark.asyncio
    async def test_auto_from_gear_uses_the_units_setpoint(self):
        entity, coordinator = self._entity(self._state(work_mode=1, mode_value=1, frame_target=55))
        await entity.async_set_mode("auto")
        assert coordinator.async_control_device.call_args[0][1] == WorkModeCommand(work_mode=3, mode_value=55)

    @pytest.mark.asyncio
    async def test_auto_on_a_pinned_setpoint_model_keeps_the_old_rule(self, h7152_device):  # noqa: F811
        """H7152: Auto's modeValue is not a setpoint, so the frame value is not used."""
        from custom_components.govee.humidifier import GoveeHumidifierEntity

        state = self._state(work_mode=1, mode_value=1, frame_target=55)
        coordinator = MagicMock()
        coordinator.devices = {h7152_device.device_id: h7152_device}
        coordinator.get_state = MagicMock(return_value=state)
        coordinator.async_control_device = AsyncMock(return_value=True)
        entity = GoveeHumidifierEntity(coordinator, h7152_device)
        await entity.async_set_mode("auto")
        command = coordinator.async_control_device.call_args[0][1]
        assert command.mode_value != 55
