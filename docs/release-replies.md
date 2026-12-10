# Release reply queue

Replies to post after the next release, on threads that no released commit references with `#N`. Those get replies automatically. The daily-release workflow (`.github/workflows/daily-release.yml`) posts each entry below after it creates the release, then empties this list and commits that. On a night with no release, the entries wait.

Add one `##` section per thread:
- `close: yes|no|duplicate|declined`: close the thread after replying (`no` leaves it open; `duplicate` and `declined` close it as not planned). Only use `yes` when the reporter confirmed the fix or asked for it to be closed.
- `brief:` what the reply must say. The workflow writes the comment from the brief, citing the released version only where the brief asks for it.

<!-- entries below; the workflow removes them once posted -->




## #329
close: no
brief: This release (cite the version) adds ice maker support built from the captures in this thread. The H8120 is no longer a light: its power is a switch and its nightlight its own light. New entities: Ice size select (Small/Medium/Large Nugget), Mode select (ice making or cleaning), Pre-cool switch, Ice full / Water shortage / Ice bin removed binary sensors, a Status sensor (making ice, ice full, out of water, ice bin removed, defrosting, standby) with the reported off reasons as an attribute (button, app, schedule, no_water, bin_removed), and an event entity for cleaning completed and run interrupted. Ice full and water shortage also follow the OpenAPI events. The status entities need the Govee account sign-in (AWS IoT). Say that nothing breaks for current users: the machine's old light entity is kept so automations using it keep working, and a Repairs notice asks them to move those to the new power switch and then disable the old light, after which it disappears. New installs no longer get the light. Ask bradleytech25, neiltaylor07 and oakbot-com to update, run a cycle, and say whether each entity matches the machine; a UI diagnostics download (Settings → Devices & services → Govee → ⋮ → Download diagnostics) helps if anything is off.

## #314
close: no
brief: This release (cite the version) lists the DIYs that only the Govee app has in the DIY scene dropdown, after the ones the Developer API returns; it needs the Govee account email/password sign-in. Starting one is not confirmed on hardware yet, so the integration tries three ways in turn: the app's own effect data sent over the cloud link, Govee's official DIY command with the app's id, and a short DIY mode command. Ask them to update, restart, pick each of the missing DIYs, say whether the strip shows it, and attach a fresh UI diagnostics download (Settings → Devices & services → Govee → ⋮ → Download diagnostics); its app_diy_activation value shows which way was used.

## #298
close: no
brief: Same as #314 for the H7087: this release (cite the version) adds the 9 app-only DIYs to a DIY scene dropdown (the tree had none before, because the Developer API returned no DIYs). It needs the Govee account sign-in. Ask them to update, restart, try a few DIYs, say whether the tree shows them, and attach a fresh UI diagnostics download (Settings → Devices & services → Govee → ⋮ → Download diagnostics), whose app_diy_activation value shows which way of starting them was used.

## #324
close: no
brief: Same gap as #314 and #298. This release (cite the version) adds the DIYs that only the Govee app lists to the DIY dropdown when the Govee account email/password sign-in is set up. Ask them to update, restart, try one, say whether the light shows it, and attach a fresh UI diagnostics download (Settings → Devices & services → Govee → ⋮ → Download diagnostics).

## #261
close: yes
brief: Thank cbaum0407 for confirming on v2026.11.1 that all five H1A42 segments are exposed and each controls exactly its own part of the strip. Closing; reopen if it comes back.

## #305
close: yes
brief: Thank WaldenL for confirming the via_device change works. On the follow-up: the leak sensor code builds its DeviceInfo as a normal dictionary before handing it to Home Assistant, which is how HA expects DeviceInfo to be built, so it isn't the deprecated pattern. If Home Assistant logs an actual deprecation warning that names this integration, open a new issue with the log line and we'll fix it. Closing this one.

## #315
close: yes
brief: Glad the H6022 is working for alauver; closing as asked. Reopen or open a new issue if it acts up again.

## #316
close: yes
brief: Thank emerybarnes for confirming the false mqtt_silent repair no longer appears when every MQTT device is off. Closing; reopen if it comes back.

## #328
close: yes
brief: Thank aholzer58 for confirming on v2026.12.0 that every Tap-to-Run now gets its own scene. Closing; reopen if any go missing again.

## #288
close: yes
brief: Tap-to-Run scenes run from Home Assistant since v2026.11.3 (miller79 confirmed), and v2026.12.0 fixed only one of several Tap-to-Runs showing up (brain169 confirmed all four appear, and #328 confirmed the same). Thank miller79 for the govee2mqtt analysis and the endpoint testing that made this possible. Closing the feature request; problems with specific Tap-to-Runs can go in a new issue.

## #296
close: no
brief: Thanks for the diagnostics, Pauli29. This release (cite the version) adds the DIYs that only the Govee app lists to the DIY dropdown when the Govee account email/password sign-in is set up, which covers the H60B3 (same gap as #314). Ask them to update, restart, try one, say whether the lamp shows it, and attach a fresh UI diagnostics download (Settings → Devices & services → Govee → ⋮ → Download diagnostics).

## #241
close: no
brief: Thank Migz93 for testing all four Part/All × Movie/Game combinations on the H6099. On the H6046 light bars not resuming: those bars join DreamView only through the Govee app's Smart-tab shortcut, which the H6099's own DreamView command doesn't start. That's a separate feature, so ask them to open a new issue for it, with a UI diagnostics download (Settings → Devices & services → Govee → ⋮ → Download diagnostics). This thread stays open until Jan-Niklas703 confirms the sync mode select works for them.

## #289
close: no
brief: Thank stuartford for the diagnostics. They show the cause, and it isn't the second interface: the integration sees both adapters (interface_count 2), but the LAN scan failed with "[Errno 98] Address in use". Something else on the Home Assistant host already holds UDP port 4002 and doesn't allow it to be shared, so the integration switches its LAN mode off entirely. That's why the device_id=ip override didn't help either, because Govee devices always send their replies to port 4002. Ask them to look for whatever else listens on 4002: the govee2mqtt add-on, another Govee LAN tool or add-on running with host networking, or an outdated copy of the built-in Govee lights local integration. Stopping it (or setting it to share the port) and then reloading the Govee integration should bring LAN up. If nothing obvious turns up, ask them to run `netstat -ulnp | grep 4002` from the Advanced SSH & Web Terminal add-on with protection mode off, and post the output. Also mention that from this release (cite the version) Home Assistant shows a Repairs notice when this happens, instead of only a log line.

## #325
close: no
brief: Thank GobraKi for the two diagnostics. They show why the H5086 power sensors read Unknown: Govee's Developer API (the API key) only reports on/off for this plug. The voltage, current, power, energy and power factor arrive only over Govee's cloud push (AWS IoT), which needs the Govee account email and password sign-in, and that isn't set up (MQTT shows not_configured). Explain how: Settings → Devices & services → Govee → ⋮ → Reconfigure, enter the Govee account email and password, then type the verification code Govee emails. Readings should appear within a few minutes; the plug sends them when asked, and the integration asks on a timer. Mention that from this release (cite the version) Home Assistant shows a Repairs notice explaining this when power-monitoring plugs are set up without an account. Ask them to confirm, and to send a new diagnostics download if the sensors still read Unknown after signing in.
