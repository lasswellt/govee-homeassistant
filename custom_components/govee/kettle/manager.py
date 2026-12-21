"""Coordinator-owned handling of the H7175 kettle's AWS IoT pushes.

The H7175 pushes its water and target temperature under ``sta`` and its
mode, preset temperatures, heating status and keep warm as BLE-format frames
(:mod:`.frames`). Without decoding them a push moved only ``onOff`` yet still
marked the kettle locally fresh, so cloud polls were skipped and the
temperature went stale.

The push carries no unit. Until a poll has told us the kettle's unit, pushed
temperatures are withheld (a °F reading stored as °C showed 187 and 349 on a
real kettle), and that poll is never skipped as locally fresh.

Freshness. A kettle starts heating on command but does not push until
asked, so after a command it is re-read (KETTLE_FOLLOWUP_DELAYS: one cloud
read, then a status query), and a heating kettle is polled every cycle. Both
yield to the request budget. The cloud can answer with values older than a
push or a command: a field a push or command set keeps that value through
cloud reads until the cloud agrees or KETTLE_PROTECT_SECONDS pass.

Push decoding, follow-up reads and poll forcing are for the decoded kettles
(the H7175 layout and the H717A's, see ``kettle_frame_layout``); other
kettles' pushes are only recorded (:meth:`KettleManager.record_frames`).
Command protection and :meth:`merge_poll` also serve the other kettles with
cloud controls (``has_kettle_controls``).
"""

from __future__ import annotations

import logging
import time
from collections import deque
from collections.abc import Callable
from datetime import datetime
from typing import TYPE_CHECKING, Any

from homeassistant.const import UnitOfTemperature
from homeassistant.helpers.event import async_call_later
from homeassistant.util import dt as dt_util

from ..const import (
    CONF_API_TEMPERATURE_UNIT,
    DEFAULT_API_TEMPERATURE_UNIT,
    FAHRENHEIT_REPORTING_SKUS,
    KETTLE_FOLLOWUP_DELAYS,
    KETTLE_FRAME_HISTORY,
    KETTLE_HEATING_TOLERANCE,
    KETTLE_PROTECT_SECONDS,
    KETTLE_FRAME_HISTORY_PER_KIND,
    KETTLE_FRAME_KINDS_MAX,
    resolve_fahrenheit_conversion,
)
from ..models.device import INSTANCE_SLIDER_TEMPERATURE
from ..models import (
    GoveeDeviceState,
    PowerCommand,
    RangeCommand,
    TemperatureSettingCommand,
    ToggleCommand,
    WorkModeCommand,
)
from .frames import (
    COMMAND_PREFIX,
    WRITE_PREFIX,
    KettleFrameReport,
    checksum_ok,
    decode_h717a_frames,
    decode_kettle_frames,
)
from .modes import kettle_modes, manual_work_mode, to_kettle_unit

if TYPE_CHECKING:
    from ..coordinator import GoveeCoordinator

# Keep-warm duration sent when the kettle has not reported one (the app's default).
KETTLE_KEEP_WARM_DEFAULT_MINUTES = 30
# How long after a Beep Alert write its acknowledgement (``33 1f 00``) counts.
KETTLE_ACK_SECONDS = 5

_LOGGER = logging.getLogger(__name__)
# One DEBUG line per distinct pushed frame, so a capture of an unknown frame
# does not depend on the diagnostics history. Enable on its own with
# ``custom_components.govee.kettle.capture: debug``.
_CAPTURE = logging.getLogger(f"{__package__}.capture")

# State fields only a push sets; a poll result carries them over.
_PUSH_ONLY_FIELDS = (
    "kettle_diy_slot",
    "kettle_heating_status",
    "kettle_keep_warm_enabled",
    "kettle_keep_warm_minutes",
    "kettle_keep_warm_remaining",
    "kettle_on_base",
    "kettle_no_water",
    "kettle_fault_code",
    "kettle_base_frame",
    "kettle_schedule_enabled",
    "kettle_schedule_start",
    "kettle_beep",
)


