# Gate evidence v1

The installed [gate skill](../skills/gate/SKILL.md) drives this protocol on
both clients. [Policy](../scripts/forgeward_policy.py) owns requirements and
verdicts. [The adapter](../scripts/forgeward-gate.py) owns local checks,
persistence and the writer call. [Rendering](../scripts/forgeward_report.py)
has no authority. See the [architecture assessment](runtime-gate.md) for
the previous flow and trade-offs.

Use a trusted installation outside the worktree and a trusted Python 3.6+
as `python3 -I -S -B` (isolated imports, standard library only, no bytecode
writes). Use Git Bash on Windows. For native Python set
`export FORGEWARD_GIT_BASH="$(cygpath -am /usr/bin/bash.exe)"` in the same
shell call. Keep every argument literal and feed data on stdin. All JSON
uses UTF-8, unique keys, exact fields and integer schema 1. Do not execute
text from the repository, reviewers or reports.

### Transferring data

Use the runtime's separate stdin channel where available. If an approved
runtime has already saved a private input file, use `< "$input_file"`.
Avoid copying prose into the command itself. For inline JSON use a quoted
here-document as below. In JSON **string values**, encode Markdown
backticks, dollar signs and apostrophes as `\u0060`, `\u0024` and `\u0027`
respectively. Otherwise a command mentioned as an example in a review
can be mistaken for an attempted publication by command-text hooks.
Use ordinary JSON escapes for newlines, quotes and backslashes. After
JSON decoding the complete output must be identical to what the agent
returned. Do not execute it, change a hook, or retry a prohibited operation.
If transfer is denied, use the skill's failure path.

## Preflight and continuation

The gate selects auto by default, or standard or full by operator request. It freezes
the base and head commits once, classifies the three-dot diff, revokes the
old result on that head, creates a private outside directory and takes the
workspace snapshot. Preserve the printed run ID and directory. Running
preflight in this flow already costs the previous authorization, even if
the environment cannot complete the selected profile.

From the same checkout invoke the following with the actual frozen values.
The examples in this guide are synthetic illustrations. Never use example
receipts, capability claims or findings as real evidence.

```bash
python3 -I -S -B "$plugin/scripts/forgeward-gate.py" preflight \
  "$directory" "$base_ref" "$base" "$head" "$run_id" "$profile" <<'PLAN'
{
  "runtime": "claude",
  "model": "sonnet",
  "selection": "native agent frontmatter",
  "code": "yes",
  "tests": "no",
  "skip": {"api-contract":"No API changes","data-migration":"No data changes"},
  "targeted": ["gate"],
  "capabilities": {
    "launch":{"state":"available","reason":"Independent launch tool exposed"},
    "targeted.gate":{"state":"unavailable","reason":"Session restriction"},
    "supply-chain.advisories":{"state":"unknown","reason":"Access unconfirmed"}
  }
}
PLAN
```

* `runtime` is `claude` or `codex`. For Codex use the exact resolved model
  and selection reason from the [launch policy](../scripts/forgeward-codex-reviewers.md).
  A failed selection has null model and the diagnostic as selection. Never
  change settings mid-run. Both request medium effort. The plan records
  isolation and requested settings separately from runtime observations.
* `code` and `tests` take `yes`, `no` or `unknown`. Code or uncertainty about
  it requires maintainability and testing. Tests or uncertainty about them
  require testing. Compliance always fires and security fires only on full and auto.
  For each **other** row in the skill's Step 1 table, supply a bare name
  and nonempty reason in `skip` only if certainly absent. Omission fires
  that reviewer. Site posture, external scope limitations and other context
  go in the reviewer's scope account as applicable. Never treat a missing
  capability as an absent surface.
* A coverage ID is normally the bare reviewer name and means the **entire**
  applicable rubric. For targeted, supply the classified subset of
  `money`, `gate`, `auth`, `secret`. Empty means all four when fired, or
  no classes when explicitly skipped. Each ID has prefix `targeted.`.
  Discovered additional duties still bind the reviewer. Report them in
  the scope account and withhold the axis if any mandatory work is missing.
  Supply chain has five IDs with prefix `supply-chain.` and suffixes
  `identity`, `licensing`, `advisories`, `install`, `lockfile` under full and
  auto. Standard requires the other four: the advisory lookup is part of the
  vulnerability review, which standard leaves pending. A standard request may
  still carry a `supply-chain.advisories` observation where supply-chain fires.
  The plan keeps it in `request` and it binds nothing.
