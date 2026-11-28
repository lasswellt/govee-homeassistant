# Release reply queue

Replies to post after the next release, on threads that no released commit references with `#N`. Those get replies automatically. The daily-release workflow (`.github/workflows/daily-release.yml`) posts each entry below after it creates the release, then empties this list and commits that. On a night with no release, the entries wait.

Add one `##` section per thread:
- `close: yes|no|duplicate|declined`: close the thread after replying (`no` leaves it open; `duplicate` and `declined` close it as not planned). Only use `yes` when the reporter confirmed the fix or asked for it to be closed.
- `brief:` what the reply must say. The workflow writes the comment from the brief, citing the released version only where the brief asks for it.

<!-- entries below; the workflow removes them once posted -->




## #288
close: no
brief: Tap-to-Run is added in this release (cite the version). Thank the reporter for the exec-plat/home test, which showed the integration's existing account login is enough, so no extra sign-in is needed. How to use it: needs the Govee account email/password sign-in; turn on "Tap-to-Run scenes" in the integration's options (Settings → Devices & services → Govee → Configure). Each Tap-to-Run then appears as a scene named "Tap-to-Run <name>" on the "Govee Integration" device; activating it (or `scene.turn_on`) sends the same stored commands the app sends, in order. The list refreshes every 24 hours (reload the integration to pick up changes sooner). Tap-to-Runs whose steps only work over Bluetooth are skipped, and scenes are unavailable while the MQTT connection is down. Ask them to update, turn the option on, check that each scene behaves like the app, and attach the UI diagnostics download (Settings → Devices & services → Govee → ⋮ → Download diagnostics), which shows how many Tap-to-Runs were found and skipped. Leave the issue open until they confirm.

## #314
close: no
brief: Explain from their diagnostics: Govee's official Developer API returned 3 DIY scenes for the H61D3 with no error, so the integration shows everything that API sent; the three DIYs created on the device after it joined the account are missing from Govee's own response. Other Govee API users report the same partial DIY lists, and Govee has not explained the rule. This release (cite the version) adds a diagnostics-only check: for account sign-in users it reads the Govee app's own DIY list for each DIY-capable device once per start and records how many DIYs it holds and how many match the official list. It does not change the DIY dropdown yet. Ask them to update, restart, open the DIY dropdown once (or press the device's refresh-scenes button), then attach a fresh UI diagnostics download (Settings → Devices & services → Govee → ⋮ → Download diagnostics); the result decides how we add the missing scenes. Leave the issue open.

## #298
close: no
brief: Thank them for the log. It shows Govee's Developer API returned 0 DIY scenes for the H7087 ("Fetched 0 DIY scenes") with no error, so the integration is showing everything that API sent; this matches #314, where Govee's API leaves out DIYs the app shows. This release (cite the version) adds a diagnostics-only check of the Govee app's own DIY list for each DIY-capable device. Ask them to update, restart, and attach the UI diagnostics download (Settings → Devices & services → Govee → ⋮ → Download diagnostics), not the log, which shows how many DIYs the app's list holds. Leave the issue open.

## #200
close: yes
brief: The reporter said this could be closed and our stale notice (2026-11-15) got no reply. Close it, thank them for the power-monitoring data, and say a new issue with fresh diagnostics is welcome if the H7124 air-quality states come up again. Nothing in this release changes this thread, so do not cite this version.

## #201
close: yes
brief: Our stale notice (2026-11-15) said we would close in two weeks; there has been no reply since the fix shipped in v2026.09. Close it, and invite them to reopen if the value-out-of-range error comes back. Nothing in this release changes this thread, so do not cite this version.

