"""H60B0 floor lamp: any two of its ripple, side and bottom lights at once.

Checked on the lamp (2026-12): with the side light off, ripple and bottom stay
on together. Over the limit the lamp switches one off itself: ripple on turns
bottom off, bottom on turns ripple off, side on turns bottom off. The
integration mirrors that in the shared toggle state.
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from custom_components.govee import select as select_mod
from custom_components.govee.models import GoveeCapability, GoveeDevice, ToggleCommand
from custom_components.govee.models.device import (
    CAPABILITY_ON_OFF,
    CAPABILITY_TOGGLE,
    DEVICE_TYPE_LIGHT,
    INSTANCE_POWER,
)
from tests.test_cov_coordinator_control import _add, _coordinator

DEV = "AA:BB:CC:DD:EE:FF:60:B0"
RIPPLE, SIDE, BOTTOM = "rippleLightToggle", "sideLightToggle", "bottomLightToggle"


def _device(sku: str = "H60B0", toggles: tuple[str, ...] = (BOTTOM, RIPPLE, SIDE), **kwargs) -> GoveeDevice:
    return GoveeDevice(
        device_id=DEV,
        sku=sku,
        name="Floor lamp",
        device_type=DEVICE_TYPE_LIGHT,
        capabilities=(
            GoveeCapability(type=CAPABILITY_ON_OFF, instance=INSTANCE_POWER, parameters={}),
            *(GoveeCapability(type=CAPABILITY_TOGGLE, instance=t, parameters={}) for t in toggles),
        ),
        **kwargs,
    )


@pytest.mark.parametrize(
    ("lit", "switched_on", "goes_off"),
    [
        ({RIPPLE, BOTTOM}, BOTTOM, None),  # side off: both stay on
        ({RIPPLE, SIDE, BOTTOM}, BOTTOM, RIPPLE),
        ({BOTTOM, SIDE, RIPPLE}, RIPPLE, BOTTOM),
        ({RIPPLE, BOTTOM, SIDE}, SIDE, BOTTOM),
        ({SIDE, RIPPLE}, RIPPLE, None),
        ({SIDE, RIPPLE, "otherToggle"}, RIPPLE, None),  # unrelated toggles do not count
    ],
)
def test_the_lamp_switches_off_the_part_it_does(lit, switched_on, goes_off):
    assert _device().light_toggle_turned_off_by(switched_on, lit) == goes_off


def test_other_lamps_and_groups_have_no_limit():
    assert _device(sku="H60B3").light_toggle_turned_off_by(RIPPLE, {RIPPLE, SIDE, BOTTOM}) is None
    assert _device(is_group=True).light_toggle_turned_off_by(RIPPLE, {RIPPLE, SIDE, BOTTOM}) is None
    assert _device().light_toggle_turned_off_by("otherToggle", {RIPPLE, SIDE, BOTTOM}) is None


def test_a_part_the_lamp_does_not_advertise_does_not_count():
    assert _device(toggles=(RIPPLE, SIDE)).light_toggle_turned_off_by(SIDE, {RIPPLE, SIDE, BOTTOM}) is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("before", "switched_on", "after"),
    [
        ({RIPPLE: True, SIDE: False, BOTTOM: False}, BOTTOM, {RIPPLE: True, SIDE: False, BOTTOM: True}),
        ({RIPPLE: True, SIDE: True, BOTTOM: False}, BOTTOM, {RIPPLE: False, SIDE: True, BOTTOM: True}),
        ({RIPPLE: False, SIDE: True, BOTTOM: True}, RIPPLE, {RIPPLE: True, SIDE: True, BOTTOM: False}),
        ({RIPPLE: True, SIDE: False, BOTTOM: True}, SIDE, {RIPPLE: True, SIDE: True, BOTTOM: False}),
    ],
)
async def test_the_coordinator_mirrors_the_lamp(before, switched_on, after):
    coord = _coordinator()
    _add(coord, _device())
    coord._states[DEV].toggles.update(before)

    coord._apply_optimistic_update(DEV, ToggleCommand(toggle_instance=switched_on, enabled=True))

    assert coord._states[DEV].toggles == after


@pytest.mark.asyncio
async def test_switching_off_touches_nothing_else():
    coord = _coordinator()
    _add(coord, _device())
    coord._states[DEV].toggles.update({RIPPLE: True, SIDE: True})

    coord._apply_optimistic_update(DEV, ToggleCommand(toggle_instance=RIPPLE, enabled=False))

    assert coord._states[DEV].toggles == {RIPPLE: False, SIDE: True}


@pytest.mark.asyncio
async def test_the_light_mode_select_is_gone():
    coordinator = _coordinator()
    _add(coordinator, _device())
    added: list = []
    entry = MagicMock(runtime_data=coordinator, options={})

    await select_mod.async_setup_entry(MagicMock(), entry, added.extend)

    assert not [entity for entity in added if getattr(entity, "_attr_translation_key", None) == "govee_light_mode"]
