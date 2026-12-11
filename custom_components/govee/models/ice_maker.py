"""Ice maker (H8120) status decoding from the AWS IoT ``sta.stc`` string (#329).

The ``stc`` value is a run of space-separated groups, each a ``_``-separated
list of numbers. Owners decoded it from captures across full make, full, empty,
out-of-water, defrost and bin-removed cycles (#329). Fields below are counted
from 1, as in the issue:

- g2 is the operating state ``a_b_c_d``: ``a`` 1 making ice, 4 auto defrost,
  0 stopped; ``b`` the start or stop reason (1 bin full, 3 ice bin out);
  ``c`` 1 full, 2 out of water, 8 ice bin out.
- g5[4] is 1 while the bin is full.
- g7[14] is a bitmask of why the machine last stopped.

No field is required beyond g2: a status without it decodes to ``None``.
"""

from __future__ import annotations

from dataclasses import dataclass

H8120_LIGHT_STYLES = {0x01: "flow", 0x06: "cyberpunk", 0x07: "cadence", 0x09: "fire", 0x18: "paloma"}

ICE_MAKER_MAKING = "making"
ICE_MAKER_FULL = "full"
ICE_MAKER_NO_WATER = "no_water"
ICE_MAKER_BIN_REMOVED = "bin_removed"
ICE_MAKER_DEFROSTING = "defrosting"
ICE_MAKER_STANDBY = "standby"

ICE_MAKER_RUN_STATES: tuple[str, ...] = (
    ICE_MAKER_MAKING,
    ICE_MAKER_FULL,
    ICE_MAKER_NO_WATER,
    ICE_MAKER_BIN_REMOVED,
    ICE_MAKER_DEFROSTING,
    ICE_MAKER_STANDBY,
)

# g7[14] bits, as the #329 captures read them.
ICE_MAKER_OFF_REASON_BITS: tuple[tuple[int, str], ...] = (
    (2, "button"),
    (4, "app"),
    (8, "schedule"),
    (32, "no_water"),
    (64, "bin_removed"),
)

_G2_MAKING = 1
_G2_DEFROSTING = 4
_G2_STOP_FULL = 1
_G2_CODE_FULL = 1
_G2_CODE_NO_WATER = 2
_G2_CODE_BIN_OUT = 8
_OFF_NO_WATER = 32


@dataclass(frozen=True)
class IceMakerStatus:
    """What one ``stc`` status says about the ice maker."""

    run_state: str
    ice_full: bool | None
    water_shortage: bool
    bin_removed: bool
    off_reasons: tuple[str, ...]


def _number(text: str) -> float | None:
    try:
        return float(text)
    except ValueError:
        return None


def _groups(stc: str) -> list[list[float | None]]:
    return [[_number(field) for field in group.split("_")] for group in stc.split()]


def _field(groups: list[list[float | None]], group: int, field: int) -> int | None:
    """Field ``field`` of group ``group``, both counted from 1, as an int."""
    if len(groups) < group or len(groups[group - 1]) < field:
        return None
    value = groups[group - 1][field - 1]
    return None if value is None else int(value)


def _run_state(mode: int, reason: int, code: int) -> str:
    if code == _G2_CODE_NO_WATER:
        return ICE_MAKER_NO_WATER
    if code == _G2_CODE_BIN_OUT:
        return ICE_MAKER_BIN_REMOVED
    if mode == _G2_MAKING:
        return ICE_MAKER_MAKING
    if mode == _G2_DEFROSTING:
        return ICE_MAKER_DEFROSTING
    if reason == _G2_STOP_FULL and code == _G2_CODE_FULL:
        return ICE_MAKER_FULL
    return ICE_MAKER_STANDBY


def decode_ice_maker_status(sta: object) -> IceMakerStatus | None:
    """Decode the ``sta`` block of an ice maker status push.

    Args:
        sta: The push's ``sta`` value (a dict carrying ``stc``), as received.

    Returns:
        The decoded status, or None when ``stc`` is missing or its g2 group
        is not four numbers.
    """
    if not isinstance(sta, dict):
        return None
    stc = sta.get("stc")
    if not isinstance(stc, str):
        return None
    groups = _groups(stc)
    if len(groups) < 2 or len(groups[1]) < 4 or any(v is None for v in groups[1][:4]):
        return None
    mode, reason, code = (int(v) for v in groups[1][:3])  # type: ignore[arg-type]

    full_flag = _field(groups, 5, 4)
    off_code = _field(groups, 7, 14) or 0
    run_state = _run_state(mode, reason, code)
    return IceMakerStatus(
        run_state=run_state,
        ice_full=None if full_flag is None else full_flag == 1,
        water_shortage=code == _G2_CODE_NO_WATER or bool(off_code & _OFF_NO_WATER),
        bin_removed=code == _G2_CODE_BIN_OUT,
        off_reasons=tuple(name for bit, name in ICE_MAKER_OFF_REASON_BITS if off_code & bit),
    )
