"""H6093 Star Light Projector speaker volume (#366).

The Platform API has no capability for the projector's speaker, so a
"Volume" number sends the app's ptReal frame ``33 32 <1-100>``. The device
reports the volume in byte 6 of the ``aa 34`` frame it carries in every AWS
IoT status push, so the number follows changes made in the app. The frames
below are the reporter's captures from a real H6093 (BLE/WiFi FW 1.00.16).
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.components.number import NumberExtraStoredData
from homeassistant.const import PERCENTAGE
from homeassistant.exceptions import HomeAssistantError

from custom_components.govee import number as number_mod
from custom_components.govee.api.ble_packet import build_packet, build_sound_volume_ptreal
from custom_components.govee.const import SOUND_VOLUME_SKUS
from custom_components.govee.coordinator import GoveeCoordinator
from custom_components.govee.models import GoveeCapability, GoveeDevice, GoveeDeviceState
from custom_components.govee.models.device import CAPABILITY_ON_OFF, DEVICE_TYPE_LIGHT, INSTANCE_POWER
from custom_components.govee.transport_health import TransportHealthTracker
from tests.test_cov_coordinator_control import _add, _coordinator

ROOT = Path(__file__).resolve().parent.parent / "custom_components/govee"
DEV = "AA:BB:CC:DD:EE:FF:60:93"

# ``aa 34`` frames captured while changing the volume in the app (#366).
FRAME_22 = bytes.fromhex("aa34ee3ca00516c0f0da00000000000000000015")
FRAME_1 = bytes.fromhex("aa34ee3ca00501c0f0d40000000000000000000c")
FRAME_50 = bytes.fromhex("aa34ee3ca00532c0f0d300000000000000000038")
FRAME_50_TIMER_OFF = bytes.fromhex("aa34ee3ca0053240f0f00000000000000000009b")
FRAME_30 = bytes.fromhex("aa34ee3ca0051e40f0f0000000000000000000b7")
FRAME_10 = bytes.fromhex("aa34ee3ca0050a40f0f0000000000000000000a3")
FRAME_24_FOREST = bytes.fromhex("aa34ee1ca0051840f0f000000000000000000091")
# After the app's stop button: byte 4 bit 7 clear, byte 6 reads 01.
FRAME_STOPPED = bytes.fromhex("aa34ee1c20000140f0f00000000000000000000d")


def _device(sku: str = "H6093", device_id: str = DEV) -> GoveeDevice:
    return GoveeDevice(
        device_id=device_id,
        sku=sku,
        name="Star projector",
        device_type=DEVICE_TYPE_LIGHT,
        capabilities=(GoveeCapability(type=CAPABILITY_ON_OFF, instance=INSTANCE_POWER, parameters={}),),
    )


class TestFrame:
    @pytest.mark.parametrize(
        ("volume", "byte"), [(1, 0x01), (10, 0x0A), (100, 0x64), (0, 0x01), (-5, 0x01), (150, 0x64)]
    )
    def test_frame_bytes(self, volume, byte):
        assert build_sound_volume_ptreal(volume) == [0x33, 0x32, byte]

    def test_packet_matches_the_device_test(self):
        # The exact packet that set the reporter's H6093 to 10 %.
        assert build_packet(build_sound_volume_ptreal(10)).hex() == "33320a" + "00" * 16 + "0b"


class TestSupport:
    def test_h6093_supports_it(self):
        assert "H6093" in SOUND_VOLUME_SKUS
        assert _device().supports_sound_volume is True
        assert _device("h6093").supports_sound_volume is True

    def test_other_skus_do_not(self):
        assert _device("H6094").supports_sound_volume is False

    def test_groups_do_not(self):
        assert replace(_device(), is_group=True).supports_sound_volume is False


class TestStateParse:
    @pytest.mark.parametrize(
        ("frame", "volume"),
        [
            (FRAME_22, 22),
            (FRAME_1, 1),
            (FRAME_50, 50),
            (FRAME_50_TIMER_OFF, 50),
            (FRAME_30, 30),
            (FRAME_10, 10),
            (FRAME_24_FOREST, 24),
        ],
    )
    def test_volume_from_the_captured_frames(self, frame, volume):
        state = GoveeDeviceState.create_empty(DEV)
        assert state.update_sound_volume_from_frames([bytes.fromhex("aa0501"), frame]) is True
        assert state.sound_volume == volume

    def test_a_stopped_frame_keeps_the_last_volume(self):
        state = GoveeDeviceState.create_empty(DEV)
        state.sound_volume = 30
        assert state.update_sound_volume_from_frames([FRAME_STOPPED]) is False
        assert state.sound_volume == 30

    def test_bad_checksum_length_or_opcode_is_ignored(self):
        state = GoveeDeviceState.create_empty(DEV)
        bad_checksum = FRAME_50[:19] + b"\x00"
        other_opcode = bytes([0xAA, 0x30]) + FRAME_50[2:]
        assert state.update_sound_volume_from_frames([bad_checksum, FRAME_50[:19], other_opcode, b""]) is False
        assert state.sound_volume is None

    @pytest.mark.parametrize("volume", [0, 101])
    def test_out_of_range_volume_is_ignored(self, volume):
        body = bytearray(FRAME_50[:19])
        body[6] = volume
        checksum = 0
        for byte in body:
            checksum ^= byte
        state = GoveeDeviceState.create_empty(DEV)
        assert state.update_sound_volume_from_frames([bytes(body) + bytes([checksum])]) is False
        assert state.sound_volume is None


def _push_coordinator(sku: str) -> GoveeCoordinator:
    coordinator = GoveeCoordinator.__new__(GoveeCoordinator)
    coordinator._devices = {DEV: _device(sku)}
    coordinator._states = {DEV: GoveeDeviceState.create_empty(DEV)}
    coordinator._transport = TransportHealthTracker()
    coordinator._cloud_power = {}
    coordinator._lan_contradicted_power = {}
    coordinator.async_set_updated_data = MagicMock()
    return coordinator


class TestCoordinatorPush:
    def test_h6093_push_reads_the_volume(self):
        coordinator = _push_coordinator("H6093")

        coordinator._on_mqtt_state_update(DEV, {"onOff": 1, "_op_frames": [FRAME_30.hex()]})

        assert coordinator._states[DEV].sound_volume == 30
        coordinator.async_set_updated_data.assert_called_once()

    def test_other_sku_ignores_the_frame(self):
        coordinator = _push_coordinator("H6094")

        coordinator._on_mqtt_state_update(DEV, {"onOff": 1, "_op_frames": [FRAME_30.hex()]})

        assert coordinator._states[DEV].sound_volume is None


class TestPollPreservesVolume:
    def _coordinator(self, fresh: GoveeDeviceState, existing: GoveeDeviceState) -> GoveeCoordinator:
        coordinator = GoveeCoordinator.__new__(GoveeCoordinator)
        coordinator._devices = {DEV: _device()}
        coordinator._states = {DEV: existing}
        coordinator._transport = TransportHealthTracker()
        coordinator._cloud_power = {}
        coordinator._lan_contradicted_power = {}
        coordinator._bff_thermometer_ids = set()
        coordinator._ble_only_ids = set()
        coordinator._lan_devices = {}
        coordinator._sensor_reading_changed_at = {}
        coordinator.update_interval = None
        coordinator._api_client = MagicMock()
        coordinator._api_client.get_device_state = AsyncMock(return_value=fresh)
        return coordinator

    @pytest.mark.asyncio
    async def test_the_reported_volume_survives_a_poll(self):
        existing = GoveeDeviceState.create_empty(DEV)
        existing.update_sound_volume_from_frames([FRAME_22])
        fresh = GoveeDeviceState.create_empty(DEV)
        fresh.power_state = True
        coordinator = self._coordinator(fresh, existing)

        result = await coordinator._fetch_device_state(DEV, coordinator._devices[DEV])

        assert result is fresh
        assert fresh.sound_volume == 22


class TestCoordinatorWrite:
    @pytest.mark.asyncio
    async def test_sends_the_frame_and_keeps_the_value(self):
        coord = _coordinator()
        state = _add(coord, _device())
        coord.async_send_raw_ptreal = AsyncMock(return_value=True)

        assert await coord.async_set_sound_volume(DEV, 10) is True
        coord.async_send_raw_ptreal.assert_awaited_once_with(DEV, bytes([0x33, 0x32, 0x0A]))
        assert state.sound_volume == 10

    @pytest.mark.asyncio
    async def test_clamps_the_value(self):
        coord = _coordinator()
        state = _add(coord, _device())
        coord.async_send_raw_ptreal = AsyncMock(return_value=True)

        assert await coord.async_set_sound_volume(DEV, 0) is True
        coord.async_send_raw_ptreal.assert_awaited_once_with(DEV, bytes([0x33, 0x32, 0x01]))
        assert state.sound_volume == 1

    @pytest.mark.asyncio
    async def test_without_a_state_still_sends(self):
        coord = _coordinator()
        _add(coord, _device())
        del coord._states[DEV]
        coord.async_send_raw_ptreal = AsyncMock(return_value=True)

        assert await coord.async_set_sound_volume(DEV, 40) is True
        assert DEV not in coord._states

    @pytest.mark.asyncio
    async def test_a_failed_send_keeps_the_old_value(self):
        coord = _coordinator()
        state = _add(coord, _device())
        state.sound_volume = 30
        coord.async_send_raw_ptreal = AsyncMock(return_value=False)

        assert await coord.async_set_sound_volume(DEV, 10) is False
        assert state.sound_volume == 30

    @pytest.mark.asyncio
    async def test_refuses_unsupported_or_unknown_devices(self):
        coord = _coordinator()
        _add(coord, _device("H6094"))
        coord.async_send_raw_ptreal = AsyncMock(return_value=True)

        assert await coord.async_set_sound_volume(DEV, 10) is False
        assert await coord.async_set_sound_volume("nope", 10) is False
        coord.async_send_raw_ptreal.assert_not_awaited()


def _number(sent: bool = True, state: GoveeDeviceState | None = None) -> number_mod.GoveeSoundVolumeNumber:
    coordinator = MagicMock()
    coordinator.async_set_sound_volume = AsyncMock(return_value=sent)
    coordinator.get_state = MagicMock(return_value=state)
    entity = number_mod.GoveeSoundVolumeNumber(coordinator, _device())
    entity.hass = MagicMock()
    entity.async_write_ha_state = MagicMock()
    return entity


class TestNumber:
    @pytest.mark.asyncio
    async def test_created_for_h6093_only(self):
        projector, other = _device(), _device("H6094", device_id="AA:BB:CC:DD:EE:FF:60:94")
        coordinator = MagicMock()
        coordinator.devices = {projector.device_id: projector, other.device_id: other}
        entry = MagicMock()
        entry.runtime_data = coordinator
        entry.options = {}
        added: list = []
        await number_mod.async_setup_entry(MagicMock(), entry, added.extend)

        volumes = [e for e in added if isinstance(e, number_mod.GoveeSoundVolumeNumber)]
        assert [e._device_id for e in volumes] == [projector.device_id]
        assert volumes[0].unique_id == f"{DEV}_sound_volume"
        assert (volumes[0].native_min_value, volumes[0].native_max_value, volumes[0].native_step) == (1, 100, 1)
        assert volumes[0].native_unit_of_measurement == PERCENTAGE

    def test_reads_the_reported_volume(self):
        state = GoveeDeviceState.create_empty(DEV)
        state.sound_volume = 22
        entity = _number(state=state)
        entity._attr_native_value = 80.0
        assert entity.native_value == 22

    def test_falls_back_without_a_report(self):
        entity = _number(state=GoveeDeviceState.create_empty(DEV))
        entity._attr_native_value = 80.0
        assert entity.native_value == 80

    @pytest.mark.asyncio
    async def test_set_sends_and_keeps_the_value(self):
        entity = _number()
        await entity.async_set_native_value(42.4)

        entity.coordinator.async_set_sound_volume.assert_awaited_once_with(DEV, 42)
        assert entity.native_value == 42
        entity.async_write_ha_state.assert_called_once()

    @pytest.mark.asyncio
    async def test_failed_send_raises_and_keeps_the_old_value(self):
        entity = _number(sent=False)
        with pytest.raises(HomeAssistantError):
            await entity.async_set_native_value(50)
        assert entity.native_value is None
        entity.async_write_ha_state.assert_not_called()

    @pytest.mark.asyncio
    @pytest.mark.parametrize(("stored", "expected"), [(30.0, 30.0), (150.0, 100.0), (0.0, 1.0), (None, None)])
    async def test_restores_the_last_value(self, stored, expected):
        entity = _number()
        data = (
            None
            if stored is None
            else NumberExtraStoredData(
                native_max_value=100,
                native_min_value=1,
                native_step=1,
                native_unit_of_measurement=PERCENTAGE,
                native_value=stored,
            )
        )
        entity.async_get_last_number_data = AsyncMock(return_value=data)
        await entity.async_added_to_hass()
        assert entity.native_value == expected


def test_name_and_icon_exist_for_every_language():
    icons = json.loads((ROOT / "icons.json").read_text())
    assert icons["entity"]["number"]["govee_sound_volume"]["default"].startswith("mdi:")
    for path in [ROOT / "strings.json", *sorted((ROOT / "translations").glob("*.json"))]:
        strings = json.loads(path.read_text())
        assert strings["entity"]["number"]["govee_sound_volume"]["name"], path.name
