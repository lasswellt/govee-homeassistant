# H717A Smart Kettle Pro: AWS IoT frames (2026-12-12)

Captured live from one H717A (firmware 1.00.09, hardware 1.02.00) while its
owner changed each setting in the Govee app, one at a time, with the
`custom_components.govee.kettle.capture` and `custom_components.govee.api.mqtt`
loggers at debug. Decoded by `decode_h717a_frames` (kettle/frames.py); tests
in `tests/test_kettle_h717a_frames.py` use the captured frames verbatim.

## Transport

- Full status: `cmd: "status"` with every frame in `op.command`; it follows a
  status query or an app action.
- App changes: `cmd: "multiSync"` carrying only the changed frames and
  `state.sta.setTem`. These were routed to the leak/presence decoder before
  (`aa 01` misread as H5127 presence); kettles now get them.
- The kettle sent no `3a` command echoes.
- Settings (beep, unit) changed in the app are reported only with the next full
  status, for example after the next mode press.
- The cloud poll lags: it reported workMode 1 / 211 °F / 145 °F while the
  kettle was in Coffee / 205 °F / 182 °F.

## Status frames (`aa`)

| Frame | Meaning | Seen |
|---|---|---|
| `aa 05 00 <wm>` | selected mode: 1 = temperature set directly, 2 Black Tea/Boil, 3 Green Tea, 4 Oolong Tea, 5 Coffee | every mode press |
| `aa 05 <wm> <°F>` | that mode's temperature, one byte, always °F | presets 212/180/195/205; M1 edited to 201 (`aa 05 02 c9`); 190 set directly (`aa 05 01 be`) |
| `aa 10 01 <u16>` | water temperature, hundredths of °F | `52d0` = 212.00 |
| `aa 19 <code>` | 00 idle, 01 heating, 02 keeping warm, 04 reached target, 06 scheduled | |
| `aa 22 <on> <min u16> <left u16>` | keep warm | `aa 22 01 003c 003c` = on, 60 min, 60 left |
| `aa 23 <on> <until u16> <unix u32>` | scheduled start: on, minutes until, start | `aa 23 01 00b2 6b1d5888` = 09:22 EST, 178 min ahead; cancelling sends `00` and keeps the time |
| `aa 1f 06 <on>` | Beep Alert | off 06:21, on 06:40 |
| `aa 1f 08 <on>` | unit the app shows: 01 °F, 00 °C | every temperature stays °F |
| `aa 01 ..`, `aa 17 ..` | not decoded | |

Selecting or editing a mode sends the pair `aa 05 00 <wm>` + `aa 05 <wm> <°F>`
with `setTem` = temperature × 100. The schedule takes only a start time; it uses
the current mode's temperature and the keep-warm setting.

Water Ready Notification (app setting) is not on the kettle: toggling it, with
Beep Alert off and on, changed no frame. Govee notifies the phone on
"reached target" (`aa 19 04`), which the heating status sensor also shows.

## Command frames (`33`)

The Govee convention is a `33` write mirroring its `aa` status; homebridge-govee
selects a mode with `33 05 00 <wm>` + `33 01 01 <wm>`. The integration sends,
over AWS IoT ptReal:

| Control | Frame | On hardware (2026-12-12) |
|---|---|---|
| Keep warm | `33 22 <on> <min u16>` | confirmed: off, on (duration kept), 60 → 90 min; the app followed at once |
| Preset temperature | `33 05 <wm> <°F>` | confirmed: Green Tea set to 124 °F; **the kettle also selected Green Tea** |
| Re-select a mode | `33 05 00 <wm>` | acknowledged (`33 05 00 00`) but too early in the same message as a preset write: the kettle switches to the edited preset after both. Not used. |
| Beep Alert | `33 1f 06 <on>` | confirmed: off, and the app's setting followed |

After a preset write the integration waits for the kettle to report the
switch (`aa 05 00 <edited>`, within 15 s) and then restores the earlier mode
with the cloud workMode command (mode 1: its temperature set again). The
kettle is in the edited preset for a moment and may start heating meanwhile.

These controls show only what the kettle reports back, so a frame it refuses
leaves them unchanged. Each sent message is in the diagnostics command history
(`ptReal <hex> ...`).
