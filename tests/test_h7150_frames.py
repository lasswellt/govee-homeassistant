"""H7150 dehumidifier: bucket switch and live temperature/humidity from AWS IoT status frames.

The H7150's OpenAPI ``waterFullEvent`` push is edge-only, never cleared, and
on some accounts stops arriving for days, so the water-tank sensor could miss
a full bucket entirely. The status push it sends every few minutes carries
the bucket switch as a live flag instead: byte 5 of the ``aa 17`` frame reads
``0x01`` while the bucket is full or pulled out and ``0x00`` once it is back.

Captured live with ``govee.request_status`` bursts every 10 s while the
bucket was pulled for about 76 s: byte 5 was the only byte that changed in any
frame, and the checksum followed it. Every frame below is verbatim from that
capture (or the minutes around it).

The same push carries the H7151/H7152 packed temperature/humidity value, but
as ``aa 10 01`` instead of ``aa 10 81``. Captured readings sat close to a room
sensor next to the unit (unit 21.5 degC / 56.6 % while running; room 22.7 degC
/ 55-57 %), drifting up while the compressor was off.
"""

from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest

from custom_components.govee.coordinator import GoveeCoordinator
from custom_components.govee.models import GoveeCapability, GoveeDevice, GoveeDeviceState
from custom_components.govee.models.device import (
    CAPABILITY_EVENT,
    CAPABILITY_ON_OFF,
    DEVICE_TYPE_DEHUMIDIFIER,
    INSTANCE_POWER,
)
from custom_components.govee.transport_health import TransportHealthTracker

H7150_ID = "AA:BB:CC:DD:EE:FF:71:50"
H7151_ID = "AA:BB:CC:DD:EE:FF:71:51"
H7152_ID = "AA:BB:CC:DD:EE:FF:71:52"

# Bucket in place / pulled out — verbatim, 2 s apart in the capture.
FRAME_TANK_IN = bytes.fromhex("aa170100000000000000000000000000000000bc")
FRAME_TANK_OUT = bytes.fromhex("aa170100000100000000000000000000000000bd")

# Live climate frames (verbatim): running, just after the compressor stopped,
# and 20 min later with the compressor off.
FRAME_CLIMATE_RUNNING = bytes.fromhex("aa1001035da60000000000000000000000000043")
FRAME_CLIMATE_STOPPED = bytes.fromhex("aa1001034a0e00000000000000000000000000fc")
FRAME_CLIMATE_IDLE = bytes.fromhex("aa1001038cad0000000000000000000000000099")

# The rest of a real H7150 push, unchanged across the whole capture.
FRAMES_REST = [
    bytes.fromhex("aa120000000000000000000000000000000000b8"),
    bytes.fromhex("aa110000000000000000000000000000000000bb"),
    bytes.fromhex("aa050103000000000000000000000000000000ad"),
    bytes.fromhex("aa05030100157c000000000000000000000000c4"),
    bytes.fromhex("aa050003000000000000000000000000000000ac"),
    bytes.fromhex("aa1f0200000000000000000000000000000000b7"),
    bytes.fromhex("aa1601ffffffff000000000000000000000000bd"),
]

# H7152 frames (verbatim from test_pump_state / test_h7152_temperature_humidity): its
# aa 17 frame keeps the pump fault at byte 12 and must not drive the tank flag.
FRAME_H7152_PUMP_FAULT = bytes.fromhex("aa170000000000000000000001000000000000bc")
FRAME_H7152_CLIMATE = bytes.fromhex("aa1081036db000000000000000000000000000e5")


def _dehumidifier(device_id: str, sku: str) -> GoveeDevice:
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


def _push(*frames: bytes) -> dict:
    return {"onOff": 0, "result": 1, "_op_frames": [frame.hex() for frame in frames]}


def _coordinator() -> GoveeCoordinator:
    coordinator = GoveeCoordinator.__new__(GoveeCoordinator)
    devices = [
        _dehumidifier(H7150_ID, "H7150"),
        _dehumidifier(H7151_ID, "H7151"),
        _dehumidifier(H7152_ID, "H7152"),
    ]
    coordinator._devices = {d.device_id: d for d in devices}
    coordinator._states = {d.device_id: GoveeDeviceState.create_empty(d.device_id) for d in devices}
    coordinator._transport = TransportHealthTracker()
    coordinator.async_set_updated_data = MagicMock()
    coordinator._config_entry = MagicMock(options={})
    coordinator._bff_thermometer_ids = set()
    coordinator._display_fahrenheit = {}
    coordinator._water_full_changed_at = {}
    return coordinator


