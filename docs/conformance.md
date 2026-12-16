# Live conformance and evidence assurance

Forgeward distinguishes what a reviewer declared, what local code observed,
and what an approved producer attested. The first is a statement about work.
The second is a measurement of specific local facts. The third adds a
producer identity and a signature. None proves the quality of human or
model judgment.

## Run the plugin in chat

With Forgeward installed in your current Claude Code or Codex session, ask
“Run Forgeward on this branch.” You can also use `/forgeward:gate` in Claude Code
or `$gate` in Codex. The assistant runs the bundled helpers and reports the gate
result. Publication requires an explicit request.

The gate may need to write Git metadata at the start and at finalization. If the
client needs approval and permits asking, the assistant requests it through the
client's normal approval flow for the exact operation. It stops on an explicit
denial or when the required access is unavailable in a noninteractive session.
An earlier authorization may still be valid if the gate stops before recording
the initial revocation.

## Local host

The local host is an advanced opt-in workflow for an authorized operator who
wants to run Forgeward independently of the in-chat gate. The operator starts
it from a trusted local shell in the repository being reviewed. Set `plugin`
to the absolute path of a trusted Forgeward installation **outside** that
checkout. Use the same Git Bash and Python setup as the [evidence CLI](gate-evidence.md).
Run the command for your client.

```bash
python3 -I -S -B "$plugin/scripts/forgeward-host.py" codex --profile standard
python3 -I -S -B "$plugin/scripts/forgeward-host.py" claude --profile standard
```

Standard is the default. Specify `--profile full` once for full. A Codex operator
can supply the existing [model policy](../scripts/forgeward-codex-reviewers.md) with
`--reviewers '{"model":"gpt-6.2-sol"}'`. Selection still depends on the
actual catalog. Do not copy model settings or plan IDs from prior sessions.

1. The host detects the publish boundary and freezes both commits. Empty
   or unresolved ranges stop before revocation. A real run supersedes any
   previous authorization for that head **before calling a client**, even
   if the account is unavailable. The host creates a private directory,
   takes the guard snapshot and retains its digest.
2. The first client invocation classifies the frozen diff, records scope
   limitations and reports capabilities. The host selects the runtime,
   profile and model. For Codex it applies the existing resolver to the
   client’s live catalog. Missing or malformed input grants no credit.
   Scope disclosures are kept in `scope.json` beside `plan.json`.
3. Review the printed preflight. Unknown capabilities can proceed.
   Known denials stop dispatch unless you explicitly add `--partial`.
   Partial mode omits only reviewers with denied work. A global launch or
   read denial stops all dispatch. The original plan still requires all
   selected reviewers. A trusted prior report can be passed as
   `--previous /absolute/path/report.json` for negative hints.
4. The second invocation receives the frozen range, settings, plan ID,
   permitted reviewers and scope notes. It must dispatch actual independent
   reviewers and return their evidence via stdout. Each of the two CLI invocations
   can incur charges. A lost capability or conflicting setting blocks certification.
5. The same finalizer as the direct gate checks the workspace, evaluates
   the evidence and alone calls the writer. Nonzero review process status
   with valid evidence preserves the findings and forces ERROR. No client
   command, aggregate decision or workspace claim is executed or trusted.
   The host prints the report location and digest. Require exit zero and
   the expected authorized marker tier. Nonzero means no certified result
   from this invocation. Read any revocation diagnostics before relying on
   earlier results. An interruption can leave reviewer termination unknown.

The host does not delegate its filesystem permissions or change global
client settings. Codex receives an explicit read-only sandbox. Claude is
instructed to stay read-only and its edit, write and notebook edit tools
are excluded for these calls. Its normal Bash and provider policies still
apply. This does not create OS-level isolation for Claude. Use the trusted
client and execution controls your project requires. Neither path proves
that reported observations are truthful. The host never substitutes for
work prohibited by a client, installs hooks, hands off to ship or pushes.
If the local shell itself cannot record a run, it stops before the first
client call. Only the operator can choose to start the host. A denied in-chat
gate stops at the applicable permission boundary.

