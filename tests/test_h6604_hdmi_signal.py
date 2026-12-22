"""H6604 HDMI signal over encrypted BLE: decode, read, push, coordinator and entity; no radio I/O."""

import asyncio
from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from bleak.backends.device import BLEDevice
from bleak.exc import BleakError

from custom_components.govee.api.ble import BLE_COMMAND_SUPPORTED_MODELS, GoveeBLEDevice
from custom_components.govee.api.ble_crypto_v1 import FrameCipher, GoveeBLEV1Session, async_establish_v1_session
from custom_components.govee.api.ble_packet import build_packet
from custom_components.govee.api.ble_status import H6604_HDMI_SIGNAL_QUERY, decode_h6604_hdmi_signal
from custom_components.govee.binary_sensor import GoveeHdmiSignalBinarySensor
from custom_components.govee.const import CONF_BLE_ONLY_DEVICES, CONF_ENABLE_H6604_HDMI_SIGNAL

BOX_ID = "11:22:A4:C1:38:5D:1A:2B"
ON = {CONF_ENABLE_H6604_HDMI_SIGNAL: True}
# Frames captured from the box (decrypted): selected input with and without a picture.
READ_PICTURE = bytes.fromhex("aaa9030201800000000000000000000000000083")
READ_DARK = bytes.fromhex("aaa9030201000000000000000000000000000003")
PUSH_PICTURE = bytes.fromhex("ee3003020180000000000000000000000000005e")
PUSH_DARK = bytes.fromhex("ee300302010000000000000000000000000000de")


def test_decode_reads_and_pushes() -> None:
    """Byte 5 is 0x80 with a picture and 0x00 without, in the read reply and the notification."""
    assert decode_h6604_hdmi_signal(READ_PICTURE) is True
    assert decode_h6604_hdmi_signal(READ_DARK) is False
    assert decode_h6604_hdmi_signal(PUSH_PICTURE) is True
    assert decode_h6604_hdmi_signal(PUSH_DARK) is False


@pytest.mark.parametrize(
    "body",
    [
        [],  # the padded query itself, if a firmware echoes it
        [0xFF, 0xFF],  # an unknown layout
        [0x02, 0x05, 0x80],  # no such input
        [0x02, 0x01, 0x81],  # unknown flag bits
        [0x03, 0x01, 0x80],  # unknown discriminator
        [0x02, 0x01, 0x80, 0x01],  # non-zero padding
    ],
)
def test_decode_rejects_unknown_bodies(body: list[int]) -> None:
    """Anything but the captured layout is unknown, never "no signal"."""
    assert decode_h6604_hdmi_signal(build_packet([0xAA, 0xA9, 0x03, *body])) is None


def test_decode_rejects_other_frames() -> None:
    """Bad checksums, other reads, power reports and short frames carry no signal."""
    corrupt = READ_PICTURE[:-1] + bytes([READ_PICTURE[-1] ^ 1])
    assert decode_h6604_hdmi_signal(corrupt) is None
    assert decode_h6604_hdmi_signal(bytes.fromhex("aaa901013800000000000000000000000000003b")) is None
    assert decode_h6604_hdmi_signal(bytes.fromhex("aa010100000000000000000000000000000000aa")) is None
    assert decode_h6604_hdmi_signal(READ_PICTURE[:19]) is None


def _session() -> GoveeBLEV1Session:
    return GoveeBLEV1Session(bytes(range(16)))


async def test_session_query_and_reports_in_receive_order() -> None:
    """Replies and ee pushes reach on_report in arrival order; other frames don't."""
    session = _session()
    reports: list[bytes] = []
    session.on_report = reports.append
    client = MagicMock()

    async def write(_uuid: str, packet: bytes, response: bool = False) -> None:
        assert session.unwrap(packet)[:3] == H6604_HDMI_SIGNAL_QUERY
        session.on_frame(PUSH_DARK)
        session.on_frame(bytes.fromhex("aa010100000000000000000000000000000000aa"))
        session.on_frame(READ_PICTURE)

    client.write_gatt_char = AsyncMock(side_effect=write)
    assert await session.async_query(client, "uuid", H6604_HDMI_SIGNAL_QUERY) == READ_PICTURE
    assert reports == [PUSH_DARK, READ_PICTURE]
    assert session._pending_query is None


