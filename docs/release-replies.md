# Release reply queue

Replies to post after the next release, on threads that no released commit references with `#N`. Those get replies automatically. The daily-release workflow (`.github/workflows/daily-release.yml`) posts each entry below after it creates the release, then empties this list and commits that. On a night with no release, the entries wait.

Add one `##` section per thread:
- `close: yes|no|duplicate|declined`: close the thread after replying (`no` leaves it open; `duplicate` and `declined` close it as not planned). Only use `yes` when the reporter confirmed the fix or asked for it to be closed.
- `brief:` what the reply must say. The workflow writes the comment from the brief, citing the released version only where the brief asks for it.

<!-- entries below; the workflow removes them once posted -->




## #288
close: no
brief: Thank brain169 for the diagnostics and the debug lines ("1 parsed, 3 skipped"). Same cause as #328: their Tap-to-Runs arrive from Govee sharing one internal id pair, and the integration kept only the first. This release (cite the version) keeps every Tap-to-Run. Warn plainly: on accounts with this problem, the one Tap-to-Run scene that already showed gets a new internal id once; after updating and restarting it keeps the same default entity id, so automations using it keep working, but a custom entity id, area or name set on that scene has to be set again. Also, on these accounts renaming a Tap-to-Run in the Govee app makes HA treat it as a new scene. Ask them to update, restart, confirm all four appear and run, and attach a fresh UI diagnostics download (Settings → Devices & services → Govee → ⋮ → Download diagnostics); its Tap-to-Run section now shows how many ids came from Govee's id pair and how many fell back to the name, which confirms the cause.

## #310
close: yes
brief: The reporter confirmed all 30 bulbs work on v2026.11.2 or later. Thank them for the hardware-verified frames and close. Nothing in this release changes this thread, so do not cite this version.

## #314
close: no
brief: Thank them for the diagnostics. They confirm the gap: the Govee app's own DIY list for the H61D3 holds 7 DIYs, the official Developer API returned 3, and the two lists share none by id, so the missing DIYs exist only in the app's list. The next step is listing the app's DIYs in the dropdown and finding how to start them, which is being worked on; it is not in this release. No action needed from them for now. Do not cite this version.

## #298
close: no
brief: Thank them for the diagnostics. The Govee app's DIY list for the H7087 holds 9 DIYs while the official Developer API returned none, the same gap as #314. Listing the app's DIYs in the dropdown is being worked on (tracked with #314); it is not in this release. No action needed for now. Do not cite this version.

## #324
close: no
brief: Thank them for the diagnostics. This is the same gap as #314 and #298: Govee's official Developer API leaves out DIYs the Govee app shows, so the integration has nothing to list. The fix is tracked with #314 (reading the app's own DIY list); it is not in this release. Ask them, if they use the Govee account email/password sign-in, to attach a fresh UI diagnostics download (Settings → Devices & services → Govee → ⋮ → Download diagnostics) after updating to v2026.11.3 or later, since its diy_scenes section counts the app's DIYs. Do not cite this version.

## #325
close: no
brief: Thank them. Ask for the H5086's UI diagnostics download (the device's page → ⋮ → Download diagnostics, or Settings → Devices & services → Govee → ⋮ → Download diagnostics), taken while something is plugged in and drawing power, so we can see which power and energy values Govee reports for it and why the entity shows Unknown. Do not cite this version.

## #329
close: no
brief: Thank bradleytech25 and neiltaylor07 for the event list and the full make → full → empty → out-of-water status capture. Ice maker support (H8120) is planned from these captures; it is not in this release. Nothing else is needed for now; we will ask for a test once a build exists. Do not cite this version.

## #241
close: no
brief: Thank praxis88 for the Part/All × Movie/Game table and the four working send_raw_ptreal frames. This release (cite the version) adds a "DreamView sync mode" select on the H6099 with those four modes, sending exactly those frames. Picking a mode while DreamView is on switches at once; while it is off, the choice is used the next time the DreamView switch turns on. The light never reports its mode, so the select shows the last choice (Part, game until one is made, which is what the switch has sent since v2026.11.3). Ask H6099 owners to update and confirm each of the four modes behaves like the app, and that the switch starts syncing. Leave the issue open until they confirm.

