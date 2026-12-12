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
| `aa 17 00 <b3> <b4>` | base: `00 00` on, `02 02` lifted (as the H7175), `01 01` on the base but dry: boil-dry stop, held until lifted; pushed as it happens | lifted three times at 13:08 UTC; switched on empty at 13:29:47, it stopped itself at 13:30:17 (`01 01`, power off, `temp_ctrlerr` stayed 0), lifted to fill at 13:30:50, back with water at 13:32:54 |
| `aa 01 ..` | reply to a cloud power command (within 0.5 s of each one at 13:02 UTC); not decoded | |

Selecting or editing a mode sends the pair `aa 05 00 <wm>` + `aa 05 <wm> <°F>`
with `setTem` = temperature × 100. The schedule takes only a start time; it uses
the current mode's temperature and the keep-warm setting.

The kettle's own on button is not reported as such: pressing it on and off
(13:12:19 and 13:12:33 UTC) sent only `aa 19 01` and `aa 19 00`, no `aa 17`
button bit as on the H7175. So the H717A has no button event; Heating status
shows the press.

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

A preset write also selects that preset, as the Govee app's edit does (the
last preset edited is the current mode). While the kettle is on it then heats
to it; while off it stays off (12:13:02). So, like the app, the integration
allows a preset change only while the kettle is off, and sends nothing after
it: a switch back with the cloud workMode command (tried in bc6724f) started
the kettle (12:13:09: `aa 01 ..` start frame, `3a 05 02 d3` echo, then
`aa 19 01`). The cloud workMode command selects **and starts** the H717A.

So the integration selects H717A modes with the frame instead: a Brew mode as
`33 05 <wm> <its stored °F>`, a target as `33 05 01 <°F>` (workMode 1). The
cloud API carries them only without AWS IoT or before the mode's temperature
is reported. Power stays the cloud on/off. Confirmed on hardware: Coffee and
a 190 °F target were selected with the kettle off, and it stayed off. A preset
change while on is refused and sends nothing.

These controls show only what the kettle reports back, so a frame it refuses
leaves them unchanged. Each sent message is in the diagnostics command history
(`ptReal <hex> ...`).

## The manual's alerts (Govee's H717A manual V2.0, 2024-07-25)

| Kettle shows | Manual | Frames |
|---|---|---|
| `---`, solid red, 10 s beep | running out of water: boil-dry protection; add water once it has cooled | `aa 17 00 01 01` (No water) |
| ON/OFF red with water in it | false report of the kettle being lifted; re-seat it | `aa 17 00 02 02` |
| 3 beeps | finished boiling | `aa 19 04` |
| E1 or E2 | unplug the kettle, contact Customer Support | not seen; `sta.temp_ctrlerr` taken to carry it (always 0 so far), shown as the Fault sensor |

Below the water temperature, the target stops heating and the kettle keeps warm (manual), so `temp_ctrlerr` is not a water-above-target error.
