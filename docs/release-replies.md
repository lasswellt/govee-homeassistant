# Release reply queue

Replies to post after the next release, on threads that no released commit references with `#N`. Those get replies automatically. The daily-release workflow (`.github/workflows/daily-release.yml`) posts each entry below after it creates the release, then empties this list and commits that. On a night with no release, the entries wait.

Add one `##` section per thread:
- `close: yes|no|duplicate|declined`: close the thread after replying (`no` leaves it open; `duplicate` and `declined` close it as not planned). Only use `yes` when the reporter confirmed the fix or asked for it to be closed.
- `brief:` what the reply must say. The workflow writes the comment from the brief, citing the released version only where the brief asks for it.

<!-- entries below; the workflow removes them once posted -->






## #351
close: no
brief: Thank picklem7 for the diagnostics. They show both H8022 lamps on the Govee account, and one answering the local network scan, but neither is in the list Govee's Developer API returns. The integration builds its lights from that list, which is why they aren't detected and why adding them by IP doesn't help; Tap-to-Run works because it goes through the account. The lamp that answered the scan didn't reply to a status request, so local control isn't confirmed either. Ask two things: is LAN Control turned on for both lamps in the Govee app (device settings), and could they ask Govee support to add the H8022 to the Developer API, which would make the lamps appear here. Meanwhile the lamps appear to support Matter, so Home Assistant's own Matter integration may be able to control them. Don't promise support or a date, and don't quote any codes or IDs from the file.

## #342
close: no
brief: Thank Alkynao for the two logs. Alkynao read them right: both contain the same frame (33 05 00 followed by zeros), which is the box's reply to a command and carries no mode, so they can't tell the modes apart. The box's own status report should. Ask for this, once per DreamView mode: pick the mode in the Govee app, run the govee.request_status action on the H8604 from Developer tools → Actions, wait a few seconds, then get a diagnostics download (Settings → Devices & services → Govee → ⋮ → Download diagnostics) and name the file after the mode. Two different modes are enough to start.
