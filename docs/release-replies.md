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