## Run one calibration sample

Use a trusted checkout of the plugin. Each command below with `--live` starts
one gate, uses the account configured for that CLI and can incur usage
charges. Run only a client you have permission to use. The normal regression
suite does not invoke either client.

```bash
python3 -I -S -B live-test/conformance.py run claude --context local-default --live
python3 -I -S -B live-test/conformance.py run codex --context local-default --live
python3 -I -S -B live-test/conformance.py matrix /path/to/first/sample.json /path/to/second/sample.json
```

Add `--host` to a run command to exercise the local host instead of direct
client orchestration. This calls the same host as a normal operator, on a
fresh synthetic repository. The sample records the host exit status. Exit
1 with a verified non-passing report preserves that gate decision. The
matrix includes the execution mode. Add `--host` alongside `--match` to
limit matching history to host runs. Samples without a mode are direct.

The runner creates a private temporary directory and prints its path.
It creates a separate Git repository for each run, with the same two
commits. A single line about mint changes in a README. There is no remote.
The harness supplies isolated Git configuration, stages the development
gate and its support files outside the fixture, and requests one standard
gate through finalization. It prohibits handoff, publication, retries and
permission changes. This is a request to an actual CLI under its normal
policies. The runner is not a sandbox. Never give it a production checkout
as a fixture. There is no argument for a different review target.

Claude uses the session plugin directory. Codex loads the development
skill by explicit absolute path, avoiding ambiguity with an installed
older version. The test exercises gate execution. It does not certify
marketplace installation, hook trust or every reviewer. The intended scope
is a prose-only compliance review. Differences in actual routing appear in
the sample. Use the existing [interactive scenarios](../live-test/LIVE-TEST.md)
for additional client testing. Cancellation, errors and concurrency have
offline synthetic regression coverage. A client interruption leaves
reviewer termination unconfirmed unless the gate itself finalized it.

### Reading the results

Keep the directory private. It contains raw client output in `stdout`
and `stderr`, which can include environment details and tool arguments.
Keep only the artifacts required by your retention policy. The runner
writes `sample.json` with the CLI version, plugin version, policy,
environment label, frozen fixture IDs, times, process exit, stop diagnostic
and any verified gate observation. Use a short non-sensitive context label.
Each sample is specific to its session. Compare like versions, scope,
policy, model and permission context. Treat every untested combination
as unknown. Do not copy conclusions about an account to other accounts.

* The runner requires a single report under the private artifact root,
  matching plan, installed rubric hashes, snapshot, scope and runtime.
  It recomputes the result, checks the fixture and observes the current
  marker on success or a replacement run and absent marker on denial.
  Only CLI exit zero with verified PASS returns zero from the live runner.
* A client can return zero after reporting a permission problem. No report
  means **unmeasured**, even then. Check the stop diagnostic and the local
  transcript. A subscription error requires resolving account access.
  A refusal to record a gate run requires an environment where the normal
  run lifecycle is authorized. Repeating the same invocation does not
  resolve either problem. Do not relax provider policies or forge receipts.
* The matrix is a historical summary of the supplied local samples. It
  reports missing evidence under `gaps` and available predictions without
  matching evidence under `surprises`. A measured code blocker can still
  demonstrate successful execution. Launch evidence uses distinct receipts
  without conflicting settings. Read access is inferred from complete
  responses. These observations cannot authenticate a client's mailbox.
  Missing evidence by itself does not establish a provider restriction.
* Add `--match codex "codex-cli 0.177.4" local-default` to the matrix
  command with the actual runtime, exact version output and permission
  label. Only samples for that context and installed policy and plugin
  versions contribute to `matching_history`. Review prior stops and gaps
  before spending another call. Current availability stays unknown.
