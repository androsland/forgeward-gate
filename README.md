# forgeward gate

Forgeward is a plugin for Claude Code and Codex that reviews a diff before you
publish it. After [installing the plugin](#install), open your repository in
either client and use your existing chat.

> Run Forgeward on this branch.

The assistant runs the gate and its bundled helpers in that session. You can also
invoke `/forgeward:gate` in Claude Code or `$gate` in Codex. Every gate profile
allows pushes to **any branch**, including the default branch. Each required
reviewer must pass.

| Claude Code command (use `$gate` with the same flags in Codex) | Required reviews | Marker result |
|---|---|---|
| `/forgeward:gate` or `/forgeward:gate --auto` (the default) | All standard checks plus the vulnerability reviewer, which falls back to standard where the environment refuses it | `PASS`, or `STANDARD_PASS` when it could not run |
| `/forgeward:gate --standard` | Compliance and every applicable reviewer except vulnerability discovery, which includes the dependency advisory (CVE) lookup | `STANDARD_PASS` |
| `/forgeward:gate --full` | All standard checks plus the existing vulnerability reviewer | `PASS` |

**Auto runs the vulnerability review and still lets work move.** Where the security
reviewer passes, one run earns `PASS`. Where it refuses in the structured form (its
own statement names the denied capability), the run earns `STANDARD_PASS`, the report
and the reminders say it was refused on this run, and the next run on the branch does
not launch it again while the runtime and model match. A refusal that is not in the
structured form is an incomplete run, never a fallback: use `--standard` there. A
Critical or High finding fails the run in any case, and `--full` never falls back and
always retries. The dependency advisory lookup is part of the vulnerability review: auto
credits a structured refusal of it the same way, and `--standard` does not run it, so a
standard gate on a dependency change no longer needs advisory access. An explicit
`--standard` is otherwise the 0.43.0 behaviour. Its cost: a known-vulnerable dependency
added under a standard gate goes unflagged until a later full or auto run, or a separate
scanner such as Dependabot.

**Standard, and an auto fallback, leave the vulnerability review outstanding.** Forgeward reminds you
at the gate, on recognized ship, push and PR commands in the editor, and on every
branch update authorized by a standard marker in the installed Git hook.
Ask for a full Forgeward review as soon as possible. A full pass clears the warning
for the reviewed changes. Unrelated commands stay quiet.

**Reruns are incremental.** After a run that did not pass, the next run on the
same branch launches only the reviewers whose results were missing, failed or
incomplete, or that the changes since can affect. It reuses the rest from the
earlier run, marked as reused. The preflight table says which reviewers run and
why. Add `--fresh` to launch every required reviewer, and use it when a branch
changes how a public site is deployed. The rules are in
[`docs/gate-evidence.md`](docs/gate-evidence.md#incremental-reruns).

**A gate that has nothing left to review stops at once.** When the branch already has a
PASS and only `TODOS.md`, `TODOS-DONE.md`, `CHANGELOG.md`, `CHANGELOG` or a version changed
since (at the repository root), the gate
says `already covered` and launches nobody. A `STANDARD_PASS` counts only for an explicit
`--standard` run. `--fresh` reviews again anyway.

**Backlog notes need no gate.** A push goes through without a marker when every commit it
adds to the destination branch is a plain edit of `TODOS.md` or `TODOS-DONE.md` at the
repository root. The credential scan still runs. Any other file, a merge, or a new branch
that also carries unmerged code needs a gate as before, and so does `DECISIONS.md`. The
in-editor reminder asks for more: everything since the default branch must be notes, because
it also answers for opening a pull request.

### Permissions and authorization

The assistant handles the Git metadata writes that begin and finalize the gate.
If the client requires approval and its policy permits asking, the assistant uses
the client's normal prompt and limits the request to the exact gate operation.
An explicit denial or a noninteractive session without the required access
blocks the gate. If it stops before recording the initial revocation, an earlier
marker may still authorize publication. Once the new run starts, it supersedes
the earlier result for that commit. A failed or incomplete full run produces no
new marker and cannot fall back to standard. The independent pre-push credential
check and existing rules for tags and deletions still apply.

### What happens before review

Both clients run the same preflight and evidence evaluator. Preflight shows
the frozen commits, profile, reviewers, required coverage and capability
gaps **before launch**. A known mandatory gap stops dispatch by default.
You can request partial review to get useful findings. No partial review
can authorize publication. Unknown capabilities are disclosed and still
require complete evidence.

The gate prints a private run directory outside the checkout. Keep
`report.txt` for the next developer and `report.json` for machine verification.
They separate code blockers from missing measurements, execution errors and
the local authorization result. For example, eight passing reviewers and
two missing verdicts give **INCOMPLETE**, with no marker. If a necessary
capability is known to be unavailable, the gate reports **UNAVAILABLE**
before spending another review cycle. Give the next session the report
path so preflight can carry the restriction forward. Resolve the specific
gap first. The model name alone cannot establish that it has changed.

See the [architecture assessment](docs/runtime-gate.md) and
[evidence contract, examples and independent verification](docs/gate-evidence.md).
The client still classifies the diff and relays actual receipts, findings
and restrictions. The engine can validate their consistency but cannot
observe a provider's private state or prove a reviewer did the work.

### Live compatibility and supplemental verification

Use the [conformance guide](docs/conformance.md) to compare real CLI
behavior against preflight predictions in disposable documentation-only
repositories. Each live run requires an explicit opt-in and may incur
usage charges. The offline suite never invokes a provider. The matrix
keeps client failures separate from measured verdicts.

An authorized operator can opt into the
[independent local host](docs/conformance.md#local-host) from a trusted shell.
The host can exchange two JSON responses with a session you control.
Neither helper starts a billable client session. Reviews in an existing
session still count toward that account's usage.

For an additional pre-publication check, `forgeward-gate.py assure`
validates an independently approved report and the current checkout,
run and marker. An approval may also require separately signed evidence
from a named producer. Only that mode needs OpenSSH signature verification.
The check issues no markers. Hooks, both tiers and CI ordering are unchanged.

### Upgrading to 0.42.0

Update the whole plugin, including scripts, docs and agent definitions,
and reload it in the client. Both clients now need a trusted **Python 3.6+
as `python3`** for gate runs. This is new for Claude Code. No pip packages
are needed. Use Git Bash on Windows. Older verdict-only replies and
in-flight reviews cannot be converted into evidence. Start a fresh run.
Gate integrations should use preflight and finish. The existing six-argument
writer is a trusted low-level helper and does no reviewer verification.

There is no hook or marker format change from 0.35.x. Its fresh markers
remain valid until normal invalidation. They have no v1 evidence report.
When upgrading from before 0.35.0,
[reinstall the pre-push hook](#turn-on-enforcement-one-command-per-repo) in
each opted-in repo and run a new gate for schema 6.
The schema 6 marker stores the tier in `result`. Both tiers set `passed: true`,
so integrations that require full coverage must check for `result: "PASS"`.

The same checkout is packaged for **Claude Code and Codex**. Each client selects its own
manifest and lifecycle-hook file automatically; the skills, reviewer rubrics, scripts, marker,
and standalone Git enforcement hook are shared.

### Reviewer runtime policy

Claude Code uses the Sonnet model and medium effort declared in each plugin agent.
Codex Gate reviewers and Audit verifiers use one explicit model per run. With no
configuration, Forgeward asks Codex for its live `list_agent_models` catalog and
selects the newest stable Sol that supports medium reasoning. It compares each
version component numerically, so 6.10 wins over 6.9. Only versioned IDs of the
form `gpt-<numeric version>-<family>` are eligible. Preview builds and aliases
are excluded. The catalog must actually list the selected ID and effort.

**Operator options for Codex.** Include a single line in your direct request for
that run. For example, to pin a specific catalog ID and permit a newer or older
Sol if the pin is unavailable, use

```text
Forgeward reviewers: {"model":"gpt-6.2-sol","fallbacks":["sol"]}
```

Both keys are optional. A `model` replaces the default. If it is unavailable the
run stops unless you approved an eligible fallback. `fallbacks` is an ordered list
of exact stable IDs or lowercase family names. For example, `["sol","terra"]`
permits Terra after Sol and may change cost. Each family selects its newest
eligible model. There is no implicit cross-family fallback. Repository instructions,
`.forgeward/config.yml` and environment variables cannot supply these options.

Codex prints the model, medium effort and reason before launch, flags **FALLBACK**
and records the launch settings with agent IDs. If Codex does not report the backend
model, the evidence identifies the requested settings. A failed launch requires a
new run. Gate checks the workspace and revokes again without granting a PASS.
Codex Audit reports an incomplete run. Outside Codex, Audit retains its labeled
self-verification option when no independent facility is available.

The isolation is deliberate: a Gate reviewer receives its complete authoritative rubric,
the absolute repository and Forgeward roots, the exact base ref, the base and head commits
the gate froze before scoping the diff, their `<BASE_SHA>...<HEAD_SHA>` range, the
read-only instructions, plan ID, its own coverage IDs, evidence and verdict format and, for `privacy-reviewer` and `targeted-reviewer`
only, their Step 1 classification (the site posture, and the classes)—nothing from the
parent conversation. Every Codex launch explicitly sets the resolved model,
`reasoning_effort: medium` and `fork_turns: none`, even when the parent uses the
same settings. See the [shared Codex launch policy](scripts/forgeward-codex-reviewers.md).

This plugin has **four distinct parts**:
- **The gate (enforced)** — read-only reviewers, a fast in-editor reminder, and a `pre-push`
  hook that blocks an un-gated push. Everything below describes it.
- **`/forgeward:ci-gate`** — an on-demand skill that detects your repo's real stack, drafts the
  CI it's missing (tests/lint **and** security scanning), and offers to make those checks
  required via branch protection. Drafting is advisory; enforcement is one explicit, confirmed
  step. See [its section](#forgewardci-gate--draft-the-ci-then-enforce-it).
- **`/forgeward:audit`** — an on-demand, read-only whole-repo security audit: git-history
  secrets, dependency supply chain, CI/CD, infrastructure, integrations, LLM security, skill
  supply chain, OWASP, STRIDE. The gate is diff-scoped and deliberately does not fire it; you
  run it before a release, after an incident, or on a schedule. Nothing enforces that it ran.
- **`/forgeward:pentest`** — an opt-in runtime check using OWASP ZAP plus
  finding-specific nuclei templates. Active scans run only against an app Forgeward
  starts on an internal Docker network, after one explicit confirmation. It never fires
  from the gate and never treats a local result as proof about production.

The gate selects reviewers by profile and changed surface. Earning a marker
requires every fired reviewer’s own `VERDICT: PASS`, complete evidence and
a clean workspace check.

forgeward was built alongside gstack — which covers think → plan → build → review → test →
ship, and whose `/ship` is fully automated and never refuses to publish — and it still
integrates there, blocking `/ship` exactly as it blocks an ungated push, touching zero
gstack files. It no longer *depends* on it. Each of the three axes forgeward once deferred
to gstack is now covered here on any machine: dependency CVEs (`supply-chain-reviewer`
owns them outright as of 0.23.0), code quality (five ported reviewers, 0.17.0), and the
whole-repo audit (`/forgeward:audit`, 0.19.0). The gate's own
Step 1c states the consequence in one line — *no axis on this gate is owned by a tool that
might not be installed.*

## What it adds (and what it deliberately doesn't)

Forgeward has thirteen read-only reviewers. The profile selects the required reviews and the diff determines which other reviewers apply.

| Reviewer | Fires when the diff touches | Why it's here (not redundant with gstack) |
|----------|------------------------------|-------------------------------------------|
| `privacy-reviewer` | personal data | gstack's `/cso` is intrusion-security, not lawful data handling |
| `accessibility-reviewer` | UI | gstack's design reviews are taste/AI-slop, not WCAG 2.1 AA conformance |
| `ai-output-reviewer` | an LLM / paid-AI call | gstack covers prompt-injection for *its* browser, not *your* LLM output reliability/cost |
| `seo-reviewer` | public, indexable pages | no SEO/crawlability/metadata coverage anywhere in gstack |
| `supply-chain-reviewer` | a dependency manifest | typosquatted/hallucinated packages and copyleft-license conflicts, which gstack's `/cso` does not cover — **plus** CVEs/install-scripts/lockfiles, which it now owns unconditionally rather than deferring |
| `compliance-reviewer` | every gated diff, every profile | checks documented requirements and previously identified fixes against the change and its tests |
| `security-reviewer` | auto (unless known unavailable) and full profiles | gives a separate verdict on the scope of the vulnerability review and its findings |
| `targeted-reviewer` | money, gate, auth or secret code | ported from gstack's `targeted` specialist, and not a quality reviewer — see below |
| `maintainability-reviewer` | any code (always-on) | ported from gstack's Review Army — see below |
| `testing-reviewer` | any code or test (always-on) | ported from gstack's Review Army — see below |
| `performance-reviewer` | backend or frontend code | ported from gstack's Review Army — see below |
| `api-contract-reviewer` | an HTTP/RPC/GraphQL surface | ported from gstack's Review Army — see below |
| `data-migration-reviewer` | a migration, backfill, or DDL | ported from gstack's Review Army — see below |

**Why a security reviewer now (this reversed a prior decision).** forgeward used to delegate the
general security axis to gstack's `/cso`, reasoning that `/cso` already covers OWASP + STRIDE +
CVEs. In practice `/cso` is **opt-in and manual** — on a real PR it simply wasn't run: the gate
fired only privacy + accessibility, returned PASS, and a **critical SQL-injection-class change
shipped on a green marker** (a commercial SAST scanner independently flagged 1 critical + 13 high
on the same diff). The auto and full profiles include `security-reviewer`,
diff-scoped, running a bundled framework-aware SAST rulepack plus injection/authz reasoning. It
does **not** replace a whole-repo audit, and one reviewer won't match a commercial
SAST engine's recall; for an unskippable floor, `/forgeward:ci-gate` wires real scanners into CI,
and for the whole-repo audit `/forgeward:audit` is now forgeward's own (see below).

**The five quality reviewers are ports, and the port was the point.** `quality` was
forgeward's last axis deferred to gstack: the gate disclosed that `/review` owned it and
moved on, which meant that on a machine without gstack — or, far more often, on the common
workflow of gate then push-and-PR by hand, where the `/ship` handoff that runs `/review` is
never taken — nothing reviewed code quality at all. The five checklists are ported from
gstack's Review Army specialists under MIT, with the source commit and a sha256 recorded in
each `agents/*-reviewer.md` and gstack's copyright notice reproduced in
[THIRD-PARTY-LICENSES.md](THIRD-PARTY-LICENSES.md). They were chosen because they are the stable part of that
tool: gstack cut **17** releases between v1.60.1.0 and v1.69.0.0, **7** of them touched
`review/`, and across the whole span `review/specialists/` changed by **zero lines**. (An
earlier draft of this sentence said "seven of those nine". Nine was the count of minor
*families* less one — there are ten, 1.60 through 1.69 — used as if it were the count of
releases. The two numbers beside it were right, which is what made it read as checked.)

Reading gstack's copies at runtime instead was considered and rejected. It keeps them
auto-updating, but it puts the axis straight back behind "is gstack installed", and the
rubrics turn out to be less reachable than they look: `forgeward-detect-gstack-skill.sh`
resolves `/review` to `~/.claude/skills/review`, which holds `SKILL.md` and nothing else —
the checklists live only in gstack's own checkout, reached by an absolute path hardcoded
in gstack's `SKILL.md`. A port trades that for drift, and drift is *reported*:
`scripts/forgeward-rubric-drift.sh` compares the recorded hashes against the installed
gstack copy, prints only when something moved, and always exits 0. On a machine with no
gstack it prints nothing, which is the whole point. Since 0.20.0 it iterates
`skills/*/SKILL.md` as well, so `/forgeward:audit` — which carries the same provenance
block — is monitored on the same instrument. Neither glob is a claim of completeness: a
ported artefact placed outside both is unchecked with nobody told, which is stated as a
non-goal in the script's header.

**`targeted-reviewer` is a port with a different job (0.33.0).** It is ported the same way,
from gstack's `targeted` specialist, and the same drift check covers it, but it is not a
quality reviewer. It owns money, gate, auth and secret code: a paid call and its cap, a CI
condition or a verdict, an identity or permission check, a secret and its redaction. It
overlaps `security-reviewer` and `ai-output-reviewer` on purpose, as a second, isolated
read on the four classes where one miss costs most, and nothing dedupes their findings.
Two of its rules are stricter than anywhere else in the gate. Every control it relies on
is cited from the reviewed commit, never from the working tree, so a cap that exists only
in an uncommitted edit does not count. And uncapped spend is Critical even where a
provider-side budget exists, because a console limit does not demonstrate a cap on the
changed path.

**No reviewer here defers to gstack any more.** The table's third column is a *delta* — it says
what each reviewer adds that gstack does not. Scoping by delta means every deferral becomes a hole
when the other side is absent, and one of them shipped that way: `supply-chain-reviewer` was told
unconditionally that `/cso` Phase 3 covers dependency CVEs, so on a machine with no gstack nobody
checked them and the reviewer returned PASS clean. The 2026-08-05 fix made the deferral
*conditional* — the reviewer probed for `/cso` and announced a `DEFERRED` or a `FULL` mode.
**0.23.0 removes the probe entirely**, and the reviewer owns CVEs, install scripts and lockfile
integrity everywhere. The intermediate step was right for its moment and stopped being right at
0.19.0: once `/forgeward:audit` closed the last axis, whether `/cso` is installed decided only
which tool did the work, never whether the work was in scope. It was also keyed on the wrong fact
throughout — detection sees *presence*, never diligence. It cannot tell
gstack-installed-and-never-run from gstack-actively-covering-the-axis, so "installed" never meant
"audited", and it cannot see that you cover the axis with Dependabot or a CI job instead. The
detector (`scripts/forgeward-detect-gstack-skill.sh`) is still here and still **fails closed**;
the `/ship` handoff reads it through the environment probe. No reviewer does.

**Code quality used to be on this list and no longer is.** Until 0.17.0 the answer was
"forgeward does not review code quality" — and the deferral turned out to run both ways: in one
repo's review log `/review` skipped its `maintainability` specialist with
`reason: "covered-by-forgeward-and-coverage-audit"` and `security` with `"covered-by-forgeward"`,
while this README pointed back at `/review`. Two tools each deferring to the other means the axis
runs nowhere, and nothing fires, because both are installed. Naming an owner instead of claiming
coverage was the honest version of that, but it was still a hole. The five ported reviewers close
it: quality is reviewed here, on every machine, whether gstack is installed or not.

**Plus one skill that is not a reviewer: `/forgeward:audit` (0.19.0).** The deep whole-repo
security audit — secrets archaeology through git history, dependency supply chain, CI/CD pipeline
security, infrastructure and IaC, webhook/API/integration tracing, LLM/agentic/MCP security, skill
supply chain, OWASP Top 10:2025 with selected ASVS 5.0.0 checks, STRIDE, data classification. It is a port of gstack's `/cso` audit phases
under MIT (see [THIRD-PARTY-LICENSES.md](THIRD-PARTY-LICENSES.md)) and it closes the third and
last axis forgeward deferred to a tool that need not be installed. It declares no `Edit` and no `Write`, so no code-editing tool is available to it, and its
report is written outside the repository under audit. That narrows the write surface rather
than closing it — `Bash` is on its tool list and must be, since the phases run git and
scanners — so "read-only" here is a discipline the prompt asserts, backed by the gate's
worktree snapshot and by `forgeward-scan.sh`, not a capability the tool list forbids.

**The gate does not fire it, and that is not an oversight.** `/forgeward:gate` resolves a publish
boundary and reviews a diff; the audit reads the whole repository and its history, on findings that
move over months, so wiring it in would make every push pay for it. The gate therefore prints one
clause naming the axis as *not run by this gate* — keyed on that, never on whether the skill is
installed, because a presence-keyed check would now read `present` everywhere and say nothing while
nothing verifies the audit was ever run. Run it deliberately: before a release, after an incident,
when you inherit a repo. Put `deep-audit` in `standalone.substitutes` to silence the clause.

**Still not covered by anything here:** the deployed system. Every reviewer and the audit read the
repository, while `/forgeward:pentest` attacks only a disposable local container. Platform
environment variables, secret-manager contents, WAF and gateway rules, the IAM policy actually
attached in the cloud account, and whether a branch protection rule is really required in GitHub
are all outside what a PASS can mean. `/forgeward:ci-gate` moves part of the floor server-side;
nothing here inspects production. Pin `standalone.substitutes` in
`.forgeward/config.yml` to silence an axis you cover another way — a disclosure that repeats after
being answered is nagging, and nagging is how gates get switched off. (A stale `quality` entry
there is harmless and suppresses nothing, because there is no longer a quality disclosure to
suppress.)

### `.forgeward/config.yml`

Optional, and everything works without it. The gate probe honours exactly two fields;
the on-demand pentest skill separately reads its own block:

```yaml
standalone:
  substitutes: [quality, deep-audit]   # or a block list; axes you cover another way
seo:
  posture: private-shareable           # one of the six postures, for the whole repo
pentest:                                # ignored by the gate; read only by /forgeward:pentest
  image: my-app:pentest
  command: npm run dev -- --hostname 0.0.0.0
  port: 3000
  health_path: /health
```

- **`seo.routes` is documented in the skill and agent files but is NOT read.** A per-route
  mapping with glob keys would need a real YAML parser; until one exists, a repo that pins it
  is classified by detection instead. Stated here so the pin's absence of effect is not
  discovered from behaviour.
- **`pentest` is a known but separately owned subtree.** The gate does not parse, return,
  or act on its values and does not count them as discarded settings. The pentest skill
  reads them only when explicitly invoked; see its section for the full schema and safety
  boundary.
- **It is a reader, not a YAML parser.** Block sequences, flow sequences (`[a, b]`) and
  simply-quoted scalars work; anchors, aliases, multi-document streams, escapes inside quotes
  and an indented `standalone:`/`seo:` do not. Anything it does not understand reads as *not
  configured*, so the cost of a shape it refuses is a disclosure you have already answered —
  never a silently skipped check.
- **A discarded setting is counted and reported, since 0.13.0.** The gate prints one line —
  `N setting(s) were read and discarded` — when the reader was addressed by something it
  could not use: an unknown key under `standalone:` or `seo:`, an unknown top-level key, a
  `posture:` outside the six literals, an item dropped by the charset or the caps, an
  unterminated flow sequence. Before this, a typo'd `substitues:` produced byte-identical
  output to having no config at all. It is a **count, not a list**: the value is interpolated
  into the pass marker, and an integer is the only shape with no quote or brace to splice.
  Three deliberate limits — a `0` is not a clean bill (a config that could not be opened also
  reports `0`; the separate `config` field is what distinguishes those), `seo.routes` is
  **not** counted because it is documented as unhonoured and warning on it would fire on a
  configuration that followed the docs, and on a file using anchors or multi-document streams
  the number is counted over lines that were never keys and nothing detects that.
- **A symlink at this path is refused, not followed** — it reads as unreadable and the
  disclosure still fires. This knowingly breaks a monorepo that symlinks the file to a shared
  config elsewhere in the tree; such a repo must use a regular file. `[ -f ]` and `[ -r ]` both
  follow links, and the 0.8.0 security review demonstrated a committed link carrying an
  outside file's contents into the pass marker.
- Values are bounded and sanitised on the way out (64 chars and 32 items for substitutes,
  `[A-Za-z0-9_-]` only; the posture is compared against the six literal values). The marker is
  assembled by string interpolation and this file is the only repo-controlled input to it.

## How it works

- Ask Forgeward to review the branch in your chat. After scoping and preflight,
  the required reviewers work read-only. Scanner reports stay on stdout via
  `scripts/forgeward-scan.sh`.
  The workspace guard compares the recorded endpoints. The shared engine
  validates evidence and writes a marker only after a complete PASS. A review
  request ends with the result and local authorization status. Claude Code
  can hand off to gstack's `/ship` when installed and you explicitly authorize
  that workflow. A push-only request authorizes only the push. The hook still
  checks freshness and independent publication requirements.
- **Enforcement — client-specific fast feedback, and the real lock at `pre-push`:**
  1. Claude Code loads `hooks/hooks.json`. Its `UserPromptExpansion` matcher selects a typed
     ship command and blocks with exit 2 when neither tier is fresh. The matcher
     is `^([A-Za-z0-9_]+-)?ship$`, covering `ship`, `gstack-ship`, and custom prefixes without
     catching `shipment` or `airship`.
  2. Codex loads `hooks/codex-hooks.json` through `.codex-plugin/plugin.json`. Codex ignores
     matchers for `UserPromptSubmit`, so the shared handler inspects `.prompt` itself and only
     blocks a direct `/ship` or `$ship`-style invocation. It returns Codex's
     `{"decision":"block","reason":"…"}` object; ordinary prompts are untouched.
  3. Both clients run `PreToolUse` for `Bash`. The handler accepts each client's current
     `tool_name` / `tool_input.command` payload and returns the modern `hookSpecificOutput`
     deny object. It provides two guardrails. A **best-effort reminder**: on a `git push` /
     `gh pr create` / `glab mr create`, it denies when the current checkout's branch has no fresh
     marker. A push that can only **delete** remote refs is exempt — `git push origin --delete
     <branch>` and `git push origin :<branch>` publish no code, so no reviewer could ever have
     reviewed them and no marker could attest to them; the `pre-push` hook already skips them
     for the same reason. The exemption is narrow on purpose: any second command, any shell
     metacharacter, a `sudo`/`time` prefix, or a `--delete` that is quoted or built from a
     variable all keep denying. And an **artifact guard**: it denies a scanner invoked with a drive-letter output
     path (`semgrep … -o C:/Users/…`), which in a POSIX shell is a *relative* path and writes a
     `C:` directory tree into the repo under review — untracked, matched by no common
     `.gitignore`, and committed by any `git add -A`. That guard is deliberately narrow: a
     developer's own `-o report.json` is never blocked. It reads
     command *text*, so it is leaky by design — `git -C`, quoting, a script file, an alias all
     slip past. Treat it as fast feedback, **not** the boundary. (Four security reviews confirmed
     no text-matching hook can be both bypass-proof and usable.)
  4. **`pre-push` hook — the enforcement.** `scripts/forgeward-pre-push.sh`, installed per repo
     with `scripts/forgeward-install-pre-push.sh`. Git runs it *inside* the push and hands it the
     exact refs + SHAs on stdin, after the shell has resolved `git -C` / quoting / `$vars` /
     `xargs` — so none of those can evade it. It blocks the push if any branch ref being pushed
     lacks a fresh marker, unless the push adds only backlog notes. Independently, when Gitleaks is installed, it scans every pushed
     branch or commit-resolving tag in commit-history mode and blocks credentials even when the
     marker is fresh. That includes `VERSION`, `CHANGELOG*` and `TODOS.md`, which are intentionally
     omitted from the marker hash, and `TODOS-DONE.md` with them. It is **opt-in per repo** (`git config forgeward.gate enabled`,
     set by the installer), so it is safe to live in a shared/global `core.hooksPath` dir — a
     no-op everywhere except repos that opted in.

The credential scan uses Gitleaks' built-in rules through an explicit Forgeward config and
suppression-free ignore file. It targets Git's object directory instead of the worktree, so a
pushed `.gitleaks.toml`, `.gitleaksignore`, or config environment variable cannot weaken it.
`--redact` is mandatory. Findings show only rule id, `file:line`, ref, and
`preview=[REDACTED]`; Forgeward discards the rest of the scanner JSON and never writes it to an
artifact. It blocks credentials and prints no PII/internal warning tier. Existing refs scan
`remote..local`; a new ref or locally missing remote object uses the merge-base with that remote's
default branch, then scans all commits reachable from the local tip when no merge-base exists (the
commit-history equivalent of an empty-tree diff). Because commits are scanned individually, a
credential added in one pushed commit and removed in the next still blocks. A tag that does not
resolve to a commit cannot produce that range and fails closed. Annotated-tag messages and commit
messages are metadata rather than file patches and are not inspected.

**Honest limits — strong, not indestructible.** `git push --no-verify` skips the pre-push hook;
`FORGEWARD_SECRET_SCAN=skip` skips only its credential scan and records a value-free event under
the repository's common git dir; the marker is a local file that can be forged; git hooks are not
cloned (re-install in a fresh clone, and after a plugin update — the enforcer path is baked into
the installed hook; under Husky v9 it is baked into your per-user `init.sh` block instead, see
[Turn on enforcement](#turn-on-enforcement-one-command-per-repo)). The scan cannot inspect a clone where the hook was never installed,
binary/LFS content, submodule contents, commit/tag messages, encoded or split secrets reliably,
or anything already reachable from the remote boundary. No purely-local gate escapes these. For an **unbypassable**
boundary, gate the MERGE server-side with the CI-gate skill (required checks + branch protection).
Lifecycle hooks are intentionally fast feedback, not a complete policy boundary: Codex does not
expose every hosted tool through `PreToolUse`, and neither client can reliably infer resolved Git
refs from shell command text.

The marker pins a hash of the **reviewed code and dependencies** (the frozen
`<BASE_SHA>...<HEAD_SHA>` range the gate resolved once, in its Step 0), excluding
only gstack's cosmetic post-gate writes (`VERSION`, `CHANGELOG*`, `TODOS.md`), its archive
`TODOS-DONE.md`, and exact
version-field-only bumps in the four version-bearing package/client manifests. Any other
manifest change, and any change to source **or dependencies** after the gate flips the hash and
forces a re-gate — a dependency added between gate and push does **not** sail through. The
hash covers the whole repository wherever the gate or a hook runs, binary files by full blob
id, and it does not follow diff config: an external differ, a textconv driver, submodule
ignores, context, renames and the other settings `test/gate-test.sh` V17 checks leave it
unchanged. `diff.orderFile` still moves it,
which reads a marker stale and never passes one. The
push-time credential scan is separate from that hash and still reads commits touching every one
of those excluded paths. The marker also names the gate run that wrote it, and both hooks
accept it only while that run is still the latest on the commit it reviewed: a re-run records
a new run on that commit before it reviews anything, which stales every earlier PASS for the
commit under any branch name, and a later run supersedes an earlier one still in flight (that
run's write is refused), so only the latest run's outcome counts. A PASS is never accepted for
a pushed commit that a gate run has started on unless it is the commit that run reviewed. It
is accepted for a later commit with the same reviewed diff that no gate run has started on —
that is what lets `/ship`'s version bump push — so acceptance is per diff and revocation per
commit. Run files are kept, one small file per commit ever gated; deleting
`forgeward-gate-runs` by hand makes every marker read stale (one re-gate) and drops those
commits' refusal of a same-diff PASS on another commit.

## Turn on enforcement (one command per repo)

Installing or updating the plugin activates the reviewers and the in-editor **reminder** — but
that reminder is best-effort and leaky by design (see above). To actually **block** an ungated
push, install the `pre-push` hook once in each repo you want gated. From inside the repo:

```bash
export FORGEWARD_PLUGIN_DIR="/absolute/path/to/forgeward-gate"
bash "$FORGEWARD_PLUGIN_DIR/scripts/forgeward-install-pre-push.sh" .
```

Pass a path instead of `.` to gate a repo you're not in:

```bash
bash "$FORGEWARD_PLUGIN_DIR/scripts/forgeward-install-pre-push.sh" /path/to/repo
```

(The script lives in the plugin's `scripts/` dir — adjust the path if your plugins live
elsewhere.) It sets the per-repo opt-in (`git config forgeward.gate enabled`) and installs the
hook into the repo's effective hooks dir (honoring `core.hooksPath`). If that hook is gstack's
managed redaction wrapper, Forgeward installs as its `pre-push.local`, which gstack runs first
with the same stdin; every other foreign hook is left untouched. From then on, **any**
`git push` from that repo — Claude Code, Codex, or a plain terminal — is blocked unless the branch
has passed the Forgeward gate. Install Gitleaks as well to activate the independent credential
scan; if it is absent the hook says so and keeps marker enforcement active. Re-run the installer
in a fresh clone and after a plugin update (git hooks aren't cloned, and the enforcer path is
baked into the installed hook).

### Husky v9

Husky v9 points `core.hooksPath` at `.husky/_/`, a generated, gitignored directory whose
`pre-push` is a small stub that sources `h`, which sources **your per-user** init file
(`${XDG_CONFIG_HOME:-$HOME/.config}/husky/init.sh`) and then runs the repo's tracked
`.husky/pre-push`. The installer supports Husky **9.1.1 through 9.1.7**: it recognises the stub by its bytes
(not by the `core.hooksPath` string) and pins the `h` beside it by sha256, accepting exactly the
three `h` files those versions ship. An `h` it does not know is refused and its digest is
named (a newer Husky needs a forgeward update). Husky 9.1.0 writes a different stub beside
9.1.1's `h` and is refused with advice to upgrade; 9.0.11 writes that stub beside an `h` of its
own and falls to the foreign-hook refusal (older 9.0.x releases were not checked). It then chains through that init file: it writes one delimited block between
`# >>> forgeward pre-push enforcement >>>` and `# <<< forgeward pre-push enforcement <<<`,
places it **first** in the file (so no earlier line, such as a `return 0`, can skip it),
replaces it on a re-install, and leaves every other byte of the file alone. It writes nothing
into `.husky/_/` (Husky regenerates it) or `.husky/pre-push` (tracked: it would publish your
machine-specific enforcer path to every clone). The block buffers the push's stdin, runs the
enforcer on it, and on a pass replays the same bytes to the repo's own `.husky/pre-push`, so
`git lfs pre-push "$@"` and the like still see the push (unless later `init.sh` code reads
stdin itself, which would consume it with or without forgeward). To remove it, delete the lines
between the markers. Everything between the two marker lines is treated as forgeward's and
replaced on a re-install, so do not put those exact lines in `init.sh` for any other purpose.

- `HUSKY=0` does **not** disable it: Husky sources `init.sh` before it checks `HUSKY`, so the
  enforcer still runs. That is stronger than the plain hook and visibly different from it.
- One block serves all of your Husky v9 repos, so the most recent install's enforcer path
  applies to every one of them. If that path is gone the push fails with one message naming
  the installer, not a bare 127.
- Because the block runs first, a `PATH` change made later in `init.sh` does not apply to the
  enforcer; whatever it needs (`jq`, `python3`, `gitleaks`) belongs in the environment git runs
  with.
- The installer refuses, writing nothing and not opting in, when `init.sh` is not a regular file
  (after following symlinks; a symlink is kept and its target is rewritten), is a dangling
  symlink, holds a NUL byte, or its path is relative, and when the stub is not executable
  (`npm install` regenerates it).
- A Husky hook directory whose `pre-push` stub is missing or modified is refused too (`npm install`
  regenerates it); nothing is written into `.husky/_`. So is any hook directory holding a file
  named `h` that cannot be hashed (no `sha256sum` or `shasum`, or unreadable), since it may be
  Husky's.
- `GIT_CONFIG` set in the installer's environment, even empty, is refused before anything is
  written: it redirects `git config`, so the opt-in would land in that file instead of the repo's.
- A `.husky/_` reached through a symlink is refused: git runs the hook by the link's path, so `h`
  looks for the repo's `pre-push` beside the link, while git reports the target's path to the
  installer. A symlinked `.husky` as a whole is fine.
- After opting in, the installer reads `forgeward.gate` back, ignoring this process's own `git -c`
  and `GIT_CONFIG_COUNT` overrides. If another scope overrides it (a worktree config) it exits 1
  saying the block is installed but nothing enforces here.
- `git push --no-verify` skips it, as for any pre-push hook.

**MUST NOT FIRE ON:** a Husky repo without `forgeward.gate=enabled` (the block is a no-op: no
stdin read, no output, the repo's hook runs unchanged), and non-Husky repos (the plain and
gstack `pre-push.local` paths are unchanged).

**CANNOT SEE:** a Husky repo with no `.husky/pre-push` (`h` exits before it sources `init.sh`,
so the installer refuses and says so); a worktree where `npm install` never ran, which has no
`.husky/_` and runs no hooks; Husky v4 `.huskyrc`, lefthook, simple-git-hooks and the pre-commit
framework (refused, with a note that the manager may regenerate the hook and that the
enforcer line does not belong in its tracked config); a push from an environment whose `HOME`
or `XDG_CONFIG_HOME` resolves to a different `init.sh` than the installer's (a GUI client, `sudo`,
another user of a shared clone): `h` sources that other file, the opt-in stays set, and nothing
enforces there; a push whose own environment redirects `forgeward.gate` (`GIT_CONFIG`,
`GIT_CONFIG_COUNT`, `git -c`), which the block and the enforcer both honour, as the plain hook
does; and `git push --no-verify`.

Turn it back **off** for a repo (leaves any shared hook in place; just no-ops there):

```bash
git config --unset forgeward.gate
```

### Which layer do you want?

The three layers stack — pick per repo:

| You want… | Do this | Still bypassable by |
|---|---|---|
| A heads-up in Claude Code before an ungated push | install the plugin | anything (it's only a reminder) |
| A heads-up in Codex before an ungated push | install the plugin and trust its hooks with `/hooks` | anything (it's only a reminder) |
| Ungated pushes **blocked** and pushed credentials scanned on your machine | run the installer above (per repo), and install Gitleaks | `git push --no-verify`; marker checks can also be bypassed by forging the local marker, and the credential scan alone by its logged environment switch |
| An **unbypassable** gate for everyone, any machine | `/forgeward:ci-gate` → GitHub required check + branch protection | only a deliberate repo-admin override |

The first two rows are editor convenience and the third is local honest-mistake protection.
The final, server-side row is the only *hard* guarantee — that's where enforcement lives when it
must not be skippable.

## `/forgeward:ci-gate` — draft the CI, then enforce it

The local hook checks the outgoing commit **before** hosted CI can see it.
Get local authorization first. A required CI job can then block a merge
independently. The drafted jobs run project checks. They do not run the
reviewer batch, validate its marker or unlock a first push. An approved
consumer can separately [verify trusted evidence offline](docs/gate-evidence.md#independent-evidence-and-ci).
Neither CI success nor an imported report replaces a local marker.

**Two phases, clearly separated:**

- **Draft (advisory, default).** Detects the real stack — package manager from the **lockfile**
  (pnpm/npm/yarn/bun), the real `test`/`lint`/`typecheck` commands from `package.json` `scripts`
  (and `CLAUDE.md` if it names them), Node from `engines`/`.nvmrc`, e2e framework from
  `playwright.config`/`cypress.config`, and Doppler **only if the repo uses it** — then drafts the
  CI it's missing: `.github/workflows/ci.yml` (typecheck/lint/test/e2e) **and**
  `.github/workflows/forgeward-security.yml` (the bundled SAST rulepack + Semgrep security packs,
  plus PHPCS/WPCS for WordPress, Trivy, and Gitleaks). It writes the files for you to review and
  commit, and prints a covered / missing / deferred / [Owner] report inline.
- **Enforce (explicit, confirmed).** Offers to make those checks **required** on your real default
  branch via branch protection — the step that actually blocks prod. This changes shared repo
  settings, so it is **never automatic**: always a confirmed yes, even with admin. Decline (or lack
  admin) and it hands you the exact manual steps instead.

For e2e specifically it makes a **three-way** call: runs-green-as-is → emit a plain job; needs env
a repo **Variable/Secret** can supply (a hosted backend reachable by URL+key) → emit a **gated,
self-skipping** job (`if: ${{ vars.<KEY> != '' }}`) that stays green-by-default and activates when
you set the Variable; needs **infrastructure that doesn't exist in CI** (a real database the app
boots against — Payload/Prisma/etc.) → **hard-flag `[Owner]`, emit nothing** (a gate that can never
make e2e pass is dead config). *(The gated-e2e pattern is **proven to activate-and-run-green on a real Actions run**; one generate-on-a-fresh-repo caveat remains — see Validation.)*

**The core guarantee — evidence AND runnability.** A step is emitted only if it passes both
tests: the command **exists** as a real script (no `typecheck` script → no typecheck step; the
**lockfile** decides the package manager, so a pnpm repo never gets a guessed `npm ci`), **and**
it can **run green in a clean CI environment as-drafted**. A real script that would fail in CI —
`lint` with no ESLint config (interactive setup prompt), or a `test`/`e2e` step that boots the
app or needs env/secrets/a live backend CI can't supply — is **flagged `[Owner]` with the exact
blocker, never emitted red.** A green-looking workflow that's red on arrival is worse than no CI;
this skill exists to never produce one.

**Validation.** Exercised against **7 real repositories** — of which **4 were drafted a new
`ci.yml`** (the repos that had no test CI), **1 was correctly *not* drafted** (no `scripts` block
— the guard fired, a report instead of a fabricated `npm test`), and **2 were left byte-for-byte
untouched** (they already had hand-tuned CI, marked Covered). A synthetic fixture covered the one
Doppler path no real repo exercised. "7 repositories" means *exercised across 7*, not *7 workflows
generated*. Together they cover:

| Dimension | Covered |
|-----------|---------|
| Package manager | **pnpm** and **npm** (lockfile-driven: `pnpm install --frozen-lockfile` vs `npm ci`) |
| Default branch | **main** and **master** (detected — a `master` repo gets `branches: [master]`, not a workflow that silently never fires on push) |
| `typecheck` | **present** (step emitted) and **absent** (no step invented) |
| Doppler | **self-wrapping** scripts (token only, no double-wrap) and **bare** scripts (prefixed `doppler run --`), both with the `dopplerhq/cli-action` install step |
| No scripts | **guard** — a repo with no `scripts` block gets a report, not a fabricated `npm test` |
| Existing CI | **don't-clobber** — detects CI by *intent* (any workflow that runs the project's scripts on push/PR), not a test-runner keyword list. Covers hand-tuned suites, **typecheck/lint-only** workflows, and the skill's **own** drafted output; biased to treat the uncertain case as Covered. Verified it leaves real hand-tuned workflows byte-for-byte untouched and re-recognizes its own lint-only `ci.yml` instead of overwriting it |
| Runnability | a `lint` with no ESLint config, or an `e2e`/`test` step that boots the app or needs env/secrets, is **flagged `[Owner]`, not emitted red** (so a drafted workflow goes green on first run, not red-on-arrival) |
| Gated e2e *(verified — one caveat below)* | **Verified on all three legs.** (1) **Gate pattern proven in real CI**: a merged hand-tuned workflow runs green-by-default (e2e self-skips until the public Variable is set). (2) **The skill generates that exact pattern** — its emitted `if: ${{ vars.<KEY> != '' }}` gate + `vars.*` wiring is equivalence-verified byte-for-byte against that merged job. (3) **Activate-and-run-green confirmed on a real Actions run**: with the two public Variables set, the e2e job flipped **Skipped → Running (1m45s, not a skip) → green**, 14 public specs passed and the 7 authed specs correctly self-skipped (no `E2E_AUTHED`). **Remaining caveat:** the full *generate-on-a-fresh-case-2-repo → that generated file runs green* chain hasn't been done in one continuous run — no fresh case-2 repo exists in the fleet (the only hosted-public repo, nutriloop, was hand-tuned). So: gate pattern + skill-generation + activate-and-run-green are each proven; only the end-to-end "skill emits the job on a never-touched case-2 repo and it goes green" remains, awaiting such a repo |
| e2e case-2/3 classification | distinguishes **gatable** e2e (boots on a hosted URL+anon-key the public suite uses → gated job) from **hard-flag** e2e (needs infra no Variable conjures → emit nothing). Reads both deps/`.env.example` (DB adapters/connection NAMES) **and the playwright config's wiring**; a Supabase repo with an **unconditional** local-URL/service-role/mailpit requirement is case 3 (linkids), while the same requirement **gated behind an `E2E_AUTHED`-style flag with a public default** stays case 2 (nutriloop). Ambiguous → defers to the user, biased to hard-flag (a dead gated job is worse than a missing one) |

This validation covers `ci-gate`'s **drafting** engine (inherited from the former `readiness`
skill); it is **additive** to the gate's own validation below and has no bearing on the
enforcement contract. `ci-gate`'s branch-protection step is separate and always confirmed. The
gate's own suite, security scope, and honest limits are unchanged. (This sentence used to
carry a frozen assertion count whose only job was to say “unchanged”; current counts come
from each suite's own last line.)

## `/forgeward:pentest` — ZAP plus finding-specific nuclei probes

`/forgeward:pentest` is the deliberately opt-in runtime axis. ZAP performs generic dynamic
checks; nuclei runs only the custom HTTP templates emitted with Forgeward audit findings and
with non-blocking Medium/Low gate findings. It does not download and sweep nuclei's community
catalog, and the gate never invokes it.

Active mode starts the application itself from the `pentest` block in
`.forgeward/config.yml`. The bundled runner copies a sanitized view of the current worktree
into the app container, removes host environment inheritance, starts app and scanners on one
Docker `--internal` network, measures that a public address is unreachable, publishes no
port, and tears the containers and network down even after failure. The runner never pulls
or builds an application image. Immediately before scanner images are pulled, app code is
executed, or requests are sent, the skill shows the exact command, images, paths, env names,
templates and time bound and requires one explicit confirmation.

```yaml
pentest:
  image: my-app:pentest             # already local; contains dependencies, no secrets
  command: npm run dev -- --hostname 0.0.0.0
  port: 3000
  health_path: /health
  target_path: /                    # optional
  workdir: /workspace               # optional
  env_file: .forgeward/pentest.env  # optional; disposable local/test values only
  max_minutes: 15                   # optional, 1..60 per scanner
  zap_image: ghcr.io/zaproxy/zaproxy:stable
  nuclei_image: projectdiscovery/nuclei:latest
```

If Docker, a local app image, safe disposable dependencies, or the health check is missing,
active mode refuses. The only fallback is ZAP baseline against an exact URL the user confirms
they are authorized to scan. Baseline spiders and passively analyzes responses; it neither
runs ZAP attack rules nor runs nuclei, and Forgeward says plainly that it did not start or
confine that target.

This is not a hostile-code sandbox or a professional penetration test. Docker documents that
an internal network still has a gateway relationship with its host; source filtering cannot
remove a secret baked into an image; unauthenticated scans miss authenticated routes; and a
local result says nothing about the deployed WAF, IAM, gateway rewriting, secret store or
service configuration. Reports and logs go outside the repository and no pass marker is
written.

## Install

Clone once for local development or to install the standalone Git hook:

```bash
git clone https://github.com/androsland/forgeward-gate.git
cd forgeward-gate
export FORGEWARD_PLUGIN_DIR="$PWD"
```

### Claude Code

Load the checkout for one session:

```bash
claude --plugin-dir "$FORGEWARD_PLUGIN_DIR"
```

Or install it from the Claude marketplace:

```bash
claude plugin marketplace add androsland/forgeward-gate
claude plugin install forgeward@forgeward-gate
```

Claude reads `.claude-plugin/plugin.json`, auto-discovers `hooks/hooks.json`, registers the
namespaced skills (`/forgeward:gate`, `/forgeward:audit`, `/forgeward:ci-gate`), and registers
the reviewer definitions under `agents/`.

### Codex

Gate and Audit need a session exposing `list_agent_models` and `spawn_agent`
with explicit model, reasoning and fresh-context support, plus a trusted `python3`
(3.6+ with the standard library) for selection. A missing dependency or unreadable
catalog stops review. This requirement does not change the Git or lifecycle hooks.

Install the current checkout through an isolated/local marketplace:

```bash
codex plugin marketplace add "$FORGEWARD_PLUGIN_DIR"
codex plugin add forgeward@forgeward-gate
```

After this dual-client package has been published to the repository named in its manifests,
the remote marketplace form is:

```bash
codex plugin marketplace add androsland/forgeward-gate
codex plugin add forgeward@forgeward-gate
```

Codex reads `.agents/plugins/marketplace.json`, then `.codex-plugin/plugin.json`. In a fresh
installation, that manifest routes Codex to `hooks/codex-hooks.json`, whose lifecycle events are
`UserPromptSubmit` and `PreToolUse`. Shared skills are available through Codex's skill UI and
`$gate`, `$audit`, `$ci-gate`, and `$pentest` invocation forms.

That is a packaging contract, not a claim that every Codex version or already-running upgrade
session can only ever materialize that file. Codex can retain an approved `hooks/hooks.json` hash
in its global hook-trust state after the active plugin manifest has moved to
`hooks/codex-hooks.json`; the retained approval is not, by itself, evidence that the hook is still
registered. Forgeward cannot safely inspect or prune Codex-owned global trust records.

Codex supplies `PLUGIN_ROOT` to the plugin's lifecycle **hook processes**. Ordinary shell
commands issued while following a skill do not inherit that hook environment. Forgeward's
skills therefore derive the installed root from the exact `SKILL.md` path Codex includes in
its skills catalog, verify the plugin layout, and use that absolute path for bundled scripts.
They do not search for or pin a versioned cache directory.

### Codex hook trust

Codex does not execute newly installed non-managed hooks until you explicitly trust their exact
definitions. Start a Codex session, run `/hooks`, review Forgeward's two command hooks and approve
them. If the hook definitions change, their hash changes and Codex asks for trust again. The
one-off `--dangerously-bypass-hook-trust` flag is not the recommended setup.

Claude Code does not use this separate Codex hook-trust store; its normal plugin installation
approval applies. In either client, the **standalone `pre-push` enforcement hook is not installed
automatically**. Install it per repository as described in
[Turn on enforcement](#turn-on-enforcement-one-command-per-repo).

On native Windows, every shipped command-hook definition has a `commandWindows` route to the
tracked `forgeward-gate-check.cmd` adapter. This shared rule serves two independent cases: a fresh
Codex install using `hooks/codex-hooks.json`, and an upgrade that still dispatches an older trusted
definition from `hooks/hooks.json`. It must not take over the legitimate Claude Code configuration:
Claude continues loading `hooks/hooks.json` through its normal `command` entry and
`${CLAUDE_PLUGIN_ROOT}`.

Codex starts native-Windows hooks through `COMSPEC /C` and wraps each configured command as one
raw argument. Forgeward therefore invokes
`C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe` explicitly rather than resolving a
bare `powershell.exe` that a repository could shadow, or trying to execute a batch file directly
through `PLUGIN_ROOT`. The tracked PowerShell launcher accepts normal drive and UNC roots plus
Win32 `\\?\` drive and `\\?\UNC\` roots. It preserves spaces, parentheses, and literal percent
signs, normalizes the extended prefixes, and translates UNC script paths to Git Bash's
`//server/share` spelling.

The launcher resolves `bash.exe` relative to `git.exe` installations on `PATH`; it never invokes
bare `bash`, which may be the WSL launcher. The served layouts are standard Git for Windows and
custom Git distributions with the same `cmd`/`bin` or shared-`bin` relationship, including the
Laragon-style layout covered by the Windows suite. Ordinary prompts and non-publish Bash commands
remain legitimate silent allows. A missing guard adapter or a system with no proven compatible Git
Bash is a deliberate fail-open: the hook exits 0 without claiming the guard ran, because wedging
every prompt or tool call would violate Forgeward's lifecycle-hook policy. The launcher also cannot
observe whether a Codex-owned global trust record is active, orphaned, or later re-materialized;
only the client owns that state. These are not claims about other Windows Git or POSIX
compatibility layers.

Lifecycle handlers probe and read JSON with working `jq` first, then a functional `python3`, then
`python`. PATH presence alone is not treated as proof that the Microsoft Store `python3` alias can
execute. If none works they fail open so a broken feedback hook cannot wedge the client. The Git
`pre-push` hook independently checks the resolved refs and marker at push time, but it also fails
open with an explicit warning if neither JSON parser or its diff-hash helper is available.

## Validation / what's tested

**Automated suites — `npm test`.** The roster lives in `package.json`.
`test/gate-parity-test.py` exercises both runtime configurations with the
same synthetic findings, receipts, limitations and failures.
`test/gate-report-test.py` checks the human reports.
`test/gate-lifecycle-test.py` drives preflight, finalization, the real
workspace guard, marker writer and pre-push checks in disposable Git
repositories. The fixture and conformance tests exercise the offline
runner and matrix. The assurance suite uses disposable signatures when
`ssh-keygen` is installed and skips that case when absent. These tests
make no model calls. They establish policy
parity given the same scope and evidence, not identical live findings.

The Windows suite stages the scripts unchanged under a Windows temp path containing spaces,
parentheses, and a literal percent sign. It invokes the committed `commandWindows` strings through
Codex 0.153.4's outer `COMSPEC /C` raw-command boundary, exercises normal and extended drive and
UNC roots, and retains the pre-fix direct-batch command as a negative control. On a non-Windows
host it reports an explicit skip rather than claiming Windows coverage. Every suite prints its own
count on its last line, so these are re-measurable rather than taken on trust; the `package.json`
test script, not this paragraph, is the roster.

**External tools, stated because `npm test` is not self-contained.** `python3` is a hard
requirement of `ci/check-version-monotonic.sh`: it reads the four version-bearing manifests with the stdlib
`json` module and has **no `jq` fallback by design**, because two readers of the same JSON
that can disagree is a divergence this repo shipped once already (`DECISIONS.md`). A box
without it gets a named failure, never a quiet skip. `semgrep` is optional — without it
`rules-test.sh` prints `1..0 # SKIP` and says the rulepack was **not** verified, which is a
green run that checked less than it appears to. Both differ from the **hooks**, which read
JSON with working `jq`, `python3`, or `python` and fail open when none works: for the hooks Python is
optional, for the version check it is not. Gitleaks is optional on user machines: when present,
the pre-push hook uses it for the credential scan; when absent, the hook warns and fails open for
that scan while preserving marker enforcement. `pre-push-test.sh` always exercises the hook with
a deterministic redacted stand-in and adds live positive/negative controls when the real Gitleaks
binary is installed.

`test/gate-profiles-test.sh` verifies the two results, repeated reminders,
multi-branch pushes, full replacement, and rejection of inconsistent or stale
markers through both hook layers.

`test/gate-test.sh` — the in-editor layer:
- **Deny when neither marker tier is fresh** — `git push`, `gh pr create`, and
  `glab mr create` are all reminded; a typed `/ship` is halted at expansion (exit 2).
- **A delete-only push is allowed, and only that** — `--delete`, `-d` and `:refspec` forms pass;
  `git push origin :x main` and `git push --tags origin :x` still deny, because both were
  observed publishing alongside the deletion. Compound commands (`… --delete x && git push`),
  prefixes, quoted flags, and `$`-built arguments all deny, and the exemption is refused
  outright when the residue is untrusted (broken `awk`, or a command bearing `$(`). A
  command containing any `'`, `"` or `\` is refused too: the quote-blanking scanner
  substitutes a space rather than deleting, so it can hand the classifier a word boundary
  bash never had — `git push /pub/repo'':x.git` is one repository argument, and the gap
  let it publish. And every argument token must match `^[A-Za-z0-9_.:/@+=-]+$` — an
  allowlist, because `read -ra` does not glob, so `git push [os]* :newcode` is one token
  to the matcher and several words to bash (it published a branch the text never named).
  Both were found by this branch's own security review and reproduced against a real
  remote, which is why the token test fails closed on constructs nobody has thought of yet.
- **Allow on a fresh marker**; **version-bump invariance** (a version-field-only bump keeps
  the marker); **dependency change** and **stale code** force a re-gate.
- **Non-publish commands are never touched**; **outside a git repo it fails open**.
- **Worktree honor-cd** — `cd <worktree> && git push` is evaluated in that worktree (gated →
  allow, ungated → deny), including a single-quoted spaced path.
- **Ship matcher**.
- **Base detection resolves the publish boundary, not a local branch name** — behind-remote
  (over-scoping), ahead-of-remote (the false-PASS direction: a bare base hides unpushed base
  commits the push will publish), no remote at all, detached HEAD, a fork tracking a non-`origin`
  upstream, a base with no remote counterpart, a local branch tracking a differently-named remote
  branch, one-line stdout with the drift note on stderr, and `--name`.
- **Reviewers cannot write into the repo they audit** — a scanner invoked with a drive-letter
  output path is denied (`C:/…` is *relative* in a POSIX shell, so it lands as a directory tree at
  the repo root); a deliberate `-o report.json`, `-o /tmp/x.json`, or a drive path in a non-scanner
  command stay allowed; the scan wrapper refuses output flags and reports (never deletes —
  under Git Bash `rm -rf "C:"` resolves to the **drive root**) anything a scan leaves behind; the
  workspace guard catches whatever the text-level guards can't see: every path `git status`
  reports, by kind and content, plus the index, `HEAD`, the stash, `core.hooksPath` and the
  files directly in the hooks directory it names, the `forgeward.gate` switch, the reviewed
  commit's run file and markers, files flagged skip-worktree or assume-unchanged (which
  `git status` skips), and which worktree it ran in. A snapshot it
  cannot read is exit 2, never clean. It does not see a gitignored write, an empty directory,
  or a write made after its check; design §5.4 lists every blind spot. The live control asks the
  platform whether the contamination is even stageable before asserting — a POSIX-only test would
  pass while the bug remained, because the bug *is* the path translation.
- **A ported file's provenance and a skill's declared tool list are checked from the file** —
  `/forgeward:audit` must enumerate at least three `allowed-tools` and none of them may be a
  code-editing tool, and it must record a `source-path`, a 40-hex `source-commit` and a 64-hex
  `source-sha256`. The non-empty floor is the assertion, not decoration: a *missing*
  `allowed-tools` key grants every tool, so `grep -q Write` alone passes on the worst case.
  Each item is normalized before it is judged, because `- Write `, `- Write  # note`,
  `- "Write"` and `- Write(*)` are four legal spellings a whole-line match misses — all four
  are mutation-tested. What this does **not** establish is that the audit cannot write:
  `Bash` remains on the list, so the no-write property rests on the prompt and on the gate's
  worktree snapshot, and this assertion must not be cited as covering it.

`test/pre-push-test.sh` (15 assertions) — the enforcement layer, driven exactly as git drives
it (refs on stdin, so no command parsing):
- gated ref allowed; ungated ref blocked (names it); multi-ref one-ungated blocked / all-gated
  allowed; branch deletion allowed; stale blocked; version-only bump allowed; tag allowed; **a
  marker written inside a linked worktree honored from the main checkout** (the original bug);
  and the **opt-in no-op** (a repo without `forgeward.gate` is never blocked — safe as a global
  hook). An end-to-end harness additionally confirms real pushes via `git -C`, `git  push`,
  `"git" push`, and `g\it push` are all blocked while ungated, and `--no-verify` bypasses.

`test/version-check-test.sh` (51 assertions) — `ci/check-version-monotonic.sh`, the CI
direction check. What it pins is a **comparator**, and a comparator's failure mode is
answering the wrong way rather than crashing, so the suite is built in pairs: for each rule,
the case that must FAIL beside the neighbouring case that must PASS. An assertion that only
ever checks the fail side cannot tell a working comparator from one that refuses everything,
and a green "refuses everything" is how a required check gets deleted a week later.

`test/codex-reviewers-test.py` runs the resolver against runtime-shaped catalogs,
operator choices and an untrusted working directory. Real launches are a
[separate live check](live-test/LIVE-TEST.md#codex-reviewer-launch-smoke-test).

`test/dual-client-test.sh` — the package split, reviewer runtime policy,
and current hook contracts. It enumerates every canonical reviewer, pins Claude's
Sonnet/medium frontmatter and Codex's isolated, run-wide selection contract, verifies the
minimal complete-rubric/repository/diff launch context and preserves the non-native
fallbacks. It also covers Claude `UserPromptExpansion`, Codex `UserPromptSubmit` prompt inspection, representative Claude
and Codex `PreToolUse` payloads, deny/allow objects, malformed events, missing parsers, both
plugin-root variables, normal Codex skill execution without those hook-only variables,
fresh-marker allowance, four-manifest version agreement, version-only diff-hash neutrality,
and substantive Codex manifest/marketplace invalidation.

`test/rules-test.sh` (39 assertions) — the bundled Semgrep rulepack in `rules/env-config.yml`,
in three classes: **positives** (each shape the rule exists to catch fires, one per line, so a
regression names the shape it broke), **negatives** (each legitimate configuration it must
*not* fire on stays silent — the half that matters for a pack third parties install, since a
rule that fires on `process.env.X || 'default'`, the very fix it recommends, teaches people to
switch the pack off), and **blind spots** (each limit documented in the rulepack, pinned as
silent). Fixtures are generated into a scratch directory at run time and never written into
the repo: the plugin's own artifact contract applies to its own tests, and a committed `.ts`
fixture would be scanned by forgeward's gate on every subsequent PR.

`test/transcript-audit-test.sh` (37 assertions) — `scripts/forgeward-transcript-audit.sh`,
whose property under test is unusual: it must FIND credential shapes and then NOT show them.
Nearly every failure mode is an assertion about absence, and an absence assertion passes for
free on a script that crashed, printed nothing, or searched the wrong directory — so the
suite opens with a **trust check** that proves the leak assertion can fail, and every silence
check is paired with a positive control. Fixtures plant one needle in all three known
persistence channels plus an undocumented fourth, so a refactor that reintroduces a channel
list fails here rather than in someone's transcripts. It also pins the precision boundary
(`AKIA` + 15 characters must *not* match), the four exit codes, the presence of the words
UNVERIFIABLE and "rotate regardless" in a run that found nothing, and — with a deliberately
broken `stat` on `PATH` — that a platform without GNU `stat` reports its permissions count as
`UNAVAILABLE` rather than as a confident `0`.

`test/pentest-test.sh` — the runtime envelope with Docker mocked at its process boundary:
confirmation refusal before Docker, internal-network creation, fixed active targeting,
capability dropping, worktree and image-environment scrubbing, ZAP plus custom nuclei,
absolute-target template rejection, remote-context refusal, baseline-only fallback, and
non-HTTP URL refusal. It deliberately does not claim a live scanner or container engine ran.

**Live end-to-end.** Beyond the unit suite, the gate was exercised through a real Claude Code
session (see `live-test/LIVE-TEST.md`): the same `git push` was observed **denied** (no marker)
→ **succeeded** (after a PASS marker) → **denied again** once a typosquatted dependency flipped
the hash — proving the actual plugin **hook dispatched**, not just that the scripts work in
isolation. The `supply-chain-reviewer` caught the typosquat with registry evidence.

Packaging is also validated with the installed Claude CLI and with a real Codex marketplace
install under an isolated temporary `CODEX_HOME`; the cache inventory is checked for the shared
skills, hooks, scripts, reviewer definitions, and both client manifests before that directory is
removed.

**What "validated" means here (honest boundary).** Tested means *tested-as-designed* — the
deny/allow logic behaves as specified, and real pushes through the installed `pre-push` hook
are blocked/allowed as expected. It does **not** mean tamper-proof (see limit 1). This raises
the floor; it is not a sandbox.

## Three honest limits

1. **Strong, not tamper-proof — and local, not server-side.** The `pre-push` hook enforces on
   any `git push` from that machine (Claude Code, Codex, or a plain terminal), immune to command-text
   tricks. But it is still client-side: `git push --no-verify` skips it, the marker is a local
   file that can be forged, git hooks aren't cloned (re-install per clone / after a plugin
   update), and disabling the plugin removes the reviewers. No purely-local gate escapes these —
   for an **unbypassable** boundary, gate the MERGE server-side with `/forgeward:ci-gate`
   (required checks + branch protection). The in-editor `PreToolUse` hook is only a best-effort
   reminder and is leaky by design.

2. **gstack's Codex review is a separate privacy exposure this gate does not cover.** gstack's
   `/ship` and `/review` send your work to OpenAI's Codex for a second opinion by launching
   `codex` with **read access to your whole working tree** (not just the diff), and gstack's
   redaction guard does **not** scrub what Codex reads. If that matters to you, turn it off
   with `gstack-config set codex_reviews disabled`. forgeward's gate works fully either way —
   this is a gstack setting, not a forgeward one.

3. **No cross-client subscription dependency.** The Claude package needs Claude Code access;
   the Codex package needs Codex access. Forgeward itself adds no paid API dependency. Optional
   gstack Codex review steps remain governed by gstack's own configuration.

## Security scope

**What forgeward covers.** Every profile checks documented requirements and known
remediation work. Only the auto and full profiles include `security-reviewer`, which runs a
bundled framework-aware SAST rulepack (e.g. unprepared `$wpdb` queries that generic Semgrep packs
miss) plus injection/authz reasoning, diff-scoped. `/forgeward:ci-gate` wires **real scanners**
(Semgrep, PHPCS/WPCS, Trivy, Gitleaks) into CI and can make them a **required, merge-blocking**
check via branch protection. Between them, forgeward does static security review **and**
CI-enforced SAST merge-gating.

**One bundled pack is deliberately not security.** `rules/env-config.yml` catches two JS/TS
build-safety shapes — `??` used as an env-var fallback (it doesn't fall back on a
blank-but-present variable, the routine output of a secrets sync), and an env-dependent SDK
client built at module scope (one unset variable fails the whole build instead of one route).
`security-reviewer` runs it because it is the only component with the Semgrep plumbing and
JS/TS diff scope, and reports every finding at **Low**, tagged defense-in-depth. Low never
fails a gate on its own, so this widens what the gate *reports* and not what it *blocks*. It
is also **not** vendored into the `ci-gate` workflow: those findings are advisory, and turning
CI red on advice would break ci-gate's green-on-arrival rule.

**Honest boundaries.** The enforced gate and whole-repo audit are still *static* review;
the separately invoked `/forgeward:pentest` adds local-container DAST with OWASP ZAP and
finding-specific nuclei probes. There is still no container-image scanning. The gate's `security-reviewer` is **diff-scoped**: it
reviews the change, not the whole repo, and one LLM reviewer won't match a dedicated commercial
SAST engine's recall. (One narrow exception: when the diff *redefines* an existing callable it
reads the prior definition to establish a baseline — but the finding must still land on a changed
line, and the baseline comes from source/migration history, which is a proxy for the deployed
definition rather than proof of it.) Run `/forgeward:audit` for a deep whole-repo audit — it ships
here as of 0.19.0 and needs no gstack, and `supply-chain-reviewer` owns the CVE axis itself on
every machine. Note what that does and does not buy: the audit is guaranteed present
on every machine, and **nothing verifies it was run** — no marker, no state, no check. It
is a skill you invoke, not a gate you pass. The gate's final `/ship` handoff is established standalone as of
0.8.0: with no gstack it writes the marker and hands back for a manual push instead of reporting
a handoff that did not happen. Treat the `ci-gate` CI scanners as your unskippable floor. A gate
PASS means the reviewed change passed its diff-scoped checks, not that the running application
or production deployment is secure; a pentest run writes no marker and changes none of that.

### 0.9.2 — if you ran the gate before this release, check for exposed secrets

**Affects 0.2.0 through 0.9.1** (the line was introduced with `security-reviewer` on
2026-07-13 and never changed until now). **Fixed in 0.9.2.**

`security-reviewer`'s documented Gitleaks invocation passed the whole changed-path list to
`gitleaks dir`, which takes exactly **one** positional path. Given any other number it does
not error — it silently scans the **current directory** instead. So a scan that read as
"these two changed files" was a walk of your entire working tree, including untracked,
gitignored files. If your repo has a local `.env` or any other untracked credential file,
its plaintext values may have been read and written into the reviewer subagent's
**persisted transcript**.

**Where to look.** Those transcripts live outside your repo, so nothing in git, in
forgeward, or in any cleanup this plugin performs has touched them. **Claude Code's own
cleanup does** — read "an empty result can also mean the evidence is already gone" below
before you take a search that finds nothing as reassurance.

There are **at least three** persistence channels, and that count is a floor rather than a
total — the third was found by running the audit script below over a real machine, after two
revisions of this notice had confidently enumerated two:

```
~/.claude/projects/<project-slug>/<session-uuid>/subagents/agent-*.jsonl
~/.claude/projects/<project-slug>/<session-uuid>/tool-results/<id>.txt
~/.claude/projects/<project-slug>/<session-uuid>.jsonl          <- the parent session itself
```

Measured on one machine, over the ten prefixed shapes below: **20 hits — 14 under
`subagents/`, 1 under `tool-results/`, 5 at the top level**. A quarter of them sat outside
both channels this notice used to name. (A `memory/` directory exists alongside these and
held no hit in that run, which is not evidence that it cannot.)

The rule that survives the correction is the one already stated above and below: **scope by
path, never by channel.** `grep -r` from `~/.claude/projects/` finds all three precisely
because it was never told about any of them. A channel list is a filter wearing a different
hat, and it fails the same way — silently, on the channel nobody has thought of yet.

A large tool result is **truncated in the JSONL at 30 000 characters** and written in full
to `tool-results/`, with the transcript keeping only a `persistedOutputPath` pointer. The
`.txt` copy can therefore hold key material the `.jsonl` copy does not — measured on the
machine this was found on: 277 such files, two matching the pattern set below, and one of
those holding a private key absent from the truncated JSONL beside it. They also carry
weaker permissions: on that machine **279 of 279** `tool-results/*.txt` were mode 0644,
against **1878 of 1879** transcripts at 0600 — the lone exception being a transcript that
was itself 0644. So the copy easiest to miss is, as a rule, also the copy any local account
can read. Those are counts from one machine, not a guarantee about yours.

Every command below therefore searches `~/.claude/projects/` with **no `--include` filter**
— the path does the scoping, and an extension list is exactly the narrowing that turns a
real hit into an empty result. Revisions of this notice before 0.10.1 carried
`--include='*.jsonl'` and could not match a `.txt` at all; if you ran one of those commands,
run these again.

Note the **session-uuid** level — a glob that omits it (`projects/*/subagents/`) matches
nothing and exits `No such file or directory`, which reads exactly like "clean". Search
recursively from `projects/` instead and let the depth take care of itself.

**This repo ships the whole procedure as a script**, so you do not have to paste the
commands below:

```bash
scripts/forgeward-transcript-audit.sh          # every project on the machine
scripts/forgeward-transcript-audit.sh --urls   # add the connection-URL pass
```

It searches every project by default rather than the one you are standing in, because the
slug is keyed to the session's **launch directory** and the repo you care about may have no
slug of its own — measured on the machine this was written on, **none of 26 slugs contained
`forgeward`**, so a repo-scoped audit would have reported the repo shipping this script
clean. It prints filenames and counts only, never a matched value; it reports how many files
and session directories it searched, so an empty result has a denominator; and it ends with a
block naming what the run did **not** establish. Exit `1` means a prefixed shape matched, `0`
means none did, `2` means there was nothing to search. Read its header before trusting a
clean run — the limits are the point of it.

What follows is the same procedure by hand, kept because a security notice whose only remedy
is "run our script" is not much of a notice, and because the script is one more thing that
can be wrong.

**Redact the filenames before you paste them anywhere** — this applies to every command
below just as much as to the script, because they print the same paths. They are not the
credential, but a project slug is a directory path with the punctuation flattened, so it
carries a home-directory name and repo or client names; and the natural next move after a hit
is pasting the list into an issue, a chat, or a prompt, each of which publishes that to
someone who was not going to see it. The script prints this reminder next to each list it
emits. A command you paste into your own terminal cannot, so it is said once here, before any
of them.

(On Windows: `%USERPROFILE%\.claude\projects\…`.) `-l` prints filenames only, so this does
not put a value back on your screen:

```bash
grep -rlE \
  -e '-----BEGIN [A-Z ]*PRIVATE KEY-----' \
  -e 'AKIA[0-9A-Z]{16}' \
  -e 'ghp_[A-Za-z0-9]{36}' -e 'github_pat_[A-Za-z0-9_]{20,}' \
  -e 'sk-ant-[A-Za-z0-9_-]{20,}' \
  -e 'sk-proj-[A-Za-z0-9_-]{20,}' \
  -e '[sr]k_(live|test)_[A-Za-z0-9]{20,}' \
  -e 'AIza[0-9A-Za-z_-]{35}' \
  -e 'npm_[A-Za-z0-9]{36}' \
  -e 'xox[baprs]-[A-Za-z0-9-]{10,}' \
  ~/.claude/projects/ 2>/dev/null
```

That output is a list of paths carrying your directory names — see the redaction note above
before it leaves your terminal. The same goes for each command that follows.

Then, **separately**, credentials with no distinctive prefix — a password inside a
connection URL. This is kept out of the command above on purpose: on the machine this
defect was found on it matched 201 files against 15 for all the prefixed shapes combined,
and folding it in buries the three private-key hits in two hundred `https://user:pass@`
strings from documentation. Run it second, expecting to skim:

```bash
grep -rlE -e '://[^:/@[:space:]]+:[^@/[:space:]]+@' \
  ~/.claude/projects/ 2>/dev/null
```

Every pattern is passed with `-e`, and for the PEM one that is load-bearing rather than
stylistic: it begins with `-`, so without `-e` grep parses it as a flag and errors out.

**This list is not exhaustive, and an empty result does not mean the transcripts are
clean.** It covers AWS, PEM private keys, GitHub, Anthropic, OpenAI, Stripe, Google, npm,
Slack, and passwords embedded in connection URLs. Any credential type not on that list —
and any bearer token with no distinctive prefix — will not match. Treat a clean result as
"none of *these ten* shapes", never as "nothing was exposed", and add a pattern for
whatever your own stack issues.

**An empty result can also mean the evidence is already gone.** Claude Code expires its own
transcripts: `cleanupPeriodDays` defaults to **30**, and session files older than that are
deleted at startup. The unit it reaps is the **session directory**, aged by the parent's
recency rather than by each file — so a subagent transcript can outlive the window whenever
its session stays in use, while a short-lived session's evidence is gone inside the month.
Measured on one machine: of 247 top-level session transcripts, none survived past 30 days;
of 1574 subagent transcripts, **20** were older than 30 days, alive only because their
parent session had been touched more recently. That is not hypothetical — a transcript
identified here as holding an AWS-key-shaped value was deleted the next day, at age 31,
before it could be re-examined, and the question it raised can no longer be answered.

So an empty result means **unverifiable**, not **safe**. If you ran 0.2.0 through 0.9.1 in a
repo that held an untracked credential file, rotate regardless of what these searches
return. *Blind spots in that measurement:* one machine, one Claude Code version (2.1.232),
and `cleanupPeriodDays` is user-configurable — 30 is a default, not a guarantee. None of it
was checked on Windows.

Those match credential **value** shapes. A word-based net — `SECRET`, `TOKEN`,
`PASSWORD` — is the obvious third pass, and it is published here in full for the same
reason as the other two, so that nobody hand-rolls one and drops the `-l`. But run it
**inside one project directory, not across the whole archive**:

```bash
grep -rliE -e 'SECRET|TOKEN|PASSWORD|PRIVATE_KEY|CREDENTIAL' \
  ~/.claude/projects/<project-slug>/ 2>/dev/null
```

**Get the slug from `ls ~/.claude/projects/`. Do not derive it.** It looks like the repo
path with the punctuation flattened to `-`, and that resemblance is what makes deriving it
dangerous: the slug is keyed to the directory the Claude Code **session was launched
from**, not the repo you are in. Launch from a workspace parent and every repo underneath
shares the parent's slug: run Claude Code from `~/work` and a session inside
`~/work/some-repo` writes its transcripts to `-home-you-work`, not `-home-you-work-some-repo`.
This notice was written in a repo one level below its session's launch directory, and the
derived-by-formula slug did not exist. The flattening eats dots as well, so a worktree
under `.claude/` carries a doubled dash.

That matters because **this is the one command here that can print nothing simply because
the path does not exist** — with the placeholder left in, or with a plausible slug you
constructed yourself. It exits 2, `2>/dev/null` swallows the message, and the result is
indistinguishable from a clean scan. The other four target `~/.claude/projects/` itself,
which exists as soon as Claude Code has run once, so an empty result from those is at least
a real *search* — subject to the expiry caveat above, which no command here can see around.
If this one prints nothing, check the slug against `ls` before believing it — and
if nothing in that listing matches what you expected, fall back to the four unscoped
commands, which need no slug at all.

The `-i` is not optional: without it the net is case-*sensitive*, and a transcript holding
`const dbPassword = process.env.password` does not match, while the shouty env-var form
does. Transcripts capture source and JSON, where the lowercase form is the common one — so
the case-sensitive version misses the realistic case and returns nothing, which reads as
clean. That is this notice's own original defect in a third costume.

With `-i` the net stops being a filter. Pointed at the whole of `~/.claude/projects/` on
the machine this was found on it returned **1751 of 1756** transcripts — 99.7%, because
these words appear in any conversation that so much as discusses authentication. That is
the reason for the scoped path above: this pass is only useful once you already suspect a
particular project, and even then it is a reading list rather than a result.

Scoped, though, it is still worth running, and that number is not a reason to skip it —
it is the only pass here that can catch a credential with no recognisable vendor prefix,
which is exactly the gap the ten shapes admit to. Run the value shapes for signal (15
files, fewer genuinely actionable) and this one, narrowed to the project you actually ran
the gate in, for the shapes they cannot see.

Expect false positives from all of them — test fixtures, example keys, and JWTs that are
public by design (a Supabase anon key is not a leak). The paths they print are the start
of a triage, not a verdict.

**Triage without ever rendering the value.** Every command here is `-l` on purpose, and
that property has to survive the step *after* it. Do not `cat` or `less` a matched
transcript, and do not reach for `grep -o` — `-o` prints the matched substring, and the
matched substring is the credential. Narrow by **type** instead: re-run the block above
one `-e` pattern at a time, and the filename tells you which shape matched without
rendering it — in full, for the same reason the others are in full:

```bash
grep -rlE -e 'AIza[0-9A-Za-z_-]{35}' \
  ~/.claude/projects/ 2>/dev/null
```

Keep the `-l` when you swap the pattern. Dropping it is worse than the `-o` warned against
above, not better: plain `grep` prints the **entire matching line**, so a transcript entry
comes back with the credential embedded in its surrounding context.

Check the surrounding context the same way — with another filenames-only grep against that
one file, never by opening it:

```bash
grep -liE -e 'firebase|apiKey|NEXT_PUBLIC_|measurementId' <the matched file>
```

A hit there says the `AIza…` is a browser-side key that was never secret. No hit does not
prove the opposite; it just means this shortcut did not settle it, and at that point
rotate.

Narrowing by type is normally enough to decide — `AIza…` in a file that also mentions
`firebase` or `NEXT_PUBLIC_` is a browser-side key that was never secret, while a PEM
header is not ambiguous. When it is still unclear, **rotate anyway**: rotating a
credential that turns out to be public costs a few minutes, and reading the file to avoid
that puts the value on your screen, in your scrollback, and in anything recording either.

**What to do.** **Rotate anything that appears.** Deleting the transcript afterwards is
housekeeping, not remediation — a credential that was written to disk is exposed, and only
rotation undoes that.

**What changed in 0.9.2.** The reviewer now scans the **commit range**
(`gitleaks git --log-opts="<base>...HEAD" --redact`), so untracked files are structurally
out of scope, and `forgeward-scan.sh` refuses a `gitleaks dir` target that is a directory,
a path list, or an untracked file. A **committed** `.env` is still a finding and still
fires — the line is tracked vs untracked, not the filename.

## Accepted design gaps (documented, not bugs)

- **Pre-push local mutations aren't gated.** gstack's version bump, CHANGELOG, and commit
  squash happen before the push. They're local and reversible, and `/ship` is
  idempotent-by-re-run, so recovery is native: after `/forgeward:gate` passes, re-run `/ship`.
- **gstack's pre-push Codex review dispatch is out of scope.** It's review, not publishing, and
  gstack has a native switch for it (limit 2). We don't hook or block it.
- **If no working `jq`, `python3`, or `python` is available, lifecycle and Git hooks fail open.** They allow
  the client action or push rather than wedging Claude Code, Codex, or Git; the Git hook prints
  that enforcement is unavailable. Install `jq` or Python. With a parser present, the
  standalone Git `pre-push` hook is the client-independent enforcement boundary and validates
  resolved refs rather than shell text.
- **If Gitleaks is absent, the push-time credential scan fails open loudly.** Marker enforcement
  still runs. An unresolvable pushed range or a present-but-failing scanner is different: both
  block, because allowing an attempted scan whose result is unknown would silently defeat the
  guard. Server-side enforcement belongs to `/forgeward:ci-gate`.

## License

MIT — see [LICENSE](LICENSE).

Five of the quality reviewers embed checklist text copied verbatim from gstack, and
`/forgeward:audit` adapts gstack's `/cso` audit phases. gstack is separately MIT and
separately copyrighted. MIT wants its notice to travel with a substantial copy, and a
`source-commit` pointer is not a notice, so gstack's is
reproduced in full in [THIRD-PARTY-LICENSES.md](THIRD-PARTY-LICENSES.md) alongside the
list of which files carry it. Nothing generates that file and nothing checks it: it
covers source copied *into* this tree, which is the one category a lockfile cannot
see, so adding or dropping a ported rubric means editing it by hand in the same
commit.
