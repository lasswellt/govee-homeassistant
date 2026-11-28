---
citations:
  - url: "https://github.com/anthropics/claude-code-action/blob/main/docs/security.md"
    title: "claude-code-action docs/security.md"
    pub_date: "2026"
    fetched_ts: "2026-10-24T12:40:00Z"
    claimed_span: "Use secrets.GITHUB_TOKEN scoped by job permissions, not a PAT; tool restriction reduces but does not eliminate token-recovery risk; hidden markdown can carry instructions"
    status: LIVE
  - url: "https://docs.github.com/en/actions/concepts/security/github_token"
    title: "GITHUB_TOKEN"
    pub_date: "2026"
    fetched_ts: "2026-10-24T12:44:00Z"
    claimed_span: "events made with GITHUB_TOKEN do not create workflow runs; workflow_dispatch and repository_dispatch always do; use a GitHub App installation access token or PAT instead"
    status: LIVE
  - url: "https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/trigger-a-workflow"
    title: "Triggering a workflow"
    pub_date: "2026"
    fetched_ts: "2026-10-24T12:46:00Z"
    claimed_span: "pushes code using the repository's GITHUB_TOKEN, a new workflow will not run even when the repository contains a workflow configured to run when push events occur"
    status: LIVE
  - url: "https://github.com/actions/create-github-app-token"
    title: "actions/create-github-app-token README"
    pub_date: "2026-10"
    fetched_ts: "2026-10-24T12:44:00Z"
    claimed_span: "An installation access token expires after 1 hour; revoked in the post step; permission-<name> inputs limit scope; default inherits all installation permissions"
    status: LIVE
  - url: "https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/creating-rulesets-for-a-repository"
    title: "Creating rulesets for a repository"
    pub_date: "2026"
    fetched_ts: "2026-10-24T12:44:00Z"
    claimed_span: "Eligible bypass actors include repository admins and GitHub Apps; modes Always allow or For pull requests only"
    status: LIVE
  - url: "https://docs.github.com/en/rest/repos/rules"
    title: "REST API endpoints for rules"
    pub_date: "2026"
    fetched_ts: "2026-10-24T12:50:00Z"
    claimed_span: "actor_type: Integration, OrganizationAdmin, RepositoryRole, Team, DeployKey, User; OrganizationAdmin is not applicable for personal repositories; exempt creates no bypass audit entry"
    status: LIVE
  - url: "https://hacs.xyz/docs/publish/integration/"
    title: "HACS: publish an integration"
    pub_date: "2026"
    fetched_ts: "2026-10-24T12:44:00Z"
    claimed_span: "It is preferred but not required to publish releases; HACS offers the five latest releases plus the default branch; manifest must define version"
    status: LIVE
  - url: "https://thehackernews.com/2026/06/claude-code-github-action-flaw-let-one.html"
    title: "Claude Code GitHub Action flaw (The Hacker News)"
    pub_date: "2026-06-04"
    fetched_ts: "2026-10-24T12:48:00Z"
    claimed_span: "RyotaK (GMO Flatt Security); crafted issue body; /proc/self/environ read despite guard; OIDC exchange to a write token; fixed in claude-code-action v1.0.94; ~50 permission-system bypasses reported"
    status: LIVE
  - url: "https://www.esecurityplanet.com/threats/ai-agents-create-critical-supply-chain-risk-in-github-actions/"
    title: "AI Agents Create Critical Supply Chain Risk in GitHub Actions (PromptPwnd coverage)"
    pub_date: "2025-12-04"
    fetched_ts: "2026-10-24T12:55:00Z"
    claimed_span: "Untrusted issue titles, PR bodies, commit messages inserted into LLM prompts in Actions; Gemini CLI, Claude Code Actions, Codex, GitHub AI Inference"
    status: LIVE
  - url: "https://labs.cloudsecurityalliance.org/research/csa-research-note-comment-control-github-prompt-injection-20/"
    title: "Comment and Control (CSA research note)"
    pub_date: "2026-04-17"
    fetched_ts: "2026-10-24T12:55:00Z"
    claimed_span: "PR title made Claude Code Security Review post ANTHROPIC_API_KEY and GITHUB_TOKEN; disclosure 2026-04-15"
    status: LIVE
  - url: "https://nvd.nist.gov/vuln/detail/CVE-2024-42471"
    title: "CVE-2024-42471 actions/artifact path traversal"
    pub_date: "2024-09"
    fetched_ts: "2026-10-24T12:55:00Z"
    claimed_span: "arbitrary file write via path traversal during artifact extraction; NVD texts give fixed versions 2.1.2 (en) and 2.1.7 (es)"
    status: LIVE
  - url: "https://osv.dev/vulnerability/GHSA-5xr6-xhww-33m4"
    title: "GHSA-5xr6-xhww-33m4 dawidd6/action-download-artifact"
    pub_date: "2024"
    fetched_ts: "2026-10-24T12:55:00Z"
    claimed_span: "artifact poisoning: fork artifacts searched by default before v6; fix allow_forks: false"
    status: LIVE
  - url: "https://github.com/orgs/community/discussions/43460"
    title: "Can we have \"Allow specified actors to bypass required status checks\" settings? #43460"
    pub_date: "2023"
    fetched_ts: "2026-10-24T12:55:00Z"
    claimed_span: "user report (Feb 2024, unconfirmed): github-actions[bot] cannot be a bypass actor; staff note on rule layering across rulesets"
    status: LIVE
  - url: "https://code.claude.com/docs/en/permissions"
    title: "Claude Code: configure permissions"
    pub_date: "2026"
    fetched_ts: "2026-10-24T12:55:00Z"
    claimed_span: "a * in a Bash rule matches any text, so a prefix rule admits any arguments"
    status: LIVE