* Capabilities are `launch` (independent dispatch under the frozen
  settings), `read` (reviewer access to the frozen inputs) and each
  required coverage ID (permission and resources for that responsibility).
  The adapter checks local helper availability, Git identities, merge
  base, current run, snapshot header and installed rubrics. Only the client can observe its session
  tools, execution limits and prior denials. Explicitly record those with
  reasons. Do not test restrictions, assume all sessions of a provider
  are alike, or mistake tool presence for permission. An optional tool
  missing is a disclosure unless required work actually becomes impossible.
* Each observation is `available`, `unavailable` or `unknown`. Missing
  observations are unknown. Any unavailable requirement makes
  `ACHIEVABLE=no` even if later evidence claims completion. Otherwise
  uncertainty makes it unknown, and all available gives yes. A successful
  preflight process means a plan exists. It never authorizes publication.
  Unknown can be resolved by complete evidence. No means skip dispatch
  by default and finalize with the gaps, or run only explicitly requested,
  permitted partial work against the same mandatory list.
* Save the printed `PLAN_ID` independently. It is the SHA-256 of
  `json.dumps(plan, sort_keys=True, separators=(",", ":"), allow_nan=False)`
  encoded as ASCII. `plan.json` includes schema, policy `forgeward/1`,
  physical repository root, base ref, base and head commit IDs, run ID,
  profile, snapshot SHA-256, request, requested settings, required checks,
  SHA-256 of each installed rubric's bytes, capabilities and achievability.
  A new plan is exclusive to its run directory. `preflight.txt` is the
  human view. A digest is a binding to the original plan, never proof of
  the origin of that plan.
* For a continuation, give the new preflight `--previous last`, or
  `--previous /absolute/path/report.json` for a private copy of that same
  report. Matching repository, policy and runtime are required. An explicit
  path that cannot be read, or that comes from another repository or runtime,
  stops preflight as before; `last` runs every reviewer instead. Prior known denials
  still applicable to this plan survive omitted and unknown observations.
  With `last`, a run that stopped before review (`launch-failed` or `cancelled`)
  passes on no denials, because its launch denial may be a failed scope exchange,
  and neither does a run whose malformed evidence was withheld with its outcome.
  A carried denial too long to fit a request drops the hints, not the run.
  A new explicit observation with a reason can supersede them. There is no
  global session cache. Keep a private copy if the temporary artifact root is
  periodically cleared. `--fresh` forces a full run. Given neither flag,
  the engine's `preflight` reuses nothing and the plan carries no `reuse`
  section. The local host and the gate skill sit a layer above and always
  pass one of the two: `--previous last` unless the run is fresh.

### When no run starts

Before a run exists, the skill and the local host ask
`forgeward-pre-push.sh --covers <base-ref> <head>`, unless the run is `--fresh`. The push
hook's own functions answer, so there is no second reader of a marker.

* Exit 0 prints `COVERED=PASS REVIEWED_HEAD=<sha>`, `COVERED=STANDARD_PASS
  REVIEWED_HEAD=<sha>` or `COVERED=NOTES`. Exit 1 prints `COVERED=no`, and so does every
  error, a detached `HEAD`, a `<head>` that is not checked out, or a missing JSON tool.
* `PASS` ends any profile. `STANDARD_PASS` ends only an explicit `--standard` run.
* The marker must belong to the checked-out branch and name the same base ref.
* `NOTES` means every commit since the base, since the remote's default branch, and every
  commit the push would add, is a plain edit of root `TODOS.md` or `TODOS-DONE.md`.
* It grants nothing. It writes no marker, run file, ledger entry, preflight record or
  report, so the branch's next real run can still reuse earlier results.
* It answers whether or not enforcement is switched on. It cannot see anything outside
  the diff, such as an advisory published after the PASS. Use `--fresh` for that.

### Incremental reruns

A rerun keeps the full current `base...HEAD` diff as the source of required
reviewers and coverage IDs. The delta from the previous reviewed head to the
current head only decides which earlier complete passes stay valid. The
design and its reasons are in `docs/incremental-reruns-design.md`.

