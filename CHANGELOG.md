# Changelog

## 0.48.1 — Unreleased

### Changed

- Re-port the `api-contract`, `data-migration`, `targeted` and `testing` checklists from gstack
  `fab7520e`. Six lines change. Upstream reworded five so that models do not refuse them
  ("auth bypass" is now "authorization gap", for example) and dropped the data-migration item
  that asked for a feature flag during a rolling deploy. What each reviewer blocks is unchanged.

## 0.48.0 — Unreleased

### Added

- **A gate that has nothing left to review stops at once.** When the branch already has a PASS
  and only hash-excluded files changed since, the gate reports `already covered` and launches
  nobody. It used to withdraw that PASS and review again. A `STANDARD_PASS` counts only for an
  explicit `--standard` run, and `--fresh` always reviews. The push hook answers the question
  itself through the new read-only `forgeward-pre-push.sh --covers <base-ref> <head>`.
- **Backlog notes need no gate.** Both hooks allow a push when every commit it adds to the
  destination branch is a plain edit of `TODOS.md` or `TODOS-DONE.md` at the repository root.
  The credential scan still runs. `DECISIONS.md`, a nested `TODOS.md`, a merge, a mode change
  and code that a later commit reverts all still need a gate. The in-editor reminder and
  `--covers` also need everything since the default branch to be notes.
- A PASS report with findings says which changes would need another gate.

### Changed

- `TODOS-DONE.md` at the repository root is left out of the marker hash, like `TODOS.md`. A
  branch that already changed it re-gates once.

### Security

- **A folder named like an excluded file is no longer left out of the marker hash.** Git reads
  a plain pathspec as a folder too, so code added under a root folder called `VERSION`,
  `CHANGELOG`, `TODOS.md` or a manifest's name after a PASS did not make the PASS stale. The
  hash of a repository without such a folder does not change.

## 0.47.0 — Unreleased

### Security

- **The branch under review can no longer configure the gate's own scanners.**
  `forgeward-scan.sh` gains per-tool arms. For trivy it appends `--config /dev/null` after
  the caller's options: with `supply-chain-reviewer`'s exact invocation, a `trivy.yaml` in the
  reviewed repo had written the report to a path outside the repo (an `output:` key; with
  `format: template` the repo chose the contents too), exit 0 and empty stdout. For
  gitleaks it appends the bundled config, the bundled ignore file, `--redact` and a new
  report template, `rules/gitleaks-report.tmpl`, which prints only RuleID, File, StartLine,
  Commit, Entropy and Fingerprint: `--redact` alone left the commit message, so a message
  quoting a key printed the key. The option is appended rather than matched because trivy
  and gitleaks take the last value of a flag and accept cuddled short clusters
  (`-qcFILE` loaded a config no flag matcher sees).
- **A gitleaks source holding a `.gitleaksignore` is refused.** gitleaks loads that file on
  top of the bundled ignore file, so the branch could hide its own findings. Scan the git
  directory instead (`git rev-parse --absolute-git-dir`); run `gitleaks stdin` from inside
  it.
- **trivy misconfiguration scans run in an empty network namespace.** A `trivy config`
  call, or a `trivy fs` call that enables the misconfiguration scanner, runs under
  `unshare -rn`: the scan otherwise fetches Terraform module sources from hosts the scanned
  repo names, and no trivy flag stops it. trivy 0.74.0 also enables that scanner through
  the value `config`, the hidden `--security-checks` alias in both forms and
  `TRIVY_SECURITY_CHECKS` (measured), and the wrapper recognises each. Where `unshare -rn` is not available the wrapper refuses the scan
  unless `--misconfig-scanners` names only scanners measured making no connection, which
  leaves Terraform out. Any other call gets that list appended, so a spelling the wrapper
  does not recognise still cannot reach Terraform outside the namespace.
- **Subcommands are allow-listed.** trivy accepts `fs`, `filesystem`, `config` and `conf`
  (plus version and help) and the subcommand must come first; `image`, `repo`, `server`,
  `plugin` and the rest are refused. osv-scanner accepts `scan` (not `scan image`) or the
  flag-led form, and refuses `--serve`, any `--call-analysis` and
  `--experimental-call-analysis`. zizmor runs with `GH_TOKEN`, `GITHUB_TOKEN` and
  `ZIZMOR_GITHUB_TOKEN` unset and refuses `--gh-token`.

### Changed

- **`security-reviewer` runs the audit's scanner recipes.** trivy runs as two calls: an
  offline dependency scan, development dependencies included, through a `jq` field filter
  (current advisories for changed dependencies stay with `supply-chain-reviewer`), and `trivy config` through the audit's
  stderr allow-list and `jq` filter. Both are read by their `rc=` and `targets` lines, so a
  run that printed nothing is a gap, not a clean scan. gitleaks scans the git directory over
  `<BASE_SHA>..<HEAD_SHA>`: two dots, because three also listed base-only commits. Two false
  sentences are gone: that trivy's vuln and misconfig output carries no secret values, and
  that `--redact` keeps everything needed. The docker fallback, which bypassed the wrapper,
  and the per-file working-tree gitleaks scan, which reviewed content outside the frozen
  commits, are removed.
- **`supply-chain-reviewer` passes `--config /dev/null` to trivy and runs no package
  manager's own audit.** `npm audit`, `yarn audit`, `pnpm audit` and `composer audit` load
  the project's configuration, and a project `.npmrc` can redirect the registry and expand
  environment tokens into the request. osv-scanner and trivy are the CVE scanners; with
  neither, the reviewer checks a small set by hand or states the gap.
