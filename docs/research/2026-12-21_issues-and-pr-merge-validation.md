---
date: 2026-12-21
topic: issues-and-pr-merge-validation
type: Feature Investigation
status: complete
---

# Open issues and PR merge validation, 2026-12-21

## Summary

A sweep of 41 open issues and 18 open PRs on `main` at `1bc6e2f` (v2026.12.1, released 2026-12-10). Four read-only triage agents covered the bug issues, the feature issues, the small PRs and the large PRs. Every PR head that merges cleanly was run through the full suite, mypy and black in a throwaway worktree. Everything below went into the 2026-12-22T02:00Z release.

## Research questions

1. Which open PRs can merge, and what must change first?
2. Which PRs overlap or supersede each other?
3. Which bug issues can be fixed now, from code alone?
4. Which feature requests have enough protocol data to build?
5. Which threads are waiting on reporters, and which can close?

## Findings

### Q1/Q2 PRs

| PR | Verdict | Notes |
|---|---|---|
| #364 | merge | Dependabot pin; the SHA matches claude-code-action v1.0.298 |
| #358, #354, #371, #357, #369, #348, #327, #334 | merge | Full suite passes on each head (≈5,000 tests, 99.6 %) |
| #343 | merge | Draft; the es/ca placeholders now match en (#359) |
| #367 | merge | Folded into the #362 conflict resolution (`KETTLE_FRAME_SKUS` keeps H7173) |
| #344 | merge, then fix | mypy `no-any-return` at `coordinator.py` `_lan_stale_seconds`; fixed by typing the interval |
| #362 | merge | Supersedes #340. It carries #369's DIY-refresh files, so #369 was merged first |
| #336 | merge with conflict resolution | Built on the old DIY probe (`_maybe_schedule_diy_probe`). The resolution keeps main's `_account_scenes` path and adds `_schedule_save()` to it |
| #333 | merge with conflict resolution | Removes the H60B0 light-mode select and the ripple/bottom/side switches in favour of lights. This is a breaking change for automations, limited to the H60B0 |
| #365 | merge, then allow-list | It read `aa 05` on every scene light. Ruling: keep #365 and limit it with `SCENE_STATE_FROM_FRAMES_SKUS` (H16B0, H6022, H1AB1, H60A1, H1A43, H66A0) |
| #332 | close, superseded | Same endpoint and hook as #365; H1AB1 only, about 1,000 lines |
| #340 | close, superseded | Strict subset of #362 |

On #365's `AppVersion 7.3.30` header: it was kept, because `docs/govee-protocol-reference.md` §4.4 documents that value for `light-effect-libraries`. The endpoint is public and sends no account data.

### Q3 Bugs fixed from code

- **#368:** H706A/H706C are added to `BFF_SEGMENT_COUNT_SKUS`. `_segment_index_out_of_range` now trusts the `bff` source, but never below `BFF_SEGMENT_COUNT_CLEANUP_FLOOR` (2).
- **#346:** `LAN_PTREAL_EXCLUDED_SKUS = {"H60A6"}` makes `_lan_ptreal_ip` return None, so `send_raw_ptreal` goes over AWS IoT.
- **#345:** `_fetch_device_state` keeps the existing power and brightness when the cloud disagrees and `_lan_read_is_fresh` holds, meaning a LAN read was applied within two poll intervals.
- **#361:** `_refresh_lan_reads` retries the devices that missed, once, with `LAN_READ_RETRY_WINDOW` (2 s). Demoted devices move to `_lan_demoted`, are read every poll, and are promoted back on their first reply.
- **#347:** a mismatched LAN write readback is read again after `LAN_WRITE_CONFIRM_RETRY_DELAY` (0.5 s) before it counts as a miss.

### Q4 Features built

- **#366:** H6093 sound volume. A number entity writes `33 32 <vol>`, and the value is read from `aa 34` byte 6 only while the playing bit is set.
- **#355:** H610A left/right side switches. They write `33 33 <val>`, are optimistic and restored, and share one value in `state.toggles`.

### Q5 Thread state

- **Need data (asks queued):** #360, #353, #351, #341, #363, #342, #338, #356.
- **Close, confirmed:** #325, #301, #241, #324 and #329 (after #357).
- **Close, stale:** we said two weeks ago that these would close without a reply.
  - Shipped fixes: #309, #307, #207.
  - Never answered: #299, #287, #281, #244, #239, #236.
- **Deferred:** #304 (H607C Music DreamView, L) and #208 (H7026, waiting for the reporter's test).

## Dissent / Contradictory Evidence

- **#365 vs #332.** #332 has the in-flight handling for mode changes started from HA, which #365 lacks; #365 guards only with the optimistic grace window. #365 was chosen for breadth (it needs no login). If HA-started scene changes flicker on the allow-listed models, port #332's `_ModeChangeFlight`.
- **#345 and #361 change LAN behaviour for every device.** The standing rule is to ship such changes on a release day of their own. Ruling: the user waived it on 2026-12-21 ("Tonight with the rest").
- **#355 with both sides off** sends `33 33 00`. Only `10`, `01` and `11` were verified on hardware.

## Recommendation

### Decision

Merge every PR except #332 and #340, which are superseded. Land the five code fixes and the two features. Queue replies and closes in `docs/release-replies.md`. Let the 02:00Z daily release ship it all.

### Rationale

Each PR head passes the full suite on its own. The integrated `main` was gated once more locally before the push: pytest, black, flake8, mypy and the coverage floor. The overlap decisions (#362 over #340, #365 over #332) and the LAN behaviour waiver are user rulings or reviewer verdicts, recorded above.