## #215
close: yes
brief: Our stale notice (2026-11-15) said we would close in two weeks; no Music Mode data arrived. Close it, mention music mode was reworked since (the app's own music frame for supported lights), and invite a reopen with a diagnostics download if it still fails. Nothing in this release changes this thread, so do not cite this version.

## #213
close: yes
brief: The H66A0 DreamView changes shipped in v2026.10.2 and nobody has reported a problem since. Close it and invite a reopen with a diagnostics download if DreamView still misbehaves. Nothing in this release changes this thread, so do not cite this version.

## #222
close: yes
brief: The silent-repair fix shipped in v2026.11.0 and there has been no follow-up since. Close it; if the H5044 gateway still sends no frames on a current version, ask them to reopen with a fresh diagnostics download. Nothing in this release changes this thread, so do not cite this version.

## #237
close: yes
brief: Fixed in v2026.10.1 (H5108 excluded from the status sweep) with no reports since. Close it and invite a reopen if the MQTT session drops again. Nothing in this release changes this thread, so do not cite this version.

## #242
close: yes
brief: Fixed in v2026.10.1 (devices with a healthy LAN/BLE link or a recent AWS IoT push stay available) with no reports since. Close it and invite a reopen if it recurs. Nothing in this release changes this thread, so do not cite this version.

## #246
close: yes
brief: Fixed in v2026.11.0 (BLE back-off after failed writes, LAN preferred while healthy) with no reports since. Close it and invite a reopen if the transport switching comes back. Nothing in this release changes this thread, so do not cite this version.

## #265
close: yes
brief: The H7130 changes shipped in v2026.10.2 with no reports since. Close it and invite a reopen with a diagnostics download if controls are still missing or the heater still turns on by itself. Nothing in this release changes this thread, so do not cite this version.

## #278
close: yes
brief: Added in v2026.11.0 after the reporter's own hardware testing. Close it as done and thank them again for the patch. Nothing in this release changes this thread, so do not cite this version.

## #282
close: yes
brief: Fixed in v2026.11.0 (the silent repair now clears on the first message of a session) with no reports since. Close it and invite a reopen if the repair sticks again. Nothing in this release changes this thread, so do not cite this version.

## #207
close: no
brief: Ask once more whether the TimeoutError conversion (shipped in v2026.09, the error now reads cannot_connect) works for them; say we will close this in two weeks without a reply. Do not cite this version unless the brief says so.

## #239
close: no
brief: Gently remind them of the questions in our last comment about White Light on the H7045 and say we will close this in two weeks without a reply; they can reopen any time with the answers. Do not cite this version unless the brief says so.

## #244
close: no
brief: Remind them of the probe-wetting test we asked for on the H5054 and say we will close this in two weeks without a reply. Do not cite this version unless the brief says so.

## #281
close: no
brief: Remind them that Govee's Platform API returned an empty DIY list for the H70B6 and of what we asked them to confirm; mention the new release adds a diagnostics check of the Govee app's own DIY list (ask for a fresh diagnostics download after updating). Say we will close this in two weeks without a reply. Do not cite this version unless the brief says so.

## #287
close: no
brief: Remind them we need a diagnostics download of the H5107 and whether the Govee app shows Fahrenheit or Celsius for it; say we will close this in two weeks without a reply. Do not cite this version unless the brief says so.

## #295
close: declined
brief: Close as not planned: the cause is Home Assistant 2026.11's Marketplace keeping a stale record of the old LaggAt/hacs-govee repository under the same domain, which this integration cannot change. Point to the workaround already posted in this thread and to the Home Assistant core issue, and thank everyone who confirmed it. Do not cite this version.

## #297
close: declined
brief: Close as not planned: Govee exposes no playlist or auto-run capability in either API we can use, so there is nothing to pull in. Repeat the script/automation workaround briefly and say we will revisit if Govee adds it. Do not cite this version.

## #306
close: declined
brief: Close as not planned: the diagnostics show the Developer API key only returns 2 of the account's devices, which is decided by Govee's API (the key's account), not by the integration. Repeat the check from our last comment (key created in the same Govee account as the devices) and invite a reopen if a key from the right account still omits the H60B2. Do not cite this version.

## #209
close: declined
brief: Close as not planned: Govee's Developer API still returns no device record for the H7105, so the integration has nothing to build an entity from. Say we will add it if Govee starts listing it, and invite a reopen then. Do not cite this version.

## #241
close: no
brief: Thank Migz93, praxis88 and benharvey1985 for the side-by-side diagnostics and for finding the frame. In this release (cite the version) the H6099's DreamView switch sends the frame they confirmed, 33 05 00 01 08 64 00 02, instead of the generic one that entered video mode with neither Part nor All selected and left the backlight dark. Other DreamView models are unchanged. Ask them to update and confirm three things: turning the switch on starts syncing with the TV, it syncs the way the app's usual Part mode does (praxis88 thought the frame might be the faster "game" style; if so, say so and attach a diagnostics download taken right after tapping Part in the app so we can match the app's default), and turning it off restores their colour. Leave the issue open until confirmed.