async def test_newer_push_wins_over_older_reply() -> None:
    """A push that arrives after the reply is the final value (no stale overwrite)."""
    device = _box()
    session = _session()
    session.on_report = device._on_v1_report
    seen: list[bool] = []
    device.register_hdmi_signal_callback(seen.append)
    client = MagicMock()

    async def write(_uuid: str, packet: bytes, response: bool = False) -> None:
        session.on_frame(READ_PICTURE)
        session.on_frame(PUSH_DARK)

    client.write_gatt_char = AsyncMock(side_effect=write)
    await session.async_query(client, "uuid", H6604_HDMI_SIGNAL_QUERY)
    assert seen == [True, False]


async def test_echo_does_not_consume_the_read() -> None:
    """An echoed request is skipped, so the real reply right behind it still answers the read."""
    session = _session()
    client = MagicMock()
    echo = build_packet(list(H6604_HDMI_SIGNAL_QUERY))

    async def write(_uuid: str, packet: bytes, response: bool = False) -> None:
        session.on_frame(echo)
        session.on_frame(READ_PICTURE)

    client.write_gatt_char = AsyncMock(side_effect=write)
    accept = lambda frame: decode_h6604_hdmi_signal(frame) is not None  # noqa: E731
    assert await session.async_query(client, "uuid", H6604_HDMI_SIGNAL_QUERY, accept=accept) == READ_PICTURE


async def test_device_read_passes_body_check() -> None:
    """The device read asks the session to accept only decodable replies."""
    device = _box()
    device._client = _client()
    session = _session()
    device._session = session
    query = AsyncMock(return_value=READ_PICTURE)
    try:
        with patch.object(session, "async_query", query):
            await device.async_read_hdmi_signal()
        accept = query.await_args.kwargs["accept"]
        assert accept(READ_DARK) is True
        assert accept(build_packet(list(H6604_HDMI_SIGNAL_QUERY))) is False
    finally:
        await device.stop()


async def test_session_query_fails_on_disconnect() -> None:
    """A dropped link fails the outstanding read instead of waiting out the timeout."""
    session = _session()
    client = MagicMock()
    client.write_gatt_char = AsyncMock(side_effect=lambda *a, **k: session.on_disconnected())
    with pytest.raises(BleakError):
        await session.async_query(client, "uuid", H6604_HDMI_SIGNAL_QUERY, timeout=1)


async def test_session_query_times_out() -> None:
    """No reply is a TimeoutError, never a negative state."""
    session = _session()
    client = MagicMock()
    client.write_gatt_char = AsyncMock()
    with pytest.raises(TimeoutError):
        await session.async_query(client, "uuid", H6604_HDMI_SIGNAL_QUERY, timeout=0.01)


async def test_ack_still_matches_while_no_query_is_pending() -> None:
    """Command acks keep their own path and are not reported as status."""
    session = _session()
    reports: list[bytes] = []
    session.on_report = reports.append
    future: asyncio.Future[bytes] = asyncio.get_running_loop().create_future()
    session._pending = (0x05, future)
    ack = bytes.fromhex("3305000000000000000000000000000000000036")
    session.on_frame(ack)
    assert future.result() == ack
    assert reports == []


async def test_push_right_behind_handshake_is_kept() -> None:
    """A status push that follows the final handshake ack is read with the session key."""
    psk = FrameCipher(b"MakingLifeSmarte")
    key = bytes(range(16, 32))
    reports: list[bytes] = []
    client = MagicMock()
    notify: dict[str, object] = {}

    async def start_notify(_uuid: str, callback) -> None:  # type: ignore[no-untyped-def]
        notify["cb"] = callback

    async def write(_uuid: str, packet: bytes, response: bool = False) -> None:
        step = psk.unwrap(packet)[1]
        callback = notify["cb"]
        if step == 1:
            callback(None, bytearray(psk.wrap(build_packet([0xE7, 0x01, *key]))))
        else:
            callback(None, bytearray(psk.wrap(build_packet([0xE7, 0x02]))))
            callback(None, bytearray(FrameCipher(key).wrap(PUSH_PICTURE)))

    client.start_notify = AsyncMock(side_effect=start_notify)
    client.write_gatt_char = AsyncMock(side_effect=write)
    session = await async_establish_v1_session(client, "w", "n", on_report=reports.append)
    assert reports == [PUSH_PICTURE]
    assert session.on_report is not None