---

# Research: Secure Claude-in-CI and a Token-Free Release Path

**Date**: 2026-10-24
**Type**: Architecture Decision
**Status**: Complete
**Stack**: Python 3.12 Home Assistant custom integration; HACS distribution from GitHub releases; GitHub Actions (`.github/workflows/daily-release.yml`, `scripts/release_replies.py`, `scripts/release_checks.sh`)

---

## Summary

The nightly release job ran `anthropics/claude-code-action` over text anyone on GitHub can write, while the same job held `RELEASE_TOKEN`, a fine-grained PAT owned by the repo admin. On 2026-10-24 we confirmed that even the first hardening left a path back to that token. The `Bash(git log:*)` rule permits `git log --output=<file>`, so Claude could overwrite a script that a later step in the same job ran with the token. Commit `56504cb` (pushed today by a parallel session) closes that path structurally. Claude now runs in its own job on its own runner with no Bash and no write token, and passes only two vetted data files to the job that publishes. The remaining weakness is the token itself. It is long-lived, carries the admin's identity, and can't be told apart from the admin's own pushes in the activity log. **Recommendation:** keep the 56504cb job split, and replace `RELEASE_TOKEN` with a GitHub App installed only on this repo. Its token lasts one hour and is minted per step with only the permissions that step needs. The App's private key lives in a `release` environment restricted to `main`. Protection on `main` moves from classic branch protection to a ruleset that lists the App as an explicit, audited bypass actor.

---

## Research Questions

### Q1: How should a Claude step that reads untrusted text be isolated from privileged secrets?
**Answer**: Run it in a separate job. Each job gets a fresh runner, so nothing Claude writes can reach a file that the token-holding job executes. Give it only the read-only `GITHUB_TOKEN`, no shell or web tools, and pass outputs as data-only artifacts that are schema-checked before any token is used. Anthropic's own security doc says to use the job-scoped `GITHUB_TOKEN` rather than a PAT, and that tool restrictions reduce but don't remove the risk of a token being recovered (claude-code-action `docs/security.md`). 56504cb implements exactly this shape (`.github/workflows/daily-release.yml:131-243`, publish at `:277`).

### Q2: Are Claude Code `Bash(<prefix>:*)` allow rules safe for "read-only" commands?
**Answer**: No. We verified locally on 2026-10-24 (Claude Code 2.1.309, `--permission-mode default`) that `Bash(git log:*)` and `Bash(git show:*)` allow `git log -1 '--format=tformat:<code>' --output=<path>`, and that the file is written with content the caller chose. Any tool with an output or exec flag falls in the same class. The June 2026 report on claude-code-action also describes a bypass of Claude's guard on `/proc/self/environ`, plus about 50 reported bypasses of the permission system (The Hacker News, 2026-06-04). Treat an allowlist as defence in depth, never as the trust boundary.

