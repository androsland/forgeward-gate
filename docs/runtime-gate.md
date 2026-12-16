# Runtime-independent gate proposal and assessment

## Findings at e85f0fa (0.35.1)

* The two plugin manifests and marketplaces package one checkout. Claude Code
  loads native agents and `hooks/hooks.json`. Codex points to
  `hooks/codex-hooks.json` and resolves the installed root from the catalogued
  skill path. Both use `skills/gate/SKILL.md`. Steps 0 and 1 choose the operator's
  profile, use `scripts/forgeward-detect-base.sh` (local refs, no fetch), freeze
  the two commits, stop before revocation on an empty diff and interpret the
  three-dot diff. Routing by meaning, deleted lines, site posture and conservative
  inclusion on uncertainty is model judgment. The environment and rubric-drift
  scripts disclose config, installed handoff and upstream differences. Neither
  measures permission to finish a review.
* Compliance always fires. Full adds security even on prose. Standard excludes
  that one reviewer and earns STANDARD_PASS. Both include applicable conditional
  axes. Ten reviewers is a plausible selection, not a fixed batch.
  `agents/targeted-reviewer.md` covers the classified work plus other classes
  discovered during review. `agents/supply-chain-reviewer.md` owns five checks
  even without gstack. Missing one preferred tool alone does not establish
  missing coverage. Conversely an explicit mandatory gap cannot mean clean.
  Optional measurements such as rendered contrast can remain unmeasured.
* Step 2a calls `forgeward-write-marker.sh --revoke` on the frozen head,
  uses `forgeward-artifact-dir.sh` and records a private workspace-guard v2
  snapshot. Claude Code launches Agent calls with Sonnet and medium effort
  from frontmatter. Codex resolves the live spawn catalog once using
  `scripts/forgeward-codex-reviewers.{md,py}`, with explicit overrides and
  fresh, medium launches. 0.35.0 defaulted to Terra. The 0.35.1 change in
  CHANGELOG.md and DECISIONS.md defaults to Sol. The reported model could
  have been requested explicitly. No original receipts are in this tree.
* Steps 2b–d account for launch receipts, wait for the corresponding final
  outputs and handle failed launch, stop, unconfirmed stop and cancellation.
  A timeout while waiting is different from a terminal error. TaskStop and
  Codex interrupt/close have different confirmation paths. The shared workspace
  guard compares endpoints including index, stash, hooks, switch, run and
  markers. Ignored files, reverted changes and later writes can escape it.
* Step 3 was a prose priority table. Workspace halt precedes launch failure or
  cancellation, then reviewer FAIL, then incomplete, then all-PASS. Exactly
  one final own-axis verdict counted. Some rubrics demand FAIL on unreadable
  inputs while compliance withholds a verdict. A PASS line does not encode
  what was measured. TODOS.md calls out unmeasured items, logging and the
  post-check window. There is no durable per-review evidence protocol.
  Eight passes and two missing verdicts would withhold both tiers. This
  validates the failure mode, not the production run, its cause or its fixes.
* The writer accepts a caller's bare reviewer CSV, checks profile membership,
  commit identity, HEAD, merge bases, frozen versus live substantive hash
  (`forgeward-diff-hash.sh`) and the per-head run before and after writing.
  It records schema 6 in the common Git directory, includes best-effort
  environment provenance and prunes dead branches on write. Each revoke
  atomically supersedes the run before removing branch aliases. Run files
  survive. Even a failed concurrent run can invalidate another success.
  See DECISIONS.md on the frozen pair, run authority, single snapshot and
  root-relative hashes, and the K/F/W cases in `test/gate-test.sh`.
* `snapshot_is_fresh` and `run_is_current` in the gate-check and pre-push
  scripts use a private marker copy. Diff-equivalent version bumps without
  their own run can use a prior marker. A new run at the pushed tip bars that
  reuse. Claude expansion, Codex prompt submission and both Bash hooks give
  early feedback. The opt-in installed Git hook checks actual branch updates
  across worktrees. Tag, deletion, parser-absence and independent credential
  scan behavior remain as documented in README.md and tested by
  `test/{gate-profiles,pre-push,dual-client}-test.sh`. Ship handoff follows
  certification only on Claude with the skill present.