* A matrix never grants a capability or a marker. A changed environment
  requires fresh observations. Use a trusted prior gate report with
  [preflight continuation](gate-evidence.md#preflight-and-continuation)
  only for a matching checkout and runtime.

## Additional verification before publication

The optional `assure` command is independent of the installed hooks.
It runs locally **after a successful gate and before publication**. It
checks an independently pinned approval, recomputes the original local
report and observes the current checkout and marker. The standard and full
tiers remain distinct. The supplemental check has no writer, revocation
or handoff path. Its failure leaves local authorization unchanged. A team
requiring this extra evidence must use its result in an explicitly approved
workflow. No hosted service or enforcement configuration is installed.

### Trusted approval

An authorized operator or existing protected approval channel must
supply the SHA-256 of the exact UTF-8 approval file independently. The
operator must check repository, plan, commit pair, selected profile, policy,
rubrics, run, reviewer settings, local report and the approved producer
before issuing the pin. A candidate supplying its own pin establishes no
trust. A synthetic example for a compliance-only run follows.

```json
{
  "schema": 1,
  "plan_id": "<expected plan digest>",
  "report_sha256": "<digest of the exact local report.json bytes>",
  "expires_at": 1800000000,
  "minimum": {"compliance": "declared"},
  "producer": null,
  "public_key": null
}
```

Times are integer Unix seconds on a trusted clock. Replace all example
values. Every coverage ID from the plan's `required` lists must occur
exactly once in `minimum`. The two levels for reviewer work are
`declared` and `attested`. Both require complete local declarations.
Observed checks always cover repository, frozen base and HEAD, current
run, branch marker, tier and substantive hash. A Git observation cannot
establish a reviewer's judgment, so `observed` is never a substitute for
a reviewer. This check is stricter than normal marker reuse. It rejects
even a diff-equivalent change of commit or base.

From the original checkout, using the trusted installation, run

```bash
python3 -I -S -B "$plugin/scripts/forgeward-gate.py" assure \
  "$approval" "$trusted_approval_sha256" --json < "$local_report"
```

### Signed independent evidence

If any ID requires `attested`, the approval must also pin a literal
producer ID and that producer's Ed25519 public key in OpenSSH format
(`ssh-ed25519`, one space, base64 key, no trailing comment). Otherwise
both fields must be null. The verification host needs an OpenSSH
`ssh-keygen` with `-Y verify` for signed input only. No private key,
key lookup service or signing account is configured by Forgeward.

An authorized independent producer returns one UTF-8 document with exactly

* `schema` equal to integer 1 and `producer` equal to the approved ID
* `issued_at` and `expires_at` bounding the verification time, with expiry
  no later than the approval's expiry
* `bundle` containing the complete [independent evidence envelope](gate-evidence.md#independent-evidence-and-ci)
  for that same plan, including actual fresh receipts and workspace testimony

The producer signs the **exact document bytes** using the SSH signature
namespace `forgeward-evidence-v1` and returns the detached signature.
Use an established authorized producer and protected channel. Do not
transfer credentials, manufacture a second set of receipts or sign a
copy of the local report. This first version requires a complete
independent PASS even when only one ID asks for attestation. Budget for
that cost. A partial independent bundle cannot establish this result.
Use a producer only where this work is permitted and independently
observable. An unavailable local responsibility always blocks the local
gate, regardless of a producer's capabilities.

```bash
python3 -I -S -B "$plugin/scripts/forgeward-gate.py" assure \
  "$approval" "$trusted_approval_sha256" --attestation "$document" \
  --signature "$signature" --json < "$local_report"
```

Zero and `satisfied: true` mean the supplemental requirements held during
observation. JSON includes the approved digests, declared IDs, observed
facts, required attested IDs, expiry and verified producer. Nonzero
means stop this workflow and diagnose the failure. There is no change
to the local marker in either case. Omit `--json` for text. The check
detects overlapping changes at observation boundaries. It does not lock
the repository or protect against changes after the last read. A push
still goes through the installed enforcement and independent CI checks.
