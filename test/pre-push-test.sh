#!/usr/bin/env bash
# Regression suite for the forgeward pre-push ENFORCER (scripts/forgeward-pre-push.sh).
#
# Drives it exactly as git does: argv = `<remote> <url>`, and on stdin one line per
# ref being pushed: `<local-ref> <local-sha> <remote-ref> <remote-sha>`. Because git
# supplies concrete refs+SHAs, this layer needs no command parsing — the shell-text
# bypasses that plagued the PreToolUse hook simply don't exist here. Framework-free.
set -uo pipefail
PLUGIN="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PREPUSH="$PLUGIN/scripts/forgeward-pre-push.sh"
INSTALL="$PLUGIN/scripts/forgeward-install-pre-push.sh"
WRITE="$PLUGIN/scripts/forgeward-write-marker.sh"
# The writer takes the reviewed commits and the gate run's id since 0.31.0. Every caller
# here gates the commit it just made, so both are resolved in the caller's cwd at call
# time, and the run is minted the way Step 2 mints it: a `--revoke` of that commit, whose
# `RUN_ID=` line is taken and whose other output is kept off this helper's stdout. That
# revoke withdraws the marker of every branch at the commit (see P29).
# Callers include compliance and security so the full profile writes a PASS.
write_marker() { # write_marker <base-ref> <fired-csv>
  local head run
  head="$(git rev-parse HEAD)"
  run="$("$WRITE" --revoke "$head" | sed -n 's/^RUN_ID=//p')"
  "$WRITE" "$1" "$2" "$(git rev-parse "$1")" "$head" "$run" full
}
ZERO='0000000000000000000000000000000000000000'
RSHA='1111111111111111111111111111111111111111'   # arbitrary "remote" sha (hook ignores it)
ORIGINAL_PATH="$PATH"

PASS=0; FAIL=0; CAPTURE_LEAK=0
ok()  { PASS=$((PASS+1)); printf 'ok %d - %s\n' "$((PASS+FAIL))" "$1"; }
nok() { FAIL=$((FAIL+1)); printf 'not ok %d - %s\n' "$((PASS+FAIL))" "$1"; [ -n "${2:-}" ] && printf '  # %s\n' "$2"; }

# run the enforcer from <cwd> with <stdin-lines>; sets RC (exit) and OUT (merged output)
pp_remote() { # pp_remote <cwd> <stdin-lines> <remote-name>
  OUT="$( cd "$1" && printf '%s' "$2" | "$PREPUSH" "$3" /nonexistent.git 2>&1 )"; RC=$?
  if [ -n "${PAT:-}" ]; then
    case "$OUT" in *"$PAT"*) CAPTURE_LEAK=1 ;; esac
  fi
}
pp() { pp_remote "$1" "$2" origin; }

TMP="$(mktemp -d "${TMPDIR:-/tmp}/forgeward-prepush.XXXXXX")" || {
  echo "pre-push-test: mktemp failed" >&2
  exit 1
}
[ -n "$TMP" ] || { echo "pre-push-test: mktemp returned an empty path" >&2; exit 1; }
trap 'rm -rf "$TMP"' EXIT

# Deterministic Gitleaks stand-in for the hook orchestration tests. It examines the
# commit patches named by --log-opts (not the tip's net tree), emits only redacted JSON,
# and validates the safety flags. The real binary gets a separate positive-control leg
# below when it is installed. Secret-shaped fixture values are generated only under
# $TMP; none is committed to this repository.
MOCK_BIN="$TMP/mock-bin"; mkdir -p "$MOCK_BIN"
cat > "$MOCK_BIN/gitleaks" <<'MOCK'
#!/usr/bin/env bash
set -uo pipefail
log_opts=""; have_redact=0; have_config=0; have_ignore=0; have_stdout=0; target=""; skip=0
for arg in "$@"; do
  # forgeward-scan.sh appends its own space-separated flag pairs after the hook's argv,
  # so the target is the last token that is neither a flag nor a flag's value.
  if [ "$skip" = 1 ]; then skip=0; continue; fi
  case "$arg" in
    --config|--gitleaks-ignore-path|--report-format|--report-template|--report-path) skip=1; continue ;;
    -*) ;;
    *) target="$arg" ;;
  esac
  case "$arg" in
    --log-opts=*) log_opts="${arg#*=}" ;;
    --redact) have_redact=1 ;;
    --config=*) have_config=1 ;;
    --gitleaks-ignore-path=*) have_ignore=1 ;;
    --report-path=-) have_stdout=1 ;;
  esac
done
[ -n "$log_opts" ] && [ "$have_redact" = 1 ] && [ "$have_config" = 1 ] \
  && [ "$have_ignore" = 1 ] && [ "$have_stdout" = 1 ] || exit 9
[ "$target" != "." ] && [ -d "$target" ] \
  && git -C "$target" rev-parse --git-dir >/dev/null 2>&1 || exit 9
[ "${MOCK_GITLEAKS_CRASH:-}" != 1 ] || exit 7
if git log -p --format= "$log_opts" 2>/dev/null \
  | /usr/bin/grep -E '^\+.*ghp_[A-Za-z0-9]{36}' >/dev/null; then
  file="src/token.txt"
  if git log --format= --name-only "$log_opts" 2>/dev/null \
    | /usr/bin/grep -F 'TODOS.md' >/dev/null; then
    file="TODOS.md"
  fi
  printf '[{"RuleID":"github-pat","File":"%s","StartLine":1,"Secret":"REDACTED","Match":"REDACTED"}]\n' "$file"
  exit 1
fi
printf '[]\n'
MOCK
chmod +x "$MOCK_BIN/gitleaks"
PATH="$MOCK_BIN:$PATH"
export PATH

R="$TMP/repo"; git init -q "$R"; cd "$R"
git config user.email t@t.t; git config user.name t; git config commit.gpgsign false
git config forgeward.gate enabled   # opt in (the enforcer no-ops without this)
printf '{\n  "name":"u","version":"1.0.0","dependencies":{"express":"^4.19.2"}\n}\n' > package.json
echo ok > src.js; git add -A; git commit -qm base; git branch -M main
git update-ref refs/remotes/origin/main "$(git rev-parse main)"
git symbolic-ref refs/remotes/origin/HEAD refs/remotes/origin/main

git checkout -qb g   main; echo g > g.js;  git add -A; git commit -qm g;  write_marker main "privacy,compliance,security" >/dev/null
SHA_G="$(git rev-parse refs/heads/g)"
git checkout -qb g2  main; echo g2 > g2.js; git add -A; git commit -qm g2; write_marker main "privacy,compliance,security" >/dev/null
SHA_G2="$(git rev-parse refs/heads/g2)"
git checkout -qb bad main; echo b > b.js;  git add -A; git commit -qm bad          # no marker
SHA_BAD="$(git rev-parse refs/heads/bad)"
git checkout -q main

# P1: gated ref -> allowed
pp "$R" "refs/heads/g $SHA_G refs/heads/g $RSHA"$'\n'
[ "$RC" = 0 ] && ok "gated ref -> push ALLOWED (exit 0)" || nok "gated allowed" "rc=$RC out=$OUT"

# P2: ungated ref -> blocked, and the message names it
pp "$R" "refs/heads/bad $SHA_BAD refs/heads/bad $RSHA"$'\n'
# `case`, not `printf | grep -q`: with the `set -o pipefail` above, grep -q exits on
# first match and printf takes SIGPIPE, so the pipeline reports failure on input it
# just matched. Same defect this suite's sibling carried; see denies() in gate-test.sh.
{ [ "$RC" = 1 ] && case "$OUT" in *bad*) true ;; *) false ;; esac; } \
  && ok "ungated ref -> push BLOCKED (exit 1, names the ref)" || nok "ungated blocked" "rc=$RC out=$OUT"

# P3: multi-ref, one ungated -> the whole push is blocked (git enumerates the refs for us)
pp "$R" "refs/heads/g $SHA_G refs/heads/g $RSHA"$'\n'"refs/heads/bad $SHA_BAD refs/heads/bad $RSHA"$'\n'
[ "$RC" = 1 ] && ok "multi-ref with an ungated ref -> push BLOCKED" || nok "multi-ref blocked" "rc=$RC out=$OUT"

# P4: multi-ref, every ref gated -> allowed
pp "$R" "refs/heads/g $SHA_G refs/heads/g $RSHA"$'\n'"refs/heads/g2 $SHA_G2 refs/heads/g2 $RSHA"$'\n'
[ "$RC" = 0 ] && ok "multi-ref, every ref gated -> ALLOWED" || nok "multi-ref allowed" "rc=$RC out=$OUT"

# P5: branch deletion (zero local sha) -> allowed (publishes no code)
pp "$R" "(delete) $ZERO refs/heads/bad $RSHA"$'\n'
[ "$RC" = 0 ] && ok "branch deletion (zero sha) -> ALLOWED" || nok "deletion allowed" "rc=$RC out=$OUT"

# P6: a NEW commit on g after the marker -> stale -> blocked
git checkout -q g; echo more >> g.js; git add -A; git commit -qm "post-gate code"
SHA_G_STALE="$(git rev-parse refs/heads/g)"; git checkout -q main; git branch -f g "$SHA_G"
pp "$R" "refs/heads/g $SHA_G_STALE refs/heads/g $RSHA"$'\n'
[ "$RC" = 1 ] && ok "post-marker commit -> stale -> BLOCKED" || nok "stale blocked" "rc=$RC out=$OUT"

# P7: version-only bump on g -> hash invariant -> still allowed
git checkout -q g
python3 -c "import json;d=json.load(open('package.json'));d['version']='1.0.1.0';open('package.json','w').write(json.dumps(d,indent=2)+chr(10))"
git add -A; git commit -qm "chore: bump version"
SHA_G_BUMP="$(git rev-parse refs/heads/g)"; git checkout -q main; git branch -f g "$SHA_G"
pp "$R" "refs/heads/g $SHA_G_BUMP refs/heads/g $RSHA"$'\n'
[ "$RC" = 0 ] && ok "version-only bump on a gated ref -> still ALLOWED (marker survives)" || nok "version bump allowed" "rc=$RC out=$OUT"

# P8: a non-branch ref (tag) -> not branch-gated here -> allowed
pp "$R" "refs/tags/v1 $SHA_BAD refs/tags/v1 $RSHA"$'\n'
[ "$RC" = 0 ] && ok "non-branch ref (tag) -> ALLOWED (not branch-gated)" || nok "tag allowed" "rc=$RC out=$OUT"

# P9 (the original worktree bug, now handled robustly): a marker written INSIDE a
# linked worktree is honored when the push is evaluated from the MAIN checkout. No cd,
# no parsing — git hands the exact ref+sha on stdin and the marker is found under the
# shared common git dir.
WT="$TMP/wt"; git -C "$R" worktree add -q -b wt "$WT" main >/dev/null 2>&1
( cd "$WT"; echo w > w.js; git add -A; git commit -qm wt; write_marker main "privacy,compliance,security" ) >/dev/null
SHA_WT="$(git -C "$R" rev-parse refs/heads/wt)"
pp "$R" "refs/heads/wt $SHA_WT refs/heads/wt $RSHA"$'\n'
[ "$RC" = 0 ] && ok "worktree: marker from a linked worktree honored from the main checkout (exact ref on stdin)" \
  || nok "worktree pre-push allow" "rc=$RC out=$OUT"

# P11: publish a GATED commit to a remote branch via a bare-SHA source
# (`git push origin <sha>:refs/heads/main`) — local_ref is the SHA, not refs/heads/*.
# Gating must key off the REMOTE ref + the commit, not the local side. ALLOWED.
pp "$R" "$SHA_G $SHA_G refs/heads/main $RSHA"$'\n'
[ "$RC" = 0 ] && ok "bare-SHA source of a gated commit -> ALLOWED (keys off remote ref + commit)" \
  || nok "sha-source gated allowed" "rc=$RC out=$OUT"

# P12: publish an UNGATED commit via a bare-SHA source -> BLOCKED. The old code keyed off
# local_ref, saw a non-refs/heads value, and SKIPPED the line — a silent fail-open.
pp "$R" "$SHA_BAD $SHA_BAD refs/heads/main $RSHA"$'\n'
[ "$RC" = 1 ] && ok "bare-SHA source of an ungated commit -> BLOCKED (fail-open fixed)" \
  || nok "sha-source ungated blocked" "rc=$RC out=$OUT"

# P13: HEAD source (`git push origin HEAD:refs/heads/main`) — local_ref is 'HEAD'.
pp "$R" "HEAD $SHA_G refs/heads/main $RSHA"$'\n'
[ "$RC" = 0 ] && ok "HEAD source of a gated commit -> ALLOWED" || nok "HEAD-source gated allowed" "rc=$RC out=$OUT"
pp "$R" "HEAD $SHA_BAD refs/heads/main $RSHA"$'\n'
[ "$RC" = 1 ] && ok "HEAD source of an ungated commit -> BLOCKED" || nok "HEAD-source ungated blocked" "rc=$RC out=$OUT"

# P29 (PRE-FIX control, end to end): this hook accepts the marker of ANY local branch at
# the pushed commit, so the writer's --revoke must withdraw a sibling branch's marker
# too. Against `git show 283c205:scripts/forgeward-write-marker.sh` the sibling's PASS
# survived the revoke and its push was still ALLOWED. The first leg is the control that
# the sibling's marker really authorized the push before the revoke. Since the run id,
# write_marker's own revoke on rv2 already withdraws rv1's marker (rv1 is at the same
# commit); that is the behaviour under test, and nothing below reads rv1's marker. The
# revoke is run from rv1 and names the frozen commit, as Step 2 does.
git checkout -qb rv1 main; echo rv > rv.js; git add -A; git commit -qm rv; write_marker main "privacy,compliance,security" >/dev/null
git checkout -qb rv2; write_marker main "privacy,compliance,security" >/dev/null
SHA_RV="$(git rev-parse refs/heads/rv2)"
pp "$R" "refs/heads/rv2 $SHA_RV refs/heads/rv2 $RSHA"$'\n'; P29_BEFORE="$RC"
git checkout -q rv1; "$WRITE" --revoke "$SHA_RV" >/dev/null
pp "$R" "refs/heads/rv2 $SHA_RV refs/heads/rv2 $RSHA"$'\n'
git checkout -q main
{ [ "$P29_BEFORE" = 0 ] && [ "$RC" = 1 ] && case "$OUT" in *"rv2"*) true ;; *) false ;; esac; } \
  && ok "revoke from one branch withdraws a sibling's PASS at the same commit -> the sibling's push is BLOCKED" \
  || nok "sibling PASS survives revoke" "before=$P29_BEFORE rc=$RC out=$OUT"

# P14: marker_get must trust jq's EXIT STATUS, not just its output.
#
# This copy of marker_get had drifted from gate-check.sh's in two ways at once: it
# discarded jq's exit status, and it still used print() instead of sys.stdout.buffer.write
# (DECISIONS.md recorded that second fix as landed; it had only ever landed next door).
#
# The exit-status half is what this pins. `command -v jq` succeeding means jq is
# INSTALLED, not that it RUNS; while it was installed-and-broken, every marker read came
# back empty, is_fresh() returned 1, and EVERY push was refused with the python3 fallback
# sitting one branch away and unreachable. Fail-closed, so nothing shipped ungated — but
# a hook that blocks every push regardless of the marker is not enforcing anything.
#
# The print() half is NOT observable on POSIX: print() appends "\n" and `$( )` strips it,
# so both forms produce identical bytes here. It only diverges on Windows, where Python
# translates that "\n" to "\r\n" in text mode and `$( )` strips only the LF — the stray
# CR then rides on `base`, fails to resolve as a ref, and a fresh marker reads as stale.
# Stated rather than asserted, because faking a CRLF stdout would test the fake. What
# catches it instead is A19 in gate-test.sh, which pins the two copies byte-identical.
#
# Own repo, deliberately WITHOUT any version-bearing manifest: forgeward-diff-hash.sh
# consults jq only to canonicalize those, so this leaves marker_get as the one jq
# consumer on the path and a red result has one cause.
R3="$TMP/repo-markerget"; git init -q "$R3"
( cd "$R3"; git config user.email t@t.t; git config user.name t; git config commit.gpgsign false
  git config forgeward.gate enabled
  echo base > a.txt; git add -A; git commit -qm base; git branch -M main
  git checkout -qb ungated; echo u > u.txt; git add -A; git commit -qm ungated
  git checkout -qb gated main; echo w > w.txt; git add -A; git commit -qm work
  write_marker main "privacy,compliance,security" ) >/dev/null 2>&1
SHA_MG="$(git -C "$R3" rev-parse refs/heads/gated)"
SHA_MGU="$(git -C "$R3" rev-parse refs/heads/ungated)"

JQFAIL="$TMP/shadow-jq"; mkdir -p "$JQFAIL"
printf '#!/bin/sh\nexit 1\n' > "$JQFAIL/jq"; chmod +x "$JQFAIL/jq"
ppjq() { OUT="$( cd "$1" && printf '%s' "$2" | PATH="$JQFAIL:$PATH" "$PREPUSH" origin /nonexistent.git 2>&1 )"; RC=$?; }

pp   "$R3" "refs/heads/gated $SHA_MG refs/heads/gated $RSHA"$'\n';   RC_HEALTHY=$RC
ppjq "$R3" "refs/heads/gated $SHA_MG refs/heads/gated $RSHA"$'\n';   RC_BROKEN=$RC
# The control that makes this non-vacuous: exit 0 also means "the hook bailed early"
# (missing tooling and a non-git cwd both fail OPEN by design). Under the SAME broken jq
# an ungated ref must still be BLOCKED, which proves the enforcer actually ran.
ppjq "$R3" "refs/heads/ungated $SHA_MGU refs/heads/ungated $RSHA"$'\n'; RC_CONTROL=$RC

{ [ "$RC_HEALTHY" = 0 ] && [ "$RC_BROKEN" = 0 ] && [ "$RC_CONTROL" = 1 ]; } \
  && ok "jq present but exiting 1 -> a valid marker is still READ (python3 answers; gated ref allowed, ungated still blocked)" \
  || nok "marker_get discards jq's exit status (a broken jq refuses every push, gated or not)" \
         "healthy=$RC_HEALTHY broken=$RC_BROKEN control=$RC_CONTROL (want 0/0/1)"