- **`/forgeward:audit`'s dependency scan has a filter of its own.** Its privacy rule sent
  every trivy call through Phase 5's misconfiguration filter, which prints no advisory, so
  Phase 3 followed literally reported none. It also said the wrapper never adds `--redact`,
  which this release made untrue.
- **`forgeward-scan.sh` exits 127 for a missing scanner before any per-tool check**, so a
  machine without trivy reads "not installed (skipped)" rather than an isolation refusal.
  The trivy `config` filter names a module that failed to load without a location too.
- Both rubrics changed, so the first rerun on a branch after upgrading launches `security`
  and `supply-chain` again instead of reusing their earlier results (`rubric changed`).
  Earlier reports still verify against the rubrics they recorded.

## 0.46.0 — Unreleased

### Added

- **`forgeward-install-pre-push.sh` supports Husky v9.** The stub in `.husky/_/` is detected
  by its content, and enforcement is chained through one delimited block in the user's own
  `${XDG_CONFIG_HOME:-$HOME/.config}/husky/init.sh`, never through a repo file. The block acts
  only on pre-push in repos with `forgeward.gate=enabled`, buffers stdin, runs the enforcer and
  replays the same bytes to the repo's `.husky/pre-push`. The block is placed first in the file
  so no earlier line can skip it, and a re-install replaces it and keeps every other byte of the
  file; the file is published atomically to the resolved target (a symlink to it survives).
  `HUSKY=0` does not disable it. The installer refuses, writing nothing and not opting in, when
  `h` is not one of the known Husky `h` files (below), when the stub is not executable, when
  the repo has no `.husky/pre-push` (Husky never reaches `init.sh` then), when the markers in
  `init.sh` are unpaired or nested, or when `init.sh` is a dangling symlink, not a regular
  file, holds a NUL byte or has a relative path.
- The Husky path is scoped to Husky 9.1.1 through 9.1.7 by the sha256 of `h` (three accepted
  digests) in place of a line-presence check, which proved neither the order of the lines nor
  that they were reachable. An unknown `h` is refused naming its digest; a Husky directory
  with a missing or modified `pre-push` stub is refused; the stub is compared byte for byte.
  `init.sh` is published with a no-replace hard link when it did not exist, so a file that
  appears mid-install is never replaced. After opting in the installer reads `forgeward.gate`
  back, ignoring its own command-scope overrides, and exits 1 when another config scope
  overrides it; it refuses outright when `GIT_CONFIG` is set, even empty. A symlink chain through
  names ending in a newline is followed intact, and the kernel, not the installer's own
  resolution, decides whether it dangles. An `h` that cannot be hashed is refused rather than
  read as "not Husky's", a directory appearing at `init.sh` mid-install is refused with nothing
  left inside it, and a `.husky/_` reached through a symlink is refused because git runs the hook
  by the link's path while reporting the target's.
- If the enforcer path baked into that block is gone, the push fails with one message naming
  the installer instead of a bare 127.

### Changed

- The foreign-hook refusal now says when the hook is tracked by the repo and then withholds the
  add-a-line advice, which would commit a machine-specific path. For an untracked one it adds
  that a hook manager may regenerate the file and that the line does not belong in the
  manager's tracked config.

## 0.45.0 — Unreleased

### Changed

- **The dependency advisory lookup is part of the vulnerability review.**
  `supply-chain.advisories` (the CVE lookup through trivy, osv-scanner, `npm audit` or an
  advisory database) now rides with the security reviewer in every profile.
- **`--standard` no longer requires the lookup.** Supply-chain still fires on a manifest
  change and covers identity, licensing, install and lockfile. Its rubric runs no
  advisory query, and its scope line says the lookup was deferred with the vulnerability
  review. A standard run in a session that forbids advisory queries is now achievable on
  a dependency-changing PR, where it used to end UNAVAILABLE before any reviewer ran. A
  standard request may still record an observation of the lookup, which binds nothing.
- **Auto credits a denial of the lookup as it credits one of security.** Where
  supply-chain is required, the plan's `conditional` gains `advisories`. A supply-chain
  reply labelled `unavailable` whose own `denied` is exactly `supply-chain.advisories`,
  with a PASS verdict on the other four checks, earns `STANDARD_PASS`, and so does a
  lookup already known unavailable at preflight (supply-chain still launches, without
  the lookup). `PASS` needs both the security review and the lookup. An unstructured,
  missing or merely skipped lookup is INCOMPLETE, and any other supply-chain denial,
  identity included, stays UNAVAILABLE.
- **`--full` never honours a carried denial of the lookup**, as it never honoured one of
  security. It launches and retries. An explicit restriction still makes it UNAVAILABLE.
- The report gains `advisories` (auto plans that require supply-chain only) and a
  `Dependency advisories` line. The standard pending line and the missing-review
  reminder in the report, the writer and both hooks now name dependency advisories.
- The marker is unchanged: schema 6, and its `security` field now speaks for the whole
  vulnerability review (`refused` when either part was refused on this run, else
  `known-unavailable`). A fallback marker's `fired` leaves out `security` even when that
  reviewer passed. Markers read across 0.44.0 and 0.45.0 in both directions.
- The local host launches supply-chain with its IDs less a deferred lookup, and labels a
  supply-chain reply `unavailable` when its own statement names a denied capability.
- **Fixed:** a reviewer statement listing the same coverage ID as both `completed` and
  `denied` is refused, for every reviewer. A contradictory PASS reply used to earn a
  complete pass, and under auto the full tier.