* **Trust.** The report file and any digest a caller gives prove nothing
  alone. The engine keeps one ledger entry per branch in the Git common
  directory, `forgeward-gate-ledger/<branch>.json`. Preflight marks it
  `started` and finish marks it `finished`, with the report's SHA-256, path,
  decision and finish time. A previous report is trusted only when it hashes
  to the branch's latest `finished` entry, recomputes to its own recorded
  result, and names the same run, head and plan as that entry. A run that
  never finished leaves `started` behind, so the next run reuses nothing, and
  so does a run whose entry was replaced, or whose commit a newer gate run
  started on, before its own finish recorded it, and a run that finished
  with uncommitted tracked changes in the checkout. Finish closes the ledger
  of the branch preflight recorded, even if the checkout has moved. Nothing
  expires an entry. Deleting the whole `forgeward-gate-ledger` directory by
  hand between runs costs reuse only: each branch's next run reuses nothing,
  as on its first run. Leave `forgeward-gate-preflights` in place while any
  ledger entry remains, because its records are what refuse reuse of a run
  whose commit a newer run started on.
* **Full run instead of reuse.** Any of these means every required reviewer
  runs, with the reason in the preflight table:
  * `--fresh`
  * no earlier gate run on this branch, or the last run did not finish
  * a report that is unreadable or does not match
  * a detached head
  * a different repository, base ref, base commit, profile, launch settings
    or engine (the bundled scripts, rule packs, gate skill and this contract)
  * the previous run's workspace was not clean
  * uncommitted tracked changes now
  * the previous head is not an ancestor of the current head
  * the base merged into the branch
  * a later gate run, from any branch, on the previous run's commit, or any
    other run on the current commit since
  * the evidence is more than 24 hours old or dated in the future
  * any changed path outside the impact classes
* **Per reviewer.** An earlier result is reused only when all of these hold:
  * it was a complete pass of that reviewer's current coverage IDs;
  * the rubric bytes and capability states are the same;
  * it was itself freshly launched. Reuse is one hop, and its age is counted
    from that original review;
  * no path in the delta can affect it.

  The impact classes:
  * **CI workflows** (`.github/workflows/<name>.yml`, `.gitlab-ci.yml`,
    `.circleci/config.yml`) and **test files in test directories outside
    served directories:** leave seo and accessibility reusable.
  * **CODEOWNERS:** reruns compliance, security, targeted, maintainability
    and privacy.
  * **Root documentation files** (README, CHANGELOG, CONTRIBUTING and
    similar at the root): keep ai-output, data-migration, performance and
    supply-chain reusable. Testing reruns, because a test can assert a
    document's text.
  * **Anything else, any symlink or submodule, and agent instruction files:**
    a full run. A file extension alone never narrows impact.
* **Preflight output.** The summary lists the previous run, the delta paths
  with their classes, and a table of each required reviewer with `run` or
  `reuse` and why, then `LAUNCH=` and `REUSE=` lines after `ACHIEVABLE=`.
  Launch exactly the `LAUNCH` reviewers. The envelope covers those only:
  a review or receipt for a reused reviewer is malformed, and so is a `reused`
  key, which only the engine writes. The engine then inserts nothing, and the
  launched reviewers' findings still count.
* **Finish.** The engine re-checks every reuse condition independently,
  including the delta and the age at finish time. Only then does it insert each
  reused result verbatim: the earlier receipt, the stored review with its
  retained output, and its origin (report digest, plan ID, run, head and review
  time). A reused review is checked against the plan ID it was written for,
  never rewritten to the new one. If any check fails, nothing is inserted,
  those reviewers are missing evidence and the run cannot pass. The marker is
  written as before, for the exact current base and head. It is never read
  as evidence.
* **Non-goals.** These are stated so they are not read as coverage:
  * Not watched by this run: another branch's ledger entry. Anything that can
    write the Git common directory as the user can already forge a run file
    and a marker, and the ledger adds nothing beyond that.
  * Cannot see: a CI workflow change that alters how a public site is built
    or deployed. It leaves seo and accessibility reusable, so pass `--fresh`
    when a branch changes deployment.
  * Cannot see: changes outside the repository, such as a new advisory or a
    dependency resolved without a lockfile change. The 24-hour limit bounds
    them.
  * Across releases: a report from an older engine is never reused, because the
    engine digest covers the bundled scripts. A 0.44 standard report that required
    supply-chain fails recomputation outright: its five-ID row is a superset of
    today's four and still vouches for nothing, because reuse matches coverage
    exactly. A 0.44 run that ended UNAVAILABLE with no reviewer launched has
    nothing to reuse. Either costs one full run.
  * Cannot see: a custom static root that serves a test directory.