# P15: interpreter discovery must probe, not merely find, python3. This mirrors the
# native-Windows Microsoft Store alias shape with a deterministic shim: jq and python3
# are both present but unusable, while `python` is a working interpreter. Exercise both
# verdict directions so an early fail-open cannot satisfy the fresh-marker control.
PYFALLBACK="$TMP/python-fallback"; mkdir -p "$PYFALLBACK"
printf '#!/bin/sh\nexit 1\n' > "$PYFALLBACK/jq"
printf '#!/bin/sh\nexit 1\n' > "$PYFALLBACK/python3"
ln -s "$(command -v python3)" "$PYFALLBACK/python"
chmod +x "$PYFALLBACK/jq" "$PYFALLBACK/python3"
pppy() { OUT="$( cd "$1" && printf '%s' "$2" | PATH="$PYFALLBACK:$PATH" "$PREPUSH" origin /nonexistent.git 2>&1 )"; RC=$?; }

pppy "$R3" "refs/heads/gated $SHA_MG refs/heads/gated $RSHA"$'\n';       RC_PY_GATED=$RC
pppy "$R3" "refs/heads/ungated $SHA_MGU refs/heads/ungated $RSHA"$'\n'; RC_PY_UNGATED=$RC
{ [ "$RC_PY_GATED" = 0 ] && [ "$RC_PY_UNGATED" = 1 ]; } \
  && ok "unusable python3 falls through to working python (gated allowed, ungated blocked)" \
  || nok "pre-push functional Python fallback" "gated=$RC_PY_GATED ungated=$RC_PY_UNGATED (want 0/1)"

# P10 (opt-in safety): a repo that never enabled the gate is a NO-OP, even for an
# ungated ref — so a shared/global pre-push hook can't block unrelated repos.
R2="$TMP/repo2"; git init -q "$R2"
( cd "$R2"; git config user.email t@t.t; git config user.name t; git config commit.gpgsign false
  echo x > f; git add -A; git commit -qm base ) >/dev/null   # NOTE: no forgeward.gate config
SHA_R2="$(git -C "$R2" rev-parse HEAD)"
pp "$R2" "refs/heads/master $SHA_R2 refs/heads/master $RSHA"$'\n'
[ "$RC" = 0 ] && ok "opt-in: a repo without forgeward.gate is a NO-OP (safe as a global hook)" \
  || nok "opt-in no-op" "rc=$RC out=$OUT"

# P16: a GitHub PAT on a new branch is caught. Build the value at runtime so the
# test suite itself never becomes a permanent scanner fixture.
PAT="ghp_$(printf 'aB3dE5fG7hJ9kL2mN4pQ6rS8tV0wX1yZ2cD4')"
git -C "$R" checkout -qb secret-new main
mkdir -p "$R/src"; printf '%s\n' "$PAT" > "$R/src/token.txt"
git -C "$R" add src/token.txt; git -C "$R" commit -qm "secret new branch"
SHA_SECRET_NEW="$(git -C "$R" rev-parse HEAD)"
( cd "$R" && write_marker main testing,compliance,security >/dev/null )
pp "$R" "refs/heads/secret-new $SHA_SECRET_NEW refs/heads/secret-new $ZERO"$'\n'
{ [ "$RC" = 1 ] \
  && { case "$OUT" in *github-pat*src/token.txt:1*'preview=[REDACTED]'*) true ;; *) false ;; esac; } \
  && { case "$OUT" in *"$PAT"*) false ;; *) true ;; esac; }; } \
  && ok "credential on a new branch -> BLOCKED with rule, file:line and fully masked preview" \
  || nok "new-branch credential scan" "rc=$RC output-shape-wrong-or-secret-leaked"

# The same new content with an unavailable non-zero remote object must take the
# merge-base fallback instead of trying an unresolvable remote..local range.
pp "$R" "refs/heads/secret-new $SHA_SECRET_NEW refs/heads/secret-new $RSHA"$'\n'
{ [ "$RC" = 1 ] \
  && { case "$OUT" in *github-pat*src/token.txt:1*) true ;; *) false ;; esac; }; } \
  && ok "remote object absent locally -> merge-base fallback still scans and BLOCKS" \
  || nok "missing-remote-object fallback" "rc=$RC output-shape-wrong"

# P17: TODOS.md is omitted from the marker hash. Write the marker first, then add the
# credential there: the marker stays fresh, so a block proves the independent scan ran.
git -C "$R" checkout -qb secret-todo main
( cd "$R" && write_marker main testing,compliance,security >/dev/null )
printf '%s\n' "$PAT" > "$R/TODOS.md"
git -C "$R" add TODOS.md; git -C "$R" commit -qm "deferred secret fixture"
SHA_SECRET_TODO="$(git -C "$R" rev-parse HEAD)"
pp "$R" "refs/heads/secret-todo $SHA_SECRET_TODO refs/heads/secret-todo $(git -C "$R" rev-parse main)"$'\n'
{ [ "$RC" = 1 ] \
  && { case "$OUT" in *github-pat*TODOS.md:1*) true ;; *) false ;; esac; } \
  && { case "$OUT" in *'have not passed /forgeward:gate'*) false ;; *"$PAT"*) false ;; *) true ;; esac; }; } \
  && ok "credential committed to TODOS.md after PASS -> marker stays fresh but scan BLOCKS" \
  || nok "TODOS credential independent of marker" "rc=$RC output-shape-wrong-marker-stale-or-secret-leaked"

# P18: commit-history mode sees an addition even when a later pushed commit removes it.
git -C "$R" checkout -qb secret-removed main
mkdir -p "$R/src"; printf '%s\n' "$PAT" > "$R/src/token.txt"
git -C "$R" add src/token.txt; git -C "$R" commit -qm "add transient credential"
git -C "$R" rm -q src/token.txt; git -C "$R" commit -qm "remove transient credential"
SHA_SECRET_REMOVED="$(git -C "$R" rev-parse HEAD)"
( cd "$R" && write_marker main testing,compliance,security >/dev/null )
pp "$R" "refs/heads/secret-removed $SHA_SECRET_REMOVED refs/heads/secret-removed $(git -C "$R" rev-parse main)"$'\n'
{ [ "$RC" = 1 ] \
  && { case "$OUT" in *github-pat*) true ;; *) false ;; esac; } \
  && { case "$OUT" in *"$PAT"*) false ;; *) true ;; esac; }; } \
  && ok "credential added then removed inside one push -> BLOCKED (commit-wise scan)" \
  || nok "transient-history credential scan" "rc=$RC output-shape-wrong-or-secret-leaked"

# P19: the PII false positives and documented placeholders stay silent. The mock owns
# only the orchestration assertion; the optional real-Gitleaks leg below owns engine
# behavior on this exact generated fixture.
PHONE_A="+35799""000003"; PHONE_B="+357 99 ""000 003"
BYTES="161061""2736"; CLOCK="1757""000000"
OAUTH="1234567890""-testclient.apps.googleusercontent.com"
AWS_EXAMPLE="AKIAIOSFODNN7""EXAMPLE"
git -C "$R" checkout -qb benign-fixtures main
{
  printf '%s\n' "$PHONE_A" "$PHONE_B" "$BYTES" "$CLOCK" "$OAUTH" "$AWS_EXAMPLE"
  printf '%s\n' 'TOKEN=REDACTED' 'API_KEY=' 'SECRET_KEY='
} > "$R/benign.txt"
printf 'API_KEY=\nSECRET_KEY=\n' > "$R/.env.example"
git -C "$R" add benign.txt .env.example; git -C "$R" commit -qm "benign scanner fixtures"
SHA_BENIGN="$(git -C "$R" rev-parse HEAD)"
( cd "$R" && write_marker main testing,compliance,security >/dev/null )
pp "$R" "refs/heads/benign-fixtures $SHA_BENIGN refs/heads/benign-fixtures $(git -C "$R" rev-parse main)"$'\n'
[ "$RC" = 0 ] && [ -z "$OUT" ] \
  && ok "PII-shaped values, AWS example, empty .env.example and REDACTED placeholder -> ALLOWED silently" \
  || nok "benign credential fixtures" "rc=$RC out=$OUT"

# P20: a tag that resolves to a commit is scanned too; tag updates do not need markers.
git -C "$R" tag secret-tag "$SHA_SECRET_NEW"
pp "$R" "refs/tags/secret-tag $SHA_SECRET_NEW refs/tags/secret-tag $ZERO"$'\n'
{ [ "$RC" = 1 ] \
  && { case "$OUT" in *github-pat*refs/tags/secret-tag*) true ;; *) false ;; esac; } \
  && { case "$OUT" in *"$PAT"*) false ;; *) true ;; esac; }; } \
  && ok "new tag resolving to a credential-bearing commit -> BLOCKED" \
  || nok "tag credential scan" "rc=$RC output-shape-wrong-or-secret-leaked"

# The default branch must belong to the remote being pushed. If origin already has the
# credential-bearing commit but a new upstream remote does not, falling back to
# origin/HEAD would produce an empty range and miss what upstream is about to receive.
git -C "$R" update-ref refs/remotes/origin/main "$SHA_SECRET_NEW"
pp_remote "$R" "refs/tags/upstream-secret $SHA_SECRET_NEW refs/tags/upstream-secret $ZERO"$'\n' upstream
git -C "$R" update-ref refs/remotes/origin/main "$(git -C "$R" rev-parse main)"
{ [ "$RC" = 1 ] \
  && { case "$OUT" in *github-pat*refs/tags/upstream-secret*) true ;; *) false ;; esac; }; } \
  && ok "new ref on another remote -> that remote's boundary used, not origin/HEAD" \
  || nok "pushed-remote-specific range" "rc=$RC output-shape-wrong"

# P21: a non-commit tag cannot produce a commit range, so the scan fails closed.
BLOB="$(printf harmless | git -C "$R" hash-object -w --stdin)"
pp "$R" "refs/tags/blob-tag $BLOB refs/tags/blob-tag $ZERO"$'\n'
{ [ "$RC" = 1 ] \
  && { case "$OUT" in *'pushed range could not be resolved'*) true ;; *) false ;; esac; }; } \
  && ok "tag not resolving to a commit -> BLOCKED (unresolvable range fails closed)" \
  || nok "non-commit tag range failure" "rc=$RC out=$OUT"

# No remote default and no merge-base: scan every commit reachable from the local tip,
# including the root diff (the commit-wise empty-tree fallback).
RE="$TMP/empty-tree"; git init -q "$RE"
git -C "$RE" config user.email t@t.t; git -C "$RE" config user.name t
git -C "$RE" config forgeward.gate enabled
mkdir -p "$RE/src"; printf '%s\n' "$PAT" > "$RE/src/token.txt"
git -C "$RE" add src/token.txt; git -C "$RE" commit -qm "root credential"
SHA_EMPTY="$(git -C "$RE" rev-parse HEAD)"
pp "$RE" "refs/tags/root-secret $SHA_EMPTY refs/tags/root-secret $ZERO"$'\n'
{ [ "$RC" = 1 ] \
  && { case "$OUT" in *github-pat*refs/tags/root-secret*) true ;; *) false ;; esac; }; } \
  && ok "no merge-base -> all reachable commits/root diff scanned and credential BLOCKS" \
  || nok "commit-wise empty-tree fallback" "rc=$RC output-shape-wrong"

# P22/P23: jq and Python must render byte-identical safe fields from the same scanner
# JSON. Run the same finding once normally, then with a failing jq shim so Python answers.
pp "$R" "refs/tags/secret-tag $SHA_SECRET_NEW refs/tags/secret-tag $ZERO"$'\n'; OUT_JQ="$OUT"; RC_JQ=$RC
JQ_DOWN="$TMP/jq-down"; mkdir -p "$JQ_DOWN"
printf '#!/usr/bin/env bash\nexit 1\n' > "$JQ_DOWN/jq"; chmod +x "$JQ_DOWN/jq"
PATH="$JQ_DOWN:$PATH" pp "$R" "refs/tags/secret-tag $SHA_SECRET_NEW refs/tags/secret-tag $ZERO"$'\n'
OUT_PY="$OUT"; RC_PY=$RC
{ [ "$RC_JQ" = 1 ] && [ "$RC_PY" = 1 ] && [ "$OUT_JQ" = "$OUT_PY" ]; } \
  && ok "Gitleaks finding parser: jq and Python output agree byte-for-byte" \
  || nok "Gitleaks parser agreement" "jq_rc=$RC_JQ py_rc=$RC_PY jq=${OUT_JQ//$PAT/[LEAK-REMOVED]} python=${OUT_PY//$PAT/[LEAK-REMOVED]}"

# P24: scanner failure is distinct from absence and fails closed without relaying raw
# scanner output. The mock emits nothing on this path; the hook supplies a fixed message.
export MOCK_GITLEAKS_CRASH=1
pp "$R" "refs/heads/benign-fixtures $SHA_BENIGN refs/heads/benign-fixtures $(git -C "$R" rev-parse main)"$'\n'
unset MOCK_GITLEAKS_CRASH
{ [ "$RC" = 1 ] \
  && { case "$OUT" in *'gitleaks failed or returned invalid output'*) true ;; *) false ;; esac; }; } \
  && ok "Gitleaks crash -> BLOCKED with fixed, non-secret-bearing error" \
  || nok "scanner crash fails closed" "rc=$RC out=$OUT"

# P25: the narrow bypass remains visible and writes only fixed metadata under the common
# git dir. The marker is fresh because the credential lives in hash-excluded TODOS.md.
export FORGEWARD_SECRET_SCAN=skip
pp "$R" "refs/heads/secret-todo $SHA_SECRET_TODO refs/heads/secret-todo $(git -C "$R" rev-parse main)"$'\n'
unset FORGEWARD_SECRET_SCAN
SKIP_LOG="$(git -C "$R" rev-parse --path-format=absolute --git-common-dir)/forgeward-security/prepush-skip.jsonl"
SKIP_BODY="$(sed -n '1,20p' "$SKIP_LOG" 2>/dev/null)"
case "$SKIP_BODY" in *"$PAT"*) CAPTURE_LEAK=1 ;; esac
{ [ "$RC" = 0 ] \
  && { case "$OUT" in *'credential scan skipped'*logged*) true ;; *) false ;; esac; } \
  && { case "$OUT$SKIP_BODY" in *"$PAT"*) false ;; *) true ;; esac; } \
  && { case "$SKIP_BODY" in *'FORGEWARD_SECRET_SCAN=skip'*) true ;; *) false ;; esac; }; } \
  && ok "FORGEWARD_SECRET_SCAN=skip -> visible, logged without refs or values, marker still enforced" \
  || nok "visible logged scan bypass" "rc=$RC output-or-log-shape-wrong-or-secret-leaked"

# P26/P27: install beside gstack without touching its managed wrapper, and refuse a
# foreign hook in either installation slot. The wrapper leg drives stdin through the
# installed pre-push.local and proves the requested composition works end to end.
RI="$TMP/install-gstack"; git init -q "$RI"
git -C "$RI" config user.email t@t.t; git -C "$RI" config user.name t
echo base > "$RI/base"; git -C "$RI" add base; git -C "$RI" commit -qm base
cat > "$RI/.git/hooks/pre-push" <<'GSTACK'
#!/usr/bin/env bash
# gstack-redact pre-push (managed)
set -uo pipefail
input="$(cat)"
local_hook="$(git rev-parse --git-path hooks/pre-push.local)"
if [ -x "$local_hook" ]; then printf '%s' "$input" | "$local_hook" "$@" || exit $?; fi
GSTACK
chmod +x "$RI/.git/hooks/pre-push"
GSTACK_BEFORE="$(git hash-object "$RI/.git/hooks/pre-push")"
INSTALL_OUT="$("$INSTALL" "$RI" 2>&1)"; INSTALL_RC=$?
GSTACK_AFTER="$(git hash-object "$RI/.git/hooks/pre-push")"
SHA_RI="$(git -C "$RI" rev-parse HEAD)"
HOOK_OUT="$(cd "$RI" && printf 'refs/heads/master %s refs/heads/master %s\n' "$SHA_RI" "$RSHA" \
  | .git/hooks/pre-push origin /nonexistent.git 2>&1)"; HOOK_RC=$?
{ [ "$INSTALL_RC" = 0 ] && [ "$GSTACK_BEFORE" = "$GSTACK_AFTER" ] \
  && [ -x "$RI/.git/hooks/pre-push.local" ] && [ "$HOOK_RC" = 1 ] \
  && { case "$INSTALL_OUT" in *pre-push.local*chained*) true ;; *) false ;; esac; }; } \
  && ok "installer: gstack managed hook preserved, forgeward installed as executable pre-push.local and receives stdin" \
  || nok "gstack pre-push.local installation" "install_rc=$INSTALL_RC hook_rc=$HOOK_RC wrapper_changed=$([ "$GSTACK_BEFORE" = "$GSTACK_AFTER" ] && echo no || echo yes)"

RF="$TMP/install-foreign"; git init -q "$RF"
printf '#!/usr/bin/env bash\necho foreign\n' > "$RF/.git/hooks/pre-push"; chmod +x "$RF/.git/hooks/pre-push"
FOREIGN_BEFORE="$(git hash-object "$RF/.git/hooks/pre-push")"
FOREIGN_OUT="$("$INSTALL" "$RF" 2>&1)"; FOREIGN_RC=$?
FOREIGN_AFTER="$(git hash-object "$RF/.git/hooks/pre-push")"
{ [ "$FOREIGN_RC" = 1 ] && [ "$FOREIGN_BEFORE" = "$FOREIGN_AFTER" ] \
  && [ -z "$(git -C "$RF" config --get forgeward.gate 2>/dev/null || true)" ] \
  && { case "$FOREIGN_OUT" in *'Left it untouched'*) true ;; *) false ;; esac; }; } \
  && ok "installer: foreign pre-push is untouched and repo is not opted in" \
  || nok "foreign hook refusal" "rc=$FOREIGN_RC changed=$([ "$FOREIGN_BEFORE" = "$FOREIGN_AFTER" ] && echo no || echo yes)"

# H1-H12: Husky v9. Git's effective pre-push is Husky's generated stub, which sources `h`,
# which sources the user's per-user init.sh before it runs the repo's .husky/pre-push. Every
# installer call and every push below runs with HOME and XDG_CONFIG_HOME under $TMP, so the
# real ~/.config/husky/init.sh is never read or written. `h` is Husky 9.1.7's, reproduced
# byte-for-byte; the hash is a trust check, because a drifted copy would make every case
# below assert against a Husky that does not exist.
HUSKY_H="$TMP/husky-h"
HUSKY_H_911="$TMP/husky-h-911"; HUSKY_H_912="$TMP/husky-h-912"
cat > "$HUSKY_H" <<'HUSKY_H_EOF'
#!/usr/bin/env sh
[ "$HUSKY" = "2" ] && set -x
n=$(basename "$0")
s=$(dirname "$(dirname "$0")")/$n

[ ! -f "$s" ] && exit 0

if [ -f "$HOME/.huskyrc" ]; then
	echo "husky - '~/.huskyrc' is DEPRECATED, please move your code to ~/.config/husky/init.sh"
