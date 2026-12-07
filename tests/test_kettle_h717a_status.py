"""H717A kettle: its status frames are decoded, nothing else (#339).

The H717A sends its heating status (``aa 19``) as a ``multiSync`` message and
its other status frames in its status push, all in the H7175 layout. Its
``aa 05`` mode and preset frames differ (a preset is one byte, whole °F), so
its mode, targets and temperatures stay on the cloud poll.
"""

from __future__ import annotations

import base64
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from custom_components.govee.api.auth import GoveeIotCredentials
from custom_components.govee.api.mqtt import GoveeAwsIotClient
from custom_components.govee.coordinator import GoveeCoordinator
from custom_components.govee.kettle.manager import KettleManager
from custom_components.govee.models import GoveeDevice, GoveeDeviceState

from .kettle_samples import DEVICE_ID, H7175_DEVICE, H7175_STATE

# Captured on an H717A (MCU 1.00.42, Wi-Fi 1.00.09): the three multiSync
# messages of a boil reaching its target, two seconds apart (verbatim).
H717A_BOIL_MULTISYNC = [
    "aa190300000000000000000000000000000000b0",
    "aa190400000000000000000000000000000000b7",
    "aa190200000000000000000000000000000000b1",
]

# The same kettle's status push, idle on its base (verbatim, diagnostics).
H717A_MQTT = {
    "onOff": 0,
    "sta": {"setTem": 21200, "temp_ctrlerr": 0},
    "result": 1,
    "_op_frames": [
        "aa1f0800000000000000000000000000000000bd",
        "aa1f0601000000000000000000000000000000b2",
        "aa050001000000000000000000000000000000ae",
        "aa0501d40000000000000000000000000000007a",
        "aa0502d400000000000000000000000000000079",
        "aa0503b400000000000000000000000000000018",
        "aa0504c300000000000000000000000000000068",
        "aa0505cd00000000000000000000000000000067",
        "aa10011c84000000000000000000000000000023",
        "aa170000000000000000000000000000000000bd",
        "aa190000000000000000000000000000000000b3",
        "aa2201001e001e00000000000000000000000089",
        "aa23000000000000000000000000000000000089",
    ],
}


def _device(sku: str = "H717A") -> GoveeDevice:
    return GoveeDevice.from_api_response({**H7175_DEVICE, "sku": sku})


def _polled() -> GoveeDeviceState:
    state = GoveeDeviceState.create_empty(DEVICE_ID)
    state.update_from_api(H7175_STATE)
    return state


def _coordinator(device: GoveeDevice | None = None) -> GoveeCoordinator:
    entry = MagicMock(entry_id="entry", options={})
    coordinator = GoveeCoordinator(
        hass=MagicMock(), config_entry=entry, api_client=MagicMock(), iot_credentials=None, poll_interval=60
    )
    coordinator._devices[DEVICE_ID] = device or _device()
    coordinator._states[DEVICE_ID] = _polled()
    coordinator.async_set_updated_data = MagicMock()
    return coordinator


def _client() -> GoveeAwsIotClient:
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
    return GoveeAwsIotClient(creds, on_state_update=MagicMock())


def _multisync(frames: list[str], sku: str = "H717A") -> dict:
    return {
        "device": DEVICE_ID,
        "sku": sku,
        "cmd": "multiSync",
        "op": {"command": [base64.b64encode(bytes.fromhex(frame)).decode() for frame in frames]},
    }


class TestDevice:
    def test_status_frames_only(self):
        assert (_device().decodes_kettle_status_frames, _device().decodes_kettle_frames) == (True, False)
        assert (_device("H7175").decodes_kettle_status_frames, _device("H7175").decodes_kettle_frames) == (True, True)
        light = GoveeDevice.from_api_response({**H7175_DEVICE, "sku": "H717A", "type": "devices.types.light"})
        assert light.decodes_kettle_status_frames is False