def _box() -> GoveeBLEDevice:
    return GoveeBLEDevice(BLEDevice("test", "Govee_H6604_1A2B", {}), sku="H6604")


def _client() -> MagicMock:
    client = MagicMock()
    client.is_connected = True
    client.disconnect = AsyncMock()
    return client


async def test_read_opens_and_releases_link_at_once() -> None:
    """A read that had to connect disconnects straight away and arms no 120 s hold."""
    device = _box()
    client = _client()
    session = _session()
    establish = AsyncMock(return_value=session)
    with (
        patch.object(session, "async_query", AsyncMock(return_value=READ_DARK)),
        patch("custom_components.govee.api.ble.close_stale_connections_by_address", AsyncMock()),
        patch("custom_components.govee.api.ble.establish_connection", AsyncMock(return_value=client)),
        patch("custom_components.govee.api.ble.async_establish_v1_session", establish),
    ):
        assert await device.async_read_hdmi_signal() is False
    assert establish.await_args.kwargs["on_report"] == device._on_v1_report
    client.disconnect.assert_awaited_once()
    assert device._client is None
    assert device._disconnect_timer is None
    assert device.idle_disconnected is True


async def test_read_on_open_link_keeps_it_and_its_timer() -> None:
    """An already-open link (a recent command) is reused and not extended."""
    device = _box()
    client = _client()
    session = _session()
    device._client = client
    device._session = session
    device._reset_disconnect_timer()
    timer = device._disconnect_timer
    try:
        with patch.object(session, "async_query", AsyncMock(return_value=READ_PICTURE)):
            assert await device.async_read_hdmi_signal() is True
        client.disconnect.assert_not_awaited()
        assert device._disconnect_timer is timer
    finally:
        await device.stop()


async def test_read_failure_drops_link() -> None:
    """A late reply must not settle a later read on the same link."""
    device = _box()
    client = _client()
    device._client = client
    device._session = _session()
    with patch.object(device._session, "async_query", AsyncMock(side_effect=TimeoutError)):
        with pytest.raises(TimeoutError):
            await device.async_read_hdmi_signal()
    client.disconnect.assert_awaited_once()
    assert device._client is None


async def test_cancel_during_release_still_disconnects() -> None:
    """A caller's timeout during the final disconnect can't leave the link held and forgotten."""
    device = _box()
    session = _session()
    client = _client()
    done = asyncio.Event()

    async def slow_disconnect() -> None:
        await asyncio.sleep(0.05)
        client.is_connected = False
        done.set()

    client.disconnect = AsyncMock(side_effect=slow_disconnect)
    with (
        patch.object(session, "async_query", AsyncMock(return_value=READ_DARK)),
        patch("custom_components.govee.api.ble.close_stale_connections_by_address", AsyncMock()),
        patch("custom_components.govee.api.ble.establish_connection", AsyncMock(return_value=client)),
        patch("custom_components.govee.api.ble.async_establish_v1_session", AsyncMock(return_value=session)),
    ):
        with pytest.raises(TimeoutError):
            async with asyncio.timeout(0.01):
                await device.async_read_hdmi_signal()
    assert done.is_set()
    assert client.is_connected is False
    assert device._client is None


async def test_repeated_cancellation_still_disconnects() -> None:
    """A read deadline followed by an unload cancellation can't abandon the link."""
    device = _box()
    device._client = client = _client()
    started = asyncio.Event()
    finish = asyncio.Event()

    async def slow_disconnect() -> None:
        started.set()
        await finish.wait()
        client.is_connected = False

    client.disconnect = AsyncMock(side_effect=slow_disconnect)
    task = asyncio.get_running_loop().create_task(device._release_link())
    await started.wait()
    task.cancel()
    await asyncio.sleep(0)
    task.cancel()
    await asyncio.sleep(0)
    assert not task.done()
    finish.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert client.is_connected is False
    assert device._client is None