* `skills/ci-gate/SKILL.md` drafts project workflows and offers confirmed
  required checks. It does not run these reviewers or read a local marker.
  This plugin's own `.github/workflows/test.yml` runs npm test and Windows
  checks. Version monotonicity is separate because the marker ignores version
  bumps. Audit and pentest are separate opt-in skills outside the gate.

## Proposal and acceptance plan

Ship the three milestones together as **0.38.0 unreleased**. Shipping the
capability UI separately would leave a prose authorization path in service.

1. **Freeze and preflight.** Keep Step 0, semantic classification, revocation
   and snapshot. A shared Python policy derives mandatory reviewers and coverage
   from the profile and conservative surface observations. Bind a versioned plan
   to repository, run, commits, snapshot, settings, rubric digests and limits.
   Inspect local prerequisites and explicit client observations before launch.
   Unknown is a real state. Never probe a restriction by trying a prohibited
   action. Show the plan, stop by default for known gaps, allow requested
   partial work, carry known restrictions into continuation and never reuse a
   positive verdict. Acceptance requires a readable preview for both clients
   and an eight-plus-two incident regression.
2. **Evaluate and finalize.** Use strict JSON, independent receipt IDs, a plan
   digest and per-axis coverage. Preserve each reviewer's final verdict lines
   for validation. No positive credit for mismatched, conflicting, stale,
   missing or malformed evidence. Compute blockers from structured severity.
   Keep every valid finding visible. Check the real workspace once even on
   cancellation or bad evidence. An invalid workspace or execution/launch
   error yields ERROR, then cancellation CANCELLED, measured blockers FAIL,
   known mandatory gaps UNAVAILABLE, insufficient evidence INCOMPLETE,
   otherwise PASS. Only a successful local writer can turn PASS into the
   corresponding authorization. Revoke again on non-success. Acceptance
   requires actual writer/guard integration, reruns, concurrent supersession
   and no stale fallback. Replace tests of the retired prose table with tests
   of this path and the skill's invocation.
3. **Portability and verification.** Keep the report outside the checkout.
   Provide human and machine views including gaps, limitations, blockers and
   publication status. A read-only verifier can independently recompute a
   decision for a trusted plan and artifact digest. Trust must come from an
   authorized channel independent of the submitted document. Verification
   never mints a local marker, imports a substitute review or grants a
   capability. Remote CI can add checks after push, never unlock the first
   push. Run identical synthetic cases with both launch configurations,
   assert decisions and reasons, test both marker tiers and run the existing
   suites. Update all version-bearing manifests and migration instructions.

### Trade-offs and limits

A single stdlib Python 3.6+ reader matches the Codex dependency and adds a
requirement for Claude **gate runs**. A shell JSON reader, duplicated jq
implementation, new package manager or hosted service would add divergent
parsers or deployment costs. Keep Bash 3.2 and Git Bash helpers, the standalone
writer and hook prerequisites intact. A new marker schema, service signatures
or a remote override would change the enforcement model. Local files and the
calling operator remain trusted, including the low-level writer. A digest
binds bytes and does not authenticate a person. Explicitly document this
boundary. Deterministic verdicts cannot make scoping, launch observations or
reviewer testimony truthful. Prefer explicit uncertainty over a static
provider denylist or file-extension-only routing. Retain the current
fail-closed race behavior and expose publication as a point-in-time result.

## Auto profile (0.44.0)

`auto` is the default profile. It requires the full set and keeps the security
reviewer on condition: launched unless the plan records it known unavailable, and
credited as `STANDARD_PASS` only on the reviewer's own structured denial or the plan's
own skip. The shared engine certifies it, the writer takes the security status as an
optional seventh argument, and both hooks only check the new marker field for
consistency with the result. The design, decisions and cannot-see list are in
`docs/auto-profile-design.md` and `docs/gate-evidence.md` (Auto profile). Explicit
`--standard` and `--full` keep their 0.43.0 plans and reports byte for byte.