### Q3: What did real incidents exploit?
**Answer**: Untrusted issue, PR or commit text in the prompt, combined with secrets reachable from the agent's process. That covers PromptPwnd (Aikido, Dec 2025, secondary coverage only), Comment and Control (CSA note 2026-04-17, disclosure 2026-04-15), and RyotaK's claude-code-action chain (`/proc/self/environ` → OIDC exchange → a write-scoped installation token → values written back into the issue; fixed in v1.0.94). Our pinned action SHA `ae68417` is tag `v1.0.259`, 283 commits past that fix (verified via the GitHub compare API). The workflow grants no `id-token: write`, so the OIDC path doesn't exist here.

### Q4: Can a GitHub App token replace the admin PAT for every current use?
**Answer**: Yes, for every use, with two caveats. Pushes made with `GITHUB_TOKEN` don't start workflow runs, but App installation tokens and PATs are GitHub's documented alternative ("Triggering a workflow" docs). The docs show only the `GITHUB_TOKEN` push case, so the claim that an App push triggers CI is implied rather than demonstrated (see Open Questions). Rulesets accept `Integration` (GitHub App) bypass actors on personal repos; only `OrganizationAdmin` is excluded (REST rules docs). Classic branch protection on a personal repo has no such bypass list. Comments posted with an App token show as the App's bot account, not as the maintainer.

### Q5: Can the bump commit on `main`, or the write token entirely, be avoided?
**Answer**: Partly, but at a cost not worth paying. HACS installs from releases and needs a `version` in `manifest.json` (HACS publish docs). A release could target a commit created through the git data API that isn't on any branch, using only `GITHUB_TOKEN` with `contents: write`. That would leave `main`'s manifest stale, put release tags off `main` (removing the audit invariant "every tag is an ancestor of `main`"), and still need somewhere other than `main` for the reply queue. An environment with required reviewers would gate the secret behind a human, but it breaks the unattended nightly cron that CLAUDE.md's Release Process specifies.

### Q6: How do we stop `CLAUDE_CODE_OAUTH_TOKEN` from leaking out of the draft job?
**Answer**: The action passes it only through step `env` (`action.yml:336` at the pinned SHA), never written into a script file. The draft job denies `Read(//proc/**)` and has no Bash, and `reject_reason` now refuses `sk-ant-`, `gh[pousr]_`, `github_pat_` and long base64 runs before anything is published (56504cb). The remaining risk is a future bypass of the `/proc` guard. The mitigation is rotation plus the output filter, which runs in a different job.

---

## Findings

### Trust boundary in the current workflow (56504cb)
- gate: read-only `GITHUB_TOKEN`. It renders commits, subjects, the queue, the previous notes and `threads/N.json` into `$RUNNER_TEMP/in` (`daily-release.yml:103-128`).
- draft: Claude with `--allowedTools "Read,Edit(/<temp>/out/**)"` and `--disallowedTools "Bash,WebFetch,WebSearch,Read(//proc/**)"`. It uploads only `notes.md` and `replies.json` (`:157-243`).
- publish: fresh runner and checkout. `check-drafts` runs before the bump. `RELEASE_TOKEN` appears in exactly three step `env` blocks (`:307`, `:329`, `:337`), and `tests/test_release_workflow.py:51-59` pins this.
- Every file the token job executes (`scripts/release_checks.sh`, `scripts/release_replies.py`, the inline bump script) comes from the `main` checkout, not from the draft job (codebase-analyst, Q2).
- Pinned `actions/download-artifact` SHA `d3f86a1` is tag `v4.3.0`, which postdates the CVE-2024-42471 fix (NVD lists `@actions/artifact` 2.1.2 in English, 2.1.7 in Spanish; v4.3.0 is past both).