async def test_release_surfaces_unexpected_disconnect_errors() -> None:
    """A non-Bluetooth failure while disconnecting is raised, not swallowed."""
    device = _box()
    device._client = client = _client()
    client.disconnect = AsyncMock(side_effect=RuntimeError("boom"))
    with pytest.raises(RuntimeError):
        await device._release_link()
    assert device._client is None


async def test_read_is_h6604_only() -> None:
    """Other SKUs never get the read."""
    device = GoveeBLEDevice(BLEDevice("test", "Govee_H6199", {}), sku="H6199")
    assert await device.async_read_hdmi_signal() is None


async def test_read_without_v1_session_returns_none() -> None:
    """A link without the v1 session (unexpected) reads nothing."""
    device = _box()
    client = _client()
    device._client = client
    try:
        assert await device.async_read_hdmi_signal() is None
    finally:
        await device.stop()


async def test_stop_clears_hdmi_callbacks() -> None:
    """Unload/reload leaves no callback into the old coordinator."""
    device = _box()
    device.register_hdmi_signal_callback(lambda _signal: None)
    await device.stop()
    assert device._hdmi_signal_callbacks == []


def test_report_on_live_link_reaches_callback() -> None:
    """The box's own notification updates the flag without a read; other frames don't."""
    device = _box()
    seen: list[bool] = []
    device.register_hdmi_signal_callback(seen.append)
    device._on_v1_report(PUSH_PICTURE)
    device._on_v1_report(bytes.fromhex("ee200000000000000000000000000000000000ce"))
    assert seen == [True]


def test_callback_errors_are_contained() -> None:
    """One bad listener doesn't break the others."""
    device = _box()
    seen: list[bool] = []
    device.register_hdmi_signal_callback(MagicMock(side_effect=RuntimeError))
    device.register_hdmi_signal_callback(seen.append)
    device._emit_hdmi_signal(False)
    assert seen == [False]


def _coord(options=None, *, sku: str = "H6604"):  # type: ignore[no-untyped-def]
    from tests.test_cov_coordinator_control import _add, _coordinator, _device

    coord = _coordinator(options=ON if options is None else options)
    _add(coord, _device(BOX_ID, sku=sku))
    coord.data = {}
    coord.async_update_listeners = MagicMock()
    return coord


def test_option_gates_support() -> None:
    """Off by default; on applies to H6604 only, cloud-listed or Bluetooth-only alike."""
    assert _coord({}).supports_hdmi_signal(BOX_ID) is False
    assert _coord().supports_hdmi_signal(BOX_ID) is True
    assert _coord(sku="H6199").supports_hdmi_signal(BOX_ID) is False
    assert _coord().supports_hdmi_signal("missing") is False
    from tests.test_cov_coordinator_control import _coordinator

    ble_only = _coordinator(options={**ON, CONF_BLE_ONLY_DEVICES: BOX_ID})
    ble_only._add_ble_only_devices()
    assert ble_only.supports_hdmi_signal(BOX_ID) is True


def test_option_excludes_groups() -> None:
    """A group that happens to carry the SKU gets no read."""
    from dataclasses import replace

    coord = _coord()
    coord._devices[BOX_ID] = replace(coord._devices[BOX_ID], is_group=True)
    assert coord.supports_hdmi_signal(BOX_ID) is False


