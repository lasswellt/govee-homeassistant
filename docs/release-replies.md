# Release reply queue

Replies to post after the next release, on threads that no released commit references with `#N`. Those get replies automatically. The daily-release workflow (`.github/workflows/daily-release.yml`) posts each entry below after it creates the release, then empties this list and commits that. On a night with no release, the entries wait.

Add one `##` section per thread:
- `close: yes|no|duplicate|declined`: close the thread after replying (`no` leaves it open; `duplicate` and `declined` close it as not planned). Only use `yes` when the reporter confirmed the fix or asked for it to be closed.
- `brief:` what the reply must say. The workflow writes the comment from the brief, citing the released version only where the brief asks for it.

<!-- entries below; the workflow removes them once posted -->





## #352
close: no
brief: This release (cite the version) includes PR #354 by jmichelsen: a write-only LAN light (a `!` entry in lan_targets) now stays available when the Govee cloud is down, since it never answers LAN reads to prove it is alive. Thank jmichelsen and Indastri, and ask Indastri to confirm once updated.

## #359
close: no
brief: This release (cite the version) includes PR #343 by felix-windsor, which removes the {device_name} placeholders from the Spanish and Catalan entity names, so Home Assistant accepts them again. Thank felix-windsor and eric9590, and ask eric9590 to confirm the Spanish names show after updating.

## #339
close: no
brief: This release (cite the version) includes PR #362 by tebbers: the H717A's status frames (heating, keep warm, on base, the reached-target frame) are decoded, and target temperature, presets, keep warm and beep can be set. Thank tebbers and yelnady (whose PR #340 first mapped the aa 19 frames). Ask yelnady to try it and say whether "reached target" now shows; the aa 19 03 state is still unmapped, so a capture taken just before it arrives would help.

## #329
close: yes
brief: The H8120 ice maker entities shipped in v2026.12.1 and neiltaylor07 and oakbot-com confirmed them. This release (cite the version) adds PR #357 by ShakataGaNai: daily ice production, cleaning hours and the nightlight state. Thank all three. Closing; open a new issue for anything else on the ice maker.

## #211
close: no
brief: This release (cite the version) includes PR #333 by joshcarst: the H60B0's ripple, side and bottom lights are now separate light entities with their own colour (or colour temperature for the bottom light) and brightness, built on the frame table posted here. They replace the earlier ripple/bottom/side switches and the light mode select, so automations that used those need updating. Thank joshcarst and JinjAdmin, and ask RuslanMelnychenko to confirm.

## #314
close: no
brief: This release (cite the version) includes PR #369 by tebbers: the Refresh scenes button now picks up DIYs created in the Govee app after setup, listed once each. Ask cwar36 to update, press Refresh scenes on the H61D3, and say whether the DIYs appear.

## #298
close: no
brief: This release (cite the version) includes PR #369 by tebbers: the Refresh scenes button now picks up DIYs created in the Govee app after setup, listed once each. Ask khilzinger to update, press Refresh scenes on the H7087, and say whether the DIYs appear.

## #296
close: no
brief: This release (cite the version) includes PR #369 by tebbers: the Refresh scenes button now picks up DIYs created in the Govee app after setup, listed once each. Ask Pauli29 to update, press Refresh scenes on the H60B3, and say whether the DIYs appear.

## #324
close: yes
brief: Thank zscramer for testing on v2026.12.1: DIYs made in the app and snapshots now list on the H3501. DIYs downloaded from Govee's Share Space still don't, because the account's DIY list doesn't include them; saving one as a snapshot in the app is the workaround. Closing; open a new issue if Share Space DIYs matter to you and we'll look at where the app keeps them.

## #325
close: yes
brief: Thank GobraKi for confirming the H5086 readings appear after signing in with the Govee account. Closing; reopen if they go missing again.

## #301
close: yes
brief: Thank ewagsjr for confirming the H3A53 now uses the account's segment count (11) on a clean install. Closing; per-light static patterns can go in a new feature request if wanted.

## #241
close: yes
brief: Migz93, praxis88 and benharvey1985 confirmed the H6099 DreamView switch and sync mode work; the shortcut follow-up lives in #356. Closing; Jan-Niklas703, reopen if it still doesn't work for you on the current version.

## #309
close: yes
brief: The scene paramId fix shipped in v2026.11.1 and there has been no reply in the two weeks since we asked. Closing; reopen with a diagnostics download if scenes still report success without changing the light.

## #307
close: yes
brief: The H6054 brightness scaling fix shipped in v2026.11.1 and there has been no reply in the two weeks since we asked. Closing; reopen with a diagnostics download if brightness still looks wrong.

## #207
close: yes
brief: The timeout handling fix shipped in v2026.9.12 and there has been no reply in the two weeks since we asked. Closing; reopen if a timeout still shows up as "Unknown error".

