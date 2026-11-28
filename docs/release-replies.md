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