def test_apply_records_ble_success_and_notifies_on_change() -> None:
    """A valid reading restores BLE health and notifies only on change or recovery."""
    coord = _coord()
    coord._record_transport_failure(BOX_ID, "ble", "write_failed")
    assert coord.hdmi_signal_available(BOX_ID) is False
    assert coord.hdmi_signal(BOX_ID) is None
    coord._apply_h6604_hdmi_signal(BOX_ID, True)
    assert coord.hdmi_signal(BOX_ID) is True
    assert coord.hdmi_signal_available(BOX_ID) is True
    coord._apply_h6604_hdmi_signal(BOX_ID, True)
    assert coord.async_update_listeners.call_count == 1
    coord._apply_h6604_hdmi_signal(BOX_ID, False)
    assert coord.async_update_listeners.call_count == 2
    assert BOX_ID not in coord._ble_connect_backoff_until


def test_apply_ignored_when_option_off() -> None:
    """Without the option nothing is stored."""
    coord = _coord({})
    coord._apply_h6604_hdmi_signal(BOX_ID, True)
    assert coord.hdmi_signal(BOX_ID) is None


def test_stale_reading_is_unavailable() -> None:
    """A reading older than three polls (at least five minutes) is not shown as current."""
    from homeassistant.util import dt as dt_util

    coord = _coord()
    coord.update_interval = timedelta(seconds=60)
    coord._apply_h6604_hdmi_signal(BOX_ID, True)
    later = dt_util.utcnow() + timedelta(seconds=301)
    with patch("custom_components.govee.coordinator.dt_util.utcnow", return_value=later):
        assert coord.hdmi_signal_available(BOX_ID) is False
    coord.update_interval = None
    assert coord.hdmi_signal_available(BOX_ID) is True


def test_unavailable_without_ble_health() -> None:
    """Cloud reachability doesn't make a Bluetooth-only reading available."""
    coord = _coord()
    coord._apply_h6604_hdmi_signal(BOX_ID, True)
    with patch.object(coord._transport, "get", return_value=None):
        assert coord.hdmi_signal_available(BOX_ID) is False


async def test_refresh_reads_when_eligible_and_swallows_errors() -> None:
    """A failed read is logged at debug and starts no write back-off."""
    coord = _coord()
    client = MagicMock(spec=GoveeBLEDevice)
    client.async_read_hdmi_signal = AsyncMock(side_effect=TimeoutError)
    coord._ble_devices[BOX_ID] = client
    with patch.object(coord, "_ble_write_eligible", return_value=True):
        await coord._async_refresh_h6604_hdmi_signal(BOX_ID)
    client.async_read_hdmi_signal.assert_awaited_once()
    assert BOX_ID not in coord._ble_connect_backoff_until


async def test_refresh_skips_ineligible_or_unenrolled() -> None:
    """No link attempt while back-off/presence says no, before the first advert, or with the option off."""
    coord = _coord()
    await coord._async_refresh_h6604_hdmi_signal(BOX_ID)
    client = MagicMock(spec=GoveeBLEDevice)
    client.async_read_hdmi_signal = AsyncMock()
    coord._ble_devices[BOX_ID] = client
    with patch.object(coord, "_ble_write_eligible", return_value=False):
        await coord._async_refresh_h6604_hdmi_signal(BOX_ID)
    await _coord({})._async_refresh_h6604_hdmi_signal(BOX_ID)
    client.async_read_hdmi_signal.assert_not_awaited()


async def test_reads_run_in_background_one_at_a_time() -> None:
    """The poll never waits on Bluetooth; a slow read isn't stacked by the next poll."""
    coord = _coord()
    started = asyncio.Event()
    release = asyncio.Event()

    async def slow(_device_id: str) -> None:
        started.set()
        await release.wait()

    tasks: list[asyncio.Task[None]] = []

    def create(_hass, coro, _name):  # type: ignore[no-untyped-def]
        task = asyncio.get_running_loop().create_task(coro)
        tasks.append(task)
        return task

    coord._config_entry.async_create_background_task = MagicMock(side_effect=create)
    with patch.object(coord, "_async_refresh_h6604_hdmi_signal", side_effect=slow):
        coord._async_schedule_hdmi_signal_reads([BOX_ID])
        await started.wait()
        coord._async_schedule_hdmi_signal_reads([BOX_ID])
        coord._async_schedule_hdmi_signal_reads([])
        assert len(tasks) == 1
        release.set()
        await tasks[0]
    coord.async_update_listeners.assert_not_called()


