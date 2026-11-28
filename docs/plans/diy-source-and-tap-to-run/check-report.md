---
result: CONDITIONAL
ts: 2026-11-28T17:58:08Z
ref: f6c63d432220873176ca0d9a47f9bb41803e3c74
scope: plan
plan: diy-source-and-tap-to-run
---

# Check: diy-source-and-tap-to-run

**Result:** CONDITIONAL · **Base:** main 89eeef4 · **Branch:** feat/tap-to-run-diy-probe

## Gates

| Gate | Result |
|---|---|
| mypy --strict (61 files) | 0 errors |
| flake8, black --check | clean |
| pytest full (Python 3.14, HA 2026.10.4) | 4900 passed, 1 skipped |
| coverage | 99.64 % total, config_flow.py 100 %, every module ≥ 96 % |
| Python 3.12 grammar (ast feature_version) | ok |
| tasks.sh verify T-001..T-009 | 9/9 pass at the fix commit |

## Critic (--mode reject, opus, fresh context)

Verdict **REJECT** on d386a0e, with 2 confirmed reject-authority findings. Both are fixed in f6c63d4, with regression tests:

1. **Every scene deleted on a broken reply.**
   - The bug: an HTTP 200 body without `data.components` parsed as an empty account, so every scene was deleted.
   - The fix: `fetch_one_clicks` now raises GoveeApiError, and the coordinator keeps the previous list.
   - Tests: `test_200_without_components_raises_api_error` (3 shapes), `test_200_with_empty_components_is_an_empty_account`.
2. **Cancelled fetch waited 24 h.**
   - The bug: `_one_clicks_fetched_at` was stamped before the request, so a startup fetch cancelled by its timeout still blocked the refresh for 24 h.
   - The fix: the time is stamped after the attempt finishes, so a cancelled one leaves no stamp.
   - Tests: `test_cancelled_fetch_leaves_no_stamp`, `test_failed_fetch_is_stamped`.

The critic was not re-run on the fix. Held-out checks: 6 of 9 passed on d386a0e. The 3 failures (T-002, T-005, T-006) were these two findings.

Advisory, not blocking:
- Stale scenes stay at setup when the list is empty.
- A probe that could not run (None) is retried on a later DIY fetch.
- A non-dict DIY option would raise. This predates the plan: `select.py` already calls `.get` on every option.

## Cannot verify

| What | Needs |
|---|---|
| Tap-to-Run scenes run like the app | the #288 reporter, after the release |
| groups-diys response shape, and overlap with the Developer ids | the #314 reporter's diagnostics |
| Entity.name cache refresh on rename under HA 2024.11 | an HA 2024.11 install (tests run on 2026.10.4) |

**Recommendation:** needs-human-review. The hardware results come from the reporters after the release.