- **Fixed:** supplemental assurance (`forgeward-gate.py assure`) requires a complete pass
  from every required reviewer, locally and in independent evidence. An auto fallback
  run, whether security or the lookup was refused or known unavailable, no longer
  satisfies an approval; that includes the security fallback 0.44.0 introduced.
- The live conformance matrix requires an excused supply-chain row to end PASS and its
  sample to carry all five supply-chain coverage entries, and grants the lane's
  exemptions to auto samples only.

### Compatibility

- Standard plans that require supply-chain changed (four IDs), and the supply-chain
  rubric changed. A standard report from an older engine that required supply-chain no
  longer passes `verify` and is never reused. Plans without supply-chain are unchanged,
  and an auto plan without supply-chain is byte-identical to 0.44.0's.
- Cost of `--standard`, stated as a non-goal: a known-vulnerable dependency added under
  a standard gate goes unflagged until a later full or auto run, or a separate scanner
  such as Dependabot.

## 0.44.0 — Unreleased

### Added

- **`auto`, the new default gate profile.** It requires the same reviewers as
  `--full` and runs the vulnerability review by default. Where the security
  reviewer passes, one run earns `PASS`. Where it refuses in the structured form
  (its own statement names the denied capability), or is already known
  unavailable, the run earns `STANDARD_PASS` instead of being stopped. A fallback
  covers security only: any other unavailable reviewer still gives UNAVAILABLE,
  a Critical or High finding still fails, and any other malformed or unstructured
  security reply is INCOMPLETE. `--auto` is accepted in `/forgeward:gate`,
  `$gate` and the host's `--profile`, which now defaults to `auto`.
- A known security denial is recorded in the plan (`conditional.security`) and
  security is not launched. It comes from a session or operator restriction, or from
  an earlier refusal carried by `--previous last`, which is honoured only when
  the runtime and the model match the run that recorded it, and only from a refusal
  the run that recorded it could have credited. `--full` never honours one and always
  launches.
- The reviewer's FORGEWARD statement may carry an optional `denied` array.
  It changes nothing for any reviewer except an auto plan's security.
- The marker stays schema 6 and gains the advisory field `security`
  (`passed`, `not-requested`, `known-unavailable` or `refused`). The writer takes
  it as an optional seventh argument. Both hooks only check it for consistency
  with `result`, and read an absent field as a pre-0.44 marker.
- Reminders say which case happened: missing review (as before), or could not run
  here (refused on this run, or known unavailable).
- `live-test/conformance.py` accepts `--profile auto`. A sample that fell back is measured over
  the reviewers the run credited, and `matrix` accepts it: a refusal keeps its receipt, and only a
  review known unavailable at preflight may lack one.
- The local host's reviewer prompt offers the optional `denied` field and, when the
  profile is auto, labels the security reviewer `unavailable` only when its own
  statement names `security` in `denied`, so the fallback works through the host as
  through the skill. Labels under an explicit `--standard` or `--full` are unchanged.
- The preflight report says `Vulnerability review — reused` when an incremental rerun
  reuses the security review.

### Changed

- The default profile is `auto` where it was `standard`. An explicit `--standard`
  or `--full` keeps its 0.43.0 plans and reports byte for byte
  (`test/gate-auto-test.py` compares them with the engine at commit `11209ed`), with
  one exception, below.
- The local host's `--help` now describes the three profiles, `--previous`'s
  `last` default and `--fresh`, so a caller who passes no flag can see both
  defaults without reading the changelog.
- `--full` no longer honours a security denial carried from an earlier report, so its
  plan after a refusal differs from 0.43.0's: it launches security instead of planning
  it unavailable.
- Observing an auto run's marker (`forgeward_assurance.py` and the live conformance
  check) takes the tier from the recomputed report's security outcome and requires the
  marker's `security` field to name the same status.

## 0.43.0 — Unreleased

### Added

- **Incremental reruns.** After a gate run that did not pass, the next run
  launches only the reviewers whose earlier result was missing, failed,
  incomplete, malformed, stale or newly required, or that the changes since
  can affect. Earlier complete passes are reused verbatim, marked as reused,
  with their original run, commit, reviewer and time. The full branch diff
  still decides which reviewers and coverage the run requires. This is the
  default in `/forgeward:gate`, `$gate` and the local host. `--fresh` launches
  every required reviewer, which every run did before 0.43.0.
- Preflight prints each required reviewer with `run` or `reuse` and the
  reason. The preflight gives the planned launch count and the report the
  number that actually ran.
- The engine keeps a per-branch ledger of started and finished runs in the
  Git common directory, and trusts a previous report only through it. It
  never trusts the report file or a digest supplied with it. A stale,
  altered, foreign or superseded report, or one from an interrupted run,
  reuses nothing.
- Reuse is one hop and at most 24 hours old. A changed base, profile, engine,
  launch setting or repository turns reuse off for the whole run, and so do
  rewritten history, a dirty checkout and any changed path outside the
  impact classes.
- At finish the engine re-checks every reuse decision before it counts a
  reused result. A marker is never read as evidence and is written only for
  the exact current base and head.
- Independent evidence cannot carry a reused result: `assess` refuses a
  bundle whose evidence holds one, so produce independent evidence for a
  `--fresh` plan.
- A reply a client sends for a reviewer the plan reuses still shows in the
  report, but never counts as that reviewer's pass and is never reused.
- Two gate runs overlapping on one commit leave the ledger unfinished, so the
  next run launches every reviewer instead of reusing a superseded result.
- A gate run on the same commit from another branch, or on the new commit
  before this branch reached it, supersedes reuse, so an earlier pass does not
  stand in for that later run's result. Runs by an engine older than 0.43.0
  record nothing and are not seen.