### What `RELEASE_TOKEN` still does (all in publish)
1. Pushes the manifest bump to `main`, bypassing the five required checks (`enforce_admins: false`), and triggers CI on it (`:323`).
2. Runs `gh release create` (`:332`). `GITHUB_TOKEN` with `contents: write` could do this.
3. Posts issue/PR comments and closes queue-listed threads (`release_replies.py` post). `issues`/`pull-requests: write` would do this.
4. Pushes the queue-clear commit to `main` (`release_replies.py` `_git_push`). Same constraint as use 1.

### GitHub App mechanics
- Installation token expires after 1 hour and is revoked in the action's `post` step. `permission-<name>` inputs narrow it below the installation's permissions (create-github-app-token README).
- The latest release is v3.3.0 (2026-10-12, under two weeks old). Pin v3.2.0 at `bcd2ba49218906704ab6c1aa796996da409d3eb1` (commit object, verified via the API) until v3.3.0 has aged.
- Ruleset bypass mode `always` records a bypass audit entry, and `exempt` does not (REST rules docs). Use `always` so every automation bypass stays visible.

### Auditability gap found in today's audit
- The repo activity API attributed every PAT push to `lasswellt`, so the audit could only separate automation from the admin by reading commit content. An App identity makes automated pushes, comments and releases separable by actor.

---

## Compatibility Analysis

### Stack Compatibility

| Aspect | Status | Notes |
|--------|--------|-------|
| Personal-account repo | Compatible | Rulesets with `Integration` bypass are allowed; only `OrganizationAdmin` is excluded |
| Classic branch protection on `main` | Requires migration | No App bypass list on personal repos; replace it with a branch ruleset (same 5 checks, no force push, no deletion) |
| Tag ruleset 25725868 | Compatible | Blocks tag update and deletion only; App-created release tags are unaffected |
| Immutable releases | Compatible | Releases are created once per night |
| `tests/test_release_workflow.py` | Requires update | Token-name assertions at `:51-59`; the read-only-permissions assertion at `:102-105` still holds, since App tokens don't need job `permissions` |
| CLAUDE.md Release Process | Requires update | Says the admin token bypasses checks; the manual hotfix steps are unchanged |
| `scripts/release_replies.py` | Compatible | Reads `GH_TOKEN` from env; the token source changes, not the interface |

### Integration Complexity

- **Effort estimate**: Medium (about a day): roughly 1 hour of GitHub UI setup plus workflow, test and doc edits.
- **Files affected**: 3–4 in the repo (`.github/workflows/daily-release.yml`, `tests/test_release_workflow.py`, `CLAUDE.md`, and possibly `scripts/release_replies.py` comments), counted from the codebase-analyst's step map. GitHub settings: the App, a ruleset on `main`, the `release` environment, deleting the classic protection and then `RELEASE_TOKEN`.
- **Breaking changes**: Release replies post as `<app>[bot]` instead of the maintainer (accepted 2026-10-24).
- **Maintainer setup**: Steps 1, 2 and the Step 4 cleanup are manual GitHub settings work; the maintainer agreed to do them (2026-10-24).
- **Migration path**: Create the App → install it on this repo only → add the branch ruleset alongside classic protection → set up the environment and secrets → switch the workflow → run one real release → delete classic protection and `RELEASE_TOKEN`.

---

## Recommendation

### Decision

Keep the 56504cb four-job split unchanged, and replace `RELEASE_TOKEN` with a dedicated GitHub App:
- **App:** "govee-ha-release", installed on `lasswellt/govee-homeassistant` only, with repository permissions `contents: write`, `issues: write`, `pull_requests: write`, `metadata: read`.
- **Key storage:** the App's ID and private key are secrets of a `release` environment whose deployment branches are limited to `main`. The publish job declares `environment: release`.
- **Tokens:** publish mints a token per step with `actions/create-github-app-token@bcd2ba49218906704ab6c1aa796996da409d3eb1` (v3.2.0). The bump, release and queue-push steps get `permission-contents: write`; the comment step gets `permission-issues: write` and `permission-pull-requests: write`.
- **`main` protection:** move from classic protection to a branch ruleset with the same five required checks, no force push and no deletion. Bypass actors are the repository admin role (keeps your direct pushes working as today) and the App, both in `always` mode.
- **Retire the PAT:** delete `RELEASE_TOKEN` after the first successful App-driven release.

### Rationale