fi
i="${XDG_CONFIG_HOME:-$HOME/.config}/husky/init.sh"
[ -f "$i" ] && . "$i"

[ "${HUSKY-}" = "0" ] && exit 0

export PATH="node_modules/.bin:$PATH"
sh -e "$s" "$@"
c=$?

[ $c != 0 ] && echo "husky - $n script failed (code $c)"
[ $c = 127 ] && echo "husky - command not found in PATH=$PATH"
exit $c
HUSKY_H_EOF
HUSKY_H_SHA="$(sha256sum < "$HUSKY_H" | cut -d' ' -f1)"
if [ "$HUSKY_H_SHA" = 70200b200ca709b0622784f93839a5b2872333a917a09afddefd7dc2d8cdc680 ]; then
  ok "H0: the Husky 9.1.7 'h' fixture is byte-identical to the shipped one"
else
  nok "H0: Husky h fixture drifted" "sha256=$HUSKY_H_SHA"
  echo "1..$((PASS+FAIL))"; echo "# pass $PASS / fail $FAIL"; exit 1
fi

hs_has() { case "$1" in *"$2"*) return 0 ;; *) return 1 ;; esac; }
hs() { env HOME="$HHOME" XDG_CONFIG_HOME="$HXDG" "$@"; }
hs_new() { # hs_new <name>: Husky v9 layout + bare remote; sets HR HB HHOME HXDG HINIT SENT
  local d="$TMP/hs-$1"
  HR="$d/repo"; HB="$d/remote.git"; HHOME="$d/home"; HXDG="$d/xdg"
  HINIT="$HXDG/husky/init.sh"; SENT="$d/sentinel"
  mkdir -p "$HR" "$HHOME" "$HXDG"
  # Every git call in the fixture runs under the sandboxed HOME, so a real global
  # core.hooksPath or forgeward.gate cannot run or decide anything here.
  (
    export HOME="$HHOME" XDG_CONFIG_HOME="$HXDG"
    git init -q "$HR"; git init -q --bare "$HB"
    cd "$HR" || exit 1
    git config user.email t@t.t; git config user.name t; git config commit.gpgsign false
    echo base > base.txt; git add -A; git commit -qm base; git branch -M main
    git remote add origin "$HB"; git push -q origin main; git remote set-head origin main >/dev/null
    mkdir -p .husky/_
    printf '#!/usr/bin/env sh\n. "$(dirname "$0")/h"' > .husky/_/pre-push
    cp "$HUSKY_H" .husky/_/h
    chmod +x .husky/_/pre-push
    printf '#!/bin/sh\ncat > "%s"\n' "$SENT" > .husky/pre-push; chmod +x .husky/pre-push
    git config core.hooksPath .husky/_
  )
}
hs_branch() { # hs_branch <branch> [marker]: a commit on <branch>; sets HSHA
  ( export HOME="$HHOME" XDG_CONFIG_HOME="$HXDG"
    cd "$HR" || exit 1
    git checkout -qb "$1" main; echo "$1" > "$1.txt"; git add -A; git commit -qm "$1"
    if [ "${2:-}" = marker ]; then
      write_marker main "privacy,compliance,security" >/dev/null
    fi )
  HSHA="$(git -C "$HR" rev-parse "$1")"
}
hs_push() { # hs_push <branch> [env...]: a real push, git drives the hook; sets RC OUT
  local b="$1"; shift
  OUT="$( cd "$HR" && env HOME="$HHOME" XDG_CONFIG_HOME="$HXDG" "$@" git push -q origin "$b" 2>&1 )"; RC=$?
}
hs_line() { printf 'refs/heads/%s %s refs/heads/%s %s\n' "$1" "$HSHA" "$1" "$ZERO"; }
# --local: a forgeward.gate in the real user's global config must not decide what the installer wrote.
hs_unset_gate() { ! env -u GIT_CONFIG git -C "$HR" config --local --get forgeward.gate >/dev/null 2>&1; }

# H1: GREEN ON f9d001b (tightened, not a regression catch: it asserts the enforcer's PUSH BLOCKED text, not the word `forgeward`, which every $TMP path
# contains; the loose form is what let a git error naming a path pass). Installed, no marker: the push is refused by forgeward and the repo's
# own script never ran, so the block sits in front of it rather than beside it.
hs_new h1; hs "$INSTALL" "$HR" >/dev/null 2>&1; hs_branch b
hs_push b
{ [ "$RC" != 0 ] && hs_has "$OUT" 'PUSH BLOCKED' && [ ! -e "$SENT" ] \
  && ! git -C "$HB" rev-parse --verify -q refs/heads/b >/dev/null; } \
  && ok "H1: Husky, installed, no marker -> push refused by forgeward, repo script not run, remote has no ref" \
  || nok "H1: Husky refusal" "rc=$RC sentinel=$([ -e "$SENT" ] && echo yes || echo no) out=$OUT"

# H2: GREEN ON MASTER BY CONSTRUCTION (master refuses the install, so nothing enforces and the
# push passes untouched). It pins the replay: with the enforcer in front, the repo's script
# still reads exactly the ref line git sent. Mutation: dropping the `exec <` fails it.
hs_new h2; hs "$INSTALL" "$HR" >/dev/null 2>&1; hs_branch b marker
hs_line b > "$TMP/h2-expected"
hs_push b
{ [ "$RC" = 0 ] && cmp -s "$SENT" "$TMP/h2-expected" \
  && git -C "$HB" rev-parse --verify -q refs/heads/b >/dev/null; } \
  && ok "H2: Husky, installed, fresh marker -> push succeeds, repo script gets the exact ref line" \
  || nok "H2: Husky fresh-marker push" "rc=$RC out=$OUT"

# H3: GREEN ON MASTER BY CONSTRUCTION, same reason as H2. Stub driven directly with two
# records and an UNTERMINATED last line: the replay must be byte-identical, not
# newline-normalised.
hs_new h3; hs "$INSTALL" "$HR" >/dev/null 2>&1; hs_branch b marker
H3IN="(delete) $ZERO refs/heads/old $RSHA"$'\n'"$(hs_line b)"; H3IN="${H3IN%$'\n'}"
printf '%s' "$H3IN" > "$TMP/h3-expected"
OUT="$( cd "$HR" && printf '%s' "$H3IN" | hs .husky/_/pre-push origin /nonexistent.git 2>&1 )"; RC=$?
{ [ "$RC" = 0 ] && cmp -s "$SENT" "$TMP/h3-expected"; } \
  && ok "H3: Husky stub, two records and an unterminated last line -> replayed byte-identically" \
  || nok "H3: stdin replay" "rc=$RC out=$OUT"

# H4: GREEN ON MASTER BY CONSTRUCTION (nothing is installed there). With the block installed
# it pins that an un-opted repo is untouched: the repo's script runs with the same stdin,
# silently. Mutation: dropping the opt-in test fails H12, not this case (the enforcer no-ops un-opted).
hs_new h4; hs "$INSTALL" "$HR" >/dev/null 2>&1; git -C "$HR" config --unset forgeward.gate; hs_branch b
hs_line b > "$TMP/h4-expected"
hs_push b
{ [ "$RC" = 0 ] && cmp -s "$SENT" "$TMP/h4-expected" && ! hs_has "$OUT" forgeward; } \
  && ok "H4: Husky, installed but not opted in -> block is a no-op, repo script runs with identical stdin, no forgeward output" \
  || nok "H4: un-opted Husky repo" "rc=$RC out=$OUT"

# H5: GREEN ON f9d001b (same PUSH BLOCKED tightening as H1). HUSKY=0 makes Husky skip the repo script, but init.sh is sourced
# first, so the enforcer still runs. This pins the README statement.
hs_new h5; hs "$INSTALL" "$HR" >/dev/null 2>&1; hs_branch b
hs_push b HUSKY=0
{ [ "$RC" != 0 ] && hs_has "$OUT" 'PUSH BLOCKED' && ! git -C "$HB" rev-parse --verify -q refs/heads/b >/dev/null; } \
  && ok "H5: HUSKY=0, opted in, no marker -> push still refused" \
  || nok "H5: HUSKY=0 still enforces" "rc=$RC out=$OUT"

