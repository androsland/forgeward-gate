# Cheaper gate reruns — design

Status: accepted 2026-12-22, built in 0.48.0. Where the build differs from the text below,
see [As built](#as-built). It follows
`docs/incremental-reruns-design.md` (0.43.0), which this design does not change.

## The question

A fix in application code reruns every reviewer, because any path the engine cannot
classify cancels reuse. The first idea was a **changes-only review**: a reviewer that
already passed reads only what changed since its pass. It was measured before being
designed, and the measurements reject it. They also found gate runs that need not happen
at all.

## Decision

1. **Do not build changes-only reviews.** They save little and miss real blockers.
2. **Build a "covered" check.** Before the gate withdraws anything, it asks whether the
   branch's PASS still authorizes this commit. If it does, the gate says so and stops.
3. **Change what the gate says after a PASS.** Fix the notes worth fixing in one batch, or
   record them in `TODOS.md`, which needs no new gate.
4. **Let backlog notes through without a gate.** Treat `TODOS-DONE.md` as `TODOS.md` is
   treated today, and allow a push whose every commit changes only those two files.

## What was measured

One machine, gate runs recorded 2026-12-16 to 2026-12-22. "Rerun" means two consecutive
recorded runs in one checkout, on the same base, where the second head descends from the
first. There are 75.

**Rechecking a reviewer that had passed rarely blocks, and never because of the fix.**
Of 478 rechecks that ended in a verdict, 4 were FAIL. In all four the blocker was already
in the code when that reviewer first passed it. So a rerun's blockers were second looks at
something missed, not breakage the fix caused.

**A changes-only review loses that second look.** Fifteen trial reviews ran in private
clones, one attempt per case:

| Trial | Result |
|---|---|
| the 4 real blockers above, changes-only | 0 of 4 found; one reviewer blocked on a different real fault instead |
| planted: a new route outside the token check, in code the change does not touch | both reviewers blocked it |
| planted: a guard that stops refusing when a sample is missing | both reviewers reported it, neither blocked (Medium and Low); the shipped collector always writes the sample |

It does catch what a change breaks elsewhere. It does not catch what the first review missed.

**It saves little.** All eight reviewers of one real gate, full against changes-only:

| | Full | Changes-only |
|---|---|---|
| token cost, adjusted to the same starting context | 1,062,400 | 820,954 (23% less) |
| reviewer time, summed | 519 s | 475 s |
| slowest reviewer, which sets the wait | 118 s | 170 s |

Cost is in input-token equivalents: cache write 1.25, cache read 0.1, output 5. Unadjusted,
the trial cost slightly more than the full run (1,080,405), because its session loaded a
longer `CLAUDE.md` into every reviewer. A rerun is also short already: over 58 reruns that
refused reuse, the slowest reviewer's median was 57 s.

**Most reruns follow a PASS.** That is where the avoidable work is:

| Earlier run | What changed | Reruns | Reviewers launched |
|---|---|---|---|
| PASS | code or other files | 30 | 239 |
| PASS | only `TODOS.md` or `DECISIONS.md` | 10 | 59 |
| PASS | only `.md` files, at least one other | 9 | 51 |
| not PASS | anything | 26 | 224 |

- **8 of the 49 reruns after a PASS had an unchanged diff hash.** All 8 changed only
  `TODOS.md`, which `forgeward-diff-hash.sh` leaves out on purpose. They launched 43
  reviewers for a push the hook would already have allowed. None reported a blocker, and
  one ended without a PASS because of a malformed reply.
- **Another 30 changed code or other files after a PASS.** In 29 of them the earlier PASS
  had left non-blocking findings. Three of the 30 found a real blocker, so they were not
  waste, but almost every one launched the full set of reviewers.

**The hook's answer was checked with a real marker** in a throwaway clone with enforcement on:

| Pushed commit | Hook |
|---|---|
| the commit that passed | allowed |
| `TODOS.md`-only commit on top | allowed |
| `DECISIONS.md` change on top of that | refused |
| the `TODOS.md`-only commit, after a gate run is started on it | refused |
| the commit that passed, after that same start | refused |

The last two rows are the harm: starting an unneeded gate withdraws a valid PASS, and a run
then abandoned leaves the branch with none.

## The covered check

```mermaid
flowchart TD
    A[Step 0 freezes base and head] --> B{--fresh?}
    B -- yes --> R[Step 1 onwards, as today]
    B -- no --> C{Hook's own freshness check accepts this branch and head?}
    C -- no --> R
    C -- yes --> D{Same base ref, and result strong enough for the profile?}
    D -- no --> R
    D -- yes --> E[Report: already covered. Revoke nothing, launch nobody, stop]
```

**Where.** At the end of Step 0, before the probes and before Step 2a's `--revoke`.

**Who decides.** The push hook's own `is_fresh`, through a new read-only mode:
`forgeward-pre-push.sh --covers <base-ref> <head>`. It reads no stdin, runs no credential
scan, writes nothing, and answers whether or not enforcement is switched on. It must be the
same function, not a copy: `is_fresh` already exists in two files kept identical by a test,
and a third reader could call a commit covered that the hook then refuses.

- Exit 0 prints `COVERED=<PASS|STANDARD_PASS> REVIEWED_HEAD=<sha>`, or `COVERED=NOTES`
  (see Backlog notes).
- Exit 1 prints `COVERED=no`. Any error, a detached HEAD or a missing tool is also exit 1.
  Every doubt therefore ends in an ordinary gate run.

**Profile.** A `PASS` covers every profile. A `STANDARD_PASS` covers only an explicit
`--standard`. Under auto or full it runs the gate, so the vulnerability review gets its
chance again.

**Message.** `forgeward gate: already covered. <RESULT> was given to <reviewed head>, and
nothing it reviews has changed since. No reviewers ran. Use --fresh to review again.` With
`STANDARD_PASS` the missing-review reminder follows, as it does today.

**It grants nothing.** The check reports what the hook would already decide. It writes no marker,
no run file, no ledger entry and no preflight record, so the branch's next real run can
still reuse earlier results.

**Hand-off.** "Already covered" counts as the gate's PASS for a user who also asked to
ship. The push hook still checks independently.

**The host.** `forgeward-host.py` makes the same call before it revokes, and exits 0 with
the same message.

## Backlog notes

Tested with the real 0.47.0 hook, enforcement on:

| Push | Today | Proposed |
|---|---|---|
| `TODOS.md` changed after a PASS | allowed | allowed |
| `TODOS.md` and `TODOS-DONE.md` changed after a PASS | refused | allowed |
| a branch that only ever changed `TODOS.md`, never gated | refused | allowed |

- **`TODOS-DONE.md` joins the diff-hash exclusions**, at the repository root only. It is the
  same text, moved. A branch that does not touch it keeps the same hash, so existing PASS
  markers stay valid.
- **A notes-only push needs no marker.** Both push hooks allow a ref when **every commit it
  publishes** changes only root `TODOS.md` or `TODOS-DONE.md`, as regular files. The commits
  are those reachable from the pushed tip and on no branch of the target remote. A merge
  commit, a symlink or mode change, an empty or unresolvable range, or any Git error means
  the ordinary marker check.
- **Per commit, never the net diff.** Code added in one commit and reverted in the next would
  vanish from a net diff while both commits are published.
- **Never by comparing the diff hash with an empty one.** That hash also leaves out `VERSION`,
  `CHANGELOG` and manifest version fields, and a version bump can trigger a release.
- **The gate says the same thing.** Step 0 asks the same `--covers` mode, which answers
  `COVERED=NOTES`, and the gate stops with `forgeward gate: only backlog notes changed. No
  gate is needed.`
- **The credential scan still runs** on every such push.

**Must not fire on:** `DECISIONS.md`, a `TODOS.md` in a subfolder, or notes mixed with any
other file in any published commit. **Cannot see:** personal data written into the notes.
Other backlog names, such as `TODO.md`, stay gated. The list is fixed in the scripts and
never read from the repository's config, which the branch under review controls.

## After a PASS

Step 3's PASS report gains one paragraph, printed only when the run has findings:

> These notes do not block. Any change other than `TODOS.md`, `TODOS-DONE.md`, `CHANGELOG` or
> a version bump needs a new gate. Fix the ones worth fixing together, in one commit, or record them in
> `TODOS.md`, which keeps this PASS.

It reports the cost and leaves the choice to the user. It must never tell anyone to skip a fix.

## Rejected

- **Changes-only reviews**, for the reasons above. Reopen if reviews become much slower or
  more expensive, and only with a trial that finds the four recorded blockers.
- **Excluding `DECISIONS.md` from the diff hash.** `compliance` reads it as the record of
  rulings. Excluding it would let a branch rewrite the ruling it is judged against after the
  PASS. One of the four blockers was a self-justifying entry there.
- **Excluding every `.md` file.** Docs can be served pages, contracts or agent instructions.
- **Rerunning only the reviewer that failed.** The four blockers came from reviewers that
  had passed.
- **Wider impact classes.** One unclassified path cancels reuse for the whole change,
  and the fixes that prompted this mixed Python, JavaScript, tests and docs.

## Limits

- **Must not fire on:** a commit with its own gate run, a code or dependency change, a
  different base ref, an amended commit whose content differs, or `--fresh`. The first four
  already make the hook refuse, except the base-ref comparison, which is new.
- **Cannot see:** anything outside the diff, such as an advisory published after the PASS.
  A PASS has no expiry today, and this check does not add one.
- **Cannot see:** a credential or personal data added to `TODOS.md` after the PASS. The
  hook's Gitleaks scan still covers credentials at push time where Gitleaks is installed.
  Personal data there is unreviewed today too, because the hook already allows that push.
- **The measurements** are one machine, one week, mostly the auto profile, and one attempt
  per trial case. They support rejecting changes-only reviews; they are not a miss rate.

## Expected effect

On this sample the covered check would have removed 8 of 75 reruns and 43 of 573 reviewer
launches (8%). The new paragraph may remove more by joining rounds together; that is not
measured and is not claimed. Neither makes a code fix cheaper to recheck.

## Proof the build must show

| Case | Expected |
|---|---|
| `TODOS.md`-only commit after a PASS | covered; marker, run files and ledger byte-identical afterwards; the hook then allows the push |
| code, `DECISIONS.md` or dependency change after a PASS | not covered |
| head with its own run file | not covered |
| marker whose run was superseded | not covered |
| `STANDARD_PASS` under auto and full; under `--standard` | not covered; covered |
| `--fresh` on a covered commit | full run |
| different base ref, detached HEAD, no `jq` and no `python3` | not covered |
| `--covers` and the real hook, over all the cases above with the marker's own base ref | same answer |
| `TODOS-DONE.md` changed after a PASS | allowed |
| never-gated branch changing only `TODOS.md` and `TODOS-DONE.md` | allowed by both hooks |
| the same, plus one commit with code that a later commit reverts | refused |
| the same, with a merge commit, a symlinked `TODOS.md`, `sub/TODOS.md`, `DECISIONS.md` or `VERSION` | refused |
| a credential in a notes-only push | refused by the scan |
| mutation: `--covers` always answers yes | the "not covered" cases fail |

Files the build touches: `scripts/forgeward-pre-push.sh`, `scripts/forgeward-gate-check.sh`,
`scripts/forgeward-diff-hash.sh`, `scripts/forgeward-host.py`,
`skills/gate/SKILL.md`, `docs/gate-evidence.md`, `README.md`, and the tests. The rejected
alternatives move to `DECISIONS.md` when the design is accepted.

## As built

Eight points are stricter than the design above. Each closes a case found while building or
in review.

- **"Published" means added to the destination branch**, not absent from every branch of the
  remote. Otherwise code sitting ungated on `origin/wip`, plus one notes commit, could be
  pushed to `main` without a gate. A new branch is measured against the remote's default
  branch, and an existing destination must be an ancestor of the pushed commit.
- **A notes commit that a gate run started on needs that run's PASS.** A failed or
  interrupted gate is not overridden by the notes exemption.
- **A new branch needs a known default branch.** With no recorded `<remote>/HEAD` and both
  `main` and `master` present, the exemption does not apply.
- **`--covers` says no when push settings send the branch to another name**, because the
  enforced hook would judge a different destination.
- **An empty commit and a deleted notes file are refused** along with the shapes listed above.
- **`--covers` reads only the checked-out branch's marker.** The enforced hook also accepts a
  sibling branch's marker at the same commit, but the in-editor reminder does not, so a yes
  would send the user round in a circle.
- **The reminder and `--covers` need everything since the default branch to be notes**, not
  only what the push adds. The reminder also answers for opening a pull request, which the
  enforced hook never sees, and that request would carry code pushed ungated earlier. The
  enforced hook still allows notes back onto such a branch.
- **A new branch is refused when the remote has a separate push address**, because the
  default branch the last fetch saw may not be the one the push lands beside.

The notes message also says that `/ship` still needs a gate, because its hook does.

The mutation in the last row of the proof table was run: with `--covers` always answering
yes, the "not covered" cases fail (N2 to N5, N8, C3 to C8 and C10).