- The token stops being long-lived and admin-scoped: each token lasts at most an hour, is revoked at job end, covers one repo and only the permissions the step needs.
- The secret becomes unreachable from other branches or jobs: environment secrets are released only to jobs on `main` that name the environment.
- Automation becomes auditable: App pushes, releases and comments carry the App's identity, which closes the gap today's audit hit.
- It's the documented replacement for PAT-triggered CI (GitHub "Triggering a workflow"; claude-code-action security doc against PATs), with no change to the CLAUDE.md release cadence or the hotfix procedure.
- The tag-only/`GITHUB_TOKEN`-only alternative removes the write secret but costs the stale `main` manifest, off-branch tags and a relocated queue, for little extra gain once the token is short-lived and gated by the environment.

### Comparison Matrix

| Criteria | A: PAT, job split (56504cb) | B: GitHub App + ruleset + env | C: GITHUB_TOKEN, tag-only | D: Env with required reviewer |
|----------|----------|----------|----------|----------|
| Long-lived secret | Admin PAT | App key (env-gated) | None | PAT or key (approval-gated) |
| Token lifetime | Up to 1 year | 1 h, revoked at job end | Job | Depends |
| Blast radius if stolen | Admin push to `main`, releases | One repo, listed permissions | n/a | Same as stored secret |
| Automated nightly | Yes | Yes | Yes | No (needs a human) |
| Automation identity in audit log | Indistinguishable from admin | App bot | `github-actions[bot]` | Depends |
| Changes `main`/tag model | No | No | Yes (stale manifest, off-branch tags) | No |
| Effort | Done | Medium | Medium-High | Low |
| **Overall** | Acceptable interim | **Recommended** | Not recommended | Not recommended |

---

## Implementation Sketch

### Step 1: Create and install the App (GitHub UI, maintainer)
In Settings → Developer settings → GitHub Apps → New: turn the webhook off, set repository permissions to contents RW, issues RW, pull requests RW, metadata R, and allow installation only on this account. Install it on `lasswellt/govee-homeassistant` only. Then generate a private key.

### Step 2: Environment and ruleset
Create a `release` environment with deployment branches limited to `main`, and add the `RELEASE_APP_CLIENT_ID` and `RELEASE_APP_PRIVATE_KEY` secrets to it. Then create the branch ruleset:

```bash
gh api -X POST repos/lasswellt/govee-homeassistant/rulesets --input - <<'EOF'
{"name":"Protect main","target":"branch","enforcement":"active",
 "conditions":{"ref_name":{"include":["~DEFAULT_BRANCH"],"exclude":[]}},
 "bypass_actors":[{"actor_type":"RepositoryRole","actor_id":5,"bypass_mode":"always"},
                  {"actor_type":"Integration","actor_id":<APP_ID>,"bypass_mode":"always"}],
 "rules":[{"type":"deletion"},{"type":"non_fast_forward"},
          {"type":"required_status_checks","parameters":{"strict_required_status_checks_policy":false,
            "required_status_checks":[{"context":"test (3.12)"},{"context":"test (3.13)"},{"context":"mypy"},
              {"context":"HACS Action"},{"context":"Home Assistant Validation"}]}}]}
EOF
```

Classic protection must go before the first App-driven release: on a personal repo only admins can skip its required checks, so it rejects the App's push even with the ruleset active. Switch the ruleset to active first (both protections then apply and your admin pushes still bypass), then delete classic protection.

### Step 3: Workflow change (publish job only)

```yaml
  publish:
    environment: release
    steps:
      - id: app-contents
        uses: actions/create-github-app-token@bcd2ba49218906704ab6c1aa796996da409d3eb1 # v3.2.0
        with:
          client-id: ${{ secrets.RELEASE_APP_CLIENT_ID }}
          private-key: ${{ secrets.RELEASE_APP_PRIVATE_KEY }}
          permission-contents: write
      - name: Bump version, push, wait for CI
        env:
          GH_TOKEN: ${{ steps.app-contents.outputs.token }}
        # body unchanged; set committer to "<slug>[bot]" so the bump is attributed to the App
```

