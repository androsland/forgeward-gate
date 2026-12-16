# Auto gate profile — plan for review

Status: plan built in 0.44.0, on `feat/auto-security-profile`, stacked on
`feat/incremental-rerun` (0.43.0).

## Why 0.35.0 made the security review opt-in, re-checked

Sources: PR #76, merged as `285bc09` on 2026-12-15; CHANGELOG 0.35.0; DECISIONS.md
"allow standard and full gate results on every branch"; `docs/runtime-gate.md`.

- **The only stated reason** (DECISIONS.md, 0.35.0): "Some review environments cannot
  perform vulnerability discovery. Requiring it for every code push prevented work from
  moving forward in those environments." The maintainer accepted "the risk that a change
  can be published before vulnerability review".
- **Not stated anywhere:** cost, time, a named model or runtime, or any measurement. PR
  #76 has no reviews or comments. Its own local gate failed (compliance and targeted
  flagged the loosening) and shipped under a one-time maintainer exception.
  `docs/runtime-gate.md` describes the profiles but gives no rationale. Later entries
  (0.35.1 to 0.42.0) re-affirm the two tiers without re-arguing the default. 0.35.1's
  Terra-to-Sol switch was about quality on large diffs, not refusals.
- **Against this design:** the reason is "an environment that cannot do the review must
  not block work". Auto keeps that. A structured refusal, or a denial already known,
  falls back to exactly today's `STANDARD_PASS`, so work still moves. No runtime in the
  repo is documented as refusing, so no runtime keeps standard as its default.
- **Where the old reason still bites:** a model whose refusal is **unstructured**
  (plain text with no `FORGEWARD` line). Under auto that reply is malformed and the run
  is INCOMPLETE, by your rule that a malformed reply never falls back. In such an
  environment today's behaviour is better, so the operator keeps it with an explicit
  `--standard` or a recorded operator restriction (see "Known unavailable"). We will
  learn whether any environment does this from live runs. None is documented.
- **Cost and time (not measured, my estimate):** one more parallel reviewer launch per
  default run. Wall-clock grows only when security is the slowest reviewer, since it
  runs scanners. The live run below records both.

## Decisions

1. **Profiles: `auto` (the new default), `standard` and `full`.** `--standard` and
   `--full` keep exactly today's meaning, plans and reports, byte for byte. Auto is
   chosen when no profile flag is given, in `/forgeward:gate`, `$gate` and the host.
2. **Under auto, `security` is required on condition.** The plan gains a key that only
   auto plans carry (standard and full plans stay byte-identical):

   ```
   conditional: {security: {preflight: launch | skip, reason}}
   ```

   It is part of `PLAN_ID`. The engine certifies a `STANDARD_PASS` fallback only when
   the plan carries this key. A standard or full plan can never fall back, and editing
   the key breaks the digest.
3. **What counts as "capability unavailable" for security.** All of these must hold:
   - the client recorded the row's state as `unavailable` with a non-empty reason;
   - the reviewer's own final reply uses the existing no-verdict shape: the
     `FORGEWARD` line is last and there is no verdict line;
   - its statement leaves `security` out of `completed`;
   - its statement carries a new, optional `denied` array that names `security`. This
     is the reviewer naming the denied mandatory capability itself;
   - it has at least one limitation and no Critical or High finding.

   **Everything else is a result**, and is decided exactly as under `--full`:
   - a PASS verdict;
   - a FAIL verdict;
   - a FAIL verdict without a measured blocker, which is malformed;
   - a plain-text refusal;
   - `unavailable` without `denied`, or with `denied` naming something else;
   - errored, timed out, stopped, unconfirmed, or not started for any other reason.

   `denied` is optional for every other reviewer and changes nothing for them.
   **Why a field and not the client's label alone:** today a mislabelled unfinished
   review earns nothing (UNAVAILABLE). Under auto the same label would earn
   `STANDARD_PASS`, so the claim must come from the reviewer's own statement.
4. **Known unavailable: launch nothing.** Under auto, preflight sets
   `preflight: skip` when the `security` capability is `unavailable`, from either:
   - **a session or operator restriction** the orchestrator records as an observation,
     exactly as today (never probed, per `docs/gate-evidence.md`);
   - **a denial carried from an earlier run** by the existing `--previous` hints
     (`carry_limits`), honoured only when the runtime **and** the requested model match
     the run that recorded it. A different model gets a fresh attempt.

   `ACHIEVABLE` ignores a security denial that is covered by the fallback. The skill
   marks security `not-started` with the recorded reason.
