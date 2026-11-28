## 2026-11-28T16:10:00Z plan created
Ruling: class=architectural tasks=9; new scene platform, account-API fetchers and an MQTT raw publish across about 15 files. The from-research doc answered the interview, and the user approved both tracks at the gate.

## 2026-11-28T16:10:59Z T-009 scope tightened
Ruling: defer opt-in; the probe is capped at once per device per load (diyScene devices only, no retry) after a side-agent review flagged unvetted traffic for all account-login users (T-009, plan).

## 2026-11-28T16:31:40Z build start (autonomous, sequential)
Ruling: defer; build on branch feat/tap-to-run-diy-probe, merge to main after the 2026-11-29T02:00Z release so v2026.11.3 carries none of it and the queued #288/#314 briefs stay true (plan, build). Gate uses the repo's mypy + pytest (venv314), not the toolchain's pyright row, which is not this repo's gate.
## 2026-11-28T16:31:40Z build T-001 start (attempt 1)
## 2026-11-28T16:33:03Z verify T-001 ok=true
Ruling: defer; pyright PostToolUse diagnostics are an environment artefact (pyright cannot see venv314 imports); mypy strict is the repo gate and passes (T-001, round 1)
## 2026-11-28T16:33:03Z build T-002 start (attempt 1)
## 2026-11-28T16:34:17Z verify T-002 ok=true
## 2026-11-28T16:34:17Z build T-003 start (attempt 1)
## 2026-11-28T16:35:13Z verify T-003 ok=true
## 2026-11-28T16:35:13Z build T-004 start (attempt 1)
## 2026-11-28T16:37:29Z T-004 verify repair
Ruling: spec-defect; the coverage check ran only 5 config-flow test files (92.58% with or without T-004); config_flow.py is 100% only across the full suite, so the check now runs the full suite (operator repair of that one verify cmd) (T-004, round 1)
## 2026-11-28T16:37:54Z verify T-004 ok=true
## 2026-11-28T16:37:54Z build T-005 start (attempt 1)
## 2026-11-28T16:41:03Z verify T-005 ok=true
## 2026-11-28T16:42:12Z verify T-005 ok=true (after main-thread fix 6526c08: never-fetched list counts as due)
## 2026-11-28T16:42:12Z build T-006 start (attempt 1)
## 2026-11-28T16:44:55Z verify T-006 ok=true
Ruling: defer; rename refresh pops the cached Entity.name (HA keeps translation_placeholders and name as separate cached properties); setup-time stale cleanup skips an empty list, so scenes deleted while HA was down stay until the next change signal or option toggle (T-006, round 1)
## 2026-11-28T16:44:55Z build T-007 start (attempt 1)
## 2026-11-28T16:46:35Z verify T-007 ok=true
## 2026-11-28T16:46:35Z build T-008 start (attempt 1)
## 2026-11-28T16:48:07Z verify T-008 ok=true
## 2026-11-28T16:48:07Z build T-009 start (attempt 1)
## 2026-11-28T16:50:19Z verify T-009 ok=true
Ruling: defer; a probe that could not run (no credentials, no goodsType, no login after retry) leaves the device unprobed, so a later Developer DIY fetch (24 h TTL) may try again; no call is made in the first two cases (T-009, round 1)
## 2026-11-28T16:51:04Z build complete 9/9 done
Ruling: defer; full sweep green on feat/tap-to-run-diy-probe (black, flake8, mypy strict, 4893 tests, 99.6% coverage, one_click.py raised from 93.2% to 100%). Merge to main after the 2026-11-29T02:00Z release, then /blitz:check --scope plan (plan, build)
## 2026-11-28T17:58:08Z check CONDITIONAL check-report.md
Ruling: spec-defect; critic REJECT (malformed 200 deleted scenes; fetch stamp set before the await) fixed in f6c63d4 with regression tests; critic not re-run (plan, check)
