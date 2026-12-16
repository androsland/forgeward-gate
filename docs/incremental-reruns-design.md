# Incremental gate reruns — design

Status: design for 0.43.0, on `feat/incremental-rerun`. This is the decision record
the build follows. The user-facing contract lives in `docs/gate-evidence.md` and the
skill; this file says why the shapes are what they are.

## Goal

After a gate run that did not pass, a small fix should not relaunch every reviewer.
The full current `base...HEAD` diff still decides **which reviewers and coverage IDs
are required**. The **delta** from the previous reviewed HEAD to the new HEAD decides
only **which earlier results stay valid**. A reviewer runs again when its earlier result
is missing, failed, incomplete, malformed, stale, newly required, or affected by the
delta; every other required reviewer's earlier complete pass is reused verbatim.

## Trust anchor: the branch ledger

A caller-supplied report file proves nothing on its own, and neither does a digest the
caller reports. The engine keeps its own record.

- **Path:** `<git common dir>/forgeward-gate-ledger/<branch>.json`, one file per branch,
  the branch name taken from `git symbolic-ref --quiet --short HEAD` and checked with
  `git check-ref-format --branch`. The resolved path must stay inside the ledger
  directory. A detached HEAD has no ledger: no reuse, no ledger write. Finish closes the
  ledger of the branch preflight recorded, read from its private copy, never the branch
  checked out at finish, so a checkout switched during review never writes another
  branch's ledger. A run directory without that copy writes no ledger at all.
- **Preflight records:** every preflight, on any branch or a detached HEAD and with or
  without a reuse flag, writes its run id to `<git common dir>/forgeward-gate-preflights/<commit>`.
  A run file cannot say whether another run reviewed a commit since the previous run on
  this branch, because this run's own revoke has just replaced it. These files are kept
  forever, one small file per commit preflighted, as run files are.
- **Writers:** `forgeward-gate.py` only, by temp file plus `os.replace` in the same
  directory (the `save()` pattern).
  - **preflight** writes a `started` entry for this run as its last step, after
    `plan.json`. It embeds the entry it replaced as `superseded` when that entry is
    `finished`, and null otherwise, so interrupted runs never nest. A preflight that
    cannot write it fails: without it, an interrupted run would leave an older
    finished entry looking current.
  - **finish** replaces it with a `finished` entry after the last `report.json` is
    persisted, on every outcome that produced a report (PASS or not). It writes only
    if the file still holds this run's exact `started` bytes, which preflight also
    keeps as `<RUN_DIR>/ledger.json` so the nested `superseded` entry is bound too;
    otherwise it leaves an unfinished entry (below). A ledger problem is printed on
    stderr.