Mint a second token (`permission-issues: write`, `permission-pull-requests: write`) for "Post replies". `_git_push` needs `contents` too, so either give that step's token both scopes or split the queue push into its own step. Update `tests/test_release_workflow.py:51-59` to assert that no step references `secrets.RELEASE_TOKEN`, and that `secrets.RELEASE_APP_PRIVATE_KEY` appears only in `create-github-app-token` steps of a job with `environment: release`. Also change the inline `python3 -` at `daily-release.yml:313` to `python3 -I -` (codebase-analyst Q2).

### Step 4: Cut over
Run the workflow once with `dry_run: true` (the preview job exercises Claude), then let the nightly run publish. Confirm that the bump commit's checks ran. `wait_checks` times out after 50×30 s and fails the job before `gh release create` if CI doesn't trigger, so failure is safe. Then delete the `RELEASE_TOKEN` secret and the PAT at github.com/settings/personal-access-tokens. If the push is rejected, the failure is safe (nothing is tagged or released); recheck that classic protection is gone and the App is in the ruleset's bypass list.

### Configuration Changes
New environment secrets `RELEASE_APP_CLIENT_ID` and `RELEASE_APP_PRIVATE_KEY`. Remove repo secret `RELEASE_TOKEN`. Update the CLAUDE.md Release Process paragraph ("push with the `RELEASE_TOKEN` admin token") and the workflow header comment.

---

## Dissent / Contradictory Evidence