## Results and accountability

Each launched reviewer returns its own redacted rubric report. Immediately
before the final unindented `<UPPERCASE-AXIS> VERDICT: PASS` or `FAIL`, require
one unindented line with this shape, substituting the actual plan ID.

```text
FORGEWARD {"plan_id":"<PLAN_ID>","reviewer":"testing","completed":["testing"],"limitations":[],"findings":[{"severity":"Low","location":"test/example:7","issue":"Unclear case name","fix":"Describe the expected behavior"}]}
TESTING VERDICT: PASS
```

The statement may carry one more key, `denied`: an array of coverage IDs from the
reviewer's own required set, or `launch` or `read`, naming the mandatory capability the
runtime denied it. A denied ID never also appears in `completed`: the engine refuses a
statement that lists one in both, because the pass is computed from `completed`. The key
is optional for every reviewer and changes nothing for any reviewer except an auto
plan's `security` and supply-chain's denial of `supply-chain.advisories` (see Auto
profile). Omit it otherwise.

Reserve the uppercase FORGEWARD prefix and verdict lines for these records.
Only include coverage actually examined, including a reasoned inapplicability
when the rubric explicitly allows that result. A limitation is a nonempty
description of a gap. Optional limitations can coexist with complete coverage.
For mandatory gaps omit the unmeasured IDs. Explicitly state why work stopped.
Use the rubric’s actual verdict or its required absence. Never append a
verdict to a refusal, with one exception: a supply-chain reply that denies only
`supply-chain.advisories` still ends with its verdict on the other four checks
(see Auto profile). Findings have the four nonempty fields shown and use
Critical, High, Medium, Low or Informational. Include all findings. Never store
credentials, raw tool logs or private data. If a reply cannot be transferred
safely, withhold it and record a reason.

The engine screens the whole reply, and one match voids all of it: the reply
earns no credit and its text is not retained. Safe structured findings in it
still count, so a blocker it reports can still fail the gate. Reviewers get
the shapes in plain words as part of the verdict format
(`skills/gate/SKILL.md` Step 2b): never secret, token, password, passwd,
api_key or api_token, in any spelling such as apiKey or API-key, alone or
ending a longer name such as client_secret, followed by a colon or an equals
sign, even as a label; never the word bearer followed by another word; never
a private-key header line; no email address except at exactly example.com,
example.net or example.org or under the .example, .invalid, .localhost or
.test domains; and no control or text-direction characters. A rejection names the failed check and its 1-based line, never
the matched text: `invalid output: credential-shaped text on line 3`,
`invalid output: email address outside the reserved domains on line 3`,
`invalid output: control or direction character on line 3` or
`invalid output: over 128 KiB`. A statement field that fails names the field
and its line within that field, such as
`invalid issue: credential-shaped text on line 1 of the field`. Lines are
counted as Python's `str.splitlines()` counts them.

The screen stays this strict on purpose. Ordinary sentences trip it
(`password: never logged`, `CSRF token: missing on the form`, `OAuth bearer
tokens are not read here`). A false positive costs a rerun; a false negative
stores a credential in a retained report, and every narrower rule considered
let a real one through. The instruction is the remedy, not a looser pattern.
Non-goals: the screen still voids credit for a reply holding a real
credential; it cannot stop a reviewer that ignores the instruction, for which
the named check is the backstop; and it cannot see a credential shape its
patterns do not know.

Whitespace-only lines between the `FORGEWARD` line and the verdict, or after
the verdict, are ignored and never retained. Any other line there still
fails. The final reply must carry the whole report, and the client copies
that reply only: on Claude Code it is the message the agent hands back.
Step 2c of the skill allows one fixed re-send request when a final reply
carries neither a `FORGEWARD` line nor a verdict line. The client discloses
it in its own report; the engine does not record it. When the re-sent report
drops or contradicts a finding or verdict the first reply stated, the client
gives that review a reason, which withholds its credit.

