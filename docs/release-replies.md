# Release reply queue

Replies to post after the next release, on threads that no released commit references with `#N`. Those get replies automatically. The daily-release workflow (`.github/workflows/daily-release.yml`) posts each entry below after it creates the release, then empties this list and commits that. On a night with no release, the entries wait.

Add one `##` section per thread:
- `close: yes|no|duplicate|declined`: close the thread after replying (`no` leaves it open; `duplicate` and `declined` close it as not planned). Only use `yes` when the reporter confirmed the fix or asked for it to be closed.
- `brief:` what the reply must say. The workflow writes the comment from the brief, citing the released version only where the brief asks for it.

<!-- entries below; the workflow removes them once posted -->







## #347
close: yes
brief: Thank brain169 for confirming that LAN control stays fast on the H61E6 since v2026.12.2, and say the issue is being closed; they can reopen or comment if the 300-second LAN pauses come back.

## #353
close: no
brief: Thank Araknus13 for the router capture. It shows the H5044 is still connected to AWS IoT and sends something near its hourly slot, so our earlier statement that the gateway had stopped publishing was too strong; the account's session simply receives nothing from it. This release does not fix that: it makes the test possible. `govee.request_status` now accepts the H5044 itself, or the H5310 behind it, and sends the query to the gateway's topic. Say that whether AWS IoT allows that publish is unknown, and that a refusal drops the MQTT session, which then reconnects; after two such drops the gateway is left out until a reload. Ask them to run the action once on the H5044, wait a minute, and report from a new diagnostics download the values of inbound_messages, last_inbound_at, status_query_strikes and connected_since (quoted fields are fine, no need to attach the file). If the query is accepted but nothing arrives, the remaining cause is on Govee's side and the hourly cloud reading stays the source.