- A run that finishes with uncommitted tracked changes backs no reuse, a
  checkout switched during review never writes another branch's ledger, and a
  `diff.relative` setting no longer narrows the changed paths.

### Upgrade note

- Reuse never crosses a change to the engine: a changed gate script, rule
  pack, gate skill or evidence contract means a full run, and a changed
  rubric reruns that reviewer. An upgrade that changes none of these, a
  version bump alone included, keeps reuse.
- The engine still reuses nothing unless preflight is given `--previous`, so
  plans and reports from callers that pass neither flag are unchanged.

## 0.42.1 — Unreleased

### Fixed

- A reviewer reply that trips the sensitive-content screen now says which
  check it failed and on which line: for example
  `invalid output: credential-shaped text on line 3`. The matched text is
  never shown. The screen is exactly as strict as before.
- Reviewers are told, as part of the verdict format, which harmless-looking
  phrasings void their whole reply (`password: never logged`) and how to
  write them instead. The targeted reviewer is told never to write a class
  name followed by a colon or an equals sign, whether it assessed the class
  or ruled it out and whether the label is a heading, bold or a list item,
  and to write `**Secret class: assessed, no finding.**` or a sentence
  instead. A reply headed `**Secret: assessed, no finding.**` voided a
  whole targeted review.
- Blank lines between the `FORGEWARD` line and the verdict, or after the
  verdict, no longer cost a reviewer its credit. Any other line there still
  does, and the blank lines are never retained.
- The gate copies each reviewer's final reply only. When that reply carries
  neither a `FORGEWARD` line nor a verdict, the gate may ask the same
  reviewer once, with a fixed message, to re-send its report, and says so
  in its report. A re-sent report that drops a finding or verdict the
  first reply stated earns no credit.

### Upgrade note

- `verify` checks a report against the installed rubrics, and the targeted
  rubric changed. A 0.42.0 report whose plan included `targeted` no longer
  verifies under 0.42.1. A 0.42.0 report rejected for unsafe output never
  verified: it stores no evidence to replay.

## 0.42.0 — Unreleased

- Run Forgeward in your existing Claude Code or Codex chat. The plugin
  runs its helpers and can use the client's normal approval prompt for
  specific gate operations when policy permits. Publishing requires an
  explicit request, and a Claude Code handoff to gstack's `/ship` requires
  authorization for that workflow.