After the final response or confirmed accounting for each reviewer, invoke
`python3 -I -S -B "$plugin/scripts/forgeward-gate.py" finish "$directory" "$head" "$plan_id"`
once. Supply the following shape on stdin. This fragment illustrates an
incomplete response with **no** passing assertion.

```json
{
  "schema": 1,
  "plan_id": "<PLAN_ID>",
  "outcome": "finished",
  "reason": "",
  "receipts": {"testing":{"agent_id":"example-id","model":null,"effort":null}},
  "reviews": [
    {"reviewer":"testing","agent_id":"example-id","state":"returned",
     "reason":"No final statement","output":"I could not complete the review."}
  ]
}
```

The client must faithfully relay the whole final text as a JSON string.
The engine validates statement and verdict syntax, agent identity against
the separate launch receipts, plan binding, severity and coverage. It cannot
observe a runtime's mailbox or interpret the truth of testimony. A receipt
is keyed by bare name and holds the unique actual ID and reported model
and effort, with null for either unreported setting. Conflicts are errors.
Include exactly one review per name on the `LAUNCH` line, which is every
required name when the plan reuses nothing. States are `returned`,
`unavailable` (a final denial of required work), `errored`, `stopped`,
`unconfirmed`, and `not-started`. The latter has null agent ID and no
receipt. Only the first two have final output. Use an empty string for
absent output. Give reasons for exceptions and leave reasons empty for
normal completion. A nonempty reason on a returned result withholds credit.
Run outcomes are `finished`, `launch-failed` and `cancelled`. Capture all
available final replies even during teardown. The client never supplies
the local workspace result.

### Input and retention limits

Keep the preflight request and result envelope each within 1 MiB,
including the line ending. The host also limits notes and selection
diagnostics to 16 KiB each and the live catalog to 64 KiB. Keep
individual reviewer responses within 128 KiB. Withhold an unsafe or
oversized response and record why. Never cut a result down to its
verdict to fit.

The evaluator checks the entire submitted text before retaining the
structured statement and verdict. Introductory prose is omitted from
the durable report. Include all findings and limitations in the structured
statement. The evaluator screens for obvious sensitive content. It cannot
identify every private value, so reviewers must redact at the source.
Rejected envelopes can leave safe findings and diagnostics without enough
evidence for offline replay. A non-replayable report cannot serve as proof.

## Auto profile

`auto` is a third value of `profile`. It requires the same reviewers as `full`, and
its plan alone carries one more key, `conditional`, which is part of `PLAN_ID`:

```json
"conditional": {"security": {"preflight": "launch", "reason": "Not known unavailable"}}
```

`preflight` is `skip` exactly when the plan's `security` capability is `unavailable`
(a session or operator restriction, or a denial carried by `--previous`), and `reason`
is then that capability's reason. A carried security denial is honoured only when the
runtime and the requested model both match the run that recorded it, and only when
that run's security reviewer named the denial itself in a reply that run could have
credited: launched by it, not reused, and with exactly one nonempty client reason and
no other diagnostic. `--full` never honours one. A
skipped `security` is not on the `LAUNCH=` line, the client marks it `not-started`
with the recorded reason, and `ACHIEVABLE` ignores its denial. A standard or full plan
has no `conditional` key and can never fall back; editing the key breaks the digest.

The engine certifies a `STANDARD_PASS` fallback only when every other required
reviewer is a complete pass and `security` is one of these:

* **refused.** The client recorded the row `unavailable` with a nonempty reason; the
  reviewer's final reply has the `FORGEWARD` line last and no verdict line; its
  `completed` leaves out `security`; its `denied` names `security`; it states at
  least one limitation; and no finding is Critical or High.
* **known unavailable.** The plan says `skip` and the row is `not-started` with the
  plan's recorded reason, with no receipt.

A complete `security` pass earns `PASS`. A Critical or High finding in any state is
FAIL. Everything else about `security` is a result decided as under `full`, except
that an auto run never ends UNAVAILABLE on it: a malformed or plain-text reply,
`unavailable` without a `denied` naming `security`, `denied` naming something else,
a FAIL verdict without a measured blocker, a missing reply, errored, stopped or
unconfirmed all leave the run INCOMPLETE or ERROR with no marker. Another reviewer
unavailable still gives UNAVAILABLE.

