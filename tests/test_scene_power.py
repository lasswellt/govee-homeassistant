"""A scene or DIY scene sent to a light that is off shows the light on.

The light switches itself on when it gets a scene, but Home Assistant kept the
power-off state until the next poll. An automation that started an effect and
then restored "off" was skipped as a no-op and left the light on.
"""

from __future__ import annotations

from custom_components.govee.coordinator import GoveeCoordinator
from custom_components.govee.models import GoveeCapability, GoveeDevice
from custom_components.govee.models.commands import DIYSceneCommand, SceneCommand
from custom_components.govee.models.state import GoveeDeviceState
from tests.test_cov_coordinator_control import _add, _coordinator

LAMP_ID = "AA:BB:CC:DD:EE:FF:60:76"

# Developer-API capabilities of an H6076 floor lamp (power, scenes, DIY scenes).
_CAPS = (
    GoveeCapability(type="devices.capabilities.on_off", instance="powerSwitch", parameters={}),
    GoveeCapability(type="devices.capabilities.dynamic_scene", instance="lightScene", parameters={}),
    GoveeCapability(type="devices.capabilities.dynamic_scene", instance="diyScene", parameters={}),
)


def _lamp_off() -> tuple[GoveeCoordinator, GoveeDeviceState]:
    coord = _coordinator()
    device = GoveeDevice(
        device_id=LAMP_ID, sku="H6076", name="Lamp", device_type="devices.types.light", capabilities=_CAPS
    )
    state = GoveeDeviceState.create_empty(LAMP_ID)
    state.power_state = False
    return coord, _add(coord, device, state)


def test_scene_turns_power_on() -> None:
    coord, state = _lamp_off()
    coord._apply_optimistic_update(LAMP_ID, SceneCommand(scene_id=1234, scene_name="Tension"))
    assert state.power_state is True
    assert state.active_scene == "1234"


def test_diy_scene_turns_power_on() -> None:
    coord, state = _lamp_off()
    coord._apply_optimistic_update(LAMP_ID, DIYSceneCommand(scene_id=5678, scene_name="F1 Yellow DIY"))
    assert state.power_state is True
    assert state.active_diy_scene == "5678"
