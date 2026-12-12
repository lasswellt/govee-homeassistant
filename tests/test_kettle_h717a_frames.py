"""H717A frame decoder, from a user's live capture (2026-12-12, frames verbatim).

The H717A pushes the H7175's opcodes in another layout: presets are one byte
in the display unit (``aa 05 <workMode> <°F>``, workMode 1 the temperature set
directly), keep warm has a two-byte minutes-left, and ``aa 23`` is the
scheduled start (``<on> <minutes until u16> <Unix time u32>``).
"""

from __future__ import annotations

from datetime import UTC, datetime

from custom_components.govee.kettle.frames import decode_h717a_frames, decode_kettle_frames


def _frames(*hexes: str) -> list[bytes]:
    return [bytes.fromhex(h) for h in hexes]


# 06:06:36: keeping warm in Coffee (workMode 5), water 207 °F, keep warm
# 30 min with 28 left, a schedule switched off (last start 05:55 EST).
KEEPING_WARM_PUSH = _frames(
    "aa1f0801000000000000000000000000000000bc",
    "aa1f0601000000000000000000000000000000b2",
    "aa050005000000000000000000000000000000aa",
    "aa0501d30000000000000000000000000000007d",
    "aa0502d400000000000000000000000000000079",
    "aa0503b400000000000000000000000000000018",
    "aa0504c300000000000000000000000000000068",
    "aa0505cd00000000000000000000000000000067",
    "aa100150dc010000000000000000000000000036",
    "aa170000000000000000000000000000000000bd",
    "aa190200000000000000000000000000000000b1",
    "aa2201001e001c0000000000000000000000008b",
    "aa230000016b1d280400000000000000000000d2",
)


class TestDecode:
    def test_a_full_status_push(self):
        report = decode_h717a_frames(KEEPING_WARM_PUSH)
        assert report.work_mode == 5
        assert report.mode_value is None
        assert report.preset_temperatures == {
            1: {0: 211.0},
            2: {0: 212.0},
            3: {0: 180.0},
            4: {0: 195.0},
            5: {0: 205.0},
        }
        assert report.manual_target is None  # Coffee, not the temperature set directly
        assert report.current_temperature == 207.0
        assert (report.heating_seen, report.heating_status) == (True, "keeping_warm")
        assert report.keep_warm == (True, 30)
        assert report.keep_warm_remaining == 28
        assert report.schedule == (False, datetime(2026, 12, 12, 10, 55, tzinfo=UTC))
        assert report.beep is True

    def test_beep_alert(self):
        """06:21:38 off, 06:40:38 on (Beep Alert in the app's settings, reported with the next status)."""
        off = decode_h717a_frames(_frames("aa1f0600000000000000000000000000000000b3"))
        on = decode_h717a_frames(_frames("aa1f0601000000000000000000000000000000b2"))
        unit = decode_h717a_frames(_frames("aa1f0800000000000000000000000000000000bd"))
        assert (off.beep, on.beep, unit.beep) == (False, True, None)

    def test_temperature_set_directly_is_workmode_1(self):
        """06:19:45: 190 °F set on the dial selects workMode 1 and stores 190 there."""
        report = decode_h717a_frames(
            _frames("aa050001000000000000000000000000000000ae", "aa0501be00000000000000000000000000000010")
        )
        assert report.work_mode == 1
        assert report.mode_value is None  # not an H7175 custom slot
        assert report.manual_target == 190.0
        assert report.preset_temperatures == {1: {0: 190.0}}

    def test_a_preset_edit(self):
        """06:17:55: Black Tea/Boil (workMode 2) edited to 201 °F."""
        report = decode_h717a_frames(
            _frames("aa050002000000000000000000000000000000ad", "aa0502c900000000000000000000000000000064")
        )
        assert (report.work_mode, report.preset_temperatures) == (2, {2: {0: 201.0}})

    def test_keep_warm_duration(self):
        """06:21:58: keep warm on, 60 minutes, 60 left."""
        report = decode_h717a_frames(_frames("aa2201003c003c00000000000000000000000089"))
        assert (report.keep_warm, report.keep_warm_remaining) == ((True, 60), 60)

    def test_schedule_on_and_off(self):
        """06:24:17 set for 09:22 EST (178 minutes ahead), then cancelled."""
        on = decode_h717a_frames(_frames("aa230100b26b1d5888000000000000000000009c"))
        off = decode_h717a_frames(_frames("aa230000b26b1d5888000000000000000000009d"))
        start = datetime(2026, 12, 12, 14, 22, tzinfo=UTC)
        assert (on.schedule, off.schedule) == ((True, start), (False, start))

    def test_bad_checksum_and_unknown_frames_are_skipped(self):
        """``aa 1f 08`` is the unit the app shows; the kettle reports °F either way, so it is not decoded."""
        report = decode_h717a_frames(
            _frames("aa0501d300000000000000000000000000000000", "aa1f0801000000000000000000000000000000bc")
        )
        assert report == decode_h717a_frames([])

    def test_the_h7175_decoder_misreads_these(self):
        """Why the H717A needs its own decoder: ``aa 05 01 d3`` is not an H7175 slot page."""
        h7175 = decode_kettle_frames(_frames("aa0501d30000000000000000000000000000007d"))
        assert h7175.preset_temperatures != {1: {0: 211.0}}


def test_on_base():
    """2026-12-12 13:08: lifted three times; ``aa 17 00 02 02`` off the base, ``00 00`` back on (as the H7175)."""
    off = decode_h717a_frames(_frames("aa170002020000000000000000000000000000bd"))
    on = decode_h717a_frames(_frames("aa170000000000000000000000000000000000bd"))
    assert (off.on_base, on.on_base) == (False, True)
    assert off.base_frame == bytes.fromhex("aa170002020000000000000000000000000000bd")
    assert off.button_down is None  # the H7175's button bit is not confirmed on the H717A


def test_no_water():
    """2026-12-12 13:30:17: switched on empty, it shut itself off with ``aa 17 00 01 01``, still on its base;
    lifted to fill (``02 02``) and put back with water (``00 00``)."""
    dry = decode_h717a_frames(_frames("aa170001010000000000000000000000000000bd"))
    lifted = decode_h717a_frames(_frames("aa170002020000000000000000000000000000bd"))
    filled = decode_h717a_frames(_frames("aa170000000000000000000000000000000000bd"))
    assert (dry.on_base, dry.no_water) == (True, True)
    assert (lifted.on_base, lifted.no_water) == (False, False)
    assert (filled.on_base, filled.no_water) == (True, False)
    assert decode_h717a_frames(_frames("aa190000000000000000000000000000000000b3")).no_water is None