def _sta_value(sta: dict[str, Any], key: str) -> float | None:
    """A ``sta`` temperature (hundredths) as degrees, None when absent or not numeric."""
    raw = sta.get(key)
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    return raw / 100.0


def _diy_slot(previous: int | None, slot_flags: dict[int, bool]) -> int | None:
    """The DIY slot after a push's slot pages (``{slot: flag set}``).

    A push may carry one page only, so a known DIY slot changes only when a
    slot in this push is clear (it becomes the DIY slot, if it is the only
    clear one) or the known one is now flagged.
    """
    clear = [slot for slot, flagged in slot_flags.items() if not flagged]
    if clear:
        return clear[0] if len(clear) == 1 else None
    if previous is not None and slot_flags.get(previous):
        return None
    return previous


class KettleManager:
    """Push decoding, unit decisions and poll rules for H7175 kettles."""

    def __init__(self, coordinator: GoveeCoordinator) -> None:
        """Initialize for a coordinator."""
        self._coordinator = coordinator
        # Diagnostics: recent distinct status frames, command echoes apart so
        # a heating kettle's changing temperature frames cannot flush them.
        # Status frames are kept per kind (the last few distinct of each), so
        # a rare frame is not flushed by the temperature frames of a heating
        # kettle.
        self._frames: dict[str, dict[bytes, deque[dict[str, str]]]] = {}
        # Undecoded kettles: per opcode, the status frames of the last push that
        # carried it, so a return to an earlier value is recorded again.
        self._last_by_opcode: dict[str, dict[bytes, set[bytes]]] = {}
        self._command_frames: dict[str, deque[dict[str, str]]] = {}
        # The kettle's button: listeners per kettle, and whether it is down.
        self._button_listeners: dict[str, list[Callable[[], None]]] = {}
        self._button_down: dict[str, bool] = {}
        # workModes outside a kettle's modes, logged once each.
        self._unlisted_logged: set[tuple[str, int]] = set()
        # Per kettle: fields a push or command set, with the value and when
        # (monotonic), kept through cloud reads that disagree.
        self._protected: dict[str, dict[str, tuple[Any, float]]] = {}
        # Per kettle: the pending follow-up read and its generation.
        self._followups: dict[str, Callable[[], None]] = {}
        # H717A Beep Alert writes awaiting the kettle's acknowledgement: (value, monotonic sent).
        self._pending_beep: dict[str, tuple[bool, float]] = {}
        self._followup_generation: dict[str, int] = {}

    # ------------------------------------------------------------------ #
    # Units
    # ------------------------------------------------------------------ #

    def _api_unit(self) -> str:
        entry = self._coordinator.config_entry
        if entry is None:
            return DEFAULT_API_TEMPERATURE_UNIT
        return str(entry.options.get(CONF_API_TEMPERATURE_UNIT, DEFAULT_API_TEMPERATURE_UNIT))

    def _declared_unit(self, device_id: str) -> str | None:
        state = self._coordinator.get_state(device_id)
        return state.device_temperature_unit if state is not None else None

    def reports_fahrenheit(self, device_id: str) -> bool:
        """Whether the kettle's raw temperatures are in °F.

        The unit the kettle declares in ``sliderTemperature`` wins. The
        integration's API-unit option exists for thermometers that report
        no unit, so it only applies while the kettle has declared none; then
        come the account's fahOpen hint and the Fahrenheit SKU list.
        """
        declared = self._declared_unit(device_id)
        if declared is not None:
            return declared.lower() == "fahrenheit"
        device = self._coordinator.devices.get(device_id)
        sku = device.sku if device is not None else ""
        return resolve_fahrenheit_conversion(
            sku, self._api_unit(), self._coordinator.account_temperature_unit(device_id)
        )

    def unit_known(self, device_id: str) -> bool:
        """Whether :meth:`reports_fahrenheit` decides on evidence rather than a guess."""
        if self._declared_unit(device_id) is not None or self._api_unit() != "auto":
            return True
        if self._coordinator.account_temperature_unit(device_id) is not None:
            return True
        device = self._coordinator.devices.get(device_id)
        return device is not None and device.sku.upper() in FAHRENHEIT_REPORTING_SKUS

    def must_poll(self, device_id: str) -> bool:
        """Whether this cycle's cloud read must not be skipped as locally fresh.

        The poll that brings the unit, and while the kettle heats (its pushes
        are not guaranteed) every poll the request budget can afford.
        """
        if not self.unit_known(device_id):
            return True
        return self.heating(device_id) and not self._coordinator.cloud_budget_tight()

    def heating(self, device_id: str) -> bool:
        """Whether the kettle is heating.

        Its own heating status decides when known, so a kettle keeping warm is
        not polled every cycle for hours, except while keeping warm far below
        its target: put back on the base, a kettle resumes keeping warm and
        reheats (seen 111 to 176 °F) while still reporting "keeping warm".
        Otherwise: on and more than KETTLE_HEATING_TOLERANCE below its target,
        or either unknown.
        """
        state = self._coordinator.get_state(device_id)
        if state is None or not state.power_state:
            return False
        current, target = state.sensor_temperature, state.kettle_target_temperature
        below = current is None or target is None or current < target - KETTLE_HEATING_TOLERANCE
        if state.kettle_heating_status is not None:
            return state.kettle_heating_status == "heating" or (
                state.kettle_heating_status == "keeping_warm" and below
            )
        return below

    # ------------------------------------------------------------------ #
    # Pushes and polls
    # ------------------------------------------------------------------ #

    def on_push(
        self, device_id: str, state: GoveeDeviceState, data: dict[str, Any], frames: list[bytes]
    ) -> KettleFrameReport:
        """Apply a push: mode, heating, keep warm and DIY slot, then temperatures."""
        device = self._coordinator.devices.get(device_id)
        if device is not None and device.kettle_frame_layout == "h717a":
            report = decode_h717a_frames(frames)
            self.record_frames(device_id, frames)
        else:
            report = decode_kettle_frames(frames)
            self._record_frames(device_id, frames)
        pushed = ["power_state"] if "onOff" in data else []
        if report.work_mode is not None:
            state.work_mode = report.work_mode
            state.mode_value = report.mode_value
            state.kettle_mode_value = report.mode_value
            pushed += ["work_mode", "mode_value", "kettle_mode_value"]
            self._check_work_mode(device_id, report.work_mode)
        if report.heating_seen:
            state.kettle_heating_status = report.heating_status
        if report.keep_warm is not None:
            state.kettle_keep_warm_enabled, state.kettle_keep_warm_minutes = report.keep_warm
        if report.keep_warm_remaining is not None:
            state.kettle_keep_warm_remaining = report.keep_warm_remaining
        if report.slot_flags:
            state.kettle_diy_slot = _diy_slot(state.kettle_diy_slot, report.slot_flags)
        if report.schedule is not None:
            state.kettle_schedule_enabled, state.kettle_schedule_start = report.schedule
        self._apply_beep_ack(device_id, state, frames)
        if report.beep is not None:
            state.kettle_beep = report.beep
        if report.on_base is not None:
            state.kettle_on_base = report.on_base
        if report.no_water is not None:
            state.kettle_no_water = report.no_water
        if report.base_frame is not None:
            state.kettle_base_frame = report.base_frame.hex()
        if report.button_down is not None:
            self._note_button(device_id, report.button_down)
        sta = data.get("sta")
        sta = sta if isinstance(sta, dict) else {}
        fault = sta.get("temp_ctrlerr")
        if isinstance(fault, int) and not isinstance(fault, bool):
            # Read before the unit check: a fault is never withheld.
            state.kettle_fault_code = fault
        if not self.unit_known(device_id):
            _LOGGER.debug("Withholding pushed temperatures for %s until its unit is known", device_id)
            self._protect(device_id, state, pushed)
            return report
        fahrenheit = self.reports_fahrenheit(device_id)
        if report.preset_temperatures:
            merged = {wm: dict(slots) for wm, slots in state.kettle_preset_temperatures.items()}
            for wm, slots in report.preset_temperatures.items():
                merged.setdefault(wm, {}).update(slots)
            state.kettle_preset_temperatures = merged
        current = _sta_value(sta, "curTem")
        if current is None and fahrenheit:
            # aa 10 is always °F, so it is used only on a kettle that reports °F.
            current = report.current_temperature
        if current is not None:
            state.sensor_temperature = current
            pushed.append("sensor_temperature")
        target = _sta_value(sta, "setTem")
        if target is None:
            target = report.manual_target
        if target is not None:
            state.kettle_target_temperature = target
            pushed.append("kettle_target_temperature")
        self._protect(device_id, state, pushed)
        return report

    def merge_poll(self, device_id: str, existing: GoveeDeviceState, polled: GoveeDeviceState) -> None:
        """Carry over what a cloud poll does not report."""
        if polled.kettle_target_temperature is None:
            polled.kettle_target_temperature = existing.kettle_target_temperature
        # The remembered slot belongs to the workMode it was seen in.
        if polled.kettle_mode_value is None and polled.work_mode in (None, existing.work_mode):
            polled.kettle_mode_value = existing.kettle_mode_value
        if not polled.kettle_preset_temperatures:
            polled.kettle_preset_temperatures = existing.kettle_preset_temperatures
        for name in _PUSH_ONLY_FIELDS:
            if getattr(polled, name) is None:
                setattr(polled, name, getattr(existing, name))
        self._keep_protected(device_id, polled)
        if polled.work_mode is not None:
            self._check_work_mode(device_id, polled.work_mode)

    def _protect(self, device_id: str, state: GoveeDeviceState, fields: list[str]) -> None:
        """Keep ``fields`` at their current values through disagreeing cloud reads."""
        now = time.monotonic()
        protected = self._protected.setdefault(device_id, {})
        for name in fields:
            protected[name] = (getattr(state, name), now)

    def _keep_protected(self, device_id: str, polled: GoveeDeviceState) -> None:
        """Put protected values back over a cloud read, until it agrees or they expire."""
        protected = self._protected.get(device_id, {})
        now = time.monotonic()
        for name, (value, at) in list(protected.items()):
            if now - at > KETTLE_PROTECT_SECONDS or getattr(polled, name) == value:
                del protected[name]
            else:
                _LOGGER.debug("Keeping %s=%s for %s over an older cloud read", name, value, device_id)
                setattr(polled, name, value)

    def apply_command(
        self,
        device_id: str,
        state: GoveeDeviceState,
        command: PowerCommand | TemperatureSettingCommand | WorkModeCommand,
    ) -> None:
        """Apply a kettle command optimistically and protect the fields it set."""
        if isinstance(command, PowerCommand):
            state.apply_optimistic_power(command.power_on)
            self._protect(device_id, state, ["power_state"])
            return
        if isinstance(command, WorkModeCommand):
            state.apply_optimistic_work_mode(command.work_mode, command.mode_value)
            state.kettle_mode_value = command.mode_value
            fields = ["work_mode", "mode_value", "kettle_mode_value"]
            # The kettle heats to the mode's preset: show it, when known.
            preset = state.kettle_preset_temperatures.get(command.work_mode, {}).get(command.mode_value)
            if preset is not None:
                state.kettle_target_temperature = preset
                fields.append("kettle_target_temperature")
            self._protect(device_id, state, fields)
            return
        unit = UnitOfTemperature.FAHRENHEIT if command.unit.lower() == "fahrenheit" else UnitOfTemperature.CELSIUS
        target = to_kettle_unit(command.temperature, unit, self.reports_fahrenheit(device_id))
        device = self._coordinator.devices.get(device_id)
        if device is None or not device.decodes_kettle_frames:
            # A kettle whose frames are not decoded: its mode after a direct
            # target is not known, so the mode is left to the poll.
            state.kettle_target_temperature = target
            self._protect(device_id, state, ["kettle_target_temperature"])
            return
        # Setting the target directly selects manual (workMode 6; 1 on the H717A).
        state.apply_optimistic_work_mode(manual_work_mode(device), 0)
        state.kettle_target_temperature = target
        state.kettle_mode_value = None
        self._protect(device_id, state, ["work_mode", "mode_value", "kettle_mode_value", "kettle_target_temperature"])

    # ------------------------------------------------------------------ #
    # Follow-up reads after a command
    # ------------------------------------------------------------------ #

    def schedule_followup(self, device_id: str) -> None:
        """Re-read the kettle at each of KETTLE_FOLLOWUP_DELAYS; a newer command restarts it."""
        self._cancel_followup(device_id)
        generation = self._followup_generation.get(device_id, 0) + 1
        self._followup_generation[device_id] = generation
        self._arm_followup(device_id, generation, 0)

    def _arm_followup(self, device_id: str, generation: int, index: int) -> None:
        if index >= len(KETTLE_FOLLOWUP_DELAYS):
            self._followups.pop(device_id, None)
            return
        delay = KETTLE_FOLLOWUP_DELAYS[index] - (KETTLE_FOLLOWUP_DELAYS[index - 1] if index else 0)

        async def _run(_now: datetime) -> None:
            await self._async_followup_read(device_id)
            # A newer command, or the entry unloading, ends this chain.
            if self._followup_generation.get(device_id) == generation:
                self._arm_followup(device_id, generation, index + 1)

        self._followups[device_id] = async_call_later(self._coordinator.hass, delay, _run)

    def _cancel_followup(self, device_id: str) -> None:
        unsub = self._followups.pop(device_id, None)
        if unsub is not None:
            unsub()

    async def _async_followup_read(self, device_id: str) -> None:
        """One cloud read, when affordable and no poll runs, then a status query.

        The status query goes out after the read, so the push it prompts
        arrives after the cloud's answer rather than racing it.
        """
        coordinator = self._coordinator
        if coordinator.poll_in_progress:
            _LOGGER.debug("Skipping kettle follow-up read for %s: a poll is running", device_id)
        elif not coordinator.extra_cloud_read_allowed():
            _LOGGER.debug("Skipping kettle follow-up read for %s: request budget", device_id)
        else:
            await coordinator.async_read_device(device_id)
        await coordinator.async_request_status(device_id)

    async def async_set_keep_warm(self, device_id: str, enabled: bool, minutes: int | None = None) -> bool:
        """Switch keep warm, for ``minutes`` or its current duration (H717A, confirmed on hardware).

        ``33 22 <on> <minutes u16>``, mirroring the ``aa 22`` status.
        """
        if minutes is None:
            state = self._coordinator.get_state(device_id)
            minutes = (state.kettle_keep_warm_minutes if state else None) or KETTLE_KEEP_WARM_DEFAULT_MINUTES
        return await self._coordinator.async_send_kettle_frames(
            device_id,
            [[WRITE_PREFIX, 0x22, int(enabled), minutes >> 8, minutes & 0xFF]],
            RangeCommand(range_instance="kettleKeepWarm", value=minutes if enabled else 0),
        )

    async def async_set_preset_temperature(self, device_id: str, work_mode: int, fahrenheit: int) -> bool:
        """Set a preset mode's temperature in °F (H717A): ``33 05 <workMode> <°F>``.

        Confirmed on hardware (2026-12-12). The kettle also selects that preset,
        as the Govee app's edit does, so the entity allows it only while the
        kettle is off (while on, the kettle would start heating). Nothing is
        sent after it: switching back with the cloud workMode command turned
        the kettle on.
        """
        return await self._coordinator.async_send_kettle_frames(
            device_id,
            [[WRITE_PREFIX, 0x05, work_mode, fahrenheit]],
            RangeCommand(range_instance=f"kettlePreset{work_mode}", value=fahrenheit),
        )

    def h717a_select_frame(self, device_id: str, command: Any) -> list[int] | None:
        """The ``33 05 <workMode> <°F>`` frame that selects a mode on an H717A without starting it.

        The cloud workMode and sliderTemperature commands also start the kettle
        (seen 2026-12-12); this frame, the one a preset edit sends, only selects.
        A Brew mode goes with its stored temperature; a target selects workMode
        1 (manual) at that temperature. None, leaving the cloud API to carry the
        command, for any other command or a temperature not yet reported.
        """
        state = self._coordinator.get_state(device_id)
        device = self._coordinator.devices.get(device_id)
        if state is None or device is None:
            return None
        if isinstance(command, TemperatureSettingCommand):
            if command.setting_instance != INSTANCE_SLIDER_TEMPERATURE:
                return None
            from_unit = (
                UnitOfTemperature.FAHRENHEIT if command.unit.lower() == "fahrenheit" else UnitOfTemperature.CELSIUS
            )
            work_mode, fahrenheit = manual_work_mode(device), to_kettle_unit(command.temperature, from_unit, True)
        elif isinstance(command, WorkModeCommand):
            work_mode = command.work_mode
            stored = state.kettle_preset_temperatures.get(work_mode, {}).get(0)
            if stored is None:
                return None
            fahrenheit = stored
        else:
            return None
        value = int(round(fahrenheit))
        if not 0 < value <= 0xFF:
            return None
        return [WRITE_PREFIX, 0x05, work_mode, value]

    async def async_set_beep(self, device_id: str, enabled: bool) -> bool:
        """Switch Beep Alert (H717A, confirmed on hardware): ``33 1f 06 <on>``, mirroring ``aa 1f 06``.

        The kettle reports Beep Alert only in a full status (10 s later on
        2026-12-12), but acknowledges the write at once (``33 1f 00``):
        :meth:`_apply_beep_ack` sets the switch from that. Recorded before the
        send, as the acknowledgement can arrive before the publish returns.
        """
        self._pending_beep[device_id] = (enabled, time.monotonic())
        ok = await self._coordinator.async_send_kettle_frames(
            device_id,
            [[WRITE_PREFIX, 0x1F, 0x06, int(enabled)]],
            ToggleCommand(toggle_instance="kettleBeep", enabled=enabled),
        )
        if not ok:
            self._pending_beep.pop(device_id, None)
        return ok

    def _apply_beep_ack(self, device_id: str, state: GoveeDeviceState, frames: list[bytes]) -> None:
        """Set Beep Alert from the kettle's ``33 1f 00`` acknowledgement of a write sent just before."""
        pending = self._pending_beep.get(device_id)
        if pending is None:
            return
        enabled, sent = pending
        if time.monotonic() - sent > KETTLE_ACK_SECONDS:
            del self._pending_beep[device_id]
            return
        for raw in frames:
            if checksum_ok(raw) and raw[0] == WRITE_PREFIX and raw[1] == 0x1F and raw[2] == 0x00:
                del self._pending_beep[device_id]
                state.kettle_beep = enabled
                return

    def async_shutdown(self) -> None:
        """Cancel pending follow-ups (entry unload)."""
        for device_id in list(self._followups):
            self._followup_generation[device_id] = -1
            self._cancel_followup(device_id)

    def _check_work_mode(self, device_id: str, work_mode: int) -> None:
        """Log, once, a workMode that is none of the kettle's modes (shown as unknown)."""
        device = self._coordinator.devices.get(device_id)
        if device is None or (device_id, work_mode) in self._unlisted_logged:
            return
        if all(wm != work_mode for wm, _ in kettle_modes(device).values()):
            self._unlisted_logged.add((device_id, work_mode))
            _LOGGER.debug("Kettle %s reports workMode %s, which is not one of its modes", device_id, work_mode)

    # ------------------------------------------------------------------ #
    # Button
    # ------------------------------------------------------------------ #

    def add_button_listener(self, device_id: str, listener: Callable[[], None]) -> Callable[[], None]:
        """Call ``listener`` on each press of the kettle's button; returns the remover."""
        listeners = self._button_listeners.setdefault(device_id, [])
        listeners.append(listener)
        return lambda: listeners.remove(listener)

    def _note_button(self, device_id: str, down: bool) -> None:
        """Fire once per press: on the change into the pressed state.

        The bit stays set until a later frame clears it (about 3 s), so a
        status push repeating the pressed frame is not another press.
        """
        was_down = self._button_down.get(device_id, False)
        self._button_down[device_id] = down
        if down and not was_down:
            for listener in list(self._button_listeners.get(device_id, ())):
                listener()

    # ------------------------------------------------------------------ #
    # Diagnostics
    # ------------------------------------------------------------------ #

    def record_frames(self, device_id: str, frames: list[bytes]) -> None:
        """Record a push of a kettle whose frames are not decoded (H717A), for diagnostics.

        Nothing is decoded or applied; the frames land in :meth:`recent_frames`
        and the capture log, so app changes can be mapped to frames. Kinds are
        the first three bytes: ``aa 05 01`` is not a slot page on these kettles.
        A status frame is recorded when the last push carrying its opcode did
        not have it, so heating then idle again gives three entries, and a
        push with only some opcodes does not make the next full one look new.
        """
        last = self._last_by_opcode.setdefault(device_id, {})
        pushed: dict[bytes, set[bytes]] = {}
        changed: list[bytes] = []
        for frame in frames:
            if frame[:1] == bytes([COMMAND_PREFIX]):
                changed.append(frame)
                continue
            opcode = bytes(frame[:2])
            pushed.setdefault(opcode, set()).add(bytes(frame))
            if bytes(frame) not in last.get(opcode, set()):
                changed.append(frame)
        last.update(pushed)
        self._record_frames(device_id, changed, slot_pages=False, repeat=True)

    def _record_frames(
        self, device_id: str, frames: list[bytes], *, slot_pages: bool = True, repeat: bool = False
    ) -> None:
        """Keep the last few distinct status frames of each kind, and every command echo.

        ``repeat`` records a frame even when it equals its kind's last entry
        (the caller has already decided it is a change).
        """
        by_kind = self._frames.setdefault(device_id, {})
        commands = self._command_frames.setdefault(device_id, deque(maxlen=KETTLE_FRAME_HISTORY))
        now = dt_util.utcnow().isoformat()
        for frame in frames:
            if frame[:1] == bytes([COMMAND_PREFIX]):
                commands.append({"at": now, "frame": frame.hex()})
                _CAPTURE.debug("%s %s command %s", device_id, now, frame.hex())
                continue
            # The custom-slot pages (aa 05 01 <page>) are told apart by page.
            kind = bytes(frame[:4]) if slot_pages and frame[:3] == b"\xaa\x05\x01" else bytes(frame[:3])
            if kind not in by_kind and len(by_kind) >= KETTLE_FRAME_KINDS_MAX:
                continue
            history = by_kind.setdefault(kind, deque(maxlen=KETTLE_FRAME_HISTORY_PER_KIND))
            if repeat or not history or history[-1]["frame"] != frame.hex():
                history.append({"at": now, "frame": frame.hex()})
                _CAPTURE.debug("%s %s status %s", device_id, now, frame.hex())

    def recent_frames(self, device_id: str) -> list[dict[str, str]]:
        """Recent distinct pushed frames, oldest first."""
        statuses = [entry for history in self._frames.get(device_id, {}).values() for entry in history]
        merged = [*statuses, *self._command_frames.get(device_id, ())]
        return sorted(merged, key=lambda entry: entry["at"])