class TestDeviceSupport:
    def test_h7150_supports_tank_frame(self):
        assert _dehumidifier(H7150_ID, "H7150").supports_tank_frame is True

    @pytest.mark.parametrize("sku", ["H7151", "H7152"])
    def test_other_dehumidifiers_do_not(self, sku):
        assert _dehumidifier(H7151_ID, sku).supports_tank_frame is False

    @pytest.mark.parametrize(("sku", "subtype"), [("H7150", 0x01), ("H7151", 0x81), ("H7152", 0x81), ("h7150", 0x01)])
    def test_climate_subtype(self, sku, subtype):
        assert _dehumidifier(H7150_ID, sku).frame_climate_subtype == subtype

    def test_no_climate_subtype_for_other_devices(self):
        device = GoveeDevice(
            device_id="AA:BB:CC:DD:EE:FF:60:54",
            sku="H6054",
            name="Lamp",
            device_type="devices.types.light",
            capabilities=(GoveeCapability(type=CAPABILITY_ON_OFF, instance=INSTANCE_POWER),),
        )
        assert device.frame_climate_subtype is None
        assert device.supports_tank_frame is False

    def test_h7150_gets_temperature_and_humidity_sensors(self):
        device = _dehumidifier(H7150_ID, "H7150")
        assert device.supports_temperature_sensor is True
        assert device.supports_humidity_sensor is True


class TestUpdateWaterFullFromFrames:
    def test_bucket_out(self):
        state = GoveeDeviceState.create_empty(H7150_ID)
        assert state.update_water_full_from_frames([*FRAMES_REST, FRAME_TANK_OUT]) is True
        assert state.water_full is True

    def test_bucket_in(self):
        state = GoveeDeviceState.create_empty(H7150_ID)
        state.water_full = True
        assert state.update_water_full_from_frames([*FRAMES_REST, FRAME_TANK_IN]) is True
        assert state.water_full is False

    def test_no_aa17_frame_leaves_state(self):
        state = GoveeDeviceState.create_empty(H7150_ID)
        state.water_full = True
        assert state.update_water_full_from_frames(FRAMES_REST) is False
        assert state.water_full is True

    def test_short_frame_is_ignored(self):
        state = GoveeDeviceState.create_empty(H7150_ID)
        assert state.update_water_full_from_frames([bytes.fromhex("aa1701000001")[:5]]) is False
        assert state.water_full is None

    def test_unknown_value_is_left_alone(self):
        state = GoveeDeviceState.create_empty(H7150_ID)
        state.water_full = False
        unknown = bytes.fromhex("aa170100000200000000000000000000000000be")  # synthetic: not seen yet
        assert state.update_water_full_from_frames([unknown]) is False
        assert state.water_full is False


class TestH7150ClimateFrame:
    @pytest.mark.parametrize(
        ("frame", "celsius", "humidity"),
        [
            (FRAME_CLIMATE_RUNNING, 22.0, 58.2),
            (FRAME_CLIMATE_STOPPED, 21.5, 56.6),
            (FRAME_CLIMATE_IDLE, 23.2, 62.1),
        ],
    )
    def test_decodes_with_subtype_01(self, frame, celsius, humidity):
        state = GoveeDeviceState.create_empty(H7150_ID)
        assert state.update_temperature_from_frames([*FRAMES_REST, frame], 0x01) is True
        assert state.sensor_temperature == celsius
        assert state.sensor_humidity == humidity

    def test_default_subtype_ignores_aa1001(self):
        """The H7151/H7152 decoder (default 0x81) must not pick up an ``aa 10 01`` frame."""
        state = GoveeDeviceState.create_empty(H7152_ID)
        assert state.update_temperature_from_frames([FRAME_CLIMATE_RUNNING]) is False
        assert state.sensor_temperature is None

    def test_subtype_01_ignores_aa1081(self):
        state = GoveeDeviceState.create_empty(H7150_ID)
        assert state.update_temperature_from_frames([FRAME_H7152_CLIMATE], 0x01) is False
        assert state.sensor_humidity is None