- **Entry fields:** `schema` (1), `state` (`started` or `finished`), `branch`,
  `repository`, `base_ref`, `base`, `head`, `run_id`, `profile`, `plan_id`, `engine`;
  `started` adds `superseded` (the previous finished entry or null); `finished` adds
  `report_sha256`, `report_path` (absolute), `decision`, `finished_at` (integer Unix
  seconds from the engine's clock, below 2**32 so every platform can display it) and `closing_run_id`: the id the terminal
  `--revoke` printed on a non-PASS finish, or null after a PASS or a revoke that
  printed none. A `finished` entry carries no `superseded`.
- **An entry that cannot be used** (unparseable, wrong fields or schema, another
  branch's name) means a full run with `previous report untrusted — branch ledger entry
  invalid`. It never causes an error.
- **Why per branch and "latest only":** a reuse source must be the most recent finished
  run on the branch. Otherwise an older, more favourable report could be chosen over a
  newer failing one, and interrupting a run (which leaves `started`) would let the next
  run skip past it.
- **Not watched by the workspace guard, deliberately.** The guard snapshot is taken in
  Step 2a, before preflight writes the `started` entry, so watching the directory would
  report the gate's own write. Instead finish checks this branch's entry byte-for-byte.
  Other branches' entries are not checked by this run, exactly as other branches'
  markers are not.
- **No lock, deliberately, and an overlap on one commit is fail-closed.** Finish checks
  its started entry and then replaces it, so another run's write can land between the
  two. A run that finds its entry already replaced cannot record its outcome, so it
  leaves an unfinished entry instead: the next run reuses nothing rather than trusting
  whichever finished entry survived. A newer run on the same commit records its run id
  before it touches the ledger, so after its save finish reads the run file for its own
  head again, and leaves an unfinished entry if it no longer holds this run's id or its
  closing id. It also leaves one when the workspace check reported clean but the
  checkout has uncommitted tracked changes: the check sees only what changed during
  review, so an edit present from the start would otherwise read as a clean run. Overlapping runs on one branch share one checkout, where the workspace
  guard already fails the earlier run, so the cost is one full rerun.
- **Threat model unchanged:** anything that can write the git common dir as the user
  can already forge a run file and a marker. The ledger adds no capability beyond that.
  It exists so that a stale, altered, foreign or cherry-picked report cannot be reused
  by mistake, and so that a reviewer's write during a run is caught.

## CLI

- `forgeward-gate.py preflight … [--previous PATH|last] [--fresh]`. The two flags are
  mutually exclusive. `last` means the report the branch ledger's finished entry names.
  An explicit `PATH` must be absolute and must hash to that same entry's
  `report_sha256`. With neither flag the engine reuses nothing and writes **no**
  `reuse` key into the plan, so 0.42.x plans and reports keep validating.
- New preflight output lines after `ACHIEVABLE=`: `LAUNCH=<comma-separated names>` and
  `REUSE=<comma-separated names>` (empty value when none).
- `forgeward-host.py <runtime> [--previous PATH|last] [--fresh]`. The host's command
  line and the skill default to `--previous last`; `--fresh` forces a full run. The
  Python default of `host.run(previous=None)` stays None, so direct callers are
  unchanged. When the plan launches nobody (everything reused), the host finalizes with
  empty client evidence and never calls the client; the skill launches nobody and sends
  an envelope with no receipts and no reviews.
- Existing explicit `--previous PATH` behaviour (`carry_limits`, which only carries
  negative hints and raises on an unrelated report) is kept. With `last`, negative hints
  are carried only from a report whose digest matched the ledger, and a report from
  another runtime or repository is skipped (no hints, no reuse, reason stated) rather
  than raised, so switching runtime never makes preflight fail. Nor are hints carried
  from a run that stopped before review (outcome `launch-failed` or `cancelled`), or
  from one whose evidence was withheld as malformed, outcome and all: the host records
  its own failed scope exchange as a launch denial, and carrying it would stop every
  later default run from launching anyone. Carried hints that no longer make a valid
  request (a denial reason at the size limit plus the `Previous run — ` prefix) are
  dropped, so a previous run can never make the next preflight fail.

## Preflight: deciding reuse

Preflight first builds the plan as today. With `--previous` it then assesses reuse and
rebuilds the plan with a `reuse` section. Every refusal below means a **full run** with
the refusal as each reviewer's reason. None of them is an error.

**Live checks (need Git, the ledger, the clock), in order:**

1. `--fresh` → `fresh run requested`.
2. Detached HEAD or unusable branch name → no ledger.
3. No ledger entry → `no earlier gate run on this branch`; its state is `started` → `the last gate run on this branch did not finish`.
4. Report unreadable, or its sha256 differs from the entry → untrusted.
5. Report fails verification. Its plan must validate against its **own** rubrics (it
   is self-consistent). Every entry in its `reusable` list must re-account, against
   that plan and plan id, to exactly the saved row, and that row must be a
   `complete_pass`. When the report's `evidence` is not null, the full `recompute()`
   that `verify` makes must also agree. A report without `reusable` (written with
   neither flag) offers nothing to reuse, which means a full run.
6. Report's plan `run_id`, `head` and `plan_id` differ from the ledger entry → untrusted.
7. The previous head differs from the current one, and its run file holds neither the
   previous `run_id` (the state after a PASS) nor the ledger's `closing_run_id` (the
   state after a non-PASS finish, whose terminal revoke always records a new id) →
   superseded. A later gate run started on that head, from any branch, is what this
   catches. After the live checks pass, the preflight records give the same answer for
   both commits: the previous head's record must still hold the previous `run_id`, and
   when the head moved the current head must have none. Anything else, a sibling
   branch's run on either commit included, is `previous run superseded`. Finish requires
   that the current head's record holds this run's id, and, when the head moved, that
   the previous head's still holds the previous `run_id`.
8. Current checkout has tracked changes (`git status --porcelain --untracked-files=no
   --ignore-submodules=none` is non-empty, or an entry flagged assume-unchanged or
   skip-worktree is present in the worktree, which git status does not show) →
   `uncommitted changes`. A Git failure here counts as changes. Untracked files are out
   of scope. A checkout that keeps an assume-unchanged entry therefore never reuses.
9. Previous head is not an ancestor of the current head → `history rewritten`.
   `merge-base(base, previous head) != merge-base(base, head)`, or no merge base found for
   the previous head → `base merged into the branch`. Two failed lookups never compare equal.
10. `finished_at` is in the future, or more than 24 hours old (`REUSE_TTL_SECONDS = 86400`)
    → stale.
11. Delta computed with `git -c diff.relative=false diff --raw -z --no-renames
    --no-ext-diff --ignore-submodules=none <previous head> <head>`, so a run from a
    subdirectory under `diff.relative` still sees every path. A delta Git cannot produce
    → `uncertainty cannot be bounded: the delta could not be read`. A rename becomes a delete and an
    add, so both paths are classified. Any `unknown` path → `uncertainty cannot be
    bounded: <path>`.

**Pure checks (re-derivable offline from the plan), in `make_plan`:**

- repository, `base_ref`, `base`, profile, `requested` settings (runtime, model, effort,
  isolation) and engine digest must equal the previous plan's. A previous workspace
  other than `clean` refuses reuse.
- Per required reviewer, in this order; the first match decides `run`:
  1. not required by the previous plan → `newly required`
  2. its coverage IDs differ as a set → `coverage changed` (order is not coverage)
  3. its rubric sha256 differs → `rubric changed`
  4. capability **states** for its IDs plus `launch` and `read` differ → `capabilities changed`
  5. the previous row is not `complete_pass` → `previous result: <state, verdict or incomplete>`
  6. the previous row was itself reused → `previous result was reused; reuse is one hop`
  7. a delta path's class affects it → `affected by <class>: <path>`
  8. otherwise `reuse` → `unaffected by <classes>` or `no changes since the previous review`

**Engine digest:** sha256 over one record per file, sorted by relative path, each
`path NUL length NUL bytes`; a listed file that is absent contributes `path NUL -1 NUL`
instead, so a change in presence changes the digest and never fails preflight. The files: every regular file
directly in `scripts/` and `rules/`, plus `skills/gate/SKILL.md` and
`docs/gate-evidence.md`. It is not recursive, so `scripts/__pycache__/` is excluded.
Rubrics are compared per reviewer, not through this digest. Any plugin upgrade
therefore means a full rerun.

## Impact classes

The classifier claims a narrow role only where a tool **defines that role by location**.
Everything else is `unknown`, and any `unknown` path means a full rerun. An extension is
used only to **widen** impact, never to narrow it.

| Class | Path rule | Reviewers it cannot affect (reusable) |
|---|---|---|
| `ci-workflow` | `.github/workflows/<name>.yml` or `.yaml` (a direct child), `.gitlab-ci.yml`, `.circleci/config.yml` | seo, accessibility |
| `codeowners` | `CODEOWNERS`, `.github/CODEOWNERS`, `docs/CODEOWNERS` | every reviewer except compliance, security, targeted, maintainability, privacy |
| `test` | a directory segment `test`, `tests`, `__tests__`, `spec` or `specs`; **and** a test-shaped basename (`test_*`, `test-*`, or `.test.`, `_test.`, `-test.`, `.spec.`, `_spec.`, `-spec.` before the extension); **and** no served-directory segment (`public static www site _site dist build out app pages routes views templates layouts content docs assets`); **and** not a markup extension (`.html .htm .xhtml .shtml .md .mdx .markdown .svg`) | seo, accessibility |
| `root-doc` | at the repo root only, a basename (case-insensitive, extension `""`, `.md`, `.markdown`, `.txt` or `.rst`) of `README`, `CHANGELOG`, `CONTRIBUTING`, `CODE_OF_CONDUCT`, `SECURITY`, `SUPPORT`, `TODOS`, `DECISIONS` or `HISTORY` | ai-output, data-migration, performance, supply-chain |
| `unknown` | anything else, **any** path whose old or new mode is `120000` (symlink) or `160000` (submodule), and `CLAUDE.md`, `AGENTS.md`, `GEMINI.md`, `LICENSE*`, `NOTICE*`, `COPYING*` | none: full rerun |

Why each exclusion holds:

- **A workflow file** is executed by a CI runner and never served or rendered by the
  application. It can still deploy, call paid APIs, read secrets and pull actions, so
  everything else reruns.
- **CODEOWNERS** is data GitHub reads to assign reviews. It can change who must approve
  (gate) and can hold handles or addresses (privacy); it cannot change rendered pages,
  dependencies, endpoints, schemas, LLM calls, performance or tests.
- **A test-shaped file in a test directory outside every served directory** is not a
  page. It can still make paid calls, hold credential or PII fixtures, or weaken an
  enforcement test, so everything else reruns.
- **A root documentation file** cannot add a dependency, a migration, an LLM call or a
  performance cost. It can be served (GitHub Pages renders a root README), hold a
  credential or personal data, document a requirement (compliance), drift from an API
  (api-contract) or break a test that asserts its text (testing; this repository's own
  suite asserts README content), so those rerun.

**Non-goals, stated so they are not read as coverage:**

- **Must not fire on:** a branch where only a CI workflow changed while the site's build
  is untouched. Reusing seo and accessibility there is the intended saving.
- **Cannot see:** a workflow change that alters **how a public site is built or
  deployed**, for example a new deploy target, a `noindex` flag or a staging build
  published to production. It is classified `ci-workflow` and leaves seo and
  accessibility reusable. The skill tells the orchestrator to pass `--fresh` when the
  branch changes deployment; the host has no such judgement and the operator must pass
  `--fresh`.
- **Cannot see:** a change outside the repository: a newly published advisory, a
  dependency version resolved without a lockfile change, or an upstream service. The
  24-hour limit bounds how old such a blind spot can get.
- **Cannot see:** framework routing outside the served-directory list (a custom static
  root that serves a test directory). The markup-extension and served-directory rules
  narrow it; they do not close it.
- **Cannot see:** a run on the same commit by an engine older than 0.43.0, which writes
  no preflight record. A changed engine already refuses reuse of its own reports; it is
  the other client's older plugin, run against the same repository, that this misses.
- **Cannot see:** a newer run on *another* commit of the same branch that starts and
  finishes between an earlier run's ledger check and its save. The re-check reads the
  run file of the earlier run's own commit only, so the earlier run's entry stands and
  the newer run's result is lost. It needs the branch's checkout to move while the
  earlier run reviews, which that run's workspace check reports unless the checkout was
  moved back before it ran.

## Plan shape

The plan gains `reuse` only when `--previous` or `--fresh` was given:

- `reuse.inputs`:
  - `mode`: `fresh`, `last` or `path`
  - `refusal`: the live-check refusal or null
  - `engine`: the current engine digest
  - `previous`: null, or a summary of the trusted previous report with `report_sha256`,
    `plan_id`, `run_id`, `head`, `base`, `base_ref`, `repository`, `profile`,
    `requested`, `engine`, `finished_at` and `workspace`, plus `rows`. Each row holds
    `complete_pass`, `reused` (bool), `state`, `verdict`, `checks`, `rubric` and the
    capability states.
  - `delta`: a list of `{status, old_mode, new_mode, path, class}`
- `reuse.decisions`: `{reviewer: {action: run|reuse, reason}}` for every required reviewer.

`make_plan(scope, request, rubrics, reuse_inputs=None)` derives `decisions` from the
inputs. `validate_plan` passes `plan.get("reuse", {}).get("inputs")` back in, so a report
still validates offline from its plan alone. A plan without `reuse` is byte-identical to
today's.

## What a report keeps for reuse: `reusable`

`evaluate()` stores `evidence: null` for the whole envelope when any one reply is
malformed, so a malformed reply never gets its text archived. That rule stays. It means
a report's `evidence` cannot be the reuse source, because one screen-rejected reply
would make every other reviewer's pass unusable. That is the most common failure, and
exactly the case "rerun only the malformed reviewer" exists for.

So a report whose plan has a `reuse` section also carries `reusable`. It is a list of
`{reviewer, receipt, review}`, one per row that is a `complete_pass`, and not itself
reused. `review` is the client's entry with `output` replaced by the retained tail, the
same bytes `evidence` would hold. It is written whether or not `evidence` is null. A
malformed, incomplete or screen-rejected reply is never in it, because such a row is
never a `complete_pass`. Reuse reads `reusable` only: one reader. `verify` accepts the
key only on a plan with a `reuse` section, and checks each entry the way live check 5
does. Reports with neither flag carry no `reusable` and stay byte-identical.

## Finish: reused evidence and independent verification

- **Client evidence** keeps exactly the six v1 fields and covers launched reviewers
  only. A client review or receipt for a reviewer decided `reuse`, or a client-supplied
  `reused` key, is malformed.
- **The engine inserts reused results** as a seventh evidence key, `reused`: a list of
  `{origin, receipt, review}`:
  - `origin` is `report_sha256`, `plan_id`, `run_id`, `head` and `reviewed_at` (the
    previous ledger entry's `finished_at`)
  - `receipt` is the previous report's receipt, verbatim
  - `review` is the previous report's `reusable` entry for that reviewer, verbatim,
    including its retained output tail
- **`evaluate`** accounts each reused review against `origin.plan_id`, never against
  the new plan id, so the reviewer's FORGEWARD line is checked against the plan it was
  written for and is never rewritten. It requires one reused entry for each `reuse`
  decision and none for any other reviewer. Origin fields must equal
  `plan.reuse.inputs.previous`. The row gains `reused: origin`. Rows that were not
  reused carry no `reused` key, so 0.42.x reports still recompute byte-identically.
  `complete_pass` is computed by the same rule as for any other row, plus one: a
  reviewer the plan reuses passes only through its verified reused result. A client's
  own reply for it is accounted and shown, but it is never a complete pass, so it never
  becomes reusable for the next run.
- **Independent verification at finish, before inserting anything.** Preflight copied
  the previous report's bytes to `<RUN_DIR>/previous.json`. Finish then checks:
  - the branch ledger still holds this run's exact `started` entry, byte for byte
    against `<RUN_DIR>/ledger.json`;
  - the copy still hashes to `previous.report_sha256` and to the `superseded` entry's
    digest;
  - every live check above passes again, with the age measured at finish time;
  - the delta recomputed from Git is identical;
  - re-deriving the decisions from those live inputs gives exactly the plan's decisions.

  On any failure, finish inserts no reused entries and adds `reuse verification failed
  — <why>`. Those reviewers then have `missing reviewer evidence`: INCOMPLETE, no
  marker.
- **The marker** is written by the existing writer, unchanged, for the exact current
  base and head and this run's id. A marker is never read as evidence. The standard
  profile's pending-vulnerability line is unchanged.

## Display

- **Preflight** adds a block headed by the previous run, its head, its UTC finish time,
  the report digest and the refusal if any. It lists the delta paths with their classes,
  then a table of `reviewer`, `run` or `reuse`, and `reason`. It closes with the line
  `Launch N of M required reviewers; reuse K.`
- **The report** shows a reused row as `returned, reused from run <id> at <head>,
  reviewed <UTC>, agent <id>`. It keeps that row's verbatim findings and limitations and
  closes with `Launched X of M required reviewers; reused K.`: X counts each reviewer
  once, by its reply or its receipt, which a denial or a cancel can leave below the
  plan's N. A malformed envelope withholds the evidence and with it the receipts, so the
  line then reads `Launched at least X`. A ledger problem at finish is printed on stderr and never added to the
  report, so a run without reuse flags keeps 0.42.1's report bytes.

## Hold points

- **H1:** with no `--previous` and no `--fresh`, plans and reports must be
  byte-identical to 0.42.1, and a 0.42.1 report must still pass `verify`. If that
  cannot hold, stop and report.
- **H2:** in the acceptance case, the reuse table must reuse seo and accessibility and
  run every other required reviewer. If the classifier cannot get there without
  widening a class beyond the table above, stop and report. Do not widen it.