The report gains `security`, for auto plans only: `{"status", "reason"}` with `status`
`passed`, `refused`, `known-unavailable` or null for no credit. The marker stays
schema 6 and gains the advisory `security` field: `passed` with `PASS`, and with
`STANDARD_PASS` one of `not-requested`, `known-unavailable` or `refused`. A fallback
marker's `fired` leaves out `security`. Both hooks only check the field for consistency
with `result`, and read an absent field as a marker from before 0.44.

Cannot see: a security reviewer that quietly does a shallow review instead of
refusing earns PASS. A reviewer that states `denied` for a review it merely did not
finish earns `STANDARD_PASS`, never more than the standard profile. An unstructured
refusal is malformed and ends INCOMPLETE; `--standard` or a recorded restriction keeps
such an environment moving.

### The dependency advisory lookup

`supply-chain.advisories` (the CVE lookup through trivy, osv-scanner or an advisory
database) is part of the vulnerability review. Each profile treats it as it
treats security:

* **standard** does not require it. Supply-chain still fires on a manifest change and
  covers identity, licensing, install and lockfile. Its rubric runs no advisory query
  when the ID is not among its coverage IDs, and its scope line names the scanner as
  `deferred with the vulnerability review`.
* **full** requires all five IDs and never honours a known or carried denial of the
  lookup. A denial ends UNAVAILABLE, as before.
* **auto** requires all five. Where supply-chain is required, the plan's `conditional`
  key gains `advisories` with the same `preflight` and `reason` shape as `security`, and
  `ACHIEVABLE` ignores a covered denial of the lookup. With `skip`, supply-chain still
  launches, given its IDs less `supply-chain.advisories`. An auto plan without
  supply-chain carries no `advisories` entry, so it is unchanged from 0.44.

The fallback credits the lookup in two cases only:

* **refused.** The client recorded the supply-chain row `unavailable` with a nonempty
  reason; its statement's `denied` is exactly `["supply-chain.advisories"]`; its
  `completed` holds the other four IDs; it states at least one limitation; it ends with
  a PASS verdict; and no finding is Critical or High.
* **known unavailable.** The plan says `skip` and the row returned a PASS covering
  exactly the other four, with no `denied` and no other diagnostic.

A carried denial of the lookup follows the security rules: only to auto, only from the
same runtime and model, and only from a row with the creditable shape. That shape is
judged from the row alone, which cannot tell the client's reason from an engine
diagnostic, so a row whose client reason was empty and whose only other note is a
diagnostic is carried although its run did not credit it. The security carry has the
same gap. The result is at most a deferred lookup and a `STANDARD_PASS` on the next auto
run, never a `PASS`.

The report gains `advisories` beside `security`, for auto plans that carry the entry,
with `status` `passed`, `refused`, `known-unavailable` or null. The run earns `PASS`
only when both parts passed. A credited denial of either, with every other required
check a complete pass, earns `STANDARD_PASS`. The marker keeps its single `security`
field for the whole vulnerability review: `refused` when either part was refused on
this run, otherwise `known-unavailable`. Its `fired` leaves out `security` whenever the
result is `STANDARD_PASS`, even beside a security review that passed. The hooks and the
marker schema are unchanged, so both hooks still read a 0.44 marker and a 0.44 hook
reads this one.

An advisories result that earns no credit is never UNAVAILABLE under auto: a plain-text
refusal, `unavailable` without a `denied`, a missing verdict or limitation, or a missing
reply ends INCOMPLETE. A supply-chain reviewer whose own `denied` names anything else
keeps its UNAVAILABLE.

Non-goals, so these are not read as coverage:

* `--full` keeps all five IDs and never honours a denial of the lookup.
* An auto run where the lookup was available and the reviewer simply did not do it is
  INCOMPLETE, not a fallback.
* identity, licensing, install and lockfile stay mandatory under every profile. A
  session known to lack registry access is UNAVAILABLE for identity at preflight, and
  so is a supply-chain reply whose `denied` names identity.

Cannot see, and the cost of `--standard`: a known-vulnerable dependency added under a
standard gate goes unflagged until a later full or auto run, or a separate scanner such
as Dependabot, looks at it.

## Decision and authorization