# H6: PRE-FIX CONTROL. The block names an enforcer that no longer exists: one named message
# and exit 1, never a bare 127, and the repo script does not run.
hs_new h6; mkdir -p "$TMP/hs-h6/plug/scripts"; cp -p "$PLUGIN"/scripts/*.sh "$TMP/hs-h6/plug/scripts/"
hs "$TMP/hs-h6/plug/scripts/forgeward-install-pre-push.sh" "$HR" >/dev/null 2>&1
rm -rf "$TMP/hs-h6/plug"; hs_branch b marker
OUT="$( cd "$HR" && printf '%s\n' "$(hs_line b)" | hs .husky/_/pre-push origin /nonexistent.git 2>&1 )"; RC=$?
H6OUT="$OUT"; H6RC="$RC"
hs_push b
{ [ "$H6RC" = 1 ] && hs_has "$H6OUT" forgeward-install-pre-push.sh \
  && [ "$(printf '%s\n' "$H6OUT" | wc -l | tr -d ' ')" = 1 ] \
  && [ "$RC" != 0 ] && hs_has "$OUT" forgeward-install-pre-push.sh && [ ! -e "$SENT" ]; } \
  && ok "H6: Husky, enforcer gone -> one named message, exit 1 (not 127), repo script not run" \
  || nok "H6: missing enforcer" "direct_rc=$H6RC direct_out=$H6OUT push_rc=$RC push_out=$OUT"

# H7: PRE-FIX CONTROL (fails on f9d001b: the block stayed where the foreign lines put it). Re-install:
# the block is first, foreign bytes before and after follow byte-identically (including a missing
# final LF), a duplicate complete block is dropped, and a further install changes nothing.
hs_new h7; mkdir -p "$HXDG/husky"
H7PRE=$'export FOREIGN_ONE=1\n# keep me\n'
printf '%s' "$H7PRE" > "$HINIT"
hs "$INSTALL" "$HR" >/dev/null 2>&1
H7BLK="$(sed -n '/^# >>> forgeward pre-push enforcement >>>$/,/^# <<< forgeward pre-push enforcement <<<$/p' "$HINIT")"
H7AFTER=$'# after the block\nexport FOREIGN_TWO=2'
{ cat "$HINIT"; printf '%s\n%s' "$H7BLK" "$H7AFTER"; } > "$TMP/h7-seeded"
cp "$TMP/h7-seeded" "$HINIT"
hs "$INSTALL" "$HR" >/dev/null 2>&1
{ printf '%s\n' "$H7BLK"; printf '%s' "$H7PRE"; printf '%s' "$H7AFTER"; } > "$TMP/h7-expected"
cp "$HINIT" "$TMP/h7-after-second"
hs "$INSTALL" "$HR" >/dev/null 2>&1
{ [ "$(grep -cxF '# >>> forgeward pre-push enforcement >>>' "$HINIT")" = 1 ] \
  && [ "$(grep -cxF '# <<< forgeward pre-push enforcement <<<' "$HINIT")" = 1 ] \
  && cmp -s "$HINIT" "$TMP/h7-expected" && cmp -s "$HINIT" "$TMP/h7-after-second"; } \
  && ok "H7: re-install keeps one block, block first, foreign bytes after intact (no final LF), third install is a no-op" \
  || nok "H7: init.sh re-install" "markers=$(grep -cF 'forgeward pre-push enforcement' "$HINIT")"

# H8: PRE-FIX CONTROL (master refuses too, but with the foreign-hook text; the assertion on
# the message is what fails there). No .husky/pre-push: Husky never sources init.sh, so the installer
# must refuse rather than report an enforcement that cannot run.
hs_new h8; rm -f "$HR/.husky/pre-push"
OUT="$(hs "$INSTALL" "$HR" 2>&1)"; RC=$?
{ [ "$RC" = 1 ] && hs_has "$OUT" 'Husky sources init.sh only after' && hs_unset_gate && [ ! -e "$HINIT" ]; } \
  && ok "H8: Husky repo without .husky/pre-push -> refused with the explanation, not opted in, init.sh not created" \
  || nok "H8: no repo script" "rc=$RC out=$OUT"

# H9: PRE-FIX CONTROL (same caveat as H8: fails on the message). A stub whose h does not source init.sh.
hs_new h9; printf '#!/usr/bin/env sh\nsh -e "$s" "$@"\n' > "$HR/.husky/_/h"
OUT="$(hs "$INSTALL" "$HR" 2>&1)"; RC=$?
{ [ "$RC" = 1 ] && hs_has "$OUT" 'pins h by digest' && hs_has "$OUT" "$(sha256sum < "$HR/.husky/_/h" | cut -d' ' -f1)" && hs_unset_gate && [ ! -e "$HINIT" ]; } \
  && ok "H9: Husky h without the init.sh lines -> refused, not opted in, init.sh not created" \
  || nok "H9: h lacks init.sh" "rc=$RC out=$OUT"

# H10: PRE-FIX CONTROL (same caveat as H8: fails on the message naming init.sh). An unpaired begin marker is refused and the
# file is left exactly as it was.
hs_new h10; mkdir -p "$HXDG/husky"
printf 'export X=1\n# >>> forgeward pre-push enforcement >>>\nexport Y=2\n' > "$HINIT"
cp "$HINIT" "$TMP/h10-before"
OUT="$(hs "$INSTALL" "$HR" 2>&1)"; RC=$?
{ [ "$RC" = 1 ] && hs_has "$OUT" "$HINIT" && cmp -s "$HINIT" "$TMP/h10-before" && hs_unset_gate; } \
  && ok "H10: unpaired begin marker in init.sh -> refused naming the file, file untouched, not opted in" \
  || nok "H10: unpaired marker" "rc=$RC out=$OUT"

# H11: PRE-FIX CONTROL. A tracked foreign hook outside Husky: refused and untouched, and the
# installer must not advise committing a machine-specific path into it.
hs_new h11; H11R="$TMP/hs-h11/plain"
( export HOME="$HHOME" XDG_CONFIG_HOME="$HXDG"; git init -q "$H11R" && cd "$H11R" \
  && git config user.email t@t.t && git config user.name t && git config commit.gpgsign false \
  && mkdir .githooks && printf '#!/bin/sh\necho mine\n' > .githooks/pre-push && chmod +x .githooks/pre-push \
  && git add -A && git commit -qm hooks && git config core.hooksPath .githooks )
H11BEFORE="$(git hash-object "$H11R/.githooks/pre-push")"
OUT="$(hs "$INSTALL" "$H11R" 2>&1)"; RC=$?
{ [ "$RC" = 1 ] && [ "$H11BEFORE" = "$(git hash-object "$H11R/.githooks/pre-push")" ] \
  && [ -z "$(env -u GIT_CONFIG git -C "$H11R" config --local --get forgeward.gate 2>/dev/null || true)" ] \
  && hs_has "$OUT" 'Left it untouched' && hs_has "$OUT" 'tracked' && ! hs_has "$OUT" '|| exit 1'; } \
  && ok "H11: tracked foreign hook -> refused, untouched, not opted in, says tracked and gives no add-a-line advice" \
  || nok "H11: tracked foreign hook" "rc=$RC out=$OUT"

# H12: PRE-FIX CONTROL only through its own control leg: the push under test passes on master
# too, but master's refused install leaves no block in init.sh, so the block-present assertion
# fails there. Must-not-fire across repos: the user's init.sh holds the block from another repo's install, and a
# Husky repo that never opted in pushes silently through it.
# The other repo's install names an enforcer that is then deleted: a block that tested the
# enforcer before the opt-in would fail every other Husky repo of this user, and with the
# enforcer present the two orders are indistinguishable (the enforcer no-ops un-opted itself).
hs_new h12a; mkdir -p "$TMP/hs-h12a/plug/scripts"; cp -p "$PLUGIN"/scripts/*.sh "$TMP/hs-h12a/plug/scripts/"
hs "$TMP/hs-h12a/plug/scripts/forgeward-install-pre-push.sh" "$HR" >/dev/null 2>&1; rm -rf "$TMP/hs-h12a/plug"
H12INIT="$HINIT"; H12XDG="$HXDG"
hs_new h12b; HXDG="$H12XDG"; HINIT="$H12INIT"; hs_branch b
hs_line b > "$TMP/h12-expected"
hs_push b
{ [ "$RC" = 0 ] && cmp -s "$SENT" "$TMP/h12-expected" && ! hs_has "$OUT" forgeward \
  && grep -qxF '# >>> forgeward pre-push enforcement >>>' "$HINIT"; } \
  && ok "H12: Husky repo that never opted in, user init.sh holds the block -> silent success even though that block's enforcer is gone" \
  || nok "H12: cross-repo must-not-fire" "rc=$RC out=$OUT"

# H13: FAILS ON f9d001b (the block was appended after the foreign lines, so `return 0` ended the
# sourcing before it ran and the push went through while the installer reported success). Foreign
# lines that end or reassign things must not be able to skip the block.
hs_new h13; mkdir -p "$HXDG/husky"
printf 'return 0\nn=whatever\n' > "$HINIT"
hs "$INSTALL" "$HR" >/dev/null 2>&1; hs_branch b
hs_push b
{ [ "$RC" != 0 ] && hs_has "$OUT" 'PUSH BLOCKED' && [ ! -e "$SENT" ] \
  && [ "$(sed -n 1p "$HINIT")" = '# >>> forgeward pre-push enforcement >>>' ] \
  && grep -qxF 'return 0' "$HINIT" && grep -qxF 'n=whatever' "$HINIT"; } \
  && ok "H13: init.sh with foreign return/reassignment lines -> block first, push refused, repo script not run, foreign lines kept" \
  || nok "H13: foreign lines before block" "rc=$RC out=$OUT"

# H14: FAILS ON f9d001b (it installed and reported success although git ignores a non-executable hook).
hs_new h14; chmod -x "$HR/.husky/_/pre-push"
OUT="$(hs "$INSTALL" "$HR" 2>&1)"; RC=$?
{ [ "$RC" = 1 ] && hs_has "$OUT" 'not executable' && hs_has "$OUT" 'npm install' && hs_unset_gate && [ ! -e "$HINIT" ]; } \
  && ok "H14: Husky stub with the right bytes but not executable -> refused with the explanation, not opted in, init.sh not created" \
  || nok "H14: non-executable stub" "rc=$RC out=$OUT"

# H15: FAILS ON f9d001b (it wrote through the link into /dev/null and reported success).
hs_new h15; mkdir -p "$HXDG/husky"; ln -s /dev/null "$HINIT"
OUT="$(hs "$INSTALL" "$HR" 2>&1)"; RC=$?
{ [ "$RC" = 1 ] && hs_has "$OUT" 'not a regular file' && hs_unset_gate && [ "$(readlink "$HINIT")" = /dev/null ]; } \
  && ok "H15: init.sh a symlink to /dev/null -> refused, not opted in, link unchanged" \
  || nok "H15: link to /dev/null" "rc=$RC out=$OUT"

# H15b: GREEN ON f9d001b BY CONSTRUCTION for the install and mode (it wrote through the link); the
# block-first assertion and the refused push are what fail there. Pins that a symlinked init.sh keeps
# its link and its target's mode.
hs_new h15b; mkdir -p "$HXDG/husky" "$TMP/hs-h15b/dot"
H15BT="$TMP/hs-h15b/dot/init-real.sh"; H15BF=$'export DOT=1\n# no final LF'
printf '%s' "$H15BF" > "$H15BT"; chmod 640 "$H15BT"; ln -s "$H15BT" "$HINIT"
hs "$INSTALL" "$HR" >/dev/null 2>&1; hs_branch b
H15BBLK="$(sed -n '/^# >>> forgeward pre-push enforcement >>>$/,/^# <<< forgeward pre-push enforcement <<<$/p' "$H15BT")"
{ printf '%s\n' "$H15BBLK"; printf '%s' "$H15BF"; } > "$TMP/h15b-expected"
hs_push b
{ [ -L "$HINIT" ] && [ "$(readlink "$HINIT")" = "$H15BT" ] && [ "$(stat -c %a "$H15BT")" = 640 ] \
  && [ -n "$H15BBLK" ] && cmp -s "$H15BT" "$TMP/h15b-expected" \
  && [ "$RC" != 0 ] && hs_has "$OUT" 'PUSH BLOCKED'; } \
  && ok "H15b: init.sh a symlink to a 640 file -> link and mode kept, block first then foreign bytes, push refused" \
  || nok "H15b: symlinked init.sh" "rc=$RC out=$OUT"

# H16: FAILS ON f9d001b (bash read dropped the NUL byte silently).
hs_new h16; mkdir -p "$HXDG/husky"; printf 'a\0b\n' > "$HINIT"; cp "$HINIT" "$TMP/h16-before"
OUT="$(hs "$INSTALL" "$HR" 2>&1)"; RC=$?
{ [ "$RC" = 1 ] && hs_has "$OUT" 'NUL' && cmp -s "$HINIT" "$TMP/h16-before" && hs_unset_gate; } \
  && ok "H16: init.sh holding a NUL byte -> refused, file byte-identical, not opted in" \
  || nok "H16: NUL byte" "rc=$RC out=$OUT"

# H17: FAILS ON f9d001b (it created the link's target and reported success through a dangling link).
hs_new h17; mkdir -p "$HXDG/husky"; ln -s "$TMP/hs-h17/nowhere" "$HINIT"
OUT="$(hs "$INSTALL" "$HR" 2>&1)"; RC=$?
{ [ "$RC" = 1 ] && hs_has "$OUT" 'dangling' && hs_unset_gate && [ ! -e "$TMP/hs-h17/nowhere" ] \
  && [ "$(readlink "$HINIT")" = "$TMP/hs-h17/nowhere" ]; } \
  && ok "H17: dangling symlink init.sh -> refused, nothing created, not opted in" \
  || nok "H17: dangling link" "rc=$RC out=$OUT"

# H18: FAILS ON f9d001b (it wrote a relative path under the installer's cwd, which h never reads).
hs_new h18; mkdir -p "$TMP/hs-h18/cwd"
OUT="$( cd "$TMP/hs-h18/cwd" && env HOME="$HHOME" XDG_CONFIG_HOME=rel-xdg "$INSTALL" "$HR" 2>&1 )"; RC=$?
{ [ "$RC" = 1 ] && hs_has "$OUT" 'not absolute' && hs_unset_gate && [ -z "$(ls -A "$TMP/hs-h18/cwd")" ]; } \
  && ok "H18: relative XDG_CONFIG_HOME -> refused, nothing created, not opted in" \
  || nok "H18: relative init path" "rc=$RC out=$OUT"

# H19: FAILS ON f9d001b (substring match accepted commented-out copies of the three lines).
hs_new h19; sed 's/^/# /' "$HUSKY_H" > "$HR/.husky/_/h"
OUT="$(hs "$INSTALL" "$HR" 2>&1)"; RC=$?
{ [ "$RC" = 1 ] && hs_has "$OUT" 'pins h by digest' && hs_has "$OUT" "$(sha256sum < "$HR/.husky/_/h" | cut -d' ' -f1)" && hs_unset_gate && [ ! -e "$HINIT" ]; } \
  && ok "H19: Husky h with the three lines only in comments -> refused, not opted in, init.sh not created" \
  || nok "H19: commented h" "rc=$RC out=$OUT"

# H20: FAILS ON f9d001b only through the `>|` in the block's buffer (a user who moved the block below
# `set -eC` lines): under noclobber a plain `>` onto mktemp's file fails, so the refusal would carry the
# wrong message and the gated push would be refused too. TMPDIR is private so a leaked buffer shows.
hs_new h20; mkdir -p "$HXDG/husky" "$TMP/hs-h20/tmp"
hs "$INSTALL" "$HR" >/dev/null 2>&1
H20BLK="$(sed -n '/^# >>> forgeward pre-push enforcement >>>$/,/^# <<< forgeward pre-push enforcement <<<$/p' "$HINIT")"
{ printf 'set -eC\n:\n'; printf '%s\n' "$H20BLK"; } > "$HINIT"
hs_branch b
hs_push b TMPDIR="$TMP/hs-h20/tmp"
H20RC="$RC"; H20OUT="$OUT"; H20LEFT="$(ls -A "$TMP/hs-h20/tmp")"
# A second repo shares the init.sh: the first branch's commit removed the tracked repo script from this checkout.
H20INIT="$HINIT"; H20XDG="$HXDG"
hs_new h20b; HXDG="$H20XDG"; HINIT="$H20INIT"; mkdir -p "$TMP/hs-h20/tmp"
git -C "$HR" config forgeward.gate enabled; hs_branch c marker
hs_line c > "$TMP/h20-expected"
hs_push c TMPDIR="$TMP/hs-h20/tmp"
{ [ "$H20RC" != 0 ] && hs_has "$H20OUT" 'PUSH BLOCKED' && [ -z "$H20LEFT" ] \
  && [ "$RC" = 0 ] && cmp -s "$SENT" "$TMP/h20-expected"; } \
  && ok "H20: block below set -eC -> ungated push refused with PUSH BLOCKED, no buffer leaked, gated push passes the exact ref line" \
  || nok "H20: block under set -eC" "rc1=$H20RC out1=$H20OUT left=$H20LEFT rc2=$RC out2=$OUT"

# H0b/H0c: the 9.1.1 and 9.1.2 `h` files, byte-exact and WITHOUT a final LF (9.1.7's has one). A heredoc
# adds the LF, so each is written raw and then trimmed through printf; the hash is the trust check.
cat > "$HUSKY_H_911.raw" <<'HUSKY_H_911_EOF'
#!/usr/bin/env sh
# shellcheck disable=SC1090
[ "$HUSKY" = "2" ] && set -x
n=$(basename "$0")
s=$(dirname "$(dirname "$0")")/$n

[ ! -f "$s" ] && exit 0

if [ -f "$HOME/.huskyrc" ]; then
	echo "husky - '~/.huskyrc' is DEPRECATED, please move your code to ~/.config/husky/init.sh"
fi
i="${XDG_CONFIG_HOME:-$HOME/.config}/husky/init.sh"
[ -f "$i" ] && . "$i"

[ "${HUSKY-}" = "0" ] && exit 0

c=0
h() {
	[ $c = 0 ] && return
	[ $c != 0 ] && echo "husky - $n script failed (code $c)"
	[ $c = 127 ] && echo "husky - command not found in PATH=$PATH"
	exit 1
}
trap 'c=$?; h' EXIT
set -e
PATH=node_modules/.bin:$PATH
. "$s"
HUSKY_H_911_EOF
printf '%s' "$(cat "$HUSKY_H_911.raw")" > "$HUSKY_H_911"
cat > "$HUSKY_H_912.raw" <<'HUSKY_H_912_EOF'
#!/usr/bin/env sh
[ "$HUSKY" = "2" ] && set -x
n=$(basename "$0")
s=$(dirname "$(dirname "$0")")/$n

[ ! -f "$s" ] && exit 0

if [ -f "$HOME/.huskyrc" ]; then
	echo "husky - '~/.huskyrc' is DEPRECATED, please move your code to ~/.config/husky/init.sh"
fi
i="${XDG_CONFIG_HOME:-$HOME/.config}/husky/init.sh"
[ -f "$i" ] && . "$i"

[ "${HUSKY-}" = "0" ] && exit 0

export PATH=node_modules/.bin:$PATH
sh -e "$s" "$@"
c=$?

[ $c != 0 ] && echo "husky - $n script failed (code $c)"
[ $c = 127 ] && echo "husky - command not found in PATH=$PATH"
exit $c
HUSKY_H_912_EOF
printf '%s' "$(cat "$HUSKY_H_912.raw")" > "$HUSKY_H_912"
for hv in 911:c029a943acea5d6e2ddbaa271a1fb22c2da55d56b5c6fb59ca804ac9a4018708 \
          912:ae3413a8fe2b39372de48bdc9691f42055f089c0c7529834b2fb07a131585b6a; do
  hvf="$TMP/husky-h-${hv%%:*}"; hvs="$(sha256sum < "$hvf" | cut -d' ' -f1)"
  if [ "$hvs" = "${hv#*:}" ]; then
    ok "H0${hv%%:*}: the Husky 9.${hv:1:1}.${hv:2:1} 'h' fixture is byte-identical to the shipped one"
  else
    nok "H0${hv%%:*}: Husky h fixture drifted" "sha256=$hvs"
    echo "1..$((PASS+FAIL))"; echo "# pass $PASS / fail $FAIL"; exit 1
  fi
done

# H21: GREEN ON 1ebb42b BY CONSTRUCTION (wrong-fix control: all three of its grepped lines are in every
# version, so the old installer also installed). What it pins is that digest pinning did not drop a
# supported version: each of 9.1.1 / 9.1.2 / 9.1.7 installs AND a push with no marker is BLOCKED end to end.
# 9.1.1's h sources the repo script with `. "$s"` under an EXIT trap, the most different of the three.
for hv in 911 912 917; do
  case "$hv" in 917) hvf="$HUSKY_H" ;; *) hvf="$TMP/husky-h-$hv" ;; esac
  hs_new "h21-$hv"; cp "$hvf" "$HR/.husky/_/h"
  OUT="$(hs "$INSTALL" "$HR" 2>&1)"; H21RC=$?; H21OUT="$OUT"
  hs_branch b; hs_push b
  { [ "$H21RC" = 0 ] && hs_has "$H21OUT" 'enabled through Husky' \
    && [ "$(git -C "$HR" config --get forgeward.gate)" = enabled ] \
    && [ "$RC" != 0 ] && hs_has "$OUT" 'PUSH BLOCKED' && [ ! -e "$SENT" ]; } \
    && ok "H21: Husky 9.${hv:1:1}.${hv:2:1} h pinned -> installs, an unmarked push is BLOCKED" \
    || nok "H21: Husky h $hv" "install_rc=$H21RC install_out=$H21OUT push_rc=$RC push_out=$OUT"
done

# H22: PRE-FIX CONTROL (fails on 1ebb42b: it only grepped for the three lines). The 9.1.7 h with its
# HUSKY=0 exit moved above the init.sh lines still contains all three, and would skip the block under
# HUSKY=0. Digest pin: refused with the digest, nothing written.
hs_new h22
awk -v L='[ "${HUSKY-}" = "0" ] && exit 0' '$0==L {next} index($0,"if [ -f \"$HOME")==1 {print L} {print}' \
  "$HUSKY_H" > "$HR/.husky/_/h"
H22SHA="$(sha256sum < "$HR/.husky/_/h" | cut -d' ' -f1)"
OUT="$(hs "$INSTALL" "$HR" 2>&1)"; RC=$?
{ [ "$H22SHA" != 70200b200ca709b0622784f93839a5b2872333a917a09afddefd7dc2d8cdc680 ] \
  && grep -qxF 'n=$(basename "$0")' "$HR/.husky/_/h" \
  && [ "$RC" = 1 ] && hs_has "$OUT" "$H22SHA" && hs_has "$OUT" 'pins h by digest' \
  && hs_unset_gate && [ ! -e "$HINIT" ]; } \
  && ok "H22: h with the HUSKY=0 exit moved above init.sh -> refused naming its digest, nothing written" \
  || nok "H22: reordered h" "rc=$RC sha=$H22SHA out=$OUT"

# H23: PRE-FIX CONTROL (fails on 1ebb42b: mv -f replaced a file that appeared after the existence check).
# Deterministic race: a mktemp shim creates the destination init.sh with foreign content the moment the
# installer asks for its temp file, then runs the real mktemp.
hs_new h23; mkdir -p "$TMP/hs-h23/shim"
printf '#!/bin/sh\nfor a in "$@"; do case "$a" in *.init.sh.forgeward*) d="${a%%/*}"; [ -e "$d/init.sh" ] || printf "FOREIGN\\n" > "$d/init.sh" ;; esac; done\nexec %s "$@"\n' "$(command -v mktemp)" > "$TMP/hs-h23/shim/mktemp"
chmod +x "$TMP/hs-h23/shim/mktemp"
OUT="$(hs env PATH="$TMP/hs-h23/shim:$PATH" "$INSTALL" "$HR" 2>&1)"; RC=$?
{ [ "$RC" = 1 ] && hs_has "$OUT" 'appeared while installing' && [ "$(cat "$HINIT")" = FOREIGN ] \
  && [ "$(wc -c < "$HINIT" | tr -d ' ')" = 8 ] && hs_unset_gate \
  && [ -z "$(ls -A "$HXDG/husky" | grep -v '^init.sh$')" ]; } \
  && ok "H23: init.sh appearing mid-install -> refused, foreign bytes intact, no temp left, not opted in" \
  || nok "H23: publish race" "rc=$RC out=$OUT"

# H24: PRE-FIX CONTROL (fails on 1ebb42b: it printed success while the worktree config disabled the gate).
hs_new h24
git -C "$HR" config extensions.worktreeConfig true
git -C "$HR" config --worktree forgeward.gate disabled
OUT="$(hs "$INSTALL" "$HR" 2>&1)"; RC=$?
{ [ "$RC" = 1 ] && hs_has "$OUT" "forgeward.gate reads 'disabled'" && hs_has "$OUT" 'nothing enforces' \
  && ! hs_has "$OUT" 'enabled through Husky' && grep -qxF '# >>> forgeward pre-push enforcement >>>' "$HINIT"; } \
  && ok "H24: worktree config overrides forgeward.gate -> exit 1 with the read-back message, no success banner" \
  || nok "H24: gate read-back" "rc=$RC out=$OUT"

# H25: PRE-FIX CONTROL (fails on 1ebb42b: the newline-ending link target lost its LF, so the block was
# written into the file named `real`).
hs_new h25; mkdir -p "$HXDG/husky"
printf 'export NL=1\n' > "$HXDG/husky/"$'real\n'; printf 'FOREIGN\n' > "$HXDG/husky/real"
ln -s $'real\n' "$HINIT"
OUT="$(hs "$INSTALL" "$HR" 2>&1)"; RC=$?
{ [ "$RC" = 0 ] && grep -qxF '# >>> forgeward pre-push enforcement >>>' "$HXDG/husky/"$'real\n' \
  && grep -qxF 'export NL=1' "$HXDG/husky/"$'real\n' && [ "$(cat "$HXDG/husky/real")" = FOREIGN ] \
  && [ "$(wc -c < "$HXDG/husky/real" | tr -d ' ')" = 8 ] && [ -L "$HINIT" ]; } \
  && ok "H25: init.sh link to a newline-ending name -> block lands in that file, the file named real is untouched" \
  || nok "H25: newline link target" "rc=$RC out=$OUT"

# H26: PRE-FIX CONTROL (fails on 1ebb42b: it fell to the plain path and wrote a hook into .husky/_).
hs_new h26; rm -f "$HR/.husky/_/pre-push"
OUT="$(hs "$INSTALL" "$HR" 2>&1)"; RC=$?
{ [ "$RC" = 1 ] && hs_has "$OUT" 'no pre-push stub' && hs_has "$OUT" 'npm install' \
  && [ ! -e "$HR/.husky/_/pre-push" ] && hs_unset_gate && [ ! -e "$HINIT" ]; } \
  && ok "H26: known h and no pre-push stub -> refused, .husky/_/pre-push still absent, not opted in" \
  || nok "H26: missing stub" "rc=$RC out=$OUT"

# H27: PRE-FIX CONTROL (fails on 1ebb42b, which wrote a plain hook or offered the add-inside line).
hs_new h27; printf '\necho extra\n' >> "$HR/.husky/_/pre-push"
H27BEFORE="$(git hash-object "$HR/.husky/_/pre-push")"
OUT="$(hs "$INSTALL" "$HR" 2>&1)"; RC=$?
{ [ "$RC" = 1 ] && hs_has "$OUT" 'stub was modified' && ! hs_has "$OUT" 'add inside that hook' \
  && [ "$(git hash-object "$HR/.husky/_/pre-push")" = "$H27BEFORE" ] && hs_unset_gate && [ ! -e "$HINIT" ]; } \
  && ok "H27: known h and a stub with an extra line -> refused, no 'add inside that hook' line, stub untouched" \
  || nok "H27: modified stub" "rc=$RC out=$OUT"

# H28: PRE-FIX CONTROL (fails on 1ebb42b: `$(cat)` drops the NUL, so 40 bytes read as the 39-byte stub).
hs_new h28
{ printf '#!/usr/bin/env sh\n. "$(dirname "$0")/h"'; printf '\0'; } > "$HR/.husky/_/pre-push"
OUT="$(hs "$INSTALL" "$HR" 2>&1)"; RC=$?
{ [ "$(wc -c < "$HR/.husky/_/pre-push" | tr -d ' ')" = 40 ] \
  && [ "$RC" = 1 ] && hs_has "$OUT" 'stub was modified' && hs_unset_gate && [ ! -e "$HINIT" ]; } \
  && ok "H28: the exact stub plus a NUL byte -> not Husky's stub, refused" \
  || nok "H28: NUL in stub" "rc=$RC out=$OUT"

# H29: MUST-NOT-FIRE CONTROL (green on 1ebb42b and on master): a non-Husky hooks dir holding an unrelated
# file named h and no pre-push still takes the plain install.
hs_new h29; H29D="$TMP/hs-h29/hooks"; mkdir -p "$H29D"; echo 'unrelated' > "$H29D/h"
git -C "$HR" config core.hooksPath "$H29D"
OUT="$(hs "$INSTALL" "$HR" 2>&1)"; RC=$?
{ [ "$RC" = 0 ] && grep -qF '# forgeward-pre-push enforcement' "$H29D/pre-push" && [ -x "$H29D/pre-push" ] \
  && [ "$(git -C "$HR" config --get forgeward.gate)" = enabled ] && [ ! -e "$HINIT" ] \
  && ! hs_has "$OUT" 'pins h by digest'; } \
  && ok "H29: unrelated file named h in a non-Husky hooks dir -> plain install unchanged" \
  || nok "H29: plain path with stray h" "rc=$RC out=$OUT"

# H30: PRE-FIX CONTROL (fails on 1ebb42b, which took the plain path's foreign-hook refusal and offered the
# add-inside line for a file Husky regenerates). Husky 9.1.0's layout: 9.1.1's h beside a `${0%/*}/h`
# stub. Reinstalling would write that stub again, so the refusal must name 9.1.0 and the upgrade.
hs_new h30; cp "$HUSKY_H_911" "$HR/.husky/_/h"
printf '#!/usr/bin/env sh\n. "${0%%/*}/h"' > "$HR/.husky/_/pre-push"
H30BEFORE="$(git hash-object "$HR/.husky/_/pre-push")"
OUT="$(hs "$INSTALL" "$HR" 2>&1)"; RC=$?
{ grep -qF '${0%/*}/h' "$HR/.husky/_/pre-push" \
  && [ "$RC" = 1 ] && hs_has "$OUT" 'Husky 9.1.0' && hs_has "$OUT" 'upgrade to 9.1.1' \
  && ! hs_has "$OUT" 'add inside that hook' \
  && [ "$(git hash-object "$HR/.husky/_/pre-push")" = "$H30BEFORE" ] && hs_unset_gate && [ ! -e "$HINIT" ]; } \
  && ok "H30: Husky 9.1.0 layout -> refused with upgrade advice, no 'add inside that hook' line, not opted in" \
  || nok "H30: Husky 9.1.0" "rc=$RC out=$OUT"

# H23b/H23c: PRE-FIX CONTROL (fails on 68dd1c2: `ln` linked the temp file INSIDE a directory that appeared at
# init.sh, and the stray copy stayed there). H23's deterministic race, with a directory and a link to one.
for h23v in dir link; do
  hs_new "h23$h23v"; mkdir -p "$TMP/hs-h23$h23v/shim" "$TMP/hs-h23$h23v/elsewhere"
  cat > "$TMP/hs-h23$h23v/shim/mktemp" <<SHIM
#!/bin/sh
for a in "\$@"; do case "\$a" in *.init.sh.forgeward*) d="\${a%/*}"
  if [ ! -e "\$d/init.sh" ]; then
    if [ "$h23v" = dir ]; then mkdir "\$d/init.sh"; else ln -s "$TMP/hs-h23$h23v/elsewhere" "\$d/init.sh"; fi
  fi ;; esac; done
exec $(command -v mktemp) "\$@"
SHIM
  chmod +x "$TMP/hs-h23$h23v/shim/mktemp"
  OUT="$(hs env PATH="$TMP/hs-h23$h23v/shim:$PATH" "$INSTALL" "$HR" 2>&1)"; RC=$?
  { [ "$RC" = 1 ] && hs_has "$OUT" 'appeared while installing' && [ -d "$HINIT" ] \
    && [ -z "$(ls -A "$HINIT")" ] && [ -z "$(ls -A "$HXDG/husky" | grep -v '^init.sh$')" ] && hs_unset_gate; } \
    && ok "H23-$h23v: a $h23v appearing at init.sh mid-install -> refused, nothing left inside it or beside it" \
    || nok "H23-$h23v: publish race into a $h23v" "rc=$RC out=$OUT contents=$(ls -A "$HINIT" 2>&1)"
done

# H25b: PRE-FIX CONTROL (fails on 68dd1c2: dirname dropped the LF of an intermediate directory, so a chain that
# dangles resolved to the unrelated dir/real, which the installer rewrote).
hs_new h25b; mkdir -p "$HXDG/husky/"$'dir\n' "$HXDG/husky/dir"
ln -s real "$HXDG/husky/"$'dir\n/next'; printf 'FOREIGN\n' > "$HXDG/husky/dir/real"
ln -s $'dir\n/next' "$HINIT"
OUT="$(hs "$INSTALL" "$HR" 2>&1)"; RC=$?
{ [ "$RC" = 1 ] && hs_has "$OUT" 'dangling symlink' && [ "$(cat "$HXDG/husky/dir/real")" = FOREIGN ] \
  && [ "$(wc -c < "$HXDG/husky/dir/real" | tr -d ' ')" = 8 ] && [ ! -e "$HXDG/husky/"$'dir\n/real' ] \
  && [ -z "$(ls -A "$HXDG/husky/dir" | grep -v '^real$')" ] && hs_unset_gate; } \
  && ok "H25b: chain through a newline-ending directory that dangles -> refused, the unrelated dir/real untouched" \
  || nok "H25b: dangling chain through newline dir" "rc=$RC out=$OUT"

# H25c: PRE-FIX CONTROL (fails on 68dd1c2, which resolved to dir/real and then refused on the -ef check). The
# same chain with its real target present: the block lands in dir<LF>/real and dir/real keeps its bytes.
hs_new h25c; mkdir -p "$HXDG/husky/"$'dir\n' "$HXDG/husky/dir"
ln -s real "$HXDG/husky/"$'dir\n/next'; printf 'FOREIGN\n' > "$HXDG/husky/dir/real"
printf 'export NL=2\n' > "$HXDG/husky/"$'dir\n/real'
ln -s $'dir\n/next' "$HINIT"
OUT="$(hs "$INSTALL" "$HR" 2>&1)"; RC=$?
{ [ "$RC" = 0 ] && grep -qxF '# >>> forgeward pre-push enforcement >>>' "$HXDG/husky/"$'dir\n/real' \
  && grep -qxF 'export NL=2' "$HXDG/husky/"$'dir\n/real' && [ "$(cat "$HXDG/husky/dir/real")" = FOREIGN ] \
  && [ -L "$HINIT" ] && [ -L "$HXDG/husky/"$'dir\n/next' ]; } \
  && ok "H25c: chain through a newline-ending directory -> block lands in its real target, dir/real untouched" \
  || nok "H25c: chain through newline dir" "rc=$RC out=$OUT"

# H26b: PRE-FIX CONTROL (fails on 68dd1c2: an h it could not hash read as "not Husky's", so a missing stub fell to
# the plain path, which wrote a hook into .husky/_). Both hash tools fail here.
hs_new h26b; rm -f "$HR/.husky/_/pre-push"; mkdir -p "$TMP/hs-h26b/shim"
printf '#!/bin/sh\nexit 1\n' > "$TMP/hs-h26b/shim/sha256sum"; cp "$TMP/hs-h26b/shim/sha256sum" "$TMP/hs-h26b/shim/shasum"
chmod +x "$TMP/hs-h26b/shim/sha256sum" "$TMP/hs-h26b/shim/shasum"
OUT="$(hs env PATH="$TMP/hs-h26b/shim:$PATH" "$INSTALL" "$HR" 2>&1)"; RC=$?
{ [ "$RC" = 1 ] && hs_has "$OUT" 'could not be hashed' && [ ! -e "$HR/.husky/_/pre-push" ] \
  && hs_unset_gate && [ ! -e "$HINIT" ]; } \
  && ok "H26b: h that cannot be hashed and no stub -> refused, nothing written into .husky/_" \
  || nok "H26b: unhashable h" "rc=$RC out=$OUT"

# H31: PRE-FIX CONTROL (fails on 68dd1c2: with GIT_CONFIG set, the opt-in and its read-back both used that file,
# so the installer reported enforcement while the repo's own config was never opted in).
hs_new h31
OUT="$(hs env GIT_CONFIG="$TMP/hs-h31/alt" "$INSTALL" "$HR" 2>&1)"; RC=$?
{ [ "$RC" = 1 ] && hs_has "$OUT" 'GIT_CONFIG is set' && ! hs_has "$OUT" 'enabled through Husky' \
  && hs_unset_gate && [ ! -e "$HINIT" ] && [ ! -e "$TMP/hs-h31/alt" ]; } \
  && ok "H31: GIT_CONFIG set -> refused before writing, the repo is not opted in" \
  || nok "H31: GIT_CONFIG" "rc=$RC out=$OUT"

# H31b: PRE-FIX CONTROL (fails on 83eb216, which tested for a non-empty GIT_CONFIG and so rewrote the shared
# init.sh before the empty-named config file failed the write). An existing foreign init.sh keeps its bytes.
hs_new h31b; mkdir -p "$HXDG/husky"; printf 'export KEEP=1\n' > "$HINIT"
OUT="$(hs env GIT_CONFIG= "$INSTALL" "$HR" 2>&1)"; RC=$?
{ [ "$RC" = 1 ] && hs_has "$OUT" 'GIT_CONFIG is set' && [ "$(cat "$HINIT")" = 'export KEEP=1' ] \
  && [ "$(wc -c < "$HINIT" | tr -d ' ')" = 14 ] && hs_unset_gate; } \
  && ok "H31b: GIT_CONFIG set but empty -> refused, the existing init.sh byte-identical" \
  || nok "H31b: empty GIT_CONFIG" "rc=$RC out=$OUT"

# H24b: PRE-FIX CONTROL (fails on 83eb216: a command-scope GIT_CONFIG_COUNT override satisfied the read-back,
# while every ordinary push sees the worktree config's `disabled`).
hs_new h24b
git -C "$HR" config extensions.worktreeConfig true
git -C "$HR" config --worktree forgeward.gate disabled
OUT="$(hs env GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=forgeward.gate GIT_CONFIG_VALUE_0=enabled "$INSTALL" "$HR" 2>&1)"; RC=$?
{ [ "$RC" = 1 ] && hs_has "$OUT" "forgeward.gate reads 'disabled'" && ! hs_has "$OUT" 'enabled through Husky'; } \
  && ok "H24b: a GIT_CONFIG_COUNT override hiding a disabled worktree gate -> exit 1, no success banner" \
  || nok "H24b: command-scope override" "rc=$RC out=$OUT"

# H26c: PRE-FIX CONTROL (fails on 83eb216: dirname dropped the hooks directory's trailing LF, so the probe looked
# for h in the wrong directory and the missing stub fell to the plain path).
hs_new h26c; mv "$HR/.husky/_" "$HR/.husky/"$'_\n'; rm -f "$HR/.husky/"$'_\n/pre-push'
git -C "$HR" config core.hooksPath .husky/$'_\n'
OUT="$(hs "$INSTALL" "$HR" 2>&1)"; RC=$?
{ [ "$RC" = 1 ] && hs_has "$OUT" 'no pre-push stub' && [ ! -e "$HR/.husky/"$'_\n/pre-push' ] \
  && [ ! -e "$HR/.husky/_/pre-push" ] && hs_unset_gate && [ ! -e "$HINIT" ]; } \
  && ok "H26c: newline-ending Husky hook dir with no stub -> refused, nothing written" \
  || nok "H26c: newline hooks dir" "rc=$RC out=$OUT"

# H32: PRE-FIX CONTROL (fails on 83eb216: git reports the hook path with symlinks resolved, so the installer found
# the shared directory's pre-push and reported success, while git runs .husky/_/pre-push and h looks for the
# repo's own .husky/pre-push, which is absent, and exits before init.sh).
hs_new h32; H32S="$TMP/hs-h32/shared"; mkdir -p "$H32S"
mv "$HR/.husky/_" "$H32S/_"; ln -s "$H32S/_" "$HR/.husky/_"
mv "$HR/.husky/pre-push" "$H32S/pre-push"
OUT="$(hs "$INSTALL" "$HR" 2>&1)"; RC=$?
{ [ "$RC" = 1 ] && hs_has "$OUT" 'reached through a symlink' && hs_unset_gate && [ ! -e "$HINIT" ]; } \
  && ok "H32: symlinked .husky/_ whose target's parent holds the pre-push -> refused, not opted in" \
  || nok "H32: symlinked hooks dir" "rc=$RC out=$OUT"

# H32b: MUST-NOT-FIRE CONTROL (green on 83eb216 too): a symlinked .husky (not _) keeps both parents in one place,
# so the install goes ahead.
hs_new h32b; H32BS="$TMP/hs-h32b/shared"; mkdir -p "$H32BS"
mv "$HR/.husky" "$H32BS/.husky"; ln -s "$H32BS/.husky" "$HR/.husky"
OUT="$(hs "$INSTALL" "$HR" 2>&1)"; RC=$?
{ [ "$RC" = 0 ] && hs_has "$OUT" 'enabled through Husky' && grep -qxF '# >>> forgeward pre-push enforcement >>>' "$HINIT"; } \
  && ok "H32b: symlinked .husky directory -> installs as usual" \
  || nok "H32b: symlinked .husky" "rc=$RC out=$OUT"

# P28/P29: real-engine positive and negative controls when Gitleaks is installed. This
# is intentionally optional because Gitleaks remains a user-machine optional dependency;
# the mock assertions above keep CI deterministic and non-vacuous when it is absent.
REAL_GITLEAKS="$(PATH="$ORIGINAL_PATH" command -v gitleaks 2>/dev/null || true)"
if [ -n "$REAL_GITLEAKS" ]; then
  PATH="$ORIGINAL_PATH" pp "$R" "refs/heads/secret-new $SHA_SECRET_NEW refs/heads/secret-new $ZERO"$'\n'
  { [ "$RC" = 1 ] \
    && { case "$OUT" in *github-pat*'preview=[REDACTED]'*) true ;; *) false ;; esac; } \
    && { case "$OUT" in *"$PAT"*) false ;; *) true ;; esac; }; } \
    && ok "real Gitleaks: generated GitHub PAT fixture -> BLOCKED without value disclosure" \
    || nok "real Gitleaks positive control" "rc=$RC output-shape-wrong-or-secret-leaked"

  PATH="$ORIGINAL_PATH" pp "$R" "refs/heads/benign-fixtures $SHA_BENIGN refs/heads/benign-fixtures $(git -C "$R" rev-parse main)"$'\n'
  [ "$RC" = 0 ] && [ -z "$OUT" ] \
    && ok "real Gitleaks: required benign fixtures -> ALLOWED silently" \
    || nok "real Gitleaks benign fixtures" "rc=$RC out=$OUT"

  # A repository .gitleaksignore can suppress the raw scanner and must not suppress
  # Forgeward's independent guard. The raw leg proves the fingerprint is effective;
  # without it, a malformed ignore fixture would make the Forgeward assertion vacuous.
  git -C "$R" checkout -qb repo-suppression main
  mkdir -p "$R/src"; printf '%s\n' "$PAT" > "$R/src/token.txt"
  git -C "$R" add src/token.txt; git -C "$R" commit -qm "credential before repo ignore"
  SUPPRESSED_COMMIT="$(git -C "$R" rev-parse HEAD)"
  printf '%s:src/token.txt:github-pat:1\n' "$SUPPRESSED_COMMIT" > "$R/.gitleaksignore"
  git -C "$R" add .gitleaksignore; git -C "$R" commit -qm "repository scanner suppression"
  SHA_SUPPRESSION="$(git -C "$R" rev-parse HEAD)"
  ( cd "$R" && write_marker main testing,compliance,security >/dev/null )
  RAW_SUPPRESSION="$(cd "$R" && "$REAL_GITLEAKS" git \
    --log-opts="main..$SHA_SUPPRESSION" --no-banner --redact \
    --report-format=json --report-path=- . 2>&1)"; RAW_SUPPRESSION_RC=$?
  case "$RAW_SUPPRESSION" in *"$PAT"*) CAPTURE_LEAK=1 ;; esac
  PATH="$ORIGINAL_PATH" pp "$R" "refs/heads/repo-suppression $SHA_SUPPRESSION refs/heads/repo-suppression $(git -C "$R" rev-parse main)"$'\n'
  { [ "$RAW_SUPPRESSION_RC" = 0 ] && [ "$RC" = 1 ] \
    && { case "$OUT" in *github-pat*src/token.txt:1*) true ;; *) false ;; esac; }; } \
    && ok "real Gitleaks: repository .gitleaksignore suppresses raw scan but cannot suppress Forgeward" \
    || nok "independent Gitleaks ignore path" "raw_rc=$RAW_SUPPRESSION_RC hook_rc=$RC output-shape-wrong"
else
  ok "real Gitleaks positive control SKIPPED (optional scanner not installed; mock integration assertions ran)"
  ok "real Gitleaks benign fixtures SKIPPED (optional scanner not installed; mock integration assertions ran)"
  ok "real Gitleaks repository-ignore control SKIPPED (optional scanner not installed; explicit ignore argv still asserted by mock)"
fi

# P30..P39 -- a PASS is accepted only while the gate run that wrote it is still the latest
# on the commit it reviewed, and never for a pushed commit that a gate run has started on
# unless it is that commit (`run_is_current`, 0.31.0). The same cases as F2-F10 in
# test/gate-test.sh, driven through this, the enforced hook. Every refusal is built with
# the marker still ON DISK and its diff hash still matching, so what refuses it is the
# run file. P31-P37 are PRE-FIX controls: 6e11899's hook allows each push. P30, P38 and
# P39 are positive controls, and P38/P39 the WRONG-FIX controls for refusing any pushed
# commit other than the reviewed one. Mutation-checked: with run_is_current made to
# always succeed, P31-P37 go red while P30, P38 and P39 stay green.
RX="$TMP/repo-run"; git init -q "$RX"
( cd "$RX"; git config user.email t@t.t; git config user.name t; git config commit.gpgsign false
  git config forgeward.gate enabled
  echo base > a.txt; git add -A; git commit -qm base; git branch -M main
  git checkout -qb x; echo 'const x = 1;' > x.js; git add -A; git commit -qm x ) >/dev/null 2>&1
XB="$(git -C "$RX" rev-parse main)"; XC="$(git -C "$RX" rev-parse refs/heads/x)"
XCOMMON="$(git -C "$RX" rev-parse --path-format=absolute --git-common-dir)"
XMD="$XCOMMON/forgeward-gate-markers"; XRUNS="$XCOMMON/forgeward-gate-runs"
# xgate <commit>: a gate run on <commit> from the current checkout that PASSes -- revoke
# (which mints the run; XRUN keeps its id), then the write with that id.
xgate() {
  XRUN="$(cd "$RX" && "$WRITE" --revoke "$1" 2>/dev/null | sed -n 's/^RUN_ID=//p')"
  ( cd "$RX" && "$WRITE" main privacy,compliance,security "$XB" "$1" "$XRUN" full ) >/dev/null 2>&1
}
xrevoke() { ( cd "$RX" && "$WRITE" --revoke "$1" ) >/dev/null 2>&1; }
xpush() { pp "$RX" "refs/heads/$1 $2 refs/heads/$1 $RSHA"$'\n'; }   # xpush <remote-branch> <sha>
xblocked() { # xblocked <remote-branch> <sha>: refused as ungated, naming the ref
  [ "$RC" = 1 ] && case "$OUT" in *"have not passed /forgeward:gate"*"  - $1 @ ${2:0:12}"*) true ;; *) false ;; esac
}
xset() { # xset <marker> <key> [<json-value>]: rewrite one field of a fixture marker; no value deletes it
  python3 -I -c 'import json,sys
p,k=sys.argv[1],sys.argv[2]; d=json.load(open(p))
if len(sys.argv)>3: d[k]=json.loads(sys.argv[3])
else: d.pop(k,None)
open(p,"w").write(json.dumps(d,indent=2)+"\n")' "$@"
}

# P30 (positive control, case j): a plain PASS from the latest run on the pushed commit.
xgate "$XC"; xpush x "$XC"
[ "$RC" = 0 ] && [ -f "$XMD/x.json" ] \
  && ok "P30: a PASS from the latest gate run on the pushed commit -> ALLOWED" \
  || nok "P30: a current PASS was refused" "rc=$RC out=$OUT"

# P31 (PRE-FIX control, case a): a killed writer's marker restored after a newer run's
# revoke deleted it -- the same bytes, so the same diff hash.
cp "$XMD/x.json" "$TMP/p31.json"; xrevoke "$XC"
p31_deleted=0; [ -e "$XMD/x.json" ] || p31_deleted=1
cp "$TMP/p31.json" "$XMD/x.json"; xpush x "$XC"
[ "$p31_deleted" = 1 ] && xblocked x "$XC" \
  && ok "P31: a marker restored after a newer run started on its commit -> BLOCKED" \
  || nok "P31: a superseded run's marker authorized the push" "deleted=$p31_deleted rc=$RC out=$OUT"

# P35 (PRE-FIX control, case e): a schema-4 marker has no run_id; refused even while the
# run that wrote it is current -- the upgrade path costs one re-gate.
xgate "$XC"; xset "$XMD/x.json" run_id; xset "$XMD/x.json" schema 4; xpush x "$XC"
[ "$(cat "$XRUNS/$XC" 2>/dev/null)" = "$XRUN" ] && xblocked x "$XC" \
  && ok "P35: a schema-4 marker (no run_id) -> BLOCKED" \
  || nok "P35: a marker without run_id authorized the push" "rc=$RC out=$OUT"

# P36 (PRE-FIX control, case f): the run file is gone, as after a by-hand delete.
xgate "$XC"; rm -f "$XRUNS/$XC"; xpush x "$XC"
[ -f "$XMD/x.json" ] && xblocked x "$XC" \
  && ok "P36: a marker whose run file is missing -> BLOCKED" \
  || nok "P36: a marker with no run file authorized the push" "rc=$RC out=$OUT"

# P38 (positive and WRONG-FIX control, case h): the /ship flow. A VERSION-only commit
# after the PASS has the same diff and no gate run of its own, so the PASS still holds.
xgate "$XC"
( cd "$RX" && echo 1.0.1 > VERSION && git add VERSION && git commit -qm "chore: bump version" ) >/dev/null 2>&1
XV="$(git -C "$RX" rev-parse HEAD)"; xpush x "$XV"
[ "$XV" != "$XC" ] && [ ! -e "$XRUNS/$XV" ] && [ "$RC" = 0 ] \
  && ok "P38: a VERSION-only commit after the PASS, with no gate run of its own -> ALLOWED (the /ship flow)" \
  || nok "P38: the /ship version bump was refused" "rc=$RC out=$OUT"

# P37 (PRE-FIX control, case g): a malformed run_id or reviewed_head is refused, and no
# file outside forgeward-gate-runs/ is read. Each case PLANTS the file the bad value
# would name, holding the id it would need, so only the shape check stands between it
# and an accept; `../planted` names a file one level up. The tip is P38's VERSION commit,
# which has no run file, so nothing else can refuse it. The unmodified marker is the
# control.
cp "$XMD/x.json" "$TMP/p37.json"
xpush x "$XV"; p37_ctl=$RC
XUP="$(printf '%s' "$XC" | tr 'a-f' 'A-F')"; XRUP="$(printf '%s' "$XRUN" | tr 'a-f' 'A-F')"
p37_fail=""
p37() { # p37 <label> <key> <value> <plant-path> <plant-line>
  cp "$TMP/p37.json" "$XMD/x.json"; xset "$XMD/x.json" "$2" "\"$3\""
  printf '%s\n' "$5" > "$4"
  xpush x "$XV"; xblocked x "$XV" || p37_fail="$p37_fail $1"
  rm -f "$4"; printf '%s\n' "$XRUN" > "$XRUNS/$XC"
}
p37 head-dotdot reviewed_head ../planted "$XCOMMON/planted" "$XRUN"
p37 head-upper reviewed_head "$XUP" "$XRUNS/$XUP" "$XRUN"
p37 head-short reviewed_head "${XC:0:12}" "$XRUNS/${XC:0:12}" "$XRUN"
p37 run-upper run_id "$XRUP" "$XRUNS/$XC" "$XRUP"
p37 run-short run_id "${XRUN:0:12}" "$XRUNS/$XC" "${XRUN:0:12}"
cp "$TMP/p37.json" "$XMD/x.json"
[ "$p37_ctl" = 0 ] && [ -z "$p37_fail" ] \
  && ok "P37: a run_id or reviewed_head that is not a full lowercase id -> BLOCKED, even with the file it names planted" \
  || nok "P37: a malformed run_id or reviewed_head authorized the push" "control=$p37_ctl accepted:$p37_fail"

# P33 (PRE-FIX control, case c): the same diff on another commit. PASS on x at C1; C2 is
# C1 with a reworded message. Pushed to remote `x`, C2 is first authorized by x's marker
# through the destination-name lookup (the control); a gate run then starts on C2 (and
# FAILs) while x is still at C1, which never visits x.json; then x moves to C2.
( cd "$RX" && git checkout -q main && git branch -f x "$XC" && git checkout -q x ) >/dev/null 2>&1
xgate "$XC"
( cd "$RX" && git checkout -qb x2 && git commit -q --amend -m "x (reworded)" ) >/dev/null 2>&1
XC2="$(git -C "$RX" rev-parse refs/heads/x2)"
xpush x "$XC2"; p33_before=$RC
xrevoke "$XC2"; xpush x "$XC2"; p33_dest=$RC; p33_dest_out=$OUT
git -C "$RX" branch -f x "$XC2" >/dev/null 2>&1; xpush x "$XC2"
[ "$XC2" != "$XC" ] && [ "$p33_before" = 0 ] && [ "$p33_dest" = 1 ] && [ -f "$XMD/x.json" ] \
  && case "$p33_dest_out" in *"  - x @ ${XC2:0:12}"*) true ;; *) false ;; esac \
  && xblocked x "$XC2" \
  && ok "P33: a PASS for one commit no longer authorizes another with the same diff once a gate run started there, by either name" \
  || nok "P33: a PASS crossed onto a commit with its own gate run" "before=$p33_before dest=$p33_dest rc=$RC out=$OUT"

# P34 (PRE-FIX control, case d): a PASS written on a detached HEAD (key `HEAD`), which
# this hook reads for a push to a branch named `HEAD`; then a newer run on that commit
# started from a branch checkout, which never visits that key.
( cd "$RX" && git checkout -qb dx main && echo d > d.js && git add -A && git commit -qm d \
   && git checkout -q --detach ) >/dev/null 2>&1
XDC="$(git -C "$RX" rev-parse HEAD)"
xgate "$XDC"; xpush HEAD "$XDC"; p34_before=$RC
( cd "$RX" && git checkout -q dx ) >/dev/null 2>&1
xrevoke "$XDC"; xpush HEAD "$XDC"
[ "$p34_before" = 0 ] && [ -f "$XMD/HEAD.json" ] && xblocked HEAD "$XDC" \
  && ok "P34: a detached-HEAD PASS is BLOCKED once a newer run starts on its commit, with HEAD.json still on disk" \
  || nok "P34: a detached-HEAD PASS outlived a newer run" "before=$p34_before rc=$RC out=$OUT"

# P32 (PRE-FIX control, case b): a branch and a same-named tag, so the PASS lands at
# heads/<name>.json, the spelling this hook enumerates; the tag is deleted, a newer run's
# revoke looks only under the bare name, and the tag comes back.
( cd "$RX" && git checkout -qb feature main && echo f > f.js && git add -A && git commit -qm feature \
   && git tag feature ) >/dev/null 2>&1
XFC="$(git -C "$RX" rev-parse refs/heads/feature)"
xgate "$XFC"; xpush feature "$XFC"; p32_before=$RC
p32_written=0; [ -f "$XMD/heads/feature.json" ] && p32_written=1
git -C "$RX" tag -d feature >/dev/null 2>&1; xrevoke "$XFC"; git -C "$RX" tag feature "$XFC" >/dev/null 2>&1
xpush feature "$XFC"
[ "$p32_written" = 1 ] && [ "$p32_before" = 0 ] && [ -f "$XMD/heads/feature.json" ] && xblocked feature "$XFC" \
  && ok "P32: a PASS under the heads/<name> spelling is BLOCKED once a newer run starts on its commit" \
  || nok "P32: the stale heads/<name> PASS authorized the push" "written=$p32_written before=$p32_before rc=$RC out=$OUT"

# P39 (positive and WRONG-FIX control, case i): a sibling branch at the same commit as a
# current PASS, with no marker of its own.
( cd "$RX" && git checkout -qb s1 main && echo s > s.js && git add -A && git commit -qm s ) >/dev/null 2>&1
XSC="$(git -C "$RX" rev-parse refs/heads/s1)"
xgate "$XSC"; git -C "$RX" branch s2 "$XSC" >/dev/null 2>&1; xpush s2 "$XSC"
[ "$RC" = 0 ] && [ ! -e "$XMD/s2.json" ] \
  && ok "P39: a sibling branch at the same commit as a current PASS -> ALLOWED" \
  || nok "P39: a sibling of a current PASS was refused" "rc=$RC out=$OUT"
git -C "$RX" checkout -q main >/dev/null 2>&1

# P40: the enforced hook reads a marker ONCE (F12 in test/gate-test.sh drives the
# reminder through the same fixture). A scratch copy of scripts/ whose
# forgeward-diff-hash.sh FIRST moves a prepared marker over a named one, THEN execs the
# real helper, so the swap lands between the reads of .diff_hash and .run_id with no
# sleep. PASS on ship at C (M1); a VERSION-only C2 on top, same diff; a second run on C
# makes M1's run stale; M2 is a current PASS for a DIFFERENT diff (D, on d). Leg 1 (M1
# alone) and leg 2 (M2 in place before the push) are controls; leg 3 (M1 in place, M2
# swapped in mid-check) is the PRE-FIX control -- e9ab0e0's hook takes M1's hash and M2's
# run and ALLOWS the push; leg 4 is the positive control, a current PASS swapped for an
# identical copy of itself. A `.fired` file proves each swap really ran. Mutation-checked:
# handing run_is_current the marker PATH instead of the copy turns leg 3 red.
SW="$TMP/swap"; mkdir -p "$SW/scripts"
cp -p "$PLUGIN"/scripts/*.sh "$SW/scripts/"
mv "$SW/scripts/forgeward-diff-hash.sh" "$SW/scripts/real-diff-hash.sh"
cat > "$SW/scripts/forgeward-diff-hash.sh" <<'SWEOF'
#!/usr/bin/env bash
if [ -n "${FORGEWARD_SWAP_FROM:-}" ] && [ -f "$FORGEWARD_SWAP_FROM" ]; then
  mv -f "$FORGEWARD_SWAP_FROM" "$FORGEWARD_SWAP_TO" && : > "$FORGEWARD_SWAP_FROM.fired"
fi
exec "$(dirname "$0")/real-diff-hash.sh" "$@"
SWEOF
chmod +x "$SW/scripts/forgeward-diff-hash.sh"
SR="$TMP/swaprepo"; git init -q "$SR"
( cd "$SR"; git config user.email t@t.t; git config user.name t; git config commit.gpgsign false
  git config forgeward.gate enabled
  echo 0.1.0 > VERSION; echo base > a.txt; git add -A; git commit -qm base; git branch -M main
  git checkout -qb ship; echo 'const s = 1;' > s.js; git add -A; git commit -qm feat ) >/dev/null 2>&1
SB="$(git -C "$SR" rev-parse main)"; SC="$(git -C "$SR" rev-parse HEAD)"
SMD="$(git -C "$SR" rev-parse --path-format=absolute --git-common-dir)/forgeward-gate-markers"
sgate() { # sgate <commit>: a passing gate run on <commit> from the current checkout
  local run
  run="$(cd "$SR" && "$WRITE" --revoke "$1" 2>/dev/null | sed -n 's/^RUN_ID=//p')"
  ( cd "$SR" && "$WRITE" main privacy,compliance,security "$SB" "$1" "$run" full ) >/dev/null 2>&1
}
sgate "$SC"
( cd "$SR" && echo 0.2.0 > VERSION && git commit -qam 'chore: bump version' ) >/dev/null 2>&1
SC2="$(git -C "$SR" rev-parse HEAD)"
cp "$SMD/ship.json" "$TMP/p40.m1"
( cd "$SR" && "$WRITE" --revoke "$SC" ) >/dev/null 2>&1
( cd "$SR" && git checkout -qb d main && echo 'const d = 1;' > d.js && git add -A && git commit -qm d ) >/dev/null 2>&1
SD="$(git -C "$SR" rev-parse HEAD)"; sgate "$SD"; cp "$SMD/d.json" "$TMP/p40.m2"
git -C "$SR" checkout -q ship >/dev/null 2>&1
spush() { # spush <branch> <sha> <swap-from> <swap-to>: the copied enforcer; sets RC and OUT
  OUT="$(cd "$SR" && printf 'refs/heads/%s %s refs/heads/%s %s\n' "$1" "$2" "$1" "$RSHA" \
    | FORGEWARD_SECRET_SCAN=skip FORGEWARD_SWAP_FROM="$3" FORGEWARD_SWAP_TO="$4" \
      "$SW/scripts/forgeward-pre-push.sh" origin /nonexistent.git 2>&1)"; RC=$?
}
cp "$TMP/p40.m1" "$SMD/ship.json"; spush ship "$SC2" "" ""; p40_1=$RC; p40_1o=$OUT
cp "$TMP/p40.m2" "$SMD/ship.json"; spush ship "$SC2" "" ""; p40_2=$RC
cp "$TMP/p40.m1" "$SMD/ship.json"; cp "$TMP/p40.m2" "$TMP/p40.swap"
spush ship "$SC2" "$TMP/p40.swap" "$SMD/ship.json"; p40_3=$RC; p40_3o=$OUT
p40_3f=0; [ -e "$TMP/p40.swap.fired" ] && p40_3f=1
cp "$SMD/d.json" "$TMP/p40.same"
spush d "$SD" "$TMP/p40.same" "$SMD/d.json"; p40_4=$RC
p40_4f=0; [ -e "$TMP/p40.same.fired" ] && p40_4f=1
[ "$p40_1" = 1 ] && case "$p40_1o" in *"  - ship @ ${SC2:0:12}"*) true ;; *) false ;; esac \
  && [ "$p40_2" = 1 ] && [ "$p40_3f" = 1 ] && [ "$p40_3" = 1 ] \
  && case "$p40_3o" in *"have not passed /forgeward:gate"*"  - ship @ ${SC2:0:12}"*) true ;; *) false ;; esac \
  && [ "$p40_4f" = 1 ] && [ "$p40_4" = 0 ] \
  && ok "P40: a marker swapped in while the enforcer hashes cannot lend its run to the stale PASS it replaced -> BLOCKED" \
  || nok "P40: the enforcer combined two markers' fields" \
         "m1-alone=$p40_1 m2-alone=$p40_2 swap=$p40_3f:$p40_3 same=$p40_4f:$p40_4 out=$p40_3o"

# P41 (WRONG-FIX control for dropping revoke's deletion loop; green on e9ab0e0 by
# construction): the deletions narrow the per-diff residual for the branch's own
# follow-up commits. PASS on C1 on branch b; C2 on b changes only VERSION (same diff);
# a gate run starts on C2 and FAILs -- its revoke deletes b's marker, because b is at C2,
# while C1's run stays current; then C3 on b changes only CHANGELOG.md, with no run file.
# Had the deletion been skipped, C3 would push on C1's PASS. The first leg is the control
# that the PASS covered C2's diff before the revoke. Mutation-checked: skipping the
# deletions turns this red.
( cd "$RX" && git checkout -qb rb main && echo 'const rb = 1;' > rb.js && git add -A \
   && git commit -qm rb ) >/dev/null 2>&1
XR1="$(git -C "$RX" rev-parse HEAD)"; xgate "$XR1"
( cd "$RX" && echo 2.0.0 > VERSION && git add VERSION && git commit -qm 'chore: bump version' ) >/dev/null 2>&1
XR2="$(git -C "$RX" rev-parse HEAD)"; xpush rb "$XR2"; p41_before=$RC
xrevoke "$XR2"
( cd "$RX" && echo '# log' > CHANGELOG.md && git add CHANGELOG.md && git commit -qm 'docs: changelog' ) >/dev/null 2>&1
XR3="$(git -C "$RX" rev-parse HEAD)"; xpush rb "$XR3"
[ "$p41_before" = 0 ] && [ ! -e "$XMD/rb.json" ] && [ ! -e "$XRUNS/$XR3" ] && xblocked rb "$XR3" \
  && ok "P41: after a FAIL on a same-diff follow-up commit, a later commit on that branch with no run file -> BLOCKED" \
  || nok "P41: a follow-up commit pushed on the PASS a failed run withdrew" "before=$p41_before rc=$RC out=$OUT"

# P42 (contract pin of run_is_current's -L arm; green on e9ab0e0): a DANGLING SYMLINK at
# the pushed commit's run-file path counts as a run file of its own (`[ -e ]` alone is
# false for it). The positive control is the same push with that path absent. A VERSION-
# only commit after a PASS is the shape that is otherwise accepted (P38). Mutation-
# checked: dropping `|| [ -L ... ]` turns this red.
( cd "$RX" && git checkout -qb sl main && echo 'const sl = 1;' > sl.js && git add -A \
   && git commit -qm sl ) >/dev/null 2>&1
XSL="$(git -C "$RX" rev-parse HEAD)"; xgate "$XSL"
( cd "$RX" && echo 3.0.0 > VERSION && git add VERSION && git commit -qm 'chore: bump version' ) >/dev/null 2>&1
XSLV="$(git -C "$RX" rev-parse HEAD)"; xpush sl "$XSLV"; p42_absent=$RC
ln -s "$XRUNS/no-such-target" "$XRUNS/$XSLV"
xpush sl "$XSLV"; p42_link=$RC
rm -f "$XRUNS/$XSLV"
[ "$p42_absent" = 0 ] && [ "$p42_link" = 1 ] && xblocked sl "$XSLV" \
  && ok "P42: a dangling symlink at the pushed commit's run-file path -> BLOCKED; with the path absent -> ALLOWED" \
  || nok "P42: a dangling run-file symlink was not counted" "absent=$p42_absent link=$p42_link out=$OUT"

# P43: the writer and this hook read a run file the same way -- its FIRST line. Leg A, a
# run file holding the run id and then another line: both accept (PRE-FIX control:
# e9ab0e0's writer read the whole file with `cat` and refused while the hook accepted).
# Leg B, the run id on the SECOND line: both refuse (WRONG-FIX control for reading the
# last line or matching the id on any line; green on e9ab0e0). Leg B's marker is a valid
# PASS written before the run file is rewritten, so only the run file refuses it.
# Mutation-checked: restoring `cat` in the writer's current_run turns leg A red.
P43SUP='superseded this one (or no run is recorded for that commit); nothing was written.'
( cd "$RX" && git checkout -qb tl main && echo 'const tl = 1;' > tl.js && git add -A \
   && git commit -qm tl ) >/dev/null 2>&1
XTL="$(git -C "$RX" rev-parse HEAD)"
XRUN="$(cd "$RX" && "$WRITE" --revoke "$XTL" 2>/dev/null | sed -n 's/^RUN_ID=//p')"
printf '%s\nsecond line\n' "$XRUN" > "$XRUNS/$XTL"
p43_aw="$(cd "$RX" && "$WRITE" main privacy,compliance,security "$XB" "$XTL" "$XRUN" full 2>&1)"; p43_awrc=$?
xpush tl "$XTL"; p43_arc=$RC; p43_aout=$OUT
xgate "$XTL"
printf '%s\n%s\n' "$(printf 'c%.0s' $(seq 40))" "$XRUN" > "$XRUNS/$XTL"
xpush tl "$XTL"
p43_bw="$(cd "$RX" && "$WRITE" main privacy,compliance,security "$XB" "$XTL" "$XRUN" full 2>&1)"; p43_bwrc=$?
[ "$p43_awrc" = 0 ] && [ "$p43_arc" = 0 ] && [ "$p43_bwrc" = 1 ] && xblocked tl "$XTL" \
  && case "$p43_bw" in *"$P43SUP"*) true ;; *) false ;; esac \
  && ok "P43: run id on the first line -> the writer and the hook both accept; on the second line -> both refuse" \
  || nok "P43: the writer and the hook disagree on a two-line run file" \
         "A: write=$p43_awrc push=$p43_arc ($p43_aw / $p43_aout) B: write=$p43_bwrc push=$RC ($p43_bw / $OUT)"
git -C "$RX" checkout -q main >/dev/null 2>&1

# P44: the marker's advisory `security` field (0.44.0). The hook reads it only for consistency
# with `result`, and an absent field is a marker from before 0.44.
write_std() { # write_std <base-ref> <fired-csv> [security-status]
  local head run
  head="$(git rev-parse HEAD)"
  run="$("$WRITE" --revoke "$head" | sed -n 's/^RUN_ID=//p')"
  "$WRITE" "$1" "$2" "$(git rev-parse "$1")" "$head" "$run" standard ${3:+"$3"}
}
set_security() { # set_security <branch> <value>|--delete: rewrite the marker's field in place
  local file; file="$(git -C "$R" rev-parse --path-format=absolute --git-common-dir)/forgeward-gate-markers/$1.json"
  if [ "$2" = --delete ]; then jq 'del(.security)' "$file" > "$file.t"; else jq --arg v "$2" '.security=$v' "$file" > "$file.t"; fi
  mv "$file.t" "$file"
}
git -C "$R" checkout -qb p44 main; echo p44 > "$R/p44.txt"; git -C "$R" add p44.txt; git -C "$R" commit -qm p44
SHA_P44="$(git -C "$R" rev-parse HEAD)"
P44IN="refs/heads/p44 $SHA_P44 refs/heads/p44 $ZERO"$'\n'
( cd "$R" && write_std main testing,compliance refused >/dev/null 2>&1 )
pp "$R" "$P44IN"
{ [ "$RC" = 0 ] && case "$OUT" in *"The vulnerability review could not run here (refused on this run). Run /forgeward:gate --full where it can."*) true ;; *) false ;; esac; } \
  && ok "P44: STANDARD_PASS with security=refused -> push allowed with the refused reminder" \
  || nok "P44: refused reminder" "rc=$RC out=$OUT"
set_security p44 known-unavailable
pp "$R" "$P44IN"
{ [ "$RC" = 0 ] && case "$OUT" in *"could not run here (known unavailable). Run /forgeward:gate --full where it can."*) true ;; *) false ;; esac; } \
  && ok "P44: security=known-unavailable -> its own reminder" \
  || nok "P44: known-unavailable reminder" "rc=$RC out=$OUT"
set_security p44 not-requested
pp "$R" "$P44IN"
{ [ "$RC" = 0 ] && case "$OUT" in *"The vulnerability review, dependency advisories included, is missing. Run /forgeward:gate --full ASAP."*) true ;; *) false ;; esac; } \
  && ok "P44: security=not-requested -> today's reminder" \
  || nok "P44: not-requested reminder" "rc=$RC out=$OUT"
set_security p44 --delete
pp "$R" "$P44IN"
{ [ "$RC" = 0 ] && case "$OUT" in *"The vulnerability review, dependency advisories included, is missing. Run /forgeward:gate --full ASAP."*) true ;; *) false ;; esac; } \
  && ok "P44: a schema-6 marker without the field (pre-0.44) -> allowed with today's reminder" \
  || nok "P44: absent field" "rc=$RC out=$OUT"
set_security p44 passed
pp "$R" "$P44IN"
[ "$RC" = 1 ] && ok "P44: STANDARD_PASS with security=passed is not fresh -> BLOCKED" \
  || nok "P44: STANDARD_PASS with passed" "rc=$RC out=$OUT"
set_security p44 bogus
pp "$R" "$P44IN"
[ "$RC" = 1 ] && ok "P44: an unknown security value is not fresh -> BLOCKED" \
  || nok "P44: unknown security value" "rc=$RC out=$OUT"
git -C "$R" checkout -q main >/dev/null 2>&1
git -C "$R" checkout -qb p44f main; echo p44f > "$R/p44f.txt"; git -C "$R" add p44f.txt; git -C "$R" commit -qm p44f
SHA_P44F="$(git -C "$R" rev-parse HEAD)"
P44FIN="refs/heads/p44f $SHA_P44F refs/heads/p44f $ZERO"$'\n'
( cd "$R" && write_marker main testing,compliance,security >/dev/null 2>&1 )
pp "$R" "$P44FIN"
[ "$RC" = 0 ] && ok "P44: PASS with security=passed -> allowed" || nok "P44: PASS with passed" "rc=$RC out=$OUT"
for v in refused known-unavailable not-requested bogus; do
  set_security p44f "$v"
  pp "$R" "$P44FIN"
  [ "$RC" = 1 ] && ok "P44: PASS with security=$v is not fresh -> BLOCKED" \
    || nok "P44: PASS with $v" "rc=$RC out=$OUT"
done
set_security p44f --delete
pp "$R" "$P44FIN"
[ "$RC" = 0 ] && ok "P44: a PASS marker without the field (pre-0.44) -> allowed" || nok "P44: PASS without field" "rc=$RC out=$OUT"
git -C "$R" checkout -q main >/dev/null 2>&1

# =============================================================================
# N1..N9 -- backlog notes, and C1..C9 -- `--covers`. One repository, driven through the
# enforced hook, the fast reminder and the read-only question the gate asks, because the
# three must agree: a "no gate is needed" the hook then refuses is a dead end.
# =============================================================================
# The answers depend on push settings, so the user's own Git config must not reach them.
QHOME="$TMP/qhome"; mkdir -p "$QHOME"; q_home="${HOME-}"; q_xdg="${XDG_CONFIG_HOME-}"
export HOME="$QHOME" XDG_CONFIG_HOME="$QHOME"
CHECK="$PLUGIN/scripts/forgeward-gate-check.sh"
Q="$TMP/notes"; git init -q "$Q"
git -C "$Q" config user.email t@t.t; git -C "$Q" config user.name t
git -C "$Q" config commit.gpgsign false; git -C "$Q" config forgeward.gate enabled
( cd "$Q" && echo a > a.js && echo t > TODOS.md && echo d > TODOS-DONE.md && echo r > DECISIONS.md \
   && echo 1.0.0 > VERSION && printf '{"name":"q","version":"1.0.0"}\n' > package.json \
   && git add -A && git commit -qm base && git branch -M main \
   && git update-ref refs/remotes/origin/main HEAD \
   && git symbolic-ref refs/remotes/origin/HEAD refs/remotes/origin/main ) >/dev/null 2>&1
QMAIN="$(git -C "$Q" rev-parse main)"
QCOMMON="$(git -C "$Q" rev-parse --path-format=absolute --git-common-dir)"
qbranch() { git -C "$Q" checkout -q -b "$1" "${2:-main}" >/dev/null 2>&1; }
qadd() { # qadd <file> <text>: one commit appending <text> to <file> on the current branch
  mkdir -p "$(dirname "$Q/$1")"; printf '%s\n' "$2" >> "$Q/$1"
  git -C "$Q" add -- "$1" >/dev/null 2>&1; git -C "$Q" commit -qm "change $1" >/dev/null 2>&1
}
qhead() { git -C "$Q" rev-parse HEAD; }
qname() { git -C "$Q" rev-parse --abbrev-ref HEAD; }
qpush() { # qpush [<remote-sha>] [<destination-branch>]: the enforced hook on HEAD
  pp "$Q" "refs/heads/$(qname) $(qhead) refs/heads/${2:-$(qname)} ${1:-$ZERO}"$'\n'
}
qpassed() { qpush "$@"; [ "$RC" = 0 ]; }
# Refused for the missing gate, not for some unrelated failure.
qrefused() { qpush "$@"; [ "$RC" = 1 ] && case "$OUT" in *"have not passed /forgeward:gate"*) true ;; *) false ;; esac; }
qremind() { # qremind [<command>]
  printf '{"cwd":"%s","tool_input":{"command":"%s"}}' "$Q" "${1:-git push origin HEAD}" | "$CHECK" pretooluse
}
qreminded() { REM="$(qremind "$@")"; case "$REM" in *'"permissionDecision": "deny"'*"has not passed /forgeward:gate"*) true ;; *) false ;; esac; }
qcovers() { # qcovers <base-ref> [<head>]: sets CRC and COUT (stdout only)
  COUT="$(cd "$Q" && "$PREPUSH" --covers "$1" "${2:-$(qhead)}" 2>/dev/null </dev/null)"; CRC=$?
}
qno() { qcovers "$@"; [ "$CRC" = 1 ] && [ "$COUT" = "COVERED=no" ]; }
qnotes() { qcovers "$@"; [ "$CRC" = 0 ] && [ "$COUT" = "COVERED=NOTES" ]; }
qgate() { # qgate <profile> <fired>: a passing gate run on HEAD against origin/main
  local h run; h="$(qhead)"
  run="$(cd "$Q" && "$WRITE" --revoke "$h" 2>/dev/null | sed -n 's/^RUN_ID=//p')"
  ( cd "$Q" && "$WRITE" origin/main "$2" "$QMAIN" "$h" "$run" "$1" ) >/dev/null 2>&1
}
qstate() { # every byte of gate state, by path
  ( cd "$QCOMMON" && find . -path './forgeward*' -type f -exec sha256sum {} + | sort -k2 )
}

# N1: a branch that only ever changed the two notes files, never gated.
qbranch notes; qadd TODOS.md one; qadd TODOS-DONE.md two
if qpassed && [ -z "$(qremind)" ] && [ -z "$(qremind 'gh pr create --fill')" ] && qnotes origin/main; then
  ok "N1: a never-gated branch changing only TODOS.md and TODOS-DONE.md -> both hooks allow, --covers says NOTES"
else nok "N1: notes-only branch" "rc=$RC out=$OUT rem=$(qremind) covers=${CRC:-}:${COUT:-}"; fi

# N2: one refusing shape per row, each on top of a valid notes commit, so the shape and
# not an empty branch is what refuses. `reverted` is the wrong-fix control for reading
# the net diff: its net diff is notes only while both code commits are published.
n2_bad=""
n2() { # n2 <label>: HEAD must be refused by all three
  qrefused || n2_bad="$n2_bad [$1:hook rc=$RC]"
  qreminded || n2_bad="$n2_bad [$1:reminder]"
  qno origin/main || n2_bad="$n2_bad [$1:covers $COUT]"
}
for f in DECISIONS.md VERSION CHANGELOG.md sub/TODOS.md sub/TODOS-DONE.md TODO.md TODOS.md.js a.js; do
  qbranch "n2-$(printf '%s' "$f" | tr './' '--')"; qadd TODOS.md x; qadd "$f" x; n2 "$f"
done
qbranch n2-both; echo x >> "$Q/TODOS.md"; echo x >> "$Q/a.js"
git -C "$Q" commit -qam both; n2 one-commit-both
qbranch n2-pkg; qadd TODOS.md x
printf '{"name":"q","version":"2.0.0"}\n' > "$Q/package.json"; git -C "$Q" commit -qam bump; n2 manifest-version
qbranch n2-revert; qadd TODOS.md x; qadd a.js othercode
git -C "$Q" revert --no-edit HEAD >/dev/null 2>&1; qadd TODOS.md y
[ "$(git -C "$Q" diff --name-only main...HEAD)" = TODOS.md ] || n2_bad="$n2_bad [reverted:fixture]"
n2 reverted
qbranch n2-side; qadd TODOS-DONE.md side; qbranch n2-merge; qadd TODOS.md x
git -C "$Q" merge -q --no-ff --no-edit n2-side >/dev/null 2>&1
[ "$(git -C "$Q" rev-list --parents -n1 HEAD | wc -w | tr -d ' ')" = 3 ] || n2_bad="$n2_bad [merge:fixture]"
n2 merge
qbranch n2-link; qadd TODOS.md x
blob="$(printf 'a.js' | git -C "$Q" hash-object -w --stdin)"
git -C "$Q" update-index --cacheinfo "120000,$blob,TODOS.md"; git -C "$Q" commit -qm link; n2 symlink
git -C "$Q" checkout -q -f main
qbranch n2-exec; qadd TODOS.md x; git -C "$Q" update-index --chmod=+x TODOS.md
git -C "$Q" commit -qm mode; n2 mode-change
git -C "$Q" checkout -q -f main
qbranch n2-rm; qadd TODOS.md x; git -C "$Q" rm -q TODOS-DONE.md; git -C "$Q" commit -qm rm; n2 deletion
qbranch n2-empty; qadd TODOS.md x; git -C "$Q" commit -q --allow-empty -m empty; n2 empty-commit
qbranch n2-nothing; n2 nothing-published
git -C "$Q" checkout -q --orphan n2-orphan; git -C "$Q" rm -rqf . ; qadd TODOS.md x
[ "$(git -C "$Q" rev-list --parents HEAD | wc -w | tr -d ' ')" = 1 ] || n2_bad="$n2_bad [orphan:fixture]"
n2 orphan-branch
git -C "$Q" checkout -q -f main
# .gitmodules is branch content, and `ignore = all` hides a bump from an ordinary diff.
qbranch n2-sub-base
printf '[submodule "s"]\n\tpath = s\n\turl = ./s\n\tignore = all\n' > "$Q/.gitmodules"
git -C "$Q" add .gitmodules; git -C "$Q" update-index --add --cacheinfo "160000,$QMAIN,s"
git -C "$Q" commit -qm sub; n2_sub="$(qhead)"
qbranch n2-sub n2-sub-base; echo x >> "$Q/TODOS.md"; git -C "$Q" add TODOS.md
git -C "$Q" update-index --cacheinfo "160000,$n2_sub,s"; git -C "$Q" commit -qm bump
qrefused "$n2_sub" || n2_bad="$n2_bad [ignored-submodule:hook rc=$RC]"
git -C "$Q" checkout -q -f main
# What this machine reads must be what is sent: a replacement object swaps the code commit
# for a notes one locally. `diff.relative` would hide everything outside the caller's folder
# from `git diff`; diff-tree does not read it, and this row pins that.
qbranch n2-fake; qadd TODOS.md x; n2_fake="$(qhead)"
qbranch n2-replace; qadd a.js x; git -C "$Q" replace "$(qhead)" "$n2_fake"; n2 replaced-commit
git -C "$Q" replace -d "$(qhead)" >/dev/null 2>&1; git -C "$Q" checkout -q -f main
qbranch n2-relative; qadd sub/TODOS.md x; git -C "$Q" config diff.relative true
n2_rel="$(printf '{"cwd":"%s/sub","tool_input":{"command":"git push origin HEAD"}}' "$Q" | "$CHECK" pretooluse)"
[ -n "$n2_rel" ] || n2_bad="$n2_bad [diff.relative:reminder]"
git -C "$Q" config --unset diff.relative; git -C "$Q" checkout -q -f main
[ -z "$n2_bad" ] \
  && ok "N2: any published commit that is not a plain edit of the two root notes files -> refused by both hooks and by --covers" \
  || nok "N2: a commit that needs review was treated as notes" "$n2_bad"

# N3: "published" is measured against the branch being UPDATED. A colleague's ungated
# branch is already on the remote; one notes commit on top of it must not carry that code
# to main. Pushed back to that same branch, only the notes are new, and the enforced hook
# allows it. The reminder also answers for opening a pull request, which would carry that
# code and which the enforced hook never sees, so it asks for a gate, as --covers does.
qbranch wip; qadd a.js ungated; wip="$(qhead)"
git -C "$Q" update-ref refs/remotes/origin/wip "$wip"; qadd TODOS.md x
qpassed "$wip" && n3_same=1 || n3_same=0
qrefused "$QMAIN" main && n3_main=1 || n3_main=0
qrefused "$ZERO" fresh-name && n3_new=1 || n3_new=0
qreminded && qreminded 'gh pr create --fill' && qreminded 'glab mr create' && n3_rem=1 || n3_rem=0
[ "$n3_same$n3_main$n3_new$n3_rem" = 1111 ] && qno origin/main \
  && ok "N3: notes on an already-pushed ungated branch -> allowed back to it, refused to main, a new branch or a pull request, and the gate still reviews the branch" \
  || nok "N3: unreviewed code reached another branch behind a notes commit" "same=$n3_same main=$n3_main new=$n3_new rem=$n3_rem covers=${COUT:-}"

# N4: a forced push that drops the destination's commits is not an addition of notes.
qbranch ahead; qadd a.js later; ahead="$(qhead)"
qbranch rewind; qadd TODOS.md x
qrefused "$ahead" main && n4_rew=1 || n4_rew=0
qrefused "$RSHA" main && n4_unknown=1 || n4_unknown=0   # a destination commit not fetched
git -C "$Q" update-ref refs/remotes/origin/rewind "$ahead"
qreminded && qno origin/main && n4_peers=1 || n4_peers=0
git -C "$Q" update-ref -d refs/remotes/origin/rewind
[ "$n4_rew$n4_unknown$n4_peers" = 111 ] \
  && ok "N4: a push that drops the destination's commits, or whose destination commit is unknown -> refused" \
  || nok "N4: a rewinding push was treated as notes" "rewind=$n4_rew unknown=$n4_unknown peers=$n4_peers"

# N5: a gate run started on this commit is a request for its verdict. No PASS, no push.
qbranch gated-notes; qadd TODOS.md x
( cd "$Q" && "$WRITE" --revoke "$(qhead)" ) >/dev/null 2>&1
qrefused && qreminded && qno origin/main && n5_run=1 || n5_run=0
# A run file that is a dangling link cannot be read, which is not the same as no run.
qbranch linked-run; qadd TODOS.md linked   # not N5's text: the same commit would share its run
qpassed && n5_ctl=1 || n5_ctl=0
ln -s "$TMP/no-such-run" "$QCOMMON/forgeward-gate-runs/$(qhead)"
qrefused && qreminded && qno origin/main && n5_link=1 || n5_link=0
rm -f "$QCOMMON/forgeward-gate-runs/$(qhead)"
[ "$n5_run$n5_ctl$n5_link" = 111 ] \
  && ok "N5: a notes commit whose own gate run did not pass -> refused" \
  || nok "N5: notes overrode an unfinished gate run" "run=$n5_run control=$n5_ctl link=$n5_link"

# N6: names that shadow the remote's default branch, and a remote with no known default.
qbranch shadow; qadd a.js code; git -C "$Q" tag origin/main; qadd TODOS.md x
qrefused && n6_tag=1 || n6_tag=0
git -C "$Q" tag -d origin/main >/dev/null
git -C "$Q" checkout -q notes
pp_remote "$Q" "refs/heads/notes $(qhead) refs/heads/notes $ZERO"$'\n' elsewhere
[ "$RC" = 1 ] && n6_rem=1 || n6_rem=0
# No recorded default (`git push` never sets origin/HEAD). `main` alone stands in for it,
# still by its full name; beside `master` it could be the wrong one, so that is a no.
git -C "$Q" symbolic-ref -d refs/remotes/origin/HEAD
qpassed && n6_alone=1 || n6_alone=0
git -C "$Q" checkout -q shadow; git -C "$Q" tag origin/main HEAD~1
qrefused && n6_tag2=1 || n6_tag2=0
git -C "$Q" tag -d origin/main >/dev/null
qbranch old-default; qadd a.js unmerged; git -C "$Q" update-ref refs/remotes/origin/main HEAD
git -C "$Q" update-ref refs/remotes/origin/master "$QMAIN"; qadd TODOS.md x
qrefused && qreminded && n6_both=1 || n6_both=0
git -C "$Q" update-ref -d refs/remotes/origin/main
git -C "$Q" update-ref refs/remotes/origin/master HEAD~1; qpassed && n6_master=1 || n6_master=0
git -C "$Q" update-ref refs/remotes/origin/main "$QMAIN"
git -C "$Q" update-ref -d refs/remotes/origin/master
git -C "$Q" symbolic-ref refs/remotes/origin/HEAD refs/remotes/origin/main
[ "$n6_tag$n6_rem$n6_alone$n6_tag2$n6_both$n6_master" = 111111 ] \
  && ok "N6: a tag named origin/main, an unknown remote, or an ambiguous default branch cannot move the boundary" \
  || nok "N6: boundary resolution" "tag=$n6_tag remote=$n6_rem alone=$n6_alone tag2=$n6_tag2 both=$n6_both master=$n6_master"

# N8: push settings that send this branch to another name. The enforced hook sees the real
# destination; --covers cannot promise it, so it must not say NOTES.
qbranch topic; topic="$(qhead)"; git -C "$Q" update-ref refs/remotes/origin/topic "$topic"
qbranch ahead-main; qadd a.js merged; git -C "$Q" update-ref refs/remotes/origin/main HEAD
qbranch renamed ahead-main; qadd TODOS.md x
qnotes origin/main && n8_ctl=1 || n8_ctl=0
# Asked about an older base, the same branch carries the code between the two.
qno origin/topic && n8_base=1 || n8_base=0
git -C "$Q" config push.default upstream
git -C "$Q" config branch.renamed.remote origin; git -C "$Q" config branch.renamed.merge refs/heads/topic
git -C "$Q" config remote.origin.url /nonexistent.git
git -C "$Q" config remote.origin.fetch '+refs/heads/*:refs/remotes/origin/*'
qrefused "$topic" topic && n8_hook=1 || n8_hook=0
qno origin/main && qreminded && n8_no=1 || n8_no=0
git -C "$Q" config --unset push.default; git -C "$Q" config --remove-section remote.origin
git -C "$Q" config --unset branch.renamed.merge
# A branch tracking a local one is still pushed to origin. The next two settings send it to
# a remote nothing is known about, and a separate push address may hold other commits than
# the ones the last fetch saw.
git -C "$Q" config branch.renamed.remote .; qnotes origin/main && n8_dot=1 || n8_dot=0
n8_set=""
for k in branch.renamed.pushRemote remote.pushDefault; do
  git -C "$Q" config "$k" fork
  qno origin/main && qreminded || n8_set="$n8_set [$k]"
  git -C "$Q" config --unset "$k"
done
qpassed || n8_set="$n8_set [pushurl:control]"
git -C "$Q" config remote.origin.pushurl /elsewhere.git
qrefused && qreminded && qno origin/main || n8_set="$n8_set [pushurl]"
git -C "$Q" config --remove-section remote.origin
git -C "$Q" update-ref refs/remotes/origin/main "$QMAIN"
[ "$n8_ctl$n8_base$n8_hook$n8_no$n8_dot" = 11111 ] && [ -z "$n8_set" ] \
  && ok "N8: a branch configured to push to another name -> --covers and the reminder do not promise NOTES" \
  || nok "N8: a promised push the hook refuses" "control=$n8_ctl base=$n8_base hook=$n8_hook no=$n8_no dot=$n8_dot$n8_set"

# N9: Bash writes a large here-string to a temporary file. When it cannot, the loop reading
# it never runs, and "nothing found" is not "only notes". One commit with a long file list
# and one long run of commits, because each is read by its own loop. The wide commit is not the
# last one read, or the outer loop's own status would answer for the inner one.
n9_push() { # the enforced hook on HEAD, unable to write a file of any size
  OUT="$(cd "$Q" && trap '' XFSZ && ulimit -f 0 && printf 'refs/heads/x %s refs/heads/x %s\n' "$(qhead)" "$ZERO" \
    | FORGEWARD_SECRET_SCAN=skip "$PREPUSH" origin /nonexistent.git 2>&1)"; RC=$?
  [ "$RC" = 1 ] && case "$OUT" in *"have not passed /forgeward:gate"*) true ;; *) false ;; esac
}
( trap '' XFSZ; ulimit -f 0; env bash -c 'read -r x <<< "$(printf "%0200000d" 0)"' ) 2>/dev/null \
  && n9_fix=0 || n9_fix=1   # the fixture must really break a here-string of this size
qbranch n9-wide; qadd TODOS.md wide; n9_blob="$(git -C "$Q" rev-parse HEAD:a.js)"
awk -v b="$n9_blob" 'BEGIN { for (i = 0; i < 1500; i++) printf "100644 %s\tcode/%080d.js\n", b, i }' \
  | git -C "$Q" update-index --add --index-info
git -C "$Q" commit -qm wide; n9_push && n9_wide=1 || n9_wide=0
git -C "$Q" checkout -q -f main
{ printf 'commit refs/heads/n9-long\ncommitter t <t@t.t> 1700000000 +0000\ndata 1\nc\nfrom %s\nM 100644 inline a.js\ndata 5\ncode\n\n' "$QMAIN"
  awk 'BEGIN { for (i = 1; i <= 1500; i++) printf "commit refs/heads/n9-long\ncommitter t <t@t.t> 1700000000 +0000\ndata 1\nn\nM 100644 inline TODOS.md\ndata %d\n%d\n\n", length(i) + 1, i }'
} | git -C "$Q" fast-import --quiet
git -C "$Q" checkout -q n9-long; n9_count="$(git -C "$Q" rev-list --count main..HEAD)"
n9_push && n9_long=1 || n9_long=0
git -C "$Q" checkout -q -f main
[ "$n9_fix$n9_wide$n9_long:$n9_count" = 111:1501 ] \
  && ok "N9: a here-string Bash cannot write -> refused, never read as notes only" \
  || nok "N9: an unread list was treated as notes" "fixture=$n9_fix wide=$n9_wide long=$n9_long count=$n9_count"

# N7: the credential scan is independent of the notes exemption.
qbranch leak; qadd TODOS.md "$PAT"
qpush
{ [ "$RC" = 1 ] && case "$OUT" in *github-pat*TODOS.md:1*) true ;; *) false ;; esac; } \
  && case "$OUT" in *"have not passed /forgeward:gate"*) false ;; *) true ;; esac \
  && ok "N7: a credential in a notes-only push -> refused by the scan alone" \
  || nok "N7: credential in notes" "rc=$RC"

# C1: TODOS-only commits after a PASS. Asking changes no gate state, and the hook agrees.
qbranch feat; qadd a.js feature; FEAT="$(qhead)"
qgate full privacy,compliance,security
qcovers origin/main; c1_own="$CRC:$COUT"
qadd TODOS.md later; qadd TODOS-DONE.md moved
c1_before="$(qstate)"; qcovers origin/main; c1_after="$(qstate)"
[ "$c1_own" = "0:COVERED=PASS REVIEWED_HEAD=$FEAT" ] && [ "$CRC:$COUT" = "$c1_own" ] \
  && [ -n "$c1_before" ] && [ "$c1_before" = "$c1_after" ] && qpassed && [ -z "$(qremind)" ] \
  && ok "C1: notes after a PASS -> covered, gate state byte-identical, both hooks allow" \
  || nok "C1: covered" "own=$c1_own now=$CRC:$COUT rc=$RC"

# C2: whether enforcement is switched on is not part of the answer.
git -C "$Q" config --unset forgeward.gate; qcovers origin/main; c2="$CRC:$COUT"
git -C "$Q" config forgeward.gate enabled
[ "$c2" = "0:COVERED=PASS REVIEWED_HEAD=$FEAT" ] \
  && ok "C2: --covers answers the same with enforcement off" || nok "C2: enforcement off" "$c2"

# C3: changes that need review, asked and pushed. The control proves each row starts
# from a covered commit, so the added file is what uncovers it.
c3_bad=""
for f in a.js DECISIONS.md sub/TODOS.md; do
  qbranch "c3-$(printf '%s' "$f" | tr './' '--')" feat
  cp "$QCOMMON/forgeward-gate-markers/feat.json" "$QCOMMON/forgeward-gate-markers/$(qname).json"
  qcovers origin/main; [ "$CRC" = 0 ] || c3_bad="$c3_bad [$f:control]"
  qadd "$f" more
  { qno origin/main && qrefused; } || c3_bad="$c3_bad [$f:$COUT rc=$RC]"
done
qbranch c3-dependency feat
cp "$QCOMMON/forgeward-gate-markers/feat.json" "$QCOMMON/forgeward-gate-markers/c3-dependency.json"
printf '{"name":"q","version":"1.0.0","dependencies":{"left-pad":"1.0.0"}}\n' > "$Q/package.json"
git -C "$Q" commit -qam dependency
{ qno origin/main && qrefused; } || c3_bad="$c3_bad [dependency:$COUT rc=$RC]"
[ -z "$c3_bad" ] && ok "C3: code, a dependency, DECISIONS.md or a nested TODOS.md after a PASS -> not covered, and refused" \
  || nok "C3: a change that needs review was covered" "$c3_bad"
git -C "$Q" checkout -q feat

# C4: the marker's base ref must be the one asked about. Same commits, same diff.
qno main && ok "C4: a PASS against another base ref -> not covered" || nok "C4: base ref ignored" "$COUT"

# C5: bad questions. Each is answered `no`, never an error the caller could misread.
c5_bad=""
qno origin/main "$FEAT" || c5_bad="$c5_bad head-not-HEAD:$COUT"
qno origin/main nonsense || c5_bad="$c5_bad bad-head:$COUT"
qno origin/missing || c5_bad="$c5_bad missing-base:$COUT"
qno --all || c5_bad="$c5_bad dash-base:$COUT"
for a in "--covers" "--covers origin/main" "--covers origin/main $(qhead) extra"; do
  # shellcheck disable=SC2086
  c="$(cd "$Q" && "$PREPUSH" $a 2>/dev/null </dev/null)"; c="$?:$c"
  [ "$c" = "1:COVERED=no" ] || c5_bad="$c5_bad args[$a]:$c"
done
c="$(cd "$TMP" && "$PREPUSH" --covers origin/main "$FEAT" 2>/dev/null </dev/null)"; c="$?:$c"
[ "$c" = "1:COVERED=no" ] || c5_bad="$c5_bad no-repo:$c"
git -C "$Q" checkout -q --detach; qgate full privacy,compliance,security
[ -f "$QCOMMON/forgeward-gate-markers/HEAD.json" ] || c5_bad="$c5_bad detached:fixture"
qno origin/main || c5_bad="$c5_bad detached:$COUT"
git -C "$Q" checkout -q feat; qgate full privacy,compliance,security
qcovers origin/main; [ "$CRC" = 0 ] || c5_bad="$c5_bad control:$COUT"
[ -z "$c5_bad" ] && ok "C5: detached HEAD, another commit, a bad base or bad arguments -> COVERED=no" \
  || nok "C5: malformed question" "$c5_bad"

# C6: no working JSON reader. The hook fails open there; this answer must not.
BARE="$TMP/covers-bare"; mkdir -p "$BARE"
for t in env bash git sha256sum awk cat mktemp rm dirname sed; do ln -sf "$(command -v "$t")" "$BARE/$t"; done
c6="$(cd "$Q" && PATH="$BARE" "$PREPUSH" --covers origin/main "$(qhead)" 2>/dev/null </dev/null)"; c6="$?:$c6"
[ "$c6" = "1:COVERED=no" ] \
  && ok "C6: neither jq nor python3 -> COVERED=no" || nok "C6: missing JSON tools" "$c6"

# C10: no diff-hash helper beside the hook. It fails open there too; this answer must not.
C10="$TMP/covers-nohash"; mkdir -p "$C10"; cp "$PREPUSH" "$C10/forgeward-pre-push.sh"
c10="$(cd "$Q" && "$C10/forgeward-pre-push.sh" --covers origin/main "$(qhead)" 2>/dev/null </dev/null)"; c10="$?:$c10"
qcovers origin/main
[ "$c10" = "1:COVERED=no" ] && [ "$CRC" = 0 ] \
  && ok "C10: no diff-hash helper -> COVERED=no" || nok "C10: missing helper" "$c10 control=$CRC"

# C7: a later gate run started on the commit itself, then on the reviewed commit.
qbranch c7 feat; qgate full privacy,compliance,security; qadd TODOS.md x
qcovers origin/main; c7_ctl="$CRC"
( cd "$Q" && "$WRITE" --revoke "$(qhead)" ) >/dev/null 2>&1
qno origin/main && qrefused && c7_own=1 || c7_own=0
qbranch c7b feat; qgate full privacy,compliance,security; c7b="$(qhead)"; qadd TODOS.md y
qcovers origin/main; c7_ctl="$c7_ctl$CRC"
( cd "$Q" && "$WRITE" --revoke "$c7b" ) >/dev/null 2>&1
qno origin/main && qrefused && c7_old=1 || c7_old=0
[ "$c7_ctl$c7_own$c7_old" = 0011 ] \
  && ok "C7: a gate run started later on this commit or on the reviewed one -> not covered, and refused" \
  || nok "C7: superseded run" "controls=$c7_ctl own=$c7_own reviewed=$c7_old"

# C8: the tier is reported. A sibling branch's PASS at the same commit is not an answer:
# the enforced hook accepts it and the reminder does not, so a yes here would be a dead end.
qbranch c8 main; qadd a.js standard; C8="$(qhead)"; qgate standard privacy,compliance
qcovers origin/main; c8_std="$COUT"; qpassed; c8_push="$RC"
git -C "$Q" checkout -q -b c8-sibling
qpassed && qreminded && qno origin/main && c8_sib=1 || c8_sib=0
[ "$c8_std" = "COVERED=STANDARD_PASS REVIEWED_HEAD=$C8" ] && [ "$c8_push" = 0 ] && [ "$c8_sib" = 1 ] \
  && ok "C8: a STANDARD_PASS is reported as one, and a sibling branch's marker does not cover this branch" \
  || nok "C8: tier" "std=$c8_std push=$c8_push sibling=$c8_sib:$COUT"

# C9: a version bump after a PASS is covered; N2 pins that one alone is not backlog notes.
qbranch c9 main; qadd a.js nine; C9="$(qhead)"; qgate full privacy,compliance,security; qadd VERSION 2
qcovers origin/main
[ "$COUT" = "COVERED=PASS REVIEWED_HEAD=$C9" ] && qpassed \
  && ok "C9: a VERSION-only commit after a PASS -> covered, as the hook allows it" || nok "C9: version bump" "$COUT rc=$RC"
git -C "$Q" checkout -q main
export HOME="$q_home"
if [ -n "$q_xdg" ]; then export XDG_CONFIG_HOME="$q_xdg"; else unset XDG_CONFIG_HOME; fi

[ "$CAPTURE_LEAK" = 0 ] \
  && ok "all captured hook stdout/stderr and the bypass log omit the planted credential value" \
  || nok "captured output/log credential non-disclosure" "a captured channel contained the planted value"

echo "1..$((PASS+FAIL))"
echo "# pass $PASS / fail $FAIL"
[ "$FAIL" -eq 0 ]
