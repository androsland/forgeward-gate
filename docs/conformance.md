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

The host runs no provider CLI. Use an existing authorized client session
in the same checkout with read-only permissions. Claude Code needs the
matching native plugin loaded. Confirm the paths before sharing prompts.
They identify your installation and checkout and can include a local
user name. The host can neither set client permissions nor enforce
spending limits inside your session. Normal account usage still applies.

1. The host freezes the commits. Empty or unresolved ranges stop before
   revocation. A real run supersedes prior authorization for the head
   before requesting scope. It creates a private directory and snapshot.
2. Relay only the delimited scope request to the session. Return its
   exact response to the host on standard input as one UTF-8 JSON line.
   Keep the host's private run directory out of the conversation. The
   host applies the profile and resolves Codex settings against the live
   catalog in the response. Scope disclosures go in `scope.json`. Use
   redacted route templates and generic labels. Exclude real addresses,
   identifiers and personal data.
3. Review the printed preflight. Unknown capabilities can proceed.
   Known denials stop dispatch unless you explicitly add `--partial`.
   Partial mode omits only reviewers with denied work. A global launch or
   read denial stops all dispatch. The original plan still requires all
   selected reviewers. The host reruns incrementally by default
   (`--previous last`): it launches only the reviewers the preflight table
   marks `run`, and the finalizer adds the verified earlier passes it marks
   `reuse`. `--previous /absolute/path/report.json` names a private copy of
   the branch's latest finished report, and `--fresh` launches every
   required reviewer. See *Incremental reruns* in `docs/gate-evidence.md`.
4. When a review request appears, relay it to the same session. Wait
   for the independent reviewers to finish. Return the exact single-line
   evidence response. Never invent receipts, edit verdicts or submit
   incomplete text as a finished response. Interrupt if the session fails.
   A stop can leave reviewer termination unconfirmed.
5. The shared finalizer checks the workspace, evaluates the evidence and
   invokes the writer. Require exit zero and the expected authorized
   marker tier. Read any revocation diagnostics before relying on an
   earlier result. The host never ships or pushes.

Each response is limited to 1 MiB, including its line terminator. The host
adds its records for skipped reviewers after checking the response size.
Use a private, unrecorded input
channel. Terminals can echo responses and impose much shorter line
limits. Use a local private pipe for long responses. Never send the
exchange to a shell for execution. The operator is trusted to relay
the responses faithfully. The host cannot independently observe the
session's mailbox. Only choose this workflow in an authorized environment.
A denied in-chat gate stops at its permission boundary.

## Run one calibration sample

Use a trusted checkout of the plugin. Choose one client you have
permission to use. The harness checks its version and prepares a
disposable fixture. You decide when to send the test to your session.
A live review can consume account usage. The offline suite uses synthetic
evidence. The context label is 1–64 ASCII letters, digits, dots, underscores
or hyphens, beginning with a letter or digit.

```bash
python3 -I -S -B live-test/conformance.py run claude --context local-default --live
python3 -I -S -B live-test/conformance.py run codex --context local-default --live
python3 -I -S -B live-test/conformance.py matrix /path/to/first/sample.json /path/to/second/sample.json
```

For a direct sample, open the printed disposable checkout in your
authorized session. Follow the printed request, including the staged
plugin path and private artifact root. Run one standard gate through
finalization only. Keep the fixture remote-free. No publication,
installation, permission changes or retries. Report the observed
completion status to the runner as a decimal integer from 0 to 255.
Use zero only for normal completion. For a stopped session enter
`CONFORMANCE_STOP permission` or replace `permission` with `skill`,
`launch`, `setup`, `transfer` or `other`. The operator supplies this
status. It cannot replace a report.

Add `--host` to exercise the optional host exchange on a fresh fixture
instead. The runner observes the local host's exit status. Exit 1 with
a verified non-passing report preserves that decision. The matrix
separates the modes. Add `--host` alongside `--match` for host history.
Samples without a mode are direct.

Each sample uses the same two commits with a single README change
about mint. The expected standard reviewer is compliance. The fixture
does not exercise the whole catalogue, marketplace installation or hook
trust. See [interactive scenarios](../live-test/LIVE-TEST.md) for further
checks. Testing a fixture does not authorize any other checkout.

### Reading the results

Keep the session directory private. The runner records `sample.json`
with client and plugin versions, policy, environment label, fixture IDs,
times, status, stop diagnostic and verified observation when available.
It does not capture raw client transcripts. Compare like versions, scope,
policy, model and permission context. Treat every untested combination
as unknown.

* The runner requires a single report under the private artifact root,
  matching plan, installed rubric hashes, snapshot, scope and runtime.
  It recomputes the result, checks the fixture and observes the current
  marker on success or a replacement run and absent marker on denial.
  Only status zero with verified PASS returns zero from the live runner.
* A client can return zero after reporting a permission problem. No report
  means **unmeasured**, even then. Check the stop diagnostic and the session. A subscription error requires resolving account access.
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
