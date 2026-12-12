"""H717A app changes arrive as ``multiSync``; they reach the kettle code, not the hub decoder.

Changing keep warm, a mode or the schedule in the Govee app makes the H717A
send a ``multiSync`` message with only the changed frames. The MQTT client
handed every ``multiSync`` to the leak-hub / presence decoder and returned,
so the kettle never saw them, and its ``aa 01`` frames were read as mmWave
occupancy. A kettle's ``multiSync`` now goes down the normal state path with
its frames; the multiSync diagnostics buffer still records them.
"""

from __future__ import annotations

import base64
import json
from unittest.mock import MagicMock

from homeassistant.core import HomeAssistant

from custom_components.govee.api.auth import GoveeIotCredentials
from custom_components.govee.api.mqtt import GoveeAwsIotClient

from .kettle_samples import (
    H717A_AA01,
    H717A_DEVICE_ID,
    H717A_MULTISYNC_KEEP_WARM_OFF,
    H717A_MULTISYNC_KEEP_WARM_ON,
)
from .test_kettle_cloud_controls import _coordinator

KEEP_WARM_ON = "aa2201001e001e00000000000000000000000089"
KEEP_WARM_OFF = "aa2200001e001e00000000000000000000000088"


def _client(kettle: bool | None) -> tuple[GoveeAwsIotClient, MagicMock]:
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
    on_state_update = MagicMock()
    is_kettle = None if kettle is None else (lambda _device_id: kettle)
    return GoveeAwsIotClient(creds, on_state_update=on_state_update, is_kettle=is_kettle), on_state_update


def _message(payload: dict) -> MagicMock:
    message = MagicMock()
    message.topic = "GA/account"
    message.payload = json.dumps(payload).encode()
    return message


def _with_frame(payload: dict, frame_hex: str) -> dict:
    return {**payload, "op": {"command": [base64.b64encode(bytes.fromhex(frame_hex)).decode()]}}


class TestClient:
    async def test_kettle_multisync_reaches_the_state_callback(self):
        client, on_state_update = _client(kettle=True)
        await client._handle_message(_message(H717A_MULTISYNC_KEEP_WARM_ON))
        on_state_update.assert_called_once()
        device_id, state = on_state_update.call_args.args
        assert device_id == H717A_DEVICE_ID
        assert state["_op_frames"] == [KEEP_WARM_ON]
        assert state["sta"] == {"setTem": 20500, "temp_ctrlerr": 0}
        # Still in the multiSync diagnostics buffer.
        assert [rec["hex"] for rec in client.recent_multisync] == [KEEP_WARM_ON]

    async def test_kettle_aa01_is_not_presence(self):
        client, on_state_update = _client(kettle=True)
        await client._handle_message(_message(_with_frame(H717A_MULTISYNC_KEEP_WARM_ON, H717A_AA01)))
        states = [call.args[1] for call in on_state_update.call_args_list]
        assert all("triSta" not in state for state in states)
        assert states[0]["_op_frames"] == [H717A_AA01]

    async def test_other_devices_keep_the_hub_decoder(self):
        """Without the kettle answer (or for a hub) an aa 01 frame is still a presence report."""
        for kettle in (None, False):
            client, on_state_update = _client(kettle=kettle)
            await client._handle_message(_message(_with_frame(H717A_MULTISYNC_KEEP_WARM_ON, H717A_AA01)))
            # Byte 16 is the H5127's occupancy flag (00 here): the old path, unchanged.
            assert [call.args[1] for call in on_state_update.call_args_list] == [{"triSta": 0}]


class TestCoordinator:
    def test_coordinator_tells_the_client_its_kettles(self, hass: HomeAssistant):
        coordinator = _coordinator(hass)
        assert coordinator._mqtt_is_kettle(H717A_DEVICE_ID) is True
        assert coordinator._mqtt_is_kettle("unknown") is False

    async def test_keep_warm_on_then_off_is_recorded(self, hass: HomeAssistant):
        coordinator = _coordinator(hass)
        client = GoveeAwsIotClient(
            _client(kettle=None)[0]._credentials,
            on_state_update=coordinator._on_mqtt_state_update,
            is_kettle=coordinator._mqtt_is_kettle,
        )
        state = coordinator._states[H717A_DEVICE_ID]
        power = state.power_state
        await client._handle_message(_message(H717A_MULTISYNC_KEEP_WARM_ON))
        await client._handle_message(_message(H717A_MULTISYNC_KEEP_WARM_OFF))
        recent = [entry["frame"] for entry in coordinator.kettles.recent_frames(H717A_DEVICE_ID)]
        assert recent == [KEEP_WARM_ON, KEEP_WARM_OFF]
        assert state.power_state == power  # a multiSync carries no onOff