## #330
close: no
brief: Thank them for the detailed report. PR #336 from another user addresses this (scene lists saved between restarts and fetched in parallel with one deadline, so setup no longer waits on a slow cloud) and is under review; it is not in this release. Do not cite this version.

## #308
close: yes
brief: The reporter said this can be closed. This release (cite the version) sends power-off over LAN again for the H60A6 on firmware 1.00.49 and later, as both owners asked; firmware 1.00.48 and earlier, or a firmware version the LAN scan doesn't report, still turns off through the cloud. Thank muccijacopo and Rballesteros for the firmware testing. Close, and invite a reopen if a light on 1.00.49 or later turns back on after an off from Home Assistant.

## #285
close: duplicate
brief: Thank Irmark40 again. The Lightning-A/B/C problem was the missing scene paramId, tracked and fixed in #309 and shipped in v2026.11.1; there has been no reply since. Close as a duplicate of #309 and invite a reopen if the three scenes still look the same on v2026.11.1 or later. Do not cite this version.

## #316
close: no
brief: Short follow-up, no thanks paragraph. The mqtt_silent fix shipped in v2026.11.2 (status queries count only for devices the integration believes are online). Ask whether it is resolved for them on the current version, or for what we last asked for, and say we'll close this in two weeks without a reply. Do not cite this version.

## #309
close: no
brief: Short follow-up, no thanks paragraph. The scene paramId fix shipped in v2026.11.1. Ask whether it is resolved for them on the current version, or for what we last asked for, and say we'll close this in two weeks without a reply. Do not cite this version.

## #307
close: no
brief: Short follow-up, no thanks paragraph. The H6054 brightness scale fix shipped in v2026.11.1. Ask whether it is resolved for them on the current version, or for what we last asked for, and say we'll close this in two weeks without a reply. Do not cite this version.

## #305
close: no
brief: Short follow-up, no thanks paragraph. The via_device_id change shipped in v2026.11.1. Ask whether it is resolved for them on the current version, or for what we last asked for, and say we'll close this in two weeks without a reply. Do not cite this version.

## #301
close: no
brief: Short follow-up, no thanks paragraph. The H3A53 segment count from account settings shipped in v2026.11.1. Ask whether it is resolved for them on the current version, or for what we last asked for, and say we'll close this in two weeks without a reply. Do not cite this version.

## #261
close: no
brief: Short follow-up, no thanks paragraph. The H1A42 five-segment change shipped in v2026.11.1. Ask whether it is resolved for them on the current version, or for what we last asked for, and say we'll close this in two weeks without a reply. Do not cite this version.

## #315
close: no
brief: Short follow-up, no thanks paragraph. We asked for versions and a diagnostics download of the H6022. Ask whether it is resolved for them on the current version, or for what we last asked for, and say we'll close this in two weeks without a reply. Do not cite this version.

## #296
close: no
brief: Short follow-up, no thanks paragraph. We explained Govee's Platform API returns no DIY list for the H60B3; if they sign in with their Govee account, v2026.11.3 diagnostics now count the app's own DIY list, which would help (same gap tracked in #314). Ask whether it is resolved for them on the current version, or for what we last asked for, and say we'll close this in two weeks without a reply. Do not cite this version.

## #299
close: no
brief: Short follow-up, no thanks paragraph. We asked which device model and for a diagnostics download. Ask whether it is resolved for them on the current version, or for what we last asked for, and say we'll close this in two weeks without a reply. Do not cite this version.

## #289
close: no
brief: Short follow-up, no thanks paragraph. We asked them to update from 2026.10.0, check both adapters are enabled in Settings → System → Network, and send diagnostics (its lan_discovery block). Ask whether it is resolved for them on the current version, or for what we last asked for, and say we'll close this in two weeks without a reply. Do not cite this version.

## #236
close: no
brief: Short follow-up, no thanks paragraph. We explained the diagnostics show Govee's own stored readings for the two sensors are stale (the H5151 gateway seems to have stopped passing them on) and suggested checks and re-pairing or reading them over Home Assistant's own Bluetooth. Ask whether it is resolved for them on the current version, or for what we last asked for, and say we'll close this in two weeks without a reply. Do not cite this version.