5. **Recording the denial.** A refused run's report keeps the security row as
   `unavailable`. The next run's preflight carries it through `--previous`. With the
   incremental-reruns branch merged, that is `--previous last`, which is automatic and
   ledger-verified. Without it, it lasts as long as the orchestrator passes the
   previous report. **`--full` never honours a carried security denial**: it always
   launches, so it is the way to retry. A refusal under `--full` still ends
   UNAVAILABLE.
6. **Marker: no schema bump.** It stays schema 6 with `result` PASS or STANDARD_PASS,
   plus a new advisory field `security`, whose value is one of:
   - `passed`
   - `not-requested` (explicit `--standard`)
   - `known-unavailable`
   - `refused`

   **Why no bump:**
   - Both hooks read fields by path and ignore extra ones.
   - Allowing or denying a push still depends only on `result`, `fired`, `diff_hash` and
     the run file, which are unchanged.
   - A bump would mark every existing marker ungated, and an older installed pre-push
     hook would refuse every new marker.

   A fallback marker's `fired` excludes `security`, so the existing
   STANDARD_PASS-means-no-security invariant still holds.
7. **The hooks check the new field only for consistency, in both copies byte-for-byte**
   (`snapshot_is_fresh`, pinned by A19, F1 and F11):
   - `PASS` with any `security` value other than `passed` is not fresh;
   - `STANDARD_PASS` with `passed` is not fresh;
   - an unknown value is not fresh;
   - an absent field reads as a pre-0.44 marker: allowed, with today's reminder.
8. **Reminders say which case happened:**
   - `not-requested` or absent: unchanged, "The vulnerability review is missing. Run
     /forgeward:gate --full ASAP."
   - `refused` or `known-unavailable`: "The vulnerability review could not run here
     (refused on this run | known unavailable). Run /forgeward:gate --full where it
     can."

   This applies to the pre-push hook, the editor hook, the writer's stderr line, the
   report and skill Step 3.

## Interfaces

- **`forgeward-gate.py preflight … <auto|standard|full>`**: `check_scope` accepts
  `auto`. The host's `--profile` defaults to `auto`.
- **`forgeward-write-marker.sh`**: an optional seventh argument, the security status.
  It is allowed only with `standard`, as `not-requested` (the default), `known-unavailable`
  or `refused`. With `full` it must be absent. Anything else exits 64.
- **The engine maps auto's result to the writer's arguments:**
  - security passed → `full`;
  - fallback → `standard` plus the status, with `fired` equal to the required reviewers
    minus `security`.
- **The report** gains `security` (auto plans only) and a "Vulnerability review" line
  giving the case and the reason.
- **The FORGEWARD statement** gains the optional `denied`, a list of coverage IDs, or
  `launch` or `read`, drawn from the reviewer's own required set.
- **`live-test/conformance.py`** gains `--profile auto`. Its expectations become PASS,
  or STANDARD_PASS with `refused` and the reason printed.

## Data flow

1. Step 1 chooses the profile: auto unless a flag is given.
2. Preflight builds `requirements(full set)` plus `conditional`.
3. Carried or observed security denial? Then `preflight: skip`, otherwise `launch`.
4. Launch the batch, including security unless skipped.
5. 2c classifies each state, with the client labelling `unavailable` only for a reply
   that is itself the denied shape.
6. `finish` → `evaluate` → tier:
   - security complete pass → `full` / PASS;
   - security fallback-eligible and every other row complete → `standard` + status /
     STANDARD_PASS;
   - otherwise the decision `--full` would reach.
7. The writer, the hooks and the reminders follow from `security`.

## Policy decision table (auto)

The other reviewers are decided first, exactly as today. The table applies once they
are all complete passes.