The first applicable row determines the evidence decision. All valid
findings remain visible even when another condition takes priority.

| Decision | Condition |
|---|---|
| ERROR | Workspace changed or uncheckable, launch or execution error, conflicting launch settings |
| CANCELLED | Operator cancelled the run |
| FAIL | A bound reviewer reported at least one Critical or High finding, even with a contradictory PASS |
| UNAVAILABLE | A mandatory capability is known to be unavailable |
| INCOMPLETE | Remaining gaps, missing, ambiguous or malformed evidence, unconfirmed stop, or a FAIL without a measured blocker |
| PASS | Every required receipt and response matches, every mandatory ID was covered, every reviewer passed and no blocker remains |

`report.json` carries the frozen plan, plan ID, evidence, workspace status,
reviewer details, reasons, `evidence_decision`, final `decision`,
`authorized` and `marker`. A malformed envelope may be represented by null
evidence. A failed read of the evidence stream is an execution error.
An empty stream that was read successfully is missing evidence. Invalid
plans or local I/O errors can preclude evaluation and leave only a
diagnostic. The adapter checks the workspace once even on
cancellation. Only a local PASS invokes the writer. Success
yields STANDARD_PASS for standard or PASS for full, and for auto whichever
tier its `security` and `advisories` statuses earned. A writer or revocation
failure is ERROR. After the snapshot every non-success attempts another frozen-head revoke,
which can also supersede a concurrent run. Inability to revoke means
an older marker may still stand. A setup failure after initial revocation
and before the snapshot leaves that revocation in force. An interrupted or unfinalized run cannot
be resumed by editing artifacts. Start a fresh run.

`report.txt` summarizes blockers, lesser findings, missing coverage and
authorization **at finalization**. A later push still checks freshness and
independent requirements. Reports contain paths and findings. Keep them
outside the checkout with access limited to authorized readers. Neither
report is a marker. A manually forged local marker and run file remain
outside the honest-mistake protection of the hook.

## Independent evidence and CI

A trusted producer may supply an independent UTF-8 JSON bundle with exactly
`schema`, `plan`, `plan_id`, `evidence` and `workspace` (clean, changed or
unchecked). Use the same frozen plan and result format. The producer must
actually observe the workspace and receipt mapping. An authorized consumer
must pin the expected repository, range, run, profile, policy, rubric set
and settings via the **expected plan ID** and authenticate the exact bytes
via an independently obtained **SHA-256**. For example, use an existing
approved artifact channel with an authenticated producer and protected
metadata. Reading both pins from the candidate itself establishes no trust.
Drop evidence if provenance cannot be established. No signer, remote
transport, external account or approval flow is installed by Forgeward.
A bundle never carries a reused result: `assess` refuses evidence with a
`reused` key, because a reused result is the earlier local run's verdict.
Produce independent evidence for a plan from a `--fresh` run.

```bash
python3 -I -S -B "$plugin/scripts/forgeward-gate.py" assess "$expected_plan" "$bundle_sha256" --json < bundle.json
python3 -I -S -B "$plugin/scripts/forgeward-gate.py" verify "$expected_plan" "$report_sha256" < report.json
```

`assess` evaluates independent evidence with no authorization. Omit
`--json` for text. `verify` recomputes a historical report against installed
policy and rubric bytes and checks consistency of its recorded tier.
It cannot attest current freshness. These offline commands never call Git
or issue a marker. Exit zero means an evidence PASS for assess or a verified
historical success for verify. A non-passing result exits 1. Invalid pins
or input errors exit 2. A local finish requires exit zero **and** the
authorized report with the right marker tier.

Local pre-push precedes remote CI. Produce the local marker first and
publish through the installed hook. Existing required server checks then
apply separately. A trusted CI job may independently evaluate a bundle or
verify a report after publication, subject to project approvals. It must
use trusted installed tooling and independent pins. Hosted checks cannot
authorize an unpublished commit retroactively. A gap requires resolution
in an authorized environment and a new complete run. Never copy a marker
between repositories, downgrade full, or count independent evidence as a
replacement for an unavailable local reviewer.

For optional checks **before publication**, see [supplemental
verification](conformance.md#additional-verification-before-publication).
Unlike offline assessment it observes the exact current checkout and
requires an active local marker. Signed independent evidence is additive.