- Added an opt-in, operator-run [local host](docs/conformance.md#local-host).
  The host manages the run, snapshot, verification and marker. The operator
  relays scope and evidence from an authorized session.
- Added an opt-in `--host` calibration mode with separate history. Neither
  helper starts paid sessions or saves raw client transcripts.
  Interrupted final reporting withdraws the marker on handled failures.
- Install the entire plugin for direct gate usage or the optional host.
  The ship-blocking diagnostics now point to the in-chat gate. Required
  coverage, hook enforcement and marker schema are unchanged.

## 0.41.0 — Unreleased

- Added an opt-in, remote-free live CLI conformance runner with a versioned
  historical matrix. A CLI exit code alone never verifies a gate result.
- Added read-only pre-publication assurance with independently pinned
  approvals, local marker observation and optional signed, time-limited
  evidence. The signed mode needs OpenSSH with SSH signature verification.
  Existing local gate and pre-push requirements are unchanged.
- See [live testing and supplemental verification](docs/conformance.md).
  The release groups the unreleased 0.38.0 engine with these additions.

## 0.38.0 — Unreleased

### Added

- Shared preflight, versioned review evidence, deterministic decisions and
  human and JSON reports for Claude Code and Codex. Known mandatory gaps
  are disclosed before launch and can carry into a continuation.
- Read-only assessment of independent evidence and historical verification
  with trusted digests. Synthetic parity and Git lifecycle regression tests.

### Upgrading

- Update the entire plugin and start a fresh review for v1 evidence. Claude
  gate runs now require Python 3.6+ as `python3`, already required by Codex.
  A verdict line alone cannot complete a review. See
  [migration instructions](README.md#upgrading-to-0420).
- Schema 6, both marker tiers, installed hooks and pre-push timing remain
  unchanged. A missing measurement still blocks publication. It no longer
  appears as a code failure without an actual Critical or High finding.

## 0.35.1 — Unreleased

### Changed

- Codex Gate reviewers and Audit verifiers now default to the newest stable
  Sol that supports medium reasoning. Terra requires an explicit override or
  approved fallback.

## 0.35.0 — Unreleased

### Changed

- The gate defaults to `STANDARD_PASS` after compliance and all other applicable
  standard reviews pass. Use `/forgeward:gate --full` to include the separate
  vulnerability review and earn `PASS`. Either result permits any branch.
- Standard results trigger reminders at review time, on recognized editor
  publishing commands and on each standard branch update in the Git hook.
  A failed or incomplete full run cannot fall back to standard.

### Upgrading

- Reinstall the pre-push hook and re-run the gate. Both hooks require schema 6.
  Read `result` to distinguish the tiers. The writer now requires a sixth
  argument, `standard` or `full`.

## 0.34.0 — Unreleased

### Fixed

- Codex Gate and Audit now select the newest stable Terra with medium reasoning from
  the live spawn catalog. Operators can pin a model and approve ordered fallbacks.
  Selection is visible and stays fixed for the run. A failed selection or launch
  leaves the review incomplete.

### Upgrading

- Codex reviews require `list_agent_models`, explicit isolated spawns and Python 3.6+
  as `python3`. Claude Code stays on Sonnet with medium effort. Marker and hook
  formats are unchanged.

## 0.33.0 — 2026-11-18

### Added

- `targeted-reviewer`, ported from gstack's `targeted` specialist: a read-only reviewer for
  money, gate, auth and secret code. It fires when the diff touches spend or its caps, a CI
  or verdict gate, an identity or permission check, or a secret, and it reads deleted lines
  as closely as added ones. Uncapped spend, an auth bypass from a less-privileged entry
  point, and a secret written where it leaves the machine are Critical. Every control it
  relies on is cited from the reviewed commit, never from the working tree.

### Changed

- A diff touching money, gate, auth or secret code runs one more reviewer. A provider-side
  budget does not lower its uncapped-spend Critical, and a skipped or deleted test on an
  enforcement path is High even when the guard it covered is intact.
- The firing line prints `targeted` with the classes it fired on, as
  `targeted(money,secret)`. The pass marker and the PASS report carry the bare `targeted`.
- Step 2b now passes `privacy-reviewer` the site posture of each route group it covers, as
  Step 1a always said it did, and passes `targeted-reviewer` its classes. No other reviewer
  gets either.

## 0.32.0 — 2026-11-17

### Upgrading

- `forgeward-workspace-guard.sh snapshot` now takes the reviewed commit,
  `snapshot <HEAD_SHA>`, and writes a v2 manifest. A bare `snapshot` exits 64, and `check`
  on a snapshot from an earlier version exits 2. The gate takes its own snapshot on every
  run, so nothing changes unless you call the guard yourself.

### Changed

- An edit made in the checkout while reviewers run now halts the gate, the same as a
  reviewer's write: the guard cannot tell the two apart. Wait for the gate before editing,
  or re-run it after.
- A reviewer that returns no valid verdict line is reported as **incomplete**, apart from
  findings, instead of FAIL. It still blocks the marker.
- Step 2 waits for every launched reviewer by its agent id, and a launch receipt is never a
  result. Cancelling while reviewers are pending stops them and still checks the workspace.
  **An interrupt (Ctrl-C) is not a cancel: it skips the check.** After interrupting a gate,
  run `git status` before re-running it, because whatever a still-running reviewer writes
  becomes the next run's baseline.
- A nonexistent `FORGEWARD_ARTIFACT_ROOT` falls back to `/tmp` instead of being created.

### Fixed

- The workspace guard saw only new untracked paths. It now also sees changed content in
  dirty and untracked files, the index (skip-worktree and assume-unchanged flags included),
  `HEAD` and its branch, the stash, `core.hooksPath` and every hook file, `forgeward.gate`,
  and the reviewed commit's run file and markers.
- The guard exited 0 outside a repository and read a missing or unreadable snapshot as
  clean. Both exit 2 now.
- Step 2 kept the snapshot path in a shell variable that does not survive between tool
  calls. The run directory is now created and printed in one command.
- A failed reviewer launch ended Step 2 without checking the workspace.
- `forgeward-artifact-dir.sh` handed out a directory inside the repo when its root was a
  symlink into the repo or walked back into it with `..`, or when
  `<root>/forgeward-artifacts` was itself a symlink into the repo. The directory handed out is
  now checked, with a fresh `mktemp -d` under `/tmp` as the fallback.
- The guard now also records files flagged skip-worktree or assume-unchanged before the
  snapshot (`git status` skips them, and editing one left the index hash unchanged), and the
  worktree it ran in, so a check from another linked worktree no longer passes.
- `git rm --cached` on a tracked file made `git status` list the path twice and the guard
  report the unchanged tree as changed on every run; such records are now folded, and the
  file is not called a new path.
- A trailing newline added to `core.hooksPath` redirected hooks to another directory without
  the guard noticing, because `$(…)` strips it. It is read with a sentinel now. A failed stash
  or `HEAD` lookup is exit 2 rather than "no stash".
- Step 3's "could not be checked" row and 2d now also cover a check that was denied, timed
  out or never ran, and the repository root is printed and carried as `<REPOSITORY_ROOT>`
  because a shell variable does not survive between tool calls.
- In a worktree whose path ends in a newline the guard checked the sibling directory
  without it, and missed every write in the real one. A nested repository with such a name
  was recorded as unreadable. Both paths are read with a sentinel now.
- Setting `core.hooksPath` to the literal `unset`, or `forgeward.gate` to `absent`, read as
  not set. A set value is now recorded in single quotes, which the guard's change message
  shows (`forgeward.gate changed (was 'enabled', now absent)`).

## 0.31.0 — 2026-11-16

### Upgrading

- Every marker written before 0.31.0 reads as not passed: the hooks now require the
  marker's gate run (`run_id`, schema 5), which older markers do not carry. Run
  `/forgeward:gate` once per branch you mean to push.
- An installed pre-push hook runs the enforcer at the path it was installed from: the
  installer writes that path into the hook. Where an earlier forgeward still sits at that
  path, the enforced hook keeps running it and does not check the gate run; where the
  path is gone, every push fails with exit 127. Re-run
  `scripts/forgeward-install-pre-push.sh` in every repo where it is installed.

### Fixed

- Both hooks refuse a PASS whose gate run is no longer the latest for its commit. The
  marker records its run id, and a marker is accepted only while
  `forgeward-gate-runs/<reviewed_head>` still holds that id, and never for a pushed
  commit that has a run file of its own and is not the marker's `reviewed_head`. Before,
  the only thing standing between a newer run and an older PASS was `--revoke` deleting
  the old marker by name, and that name list missed a marker under the historical
  `heads/<name>` spelling, the detached `HEAD` key, a push's destination branch, and a
  write that landed after the delete.
- Each hook reads a marker once: every field comes from one private copy, so a marker
  replaced while a push is checked can no longer lend its current run to a stale PASS
  whose diff hash matches.
- The marker writer reads a run file's first line, as both hooks do. It read the whole
  file, so a run file holding the run id and then another line was accepted by the hooks
  and refused by the writer.
- A run file gets the same mode as the marker beside it (the umask decides both). It was
  always `0600`.
- `forgeward-diff-hash.sh` exits 1 with a message when `git diff` fails (no merge base, a
  bad ref, a missing blob). It used to hash such a pair as the empty diff and exit 0, so a
  later commit on it could match that hash.
- The diff hash is taken from the repository root wherever it runs, and no longer
  follows diff config. A gate run from a subdirectory hashed only that subdirectory, so
  the reminder, run from the same subdirectory, missed a change outside it. An external
  differ (`diff.external`, `GIT_EXTERNAL_DIFF`, a diff driver's `command`) could hide a
  binary replaced after the PASS, and so could two blobs sharing an abbreviated id once
  the first was pruned; the hash now uses full blob ids. `diff.ignoreSubmodules` or
  `submodule.<name>.ignore` could hide a gitlink change. Other diff settings (context,
  algorithm, renames, prefixes, colour, quoting) made a marker read stale for no reason.
  `diff.orderFile` still reorders the output and reads a marker stale; it cannot pass one.

- The PASS marker now certifies the commits the reviewers were given. Step 0 freezes the
  base and head commits and every later step reviews that range; the marker writer
  refuses when `HEAD` moved or the base moved in a way that changes the diff, and hashes
  the frozen pair. Before, a commit landing while reviewers ran was certified by a marker
  nobody reviewed.
- A gate run that reaches review withdraws the earlier PASS of every local branch at the
  reviewed commit first, and again on every later outcome that ends without a marker, so
  a failed re-run no longer leaves an old PASS, on this branch or a sibling at the same
  commit, authorizing the same diff.
- The marker writer refuses a reviewed pair, or a base ref and reviewed head, that share
  no merge base (an orphan branch, a shallow clone). The diff hash of such a pair was the
  empty-diff hash, which the hooks recompute identically for any later code on it.
- A reviewed commit id must resolve to itself. In a SHA-1 repo a branch named with 64 hex
  characters passed the full-id check and resolved to that branch's live tip, and an
  annotated tag's id peeled to a commit, so the moved-HEAD check passed vacuously.
- `--revoke` withdraws each branch's marker under both its short and its canonical name.
  A tag created after the write and named like the branch hid the marker from revoke,
  while the push hook still accepted it.
- `--revoke` fails loudly (exit 1) when the branches at the commit cannot be listed, for
  example because a branch ref points at a missing object, and still withdraws every
  other marker it can. It used to withdraw only the current branch's and exit 0.
- `--revoke` withdraws the markers at the commit Step 0 froze, not at live `HEAD`, so a
  checkout change during the run no longer leaves the reviewed commit's earlier PASS
  standing through a failed re-review.
- Two gate runs on the same commit no longer race: a run whose write comes after a later
  run on that commit started (and perhaps failed) is refused, and a marker it already
  wrote is removed.

### Changed

- `forgeward-write-marker.sh` takes `<base-ref> <fired-csv> <reviewed-base>
  <reviewed-head> <run-id>`; all five are required (fired may be empty), and every usage
  error exits 64. The two reviewed arguments must be the full commit ids Step 0 printed
  (40 or 64 lowercase hex) and must resolve to themselves; `HEAD`, a branch name or a
  short hex is refused. `<run-id>` is the id `--revoke` printed.
- New `--revoke <reviewed-head>` mode. It takes the commit Step 0 froze, records a new
  gate run for it, withdraws every marker at it, and on success prints `RUN_ID=<id>` as
  its last line. Recording the run is what stales the earlier markers for that commit;
  the deletions withdraw a branch's PASS for an earlier commit with the same diff, which
  that run file does not reach, and are the only revocation an enforcer installed before
  0.31.0 sees.
- Run files (`forgeward-gate-runs/<commit>` under the common git dir) are kept, one small
  file per commit ever gated; nothing deletes them. Deleting the directory by hand makes
  every marker read stale and drops those commits' refusal of a same-diff PASS on another
  commit.
- The marker is schema 5 and carries `run_id`. A `/ship` version-bump commit still
  pushes on the PASS before it. Every diff hash changes once, because the diff is now
  hashed with a pinned invocation; that costs nothing beyond the re-gate under
  Upgrading, since a marker from before 0.31.0 already reads as not passed.

## 0.30.0 — 2026-10-19

### Changed

- Re-port `maintainability-reviewer` and `testing-reviewer` from gstack `47d639ab`, the
  first re-port since the 0.17.0 port: "DRY Violations" becomes "Duplicated Behavior with
  Defects", stale user-facing strings join the stale-comment checks, and the testing
  checklist gains negative assertions, low-value or implementation-coupled tests, weak-only
  coverage and regression tests with no red proof. Checklist bodies stay verbatim; a
  forgeward-owned "Reading the ported checklist" section maps gstack's pipeline vocabulary
  and keeps the blocking surface where it was.
- Re-port `/forgeward:audit` Phases 2-11 from gstack `47d639ab`: no package-manager audit
  or install on the host, chain-traced CI/CD and infrastructure judgement, OWASP API
  Security Top 10:2023, LLM/agentic/MCP guidance, OWASP Top 10:2025 with selected ASVS 5.0.0
  requirements, STRIDE per trust transition, and a new scanner-evidence section. Upstream
  changes that the unported Phase 12 still contradicts are held back and filed.
- The re-ported audit's severity rules follow the newer method: development dependencies
  and private networks no longer cap severity, an unpinned third-party action is HIGH only
  on a traced chain to a credential or write capability, and the no-fix-available
  exclusion is gone.
- `testing-reviewer`: a test that cannot fail, including a self-comparison, stays High,
  and does not replace a deleted test; a smoke check that replaces one is Medium. The new
  `gstack:test-value keep` marker and retention bar lower only the low-value grading, never
  a High, and the reviewer never repeats a marker's reason text. A copy compared with its
  original counts as a self-comparison only when it was made without the code under test,
  so a round trip through an encoder and decoder is not one.

### Fixed

- `/forgeward:audit` passes `--config /dev/null` to every trivy call, so the audited repo's
  `trivy.yaml` cannot redirect the report to a path it chooses (measured on trivy 0.74.0).
  It never opens a tracked `.env`, scanning it through redacted gitleaks instead. It gives
  each trivy subcommand only the offline flags that subcommand accepts, runs osv-scanner
  offline, runs zizmor with no GitHub token, and never fetches the ASVS standard. The
  gate's reviewers have the same trivy exposure; it is filed at P1 in `TODOS.md`.
- `/forgeward:audit` keeps commit messages out of the transcript. On gitleaks 8.30.1,
  `--redact` blanks a history finding's secret but leaves the commit message, which can
  quote the credential. Phase 2 now passes gitleaks JSON through a `jq` filter that keeps
  only the rule id, file, line, commit and entropy. Its `git log` searches print the commit
  hash instead of the subject.
- `/forgeward:audit` lists and scans tracked `.env` files in one loop that reads each name
  as data, so a committed filename holding `$(…)` cannot run there. The rule against
  pasting a name the repository chose now covers every name Phase 2 prints. The loop also
  finds `.env.*` files below the repository root, which the old pathspec missed, and
  prints each name with `%q`, so a newline in a name cannot forge a label.
- `/forgeward:audit` scans the blob the index holds, not the work-tree copy, so a file
  marked `--skip-worktree` is judged by what was committed. It scans templates too: a
  live token in `.env.example` is MEDIUM, and a template is matched by its basename.
- `/forgeward:audit` filters trivy's output down to the check id, severity, title,
  resource and line range. On trivy 0.74.0, a misconfiguration record quoted the lines it
  flagged, and printed a Terraform resource's password. trivy's log goes through an `awk`
  allow-list, because a module that failed to load logged a token from its source URL.
- `/forgeward:audit` runs its misconfiguration scan in an empty network namespace
  (`unshare -rn`). With every offline flag set, trivy still fetched the remote Terraform
  modules the scanned tree named, from hosts that tree chose. Where `unshare -rn` fails,
  the scan leaves Terraform out and says so. Every trivy call also carries
  `--skip-version-check`.
- `/forgeward:audit` locates credential-shaped matches with `git grep … | cut -d: -f1,2`,
  so a search for an inline CI secret or a connection-string password prints where it is
  and not what it is.
- `/forgeward:audit` passes forgeward's own gitleaks config and ignore file, and scans
  from the git directory, so the audited repo's `.gitleaks.toml` and `.gitleaksignore`
  cannot suppress findings about it.
- `/forgeward:audit` reads a gitleaks exit 1 as findings only when records came back,
  since a configuration gitleaks could not load also exits 1. A `--diff` base that does
  not resolve is reported as a gap, not read as a clean history. The range is two-dot, so
  the base's own commits are not reported as the branch's. Each status line is printed by
  the command it reports on, because zsh has no `PIPESTATUS`.
- `/forgeward:audit` prints trivy's "Falling back to embedded checks" as a fixed line, not
  as a withheld error, so a machine with no cached checks bundle does not fail Phase 5.
- `/forgeward:audit` scans development dependencies with trivy's `--include-dev-deps`, now
  that they no longer cap severity, and reports pnpm and other uncovered ecosystems as a
  gap.
- `/forgeward:audit` hands a secret candidate's Phase 12 verifier the filtered scanner
  record, never the file, and that record satisfies the quote rule. The verifier grades a
  tracked `.env` by Phase 2's rule. This is forgeward's own rule, not part of the upstream
  port.
- The gate's `security-reviewer` still prints the commit message from gitleaks, prints
  trivy's misconfiguration excerpts, loads the reviewed repo's gitleaks config and lets
  trivy fetch remote modules. That is filed at P1 in `TODOS.md`, not fixed here.

### Tests

- Bump the manifest version-agreement literal in `test/dual-client-test.sh` to 0.30.0.
- R6b: every reviewer with a `source-path` must carry a `source-commit` that appears in
  its row of `THIRD-PARTY-LICENSES.md`, and the audit's must appear in the `/cso` section.
- P8n: a scanner the wrapper cannot find exits 127 with exactly the stderr line
  `/forgeward:audit` tells the model to look for, quoted once in the skill.
- P8o: runs the audit's `.env` loop against hostile file names and a stub gitleaks. No
  name runs as a command, a newline cannot forge a label, every scan reads the index
  blob with the bundled config from the git directory, and a name that merely contains
  `.env` is not scanned.
- P8k: the history recipe keeps a finding and drops a key quoted in the commit message,
  with a control that shows the raw `--redact` JSON prints it.

### Docs

- Record per-file port commits in `THIRD-PARTY-LICENSES.md`, and update the gate scope table,
  README and audit description to the new checklist names.

## 0.29.0 — 2026-09-12

### Added

- Scan every pushed branch and commit-resolving tag with Gitleaks in commit-history mode,
  independently of PASS-marker freshness, and block credentials with fully redacted
  rule/file/line output.
- Add a visible, value-free logged `FORGEWARD_SECRET_SCAN=skip` escape hatch while retaining
  Git's native `--no-verify` bypass.

### Changed

- Fail open loudly when the optional Gitleaks binary is absent, but fail closed when a
  pushed range cannot resolve or an installed scanner fails or returns invalid JSON.
- Install as `pre-push.local` when gstack's managed hook owns `pre-push`, without modifying
  that wrapper or overwriting any foreign hook.
- Drop the PII/internal warning tier; the push guard reports only blocking credential
  findings and the status of missing or bypassed capability.

### Tests

- Cover new branches, hash-excluded `TODOS.md` changes after PASS, add-then-remove history,
  tags, safe fixtures, output non-disclosure, parser agreement, scanner failure, bypass
  logging, gstack chaining, foreign-hook preservation, and optional live Gitleaks controls.

## 0.28.0 — 2026-09-10

### Added

- Add explicit-only `/forgeward:pentest`: OWASP ZAP for generic DAST and nuclei for
  application-specific HTTP templates emitted with Forgeward findings.
- Add a deterministic Docker runner that refuses caller-controlled active targets and
  remote Docker contexts, starts the reviewed app and scanners on one `--internal`
  network, measures external-route isolation before boot, sanitizes the copied worktree
  and environment, publishes no port, bounds scanner time, and tears down on exit.
- Add an explicitly authorized ZAP baseline-only fallback when the active envelope cannot
  be built. The fallback never runs ZAP attack rules or nuclei.

### Changed

- Teach audit findings and Medium/Low security-review findings to emit a confined
  `{{BaseURL}}` nuclei template when the issue is reproducible over HTTP, or a concrete
  not-applicable reason otherwise.
- Recognize the skill-owned `pentest:` config subtree without letting the gate parse,
  return, or count it as discarded configuration.
- Replace plugin-wide “no runtime scanning” claims with the narrower truth: the gate and
  audit remain static, pentest is separate and local-only, and nothing inspects production.

### Tests

- Exercise confirmation refusal, internal-network construction, fixed active targeting,
  source and image-env scrubbing, custom-template execution, absolute-target rejection,
  remote-context refusal, passive-only fallback, and non-HTTP URL refusal through a mocked
  Docker boundary.

## 0.27.1 — 2026-09-09

### Fixed

- Launch native-Windows lifecycle hooks when Codex supplies `PLUGIN_ROOT` as a normal drive or
  UNC path, or with Win32's `\\?\` drive or `\\?\UNC\` prefix. The hook calls
  `C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe` explicitly, and the tracked
  launcher normalizes the root before invoking Git Bash.
- Preserve literal percent signs, spaces, and parentheses in plugin paths, and translate UNC
  script paths to Git Bash's `//server/share` spelling.
- Fail open silently when the tracked guard adapter is absent or no compatible Git Bash can be
  proven runnable.

### Tests

- Execute committed Windows hook definitions through Codex 0.153.4's `COMSPEC /C` raw-command
  boundary for all four root spellings, exact allow/block/deny behavior, both supported Git
  layouts, and both fail-open routes.
- Retain the pre-fix direct-batch command as a negative control and assert its native exit code
  and stderr.

## 0.27.0 — 2026-09-04

### Changed

- Re-land the supply-chain reviewer's scanner-coverage procedure, lost when PR #55 was
  merged into a base branch that had itself already merged
  (`agents/supply-chain-reviewer.md`, 149 to 840 lines).
- Read a scanner's stdout as a findings record and its stderr as the coverage record.
  Four `osv-scanner` stderr checks, an exit-code table, and the `osv-scanner.toml` /
  `.trivyignore` config-suppression bypasses, each keyed on the `Loaded filter from`
  line at the default `info` verbosity.
- Pin `trivy fs` to one positional path with `--ignorefile /dev/null` and an explicit
  severity, skip, ignore-policy and pkg-relationships set, so a config file sitting
  beside the target cannot suppress a finding without saying so.
- Require single quotes and a `--` on every diff-derived string interpolated into a
  shell command — the trivy invocation, the `osv-scanner` substitute, and the registry
  existence probes — and report a manifest path carrying shell-active bytes as a
  finding rather than merely quoting it safely.
- Validate a package name against the ecosystem's own name grammar in both directions,
  so a name inside the allowlist that abuses the grammar is still caught.

### Docs

- Record in `live-test/LIVE-TEST.md` that the scanner-coverage protocol and the
  shell-quoting / package-name defence are exercised by no scenario there and by
  nothing in `npm test`.

## 0.26.0 — 2026-08-29

### Changed

- Pin every Claude Code reviewer agent to Sonnet with medium effort in native agent
  frontmatter.
- Pin every Codex reviewer spawn to `gpt-5.6-terra` with medium reasoning and no parent
  conversation fork.
- Apply the same runtime-specific selection to `/forgeward:audit` verifier subagents.
- Bound Gate reviewer prompts to the complete rubric, repository/plugin roots, exact
  base/head diff context, read-only instruction, and verdict format.

### Tests

- Enumerate all canonical reviewers and prove that none can inherit a parent model,
  effort, reasoning setting, or conversation context.
- Preserve and test Gate's fail-closed unknown-runtime behavior and Audit's labeled
  self-verification fallback.