- **The App key is still a long-lived secret** (web-researcher, Q4). If it's stolen, the attacker mints tokens until the key is revoked, in the same class as a PAT. This doc keeps the recommendation because the key is scoped to one repo and listed permissions, is released only to `main` jobs in the `release` environment, and every use shows up under the App's identity. That reduces exposure without removing it.
- **Job split plus artifacts moves risk instead of removing it** (web-researcher, Q3: CodeQL artifact-poisoning guidance, GHSA-5xr6-xhww-33m4 (fork artifacts searched by default), CVE-2024-42471 (path traversal on extraction)). Artifact content stays attacker-shaped. 56504cb treats both files as data (`check-drafts`: exact file set, regular files, schema), and the pinned `download-artifact` v4.3.0 includes the extraction fix. Prompt injection can still shape the text of notes and replies within the link and secret filters.
- **Rulesets with App bypass sometimes still block** (community discussion 136531, not fetched; 43460 has only an unconfirmed user report that `github-actions[bot]` can't be a bypass actor). The reports involve PR-review or code-owner rules, which this repo doesn't use. Keep classic protection until a real run succeeds.
- **Option C (no write secret at all)** is the only design with zero standing write credentials. It was rejected on operational cost, not security. Revisit it if the App key ever leaks.
- Incident sources are secondary coverage (The Hacker News, eSecurity Planet, CSA). The Aikido original post was not fetched.

---

## Risks

| Risk | Likelihood | Impact | Mitigation |
|------|-----------|--------|------------|
| App push doesn't trigger CI on the bump commit | Low | Medium | `wait_checks` fails the job before the release, so nothing ships. Verify on the first real run; fall back to `workflow_dispatch` of the CI workflows on that SHA |
| Ruleset misconfigured and blocks your own direct pushes | Medium | Medium | Keep the admin RepositoryRole bypass. `evaluate` mode needs GitHub Enterprise, so the ruleset was created `disabled` (id 25781812) and goes `active` alongside classic protection before classic is deleted |
| Replies post as a bot and readers lose the maintainer voice | High | Low | Accepted by the maintainer 2026-10-24 |
| App private key leaked from a misconfigured environment | Low | High | Restrict deployment branches to `main`; rotate the key in App settings; uninstalling the App revokes everything |
| A future bypass of Claude's `/proc` guard exposes `CLAUDE_CODE_OAUTH_TOKEN` | Low | Medium | Output secret filter in a separate job; rotate the token; no write token on the draft runner |

### Open Questions

- Does a push made with an App installation token trigger `push` workflows in this repo? GitHub documents App tokens as the way to trigger workflows but shows only the `GITHUB_TOKEN` push case, so this is implied, not demonstrated. It is checked on the first real run, which is safe because `wait_checks` blocks the release.
- ~~Should release replies keep your identity?~~ **Decided 2026-10-24 (maintainer):** replies post as the App's bot account; no separate issues-only PAT.
- Does `exempt` versus `always` bypass mode for the admin role matter to you? `always` logs every admin bypass; `exempt` is quieter but leaves no audit entry.

---

## Citation Health

| URL | Status | Last probed |
|-----|--------|-------------|
| https://github.com/anthropics/claude-code-action/blob/main/docs/security.md | LIVE | 2026-10-24 |
| https://docs.github.com/en/actions/concepts/security/github_token | LIVE | 2026-10-24 |
| https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/trigger-a-workflow | LIVE | 2026-10-24 |
| https://github.com/actions/create-github-app-token | LIVE | 2026-10-24 |
| https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/creating-rulesets-for-a-repository | LIVE | 2026-10-24 |
| https://docs.github.com/en/rest/repos/rules | LIVE | 2026-10-24 |
| https://hacs.xyz/docs/publish/integration/ | LIVE | 2026-10-24 |
| https://thehackernews.com/2026/06/claude-code-github-action-flaw-let-one.html | LIVE | 2026-10-24 |
| https://www.esecurityplanet.com/threats/ai-agents-create-critical-supply-chain-risk-in-github-actions/ | LIVE | 2026-10-24 |
| https://labs.cloudsecurityalliance.org/research/csa-research-note-comment-control-github-prompt-injection-20/ | LIVE | 2026-10-24 |
| https://nvd.nist.gov/vuln/detail/CVE-2024-42471 | LIVE (via NVD API) | 2026-10-24 |
| https://osv.dev/vulnerability/GHSA-5xr6-xhww-33m4 | LIVE | 2026-10-24 |
| https://github.com/orgs/community/discussions/43460 | LIVE | 2026-10-24 |
| https://code.claude.com/docs/en/permissions | LIVE | 2026-10-24 |

research-critic verdict: PASS (14/14 resolved; 3 claim gaps corrected above).

---

## References

1. claude-code-action security doc (https://github.com/anthropics/claude-code-action/blob/main/docs/security.md): job-scoped `GITHUB_TOKEN` over PAT; limits of tool restriction.
2. GITHUB_TOKEN (https://docs.github.com/en/actions/concepts/security/github_token): no workflow runs from `GITHUB_TOKEN` events; dispatch exceptions.
3. Triggering a workflow (https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/trigger-a-workflow): App token or PAT to trigger workflows.
4. actions/create-github-app-token (https://github.com/actions/create-github-app-token): 1 h expiry, post-step revoke, `permission-*` inputs.
5. Creating rulesets (https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/creating-rulesets-for-a-repository): App bypass actors, bypass modes.
6. REST rules (https://docs.github.com/en/rest/repos/rules): `actor_type` values; personal-repo exclusion; `exempt` leaves no audit entry.
7. HACS publish docs (https://hacs.xyz/docs/publish/integration/): releases preferred; manifest `version` required.
8. The Hacker News, 2026-06-04 (https://thehackernews.com/2026/06/claude-code-github-action-flaw-let-one.html): RyotaK chain, v1.0.94 fix.
9. PromptPwnd coverage (https://www.esecurityplanet.com/threats/ai-agents-create-critical-supply-chain-risk-in-github-actions/): prompt injection across AI actions.
10. Comment and Control (https://labs.cloudsecurityalliance.org/research/csa-research-note-comment-control-github-prompt-injection-20/): credential exfiltration via comments.
11. CVE-2024-42471 (https://nvd.nist.gov/vuln/detail/CVE-2024-42471) and GHSA-5xr6-xhww-33m4 (https://osv.dev/vulnerability/GHSA-5xr6-xhww-33m4): artifact extraction write bugs.
12. Community discussion 43460 (https://github.com/orgs/community/discussions/43460): request for status-check bypass actors; unconfirmed user report on `github-actions[bot]`.
13. Claude Code permissions (https://code.claude.com/docs/en/permissions): `*` in Bash rules matches any text.
14. `.github/workflows/daily-release.yml` (56504cb): four-job split, token placement (`:131-347`).
15. `tests/test_release_workflow.py:51-59,102-105`: assertions that pin token placement and job permissions.
16. `scripts/release_replies.py`: `check-drafts`, `reject_reason`, `_git_push`.