| Security row | Decision | Marker | `security` |
|---|---|---|---|
| complete pass | PASS | PASS | passed |
| fallback-eligible (decision 3) | PASS (standard tier) | STANDARD_PASS | refused |
| `preflight: skip`, not-started with the recorded reason | PASS (standard tier) | STANDARD_PASS | known-unavailable |
| any Critical or High finding, in any state | FAIL | none | — |
| FAIL verdict without a blocker, malformed, plain refusal, `unavailable` without `denied: [security]`, missing | INCOMPLETE | none | — |
| errored, timeout, stopped, unconfirmed, launch-failed, cancelled | ERROR, INCOMPLETE or CANCELLED as today | none | — |

Notes on the table:

- Any other reviewer unavailable gives UNAVAILABLE as today. The fallback covers
  `security` only.
- Under `--full`, a refusal gives UNAVAILABLE with no fallback.
- Under `--standard`, security is never required or launched: STANDARD_PASS with
  `not-requested`.

## Cases it must serve, must not change, cannot see

- **Serves:**
  - Claude Code with Sonnet on a code diff. Security launches and passes, so one run
    earns PASS instead of two.
  - Codex on a docs-only diff. Security still fires (it fires on prose under full), and
    returns PASS. If that model refuses in the structured form, the run ends
    STANDARD_PASS and the next run skips the launch.
- **Must not change** (written into the docs as a non-goal): an operator's explicit
  `--standard`. Security is never launched, the plan is byte-identical to today, the
  result is STANDARD_PASS with `not-requested` and the reminder is today's.
- **Cannot see** (written into the docs):
  - a security reviewer that quietly does a shallow review instead of refusing. That
    earns PASS.
  - a reviewer that states `denied` for a review it merely did not finish. That earns
    STANDARD_PASS, never more than today's default.

## Tests (each rule, and the policy test that proves it)

1. Security passes → PASS, marker PASS, `security: passed`.
2. Security refuses in the structured shape → STANDARD_PASS, `refused`. The next
   preflight with `--previous` plans `skip` and does not launch it.
3. Security reports a High finding → FAIL. `unavailable` with a High finding → FAIL.
4. Malformed security reply → INCOMPLETE. So are a plain-text refusal, `unavailable`
   without `denied`, `denied` naming `read`, and a FAIL verdict without a blocker.
5. Known unavailable at preflight, from an operator restriction and from a carried
   denial → not launched, STANDARD_PASS, `known-unavailable`.
6. A carried denial from a different model → launched.
7. `--full` with a refusal → UNAVAILABLE, no marker, no fallback. `--full` with a
   carried denial → launched anyway.
8. `--standard` → security never required or launched. Plan and report byte-identical
   to `86ce684`'s engine.
9. Errored, timed-out, stopped or unconfirmed security under auto → never
   STANDARD_PASS.
10. Another reviewer unavailable under auto → UNAVAILABLE.
11. A standard plan given a refused security row cannot fall back. An auto plan with an
    edited `conditional` key fails `validate_plan`.
12. Hooks:
    - STANDARD_PASS with `refused` → push allowed with the new reminder;
    - PASS with `refused`, STANDARD_PASS with `passed`, or an unknown value → not fresh;
    - a schema-6 marker without the field → today's reminder.

    The writer refuses a status with `full`, and an unknown status.
13. `verify` of an auto report recomputes. 0.42.x reports still verify.
14. **Live:** `live-test/conformance.py run claude --live --profile auto` on the
    documentation fixture. Expected PASS with `security: passed`. Record the launch
    count and the wall-clock against the same run with `--standard`.

## Interaction with other open branches

- `feat/incremental-rerun` (0.43.0) touches the same functions: `make_plan`,
  `evaluate`, `finish`, the report, the host and SKILL Step 2b. Whichever merges second
  rebases. This one would then be 0.44.0.
- Reuse must treat `auto` versus `standard` or `full` as a profile change, which means
  a full rerun. That is already its rule.
- The `--previous last` default is what makes a recorded denial automatic.
- `fix/reviewer-output-screen` (0.42.1, unmerged) adds a one-time re-send when a reply
  has neither a FORGEWARD nor a verdict line. Its fixed message ends "If you did not
  finish the review, say so and write no report", which keeps a plain refusal
  unstructured. **Ruled by the maintainer, 2026-12-16:** keep one re-send for every
  reviewer. The 0.42.1 message stays word for word and auto adds no security-specific
  re-send, so an unstructured refusal ends INCOMPLETE and does not fall back.