## #299
close: declined
brief: No reply in the two weeks since we asked which DreamView device this is and for a diagnostics download, so closing for now. Reopen (or open a new issue) with the model number and diagnostics and we'll pick it up.

## #287
close: declined
brief: No reply in the two weeks since we asked for diagnostics and the unit the Govee app shows, so closing for now. Reopen with a diagnostics download if the H5107 still shows the wrong value on the current version.

## #281
close: declined
brief: No reply in the two weeks since we asked, so closing for now. Since v2026.12.1, DIYs made in the Govee app are listed when the integration is signed in with the Govee account, which may already cover the H70B6. Reopen with a diagnostics download if the DIY selector is still missing.

## #244
close: declined
brief: No reply in the two weeks since we asked for diagnostics, so closing for now. Reopen with a diagnostics download if the H5054 still doesn't update on the current version.

## #239
close: declined
brief: No reply in the two weeks since our questions about the H7045's white mode, so closing for now. Reopen any time with the answers and we'll pick it up.

## #236
close: declined
brief: No reply in the two weeks since we asked. The diagnostics showed the H5151 gateway's cloud data itself going stale, which the integration can't work around. Closing for now; reopen if the readings stay Unknown while the Govee app shows current values on the current version, with a fresh diagnostics download.

## #340
close: declined
brief: Thank yelnady for this PR and for the aa 19 frame captures. PR #362 by tebbers, merged for this release (cite the version), covers everything here (heating status, keep warm, on base) and adds the H717A controls, so closing this one as superseded. Your aa 19 03 capture is credited there, and #339 stays open for the unmapped state.

## #332
close: declined
brief: Thank Luca-Bachini-Barr for this PR and for working through every review point. PR #365 by pjordanandrsn, merged for this release (cite the version), reads the same aa 05 mode report and the same scene catalog without needing an account login, and the H1AB1 is on its list of models, so closing this one as superseded. Ask Luca-Bachini-Barr to try the release on the H1AB1 and open an issue if a scene started in the app doesn't show, mentioning the in-flight handling from this PR if it is missed.

## #360
close: no
brief: Thanks lamjue. The cloud accepts the Christmas Gift scene on the H6076 but the light doesn't change, while it works through the Govee app over LAN, which points at a scene the Developer API can't play. Ask for a diagnostics download (Settings → Devices & services → Govee → ⋮ → Download diagnostics) taken right after trying the scene from Home Assistant, and whether other scenes on the H6076 work from Home Assistant.

## #353
close: no
brief: Thanks Araknus13. The diagnostics show the AWS IoT connection up but no frames at all from the H5044 since late September, so the gateway itself stopped publishing to the account topic; the regular poll still reads it. Ask them to update to this release (cite the version), call the govee.request_status action on the H5044 and on one sensor behind it from Developer tools → Actions, and then post a new diagnostics download, so we can see whether the gateway answers a direct status request.

## #351
close: no
brief: Thanks picklem7. The H8022 (Lamp 2S) isn't known to the integration yet, and the configuration export shows only the options. Ask for a diagnostics download (Settings → Devices & services → Govee → ⋮ → Download diagnostics): it shows whether Govee's API lists the lamp at all and which capabilities it gives, which decides how to add it.

## #341
close: no
brief: Thanks JakesPocket. The report is from v2026.10.0; ask them to update to this release (cite the version), which keeps several stale cloud states from overriding fresher ones, and to send a diagnostics download (Settings → Devices & services → Govee → ⋮ → Download diagnostics) taken right after the plug shows "on" after a scheduled off, if it still happens.

## #363
close: no
brief: Thanks davbib-solo. The H7149's numbered mist levels aren't mapped yet because the integration only knows named levels (low, medium, high). Ask for a diagnostics download (Settings → Devices & services → Govee → ⋮ → Download diagnostics): it holds the exact level names and values the API gives for the H7149, which is what the mapping needs.

## #342
close: no
brief: Thanks Alkynao. The DreamView mode select uses frames captured on the H6099, and the H8604 may use different ones. Ask for a diagnostics download (Settings → Devices & services → Govee → ⋮ → Download diagnostics) taken while each DreamView mode is active in the Govee app (one download per mode is best), since the last status frames in it show which mode bytes the H8604 uses.

## #338
close: no
brief: Thanks dubistimeless. The diagnostics mentioned in the report didn't arrive. Ask for a diagnostics download (Settings → Devices & services → Govee → ⋮ → Download diagnostics) taken while DreamView / video sync is on in the Govee app, and one with it off, so we can tell whether the H6098 uses the same frames as the H6099 before adding the switch.

## #356
close: no
brief: Thanks Migz93 and Kurokodairu for the 33 60 01 01 01 finding. Before adding it, ask whether anyone with two or more DreamView shortcuts can capture the frames for starting the second one (a diagnostics download right after starting it in the app), since the bytes after 33 60 likely pick the shortcut and one example can't show which byte that is.