class TestMultiSync:
    def test_kettle_frames_go_through_the_push_path(self):
        client = _client()
        client._handle_multisync(DEVICE_ID, _multisync(H717A_BOIL_MULTISYNC[1:2]))
        client._on_state_update.assert_called_once_with(DEVICE_ID, {"_op_frames": [H717A_BOIL_MULTISYNC[1]]})
        assert [record["hex"] for record in client.recent_multisync] == [H717A_BOIL_MULTISYNC[1]]

    def test_undecodable_entries_are_skipped(self):
        client = _client()
        message = _multisync([])
        message["op"]["command"] = ["not base64!"]
        client._handle_multisync(DEVICE_ID, message)
        client._on_state_update.assert_not_called()

    def test_a_failing_callback_is_logged(self, caplog):
        client = _client()
        client._on_state_update.side_effect = RuntimeError("boom")
        client._handle_multisync(DEVICE_ID, _multisync(H717A_BOIL_MULTISYNC[:1]))
        assert "kettle multiSync callback failed" in caplog.text

    def test_other_skus_are_not_routed(self):
        """A hub's aa frames stay config reports, as before."""
        client = _client()
        client._handle_multisync(DEVICE_ID, _multisync(H717A_BOIL_MULTISYNC[1:2], sku="H5044"))
        client._on_state_update.assert_not_called()


class TestCoordinator:
    def test_the_boil_sets_the_heating_status(self):
        coordinator = _coordinator()
        seen = []
        for frame in H717A_BOIL_MULTISYNC:
            coordinator._on_mqtt_state_update(DEVICE_ID, {"_op_frames": [frame]})
            seen.append(coordinator._states[DEVICE_ID].kettle_heating_status)
        # 03 is not a documented code yet; it reads unknown.
        assert seen == [None, "reached_target", "keeping_warm"]

    def test_status_push_applies_status_frames_only(self):
        coordinator = _coordinator()
        coordinator._on_mqtt_state_update(DEVICE_ID, dict(H717A_MQTT))
        state = coordinator._states[DEVICE_ID]
        assert (state.kettle_heating_status, state.kettle_on_base) == ("idle", True)
        assert (state.kettle_keep_warm_enabled, state.kettle_keep_warm_minutes) == (True, 30)
        assert state.kettle_keep_warm_remaining == 30
        # Mode, presets and temperatures stay as polled.
        assert (state.work_mode, state.kettle_preset_temperatures) == (1, {})
        assert (state.sensor_temperature, state.kettle_target_temperature) == (91.0, 176.0)

    async def test_a_poll_keeps_the_pushed_status(self):
        coordinator = _coordinator()
        coordinator._on_mqtt_state_update(DEVICE_ID, {"_op_frames": [H717A_BOIL_MULTISYNC[1]]})
        coordinator._api_client.get_device_state = AsyncMock(return_value=_polled())
        result = await coordinator._fetch_device_state(DEVICE_ID, coordinator._devices[DEVICE_ID])
        assert result.kettle_heating_status == "reached_target"
        assert result.kettle_target_temperature == 176.0


class TestManager:
    def _manager(self) -> tuple[KettleManager, GoveeDeviceState]:
        state = _polled()
        coordinator = SimpleNamespace(
            config_entry=SimpleNamespace(options={}),
            devices={DEVICE_ID: _device()},
            get_state=lambda _id: state,
            account_temperature_unit=lambda _id: None,
        )
        return KettleManager(coordinator), state  # type: ignore[arg-type]

    def test_merge_poll_carries_push_only_fields_only(self):
        manager, state = self._manager()
        state.kettle_heating_status = "keeping_warm"
        polled = GoveeDeviceState.create_empty(DEVICE_ID)
        manager.merge_poll(DEVICE_ID, state, polled)
        assert polled.kettle_heating_status == "keeping_warm"
        assert polled.kettle_target_temperature is None  # not carried for a status-only kettle

    def test_unknown_device_stops_after_status(self):
        manager, state = self._manager()
        manager.on_push("gone", state, {"onOff": 1}, [bytes.fromhex(frame) for frame in H717A_MQTT["_op_frames"]])
        assert (state.kettle_heating_status, state.work_mode) == ("idle", 1)