class TestCoordinatorPush:
    def test_push_applies_climate_and_tank(self):
        coordinator = _coordinator()
        coordinator._on_mqtt_state_update(H7150_ID, _push(*FRAMES_REST, FRAME_CLIMATE_STOPPED, FRAME_TANK_OUT))
        state = coordinator._states[H7150_ID]
        assert state.sensor_temperature == 21.5
        assert state.sensor_humidity == 56.6
        assert state.water_full is True
        assert coordinator.water_full_changed_at(H7150_ID) is not None
        coordinator.async_set_updated_data.assert_called_once()

    def test_bucket_back_clears_the_sensor(self):
        coordinator = _coordinator()
        coordinator._on_mqtt_state_update(H7150_ID, _push(*FRAMES_REST, FRAME_TANK_OUT))
        out_at = coordinator.water_full_changed_at(H7150_ID)
        coordinator._on_mqtt_state_update(H7150_ID, _push(*FRAMES_REST, FRAME_TANK_IN))
        assert coordinator._states[H7150_ID].water_full is False
        assert coordinator.water_full_changed_at(H7150_ID) >= out_at

    def test_unchanged_flag_does_not_restamp(self):
        coordinator = _coordinator()
        seeded = datetime(2026, 1, 1, tzinfo=timezone.utc)
        coordinator._states[H7150_ID].water_full = False
        coordinator._water_full_changed_at[H7150_ID] = seeded
        coordinator._on_mqtt_state_update(H7150_ID, _push(*FRAMES_REST, FRAME_TANK_IN))
        assert coordinator.water_full_changed_at(H7150_ID) == seeded

    def test_identical_push_notifies_nobody(self):
        """The 5-minute status push repeats the same frames: no listener wake-up, no restamp."""
        coordinator = _coordinator()
        coordinator._on_mqtt_state_update(H7150_ID, _push(*FRAMES_REST, FRAME_CLIMATE_IDLE, FRAME_TANK_OUT))
        stamped = coordinator.water_full_changed_at(H7150_ID)
        coordinator.async_set_updated_data.reset_mock()
        coordinator._on_mqtt_state_update(H7150_ID, _push(*FRAMES_REST, FRAME_CLIMATE_IDLE, FRAME_TANK_OUT))
        coordinator.async_set_updated_data.assert_not_called()
        assert coordinator.water_full_changed_at(H7150_ID) == stamped

    def test_status_push_clears_a_latched_event(self):
        """A waterFullEvent latch (bucket pulled to empty it) ends at the next status push with the bucket back."""
        coordinator = _coordinator()
        state_list = [{"name": "waterFull", "value": 1, "message": "Water bucket is full or has been pulled out"}]
        coordinator._on_openapi_event(H7150_ID, "H7150", "waterFullEvent", state_list)
        assert coordinator._states[H7150_ID].water_full is True
        coordinator._on_mqtt_state_update(H7150_ID, _push(*FRAMES_REST, FRAME_TANK_IN))
        assert coordinator._states[H7150_ID].water_full is False

    def test_push_without_aa17_keeps_the_tank_state(self):
        coordinator = _coordinator()
        coordinator._states[H7150_ID].water_full = True
        coordinator._on_mqtt_state_update(H7150_ID, _push(*FRAMES_REST, FRAME_CLIMATE_IDLE))
        assert coordinator._states[H7150_ID].water_full is True
        assert H7150_ID not in coordinator._water_full_changed_at

    def test_h7152_aa17_does_not_touch_the_tank(self):
        coordinator = _coordinator()
        coordinator._on_mqtt_state_update(H7152_ID, _push(FRAME_H7152_PUMP_FAULT, FRAME_H7152_CLIMATE))
        state = coordinator._states[H7152_ID]
        assert state.water_full is None
        assert state.pump_state is True
        assert state.sensor_temperature == 22.4

    def test_h7151_aa1001_is_not_decoded(self):
        coordinator = _coordinator()
        coordinator._on_mqtt_state_update(H7151_ID, _push(FRAME_CLIMATE_RUNNING, FRAME_TANK_OUT))
        state = coordinator._states[H7151_ID]
        assert state.sensor_temperature is None
        assert state.water_full is None