async def test_cycle_notifies_only_on_availability_change() -> None:
    """A reading that goes stale during a cycle is published; an unchanged cycle isn't."""
    coord = _coord()
    coord._apply_h6604_hdmi_signal(BOX_ID, True)
    coord.async_update_listeners.reset_mock()
    with patch.object(coord, "_async_refresh_h6604_hdmi_signal", AsyncMock()):
        await coord._async_read_hdmi_signals([BOX_ID])
        coord.async_update_listeners.assert_not_called()
        with patch.object(coord, "hdmi_signal_available", side_effect=[True, False]):
            await coord._async_read_hdmi_signals([BOX_ID])
    coord.async_update_listeners.assert_called_once()


async def test_unload_cancels_a_blocked_read_before_stopping_ble() -> None:
    """Shutdown doesn't wait out a read that holds the device lock."""
    coord = _coord()
    blocked = asyncio.Event()

    async def hang() -> None:
        blocked.set()
        await asyncio.Event().wait()

    coord._hdmi_read_task = asyncio.get_running_loop().create_task(hang())
    await blocked.wait()
    ble = MagicMock(spec=GoveeBLEDevice)
    ble.stop = AsyncMock()
    coord._ble_devices[BOX_ID] = ble
    coord._api_client.close = AsyncMock()
    async with asyncio.timeout(1):
        await coord.async_shutdown()
    assert coord._hdmi_read_task is None
    ble.stop.assert_awaited_once()


def test_enrollment_registers_hdmi_callback() -> None:
    """The advert handler wires the box's reads and pushes into coordinator state."""
    from custom_components.govee.ble_advertisement import BleAdvertisementHandler

    coord = _coord()
    info = MagicMock()
    info.name = "Govee_H6604_1A2B"
    info.address = "A4:C1:38:5D:1A:2B"
    bt = MagicMock()
    bt.async_scanner_count.return_value = 1
    with (
        patch("custom_components.govee.ble_advertisement.bt_component", bt, create=True),
        patch(
            "custom_components.govee.ble_advertisement.BLE_COMMAND_SUPPORTED_MODELS",
            BLE_COMMAND_SUPPORTED_MODELS,
            create=True,
        ),
        patch("custom_components.govee.ble_advertisement.SEGMENTED_MODELS", frozenset(), create=True),
        patch("custom_components.govee.ble_advertisement.GoveeBLEDevice", GoveeBLEDevice, create=True),
    ):
        BleAdvertisementHandler(coord).handle_advertisement(info)
    coord._ble_devices[BOX_ID]._on_v1_report(PUSH_DARK)
    assert coord.hdmi_signal(BOX_ID) is False


async def test_entity_created_only_with_option_and_follows_ble() -> None:
    """The binary sensor exists only with the option and its availability follows Bluetooth."""
    from custom_components.govee.binary_sensor import async_setup_entry

    async def entities(coord):  # type: ignore[no-untyped-def]
        entry = MagicMock()
        entry.runtime_data = coord
        entry.options = {}
        coord.register_leak_hubs = MagicMock()
        added: list = []
        with patch.object(type(coord), "leak_sensors", new={}, create=True):
            await async_setup_entry(MagicMock(), entry, lambda e: added.extend(e))
        return [e for e in added if isinstance(e, GoveeHdmiSignalBinarySensor)]

    assert await entities(_coord({})) == []
    coord = _coord()
    sensors = await entities(coord)
    assert len(sensors) == 1
    sensor = sensors[0]
    assert sensor.unique_id == f"{BOX_ID}_hdmi_signal"
    assert sensor.is_on is None
    coord._apply_h6604_hdmi_signal(BOX_ID, True)
    assert sensor.is_on is True
    assert sensor.available is True
    with patch.object(coord._transport, "get", return_value=None):
        assert sensor.available is False


def test_fixture_frames_are_checksummed() -> None:
    """The captured fixtures are internally consistent."""
    for frame in (READ_PICTURE, READ_DARK, PUSH_PICTURE, PUSH_DARK):
        assert build_packet(list(frame[:19])) == frame
