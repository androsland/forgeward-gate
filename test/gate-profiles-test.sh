#!/usr/bin/env bash
# Exercise profile receipts through the writer and both kinds of publish hook.
set -euo pipefail

PLUGIN="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WRITE="$PLUGIN/scripts/forgeward-write-marker.sh"
CHECK="$PLUGIN/scripts/forgeward-gate-check.sh"
PREPUSH="$PLUGIN/scripts/forgeward-pre-push.sh"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/forgeward-profiles.XXXXXX")" || {
  echo 'gate-profiles-test: mktemp failed' >&2
  exit 1
}
[ -n "$TMP" ] || { echo 'gate-profiles-test: mktemp returned an empty path' >&2; exit 1; }
trap 'rm -rf -- "$TMP"' EXIT

export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1
unset GIT_DIR GIT_WORK_TREE GIT_COMMON_DIR GIT_INDEX_FILE
git init -q --template= -b main "$TMP/repo"
cd "$TMP/repo"
git config user.name test
git config user.email test@example.invalid
git config commit.gpgsign false
git config forgeward.gate enabled
printf 'base\n' > app.txt
git add app.txt
git commit -qm base
BASE="$(git rev-parse HEAD)"
BASE_REF=refs/remotes/origin/main
git update-ref "$BASE_REF" "$BASE"
JSON_CWD="$(python3 -I -c 'import json, os; print(json.dumps(os.getcwd()))')"

capture() {
  RC=0
  OUT="$("$@" 2>"$TMP/stderr")" || RC=$?
  ERR="$(< "$TMP/stderr")"
}
fail() {
  printf 'not ok - %s\n  exit=%s\n  stdout=%s\n  stderr=%s\n' "$1" "$RC" "$OUT" "$ERR" >&2
  exit 1
}
notice() { [[ "$1" == *STANDARD_PASS* && "$1" == *'vulnerability review, dependency advisories included,'* && "$1" == *ASAP* && "$1" == *--full* ]]; }
point_at_head() {
  BRANCH="$(git branch --show-current)"
  TIP="$(git rev-parse HEAD)"
  MARKER=".git/forgeward-gate-markers/$BRANCH.json"
  REF="refs/heads/$BRANCH $TIP refs/heads/$BRANCH $BASE"
}
mint_run() {
  capture "$WRITE" --revoke "$TIP"
  RUN="$(sed -n 's/^RUN_ID=//p' <<< "$OUT")"
  [ "$RC" -eq 0 ] && [ -n "$RUN" ] || fail 'mint a gate run'
}
write_profile() { # profile, reviewers, expected result
  capture "$WRITE" "$BASE_REF" "$2" "$BASE" "$TIP" "$RUN" "$1"
  [ "$RC" -eq 0 ] && [[ "$OUT" == *"$3 marker written"* ]] || fail "write $3 for $BRANCH"
  if [ "$3" = STANDARD_PASS ]; then
    notice "$ERR" || fail "writer reports the missing vulnerability review for $BRANCH"
  else
    [ -z "$ERR" ] || fail 'full writer is quiet on stderr'
  fi
  python3 -I -c 'import json, sys
with open(sys.argv[1]) as f:
    marker = json.load(f)
assert marker["schema"] == 6 and marker["passed"] is True
assert [marker["result"], marker["fired"]] == sys.argv[2:]' "$MARKER" "$3" "$2" || fail "persist $3 receipt"
}
push_check() { FORGEWARD_SECRET_SCAN=skip capture "$PREPUSH" origin example.invalid <<< "$1"; }
fast_hooks() { # expected result, failure context
  local mode fields message
  for mode in expansion prompt-submit pretooluse; do
    # The Codex event contains the literal skill invocation.
    # shellcheck disable=SC2016
    case "$mode" in
      expansion) fields='"hook_event_name":"UserPromptExpansion","command_name":"ship","prompt":"/ship"' ;;
      prompt-submit) fields='"hook_event_name":"UserPromptSubmit","prompt":"$ship","session_id":"s","turn_id":"t"' ;;
      pretooluse) fields='"hook_event_name":"PreToolUse","tool_name":"Bash","tool_input":{"command":"git push"}' ;;
    esac
    capture "$CHECK" "$mode" <<< "{\"cwd\":$JSON_CWD,$fields}"
    case "$1" in
      PASS) [ "$RC" -eq 0 ] && [ -z "$OUT$ERR" ] || fail "$mode quietly allows $2" ;;
      STANDARD_PASS)
        [ "$RC" -eq 0 ] || fail "$mode allows $2"
        message="$(python3 -I -c 'import json, sys
d = json.load(sys.stdin)
assert d.get("decision") != "block"
assert d.get("hookSpecificOutput", {}).get("permissionDecision") != "deny"
assert isinstance(d["systemMessage"], str)
print(d["systemMessage"])' <<< "$OUT")" || fail "$mode emits a valid advisory response for $2"
        notice "$message" || fail "$mode warns about $2" ;;
      blocked)
        case "$mode" in
          expansion) [ "$RC" -eq 2 ] && [[ "$ERR" == *'/ship halted'* ]] ;;
          prompt-submit|pretooluse)
            [ "$RC" -eq 0 ] && python3 -I -c 'import json, sys
d = json.load(sys.stdin)
if sys.argv[1] == "prompt-submit":
    assert d["decision"] == "block" and "ship halted" in d["reason"]
else:
    hook = d["hookSpecificOutput"]
    assert hook["permissionDecision"] == "deny" and "has not passed /forgeward:gate" in hook["permissionDecisionReason"]' "$mode" <<< "$OUT" ;;
        esac || fail "$mode blocks $2"
        [[ "$OUT$ERR" != *STANDARD_PASS* ]] || fail "$mode gives no eligibility warning for $2" ;;
    esac
  done
}
blocked() {
  push_check "$REF"
  [ "$RC" -eq 1 ] && [[ "$ERR" == *'PUSH BLOCKED'*"$BRANCH"* && "$ERR" != *STANDARD_PASS* ]] || fail "pre-push blocks $1"
  fast_hooks blocked "$1"
}

printf 'main\n' >> app.txt
git commit -qam main-change
point_at_head
mint_run
write_profile standard privacy,compliance STANDARD_PASS
MAIN_REF="$REF"

git checkout -qb feature "$BASE"
printf 'feature\n' >> app.txt
git commit -qam feature-change
point_at_head
mint_run
for invalid in 'bogus compliance' 'standard privacy,release-compliance' 'standard security,compliance' \
  'full security,release-compliance' 'full compliance,application-security'; do
  capture "$WRITE" "$BASE_REF" "${invalid#* }" "$BASE" "$TIP" "$RUN" "${invalid%% *}"
  [ "$RC" -ne 0 ] && [ ! -e "$MARKER" ] && [[ "$ERR" == *profile* || "$ERR" == *reviewer* || "$ERR" == *usage* ]] \
    || fail "reject invalid writer inputs ($invalid)"
done
write_profile standard privacy,compliance STANDARD_PASS
push_check "$MAIN_REF"$'\n'"$REF"
[[ "$RC" -eq 0 && "$ERR" == *refs/heads/main* && "$ERR" == *refs/heads/feature* \
  && "$ERR" == *STANDARD_PASS*STANDARD_PASS* ]] || fail 'pre-push warns for each standard ref in one push'
for attempt in 1 2; do
  for ref in "$MAIN_REF" "$REF"; do
    push_check "$ref"
    if [[ "$RC" -ne 0 || -n "$OUT" ]] || ! notice "$ERR"; then
      fail "pre-push warning on attempt $attempt for ${ref%% *}"
    fi
  done
  fast_hooks STANDARD_PASS "the standard receipt on attempt $attempt"
done

# Other recognized publishing commands get the same advisory. Ordinary work stays quiet.
for command_text in 'gh pr create' 'glab mr create' 'git status'; do
  capture "$CHECK" pretooluse <<< "{\"cwd\":$JSON_CWD,\"tool_input\":{\"command\":\"$command_text\"}}"
  [ "$RC" -eq 0 ] || fail "$command_text allowed"
  if [ "$command_text" = 'git status' ]; then
    [ -z "$OUT$ERR" ] || fail 'ordinary work stays quiet'
  else
    notice "$OUT" && [[ "$OUT" != *deny* ]] || fail "$command_text reminder"
  fi
done

cp "$MARKER" "$TMP/receipt"
for patch in '{}' '{"result":"UNKNOWN"}' '{"schema":5}' '{"passed":false}' \
  '{"result":"PASS"}' '{"fired":"privacy,security,compliance"}' '{"fired":"privacy,release-compliance"}'; do
  python3 -I -c 'import json, sys
with open(sys.argv[1]) as f:
    marker = json.load(f)
patch = json.loads(sys.argv[2])
if patch:
    marker.update(patch)
else:
    del marker["result"]
print(json.dumps(marker))' "$TMP/receipt" "$patch" > "$MARKER"
  blocked "a receipt with patch $patch (empty patch removes result)"
done
cp "$TMP/receipt" "$MARKER"
mint_run
cp "$TMP/receipt" "$MARKER"
blocked 'a restored but revoked standard receipt'
write_profile full privacy,security,compliance PASS
fast_hooks PASS 'the replacement full receipt'
push_check "$REF"
[[ "$RC" -eq 0 && -z "$OUT" && "$ERR" != *STANDARD_PASS* && "$ERR" != *'vulnerability review'* && "$ERR" != *--full* ]] \
  || fail 'pre-push allows a full receipt without the standard warning'
push_check "$MAIN_REF"$'\n'"$REF"
[ "$RC" -eq 0 ] && notice "$ERR" && [[ "$ERR" == *refs/heads/main* && "${ERR#*STANDARD_PASS}" != *STANDARD_PASS* ]] \
  || fail 'a mixed standard/full push warns once for main'

printf 'stale\n' >> app.txt
git commit -qam stale-change
point_at_head
blocked 'a stale full receipt after a substantive commit'
push_check "$MAIN_REF"$'\n'"$REF"
if [[ "$RC" -ne 1 || "$ERR" != *'PUSH BLOCKED'*feature* ]] || ! notice "$ERR"; then
  fail 'a standard receipt does not authorize an ungated ref in the same push'
fi

# The auto profile's fallback markers (0.44.0): the writer's optional seventh argument, the
# marker's advisory field and the two reminders through every hook.
git checkout -qb fallback "$BASE"
printf 'fallback\n' >> app.txt
git commit -qam fallback-change
point_at_head
mint_run
for bad in 'full privacy,security,compliance refused' 'full privacy,security,compliance passed' \
  'full privacy,security,compliance not-requested' 'standard privacy,compliance passed' \
  'standard privacy,compliance bogus' 'standard privacy,compliance REFUSED'; do
  # shellcheck disable=SC2086
  set -- $bad
  capture "$WRITE" "$BASE_REF" "$2" "$BASE" "$TIP" "$RUN" "$1" "$3"
  [ "$RC" -eq 64 ] && [ ! -e "$MARKER" ] && [[ "$ERR" == *usage* ]] || fail "writer refuses a status it cannot take ($bad)"
done
capture "$WRITE" "$BASE_REF" privacy,compliance "$BASE" "$TIP" "$RUN" standard ''
[ "$RC" -eq 64 ] && [ ! -e "$MARKER" ] || fail 'writer refuses an empty status'
auto_notice() { [[ "$1" == *STANDARD_PASS* && "$1" == *"could not run here ($2)"* && "$1" == *'--full where it can'* \
  && "$1" != *'is missing'* ]]; }
for pair in 'refused|refused on this run' 'known-unavailable|known unavailable'; do
  status="${pair%%|*}"; label="${pair#*|}"
  capture "$WRITE" "$BASE_REF" privacy,compliance "$BASE" "$TIP" "$RUN" standard "$status"
  [ "$RC" -eq 0 ] && [[ "$OUT" == *'STANDARD_PASS marker written'* ]] && auto_notice "$ERR" "$label" \
    || fail "writer reminds for $status"
  python3 -I -c 'import json, sys
with open(sys.argv[1]) as f:
    marker = json.load(f)
assert [marker["result"], marker["security"], marker["fired"]] == ["STANDARD_PASS", sys.argv[2], "privacy,compliance"]' \
    "$MARKER" "$status" || fail "persist security=$status"
  push_check "$REF"
  [ "$RC" -eq 0 ] && [ -z "$OUT" ] && auto_notice "$ERR" "$label" || fail "pre-push reminds for $status"
  for mode in expansion prompt-submit pretooluse; do
    case "$mode" in
      expansion) fields='"hook_event_name":"UserPromptExpansion","command_name":"ship","prompt":"/ship"' ;;
      prompt-submit) fields='"hook_event_name":"UserPromptSubmit","prompt":"$ship","session_id":"s","turn_id":"t"' ;;
      pretooluse) fields='"hook_event_name":"PreToolUse","tool_name":"Bash","tool_input":{"command":"git push"}' ;;
    esac
    capture "$CHECK" "$mode" <<< "{\"cwd\":$JSON_CWD,$fields}"
    [ "$RC" -eq 0 ] && auto_notice "$OUT" "$label" || fail "$mode reminds for $status"
  done
done
capture "$WRITE" "$BASE_REF" privacy,compliance "$BASE" "$TIP" "$RUN" standard
[ "$RC" -eq 0 ] && [[ "$ERR" == *'is missing. Run /forgeward:gate --full ASAP.'* ]] || fail 'default standard status keeps today reminder'
python3 -I -c 'import json, sys
with open(sys.argv[1]) as f:
    assert json.load(f)["security"] == "not-requested"' "$MARKER" || fail 'default status is not-requested'

# Both hook layers check the field only for consistency with the result.
set_security() { # a value, or "-" to delete the field
  python3 -I -c 'import json, sys
with open(sys.argv[1]) as f:
    marker = json.load(f)
if sys.argv[2] == "-":
    del marker["security"]
else:
    marker["security"] = sys.argv[2]
print(json.dumps(marker))' "$MARKER" "$1" > "$TMP/marker.new" && cp "$TMP/marker.new" "$MARKER"
}
for value in passed bogus; do
  set_security "$value"
  blocked "a standard receipt with security=$value"
done
for value in refused known-unavailable not-requested; do
  set_security "$value"
  push_check "$REF"
  [ "$RC" -eq 0 ] && [ -z "$OUT" ] || fail "pre-push allows a standard receipt with security=$value"
  [ "$value" != not-requested ] || fast_hooks STANDARD_PASS "a standard receipt with security=$value"
done
set_security -
push_check "$REF"
[ "$RC" -eq 0 ] && notice "$ERR" || fail 'pre-push allows a standard receipt without the field, with today reminder'
fast_hooks STANDARD_PASS 'a standard receipt without the field'
mint_run
write_profile full privacy,security,compliance PASS
for value in refused known-unavailable not-requested bogus; do
  set_security "$value"
  blocked "a full receipt with security=$value"
done
set_security passed
fast_hooks PASS 'a full receipt with security=passed'
set_security -
fast_hooks PASS 'a full receipt without the field'

# 0.45.0: the dependency advisory lookup joins the vulnerability review. The marker keeps one
# `security` field for the whole review, so an auto run whose security reviewer passed and whose
# advisory lookup was refused writes a fallback that fires supply-chain and leaves security out.
mint_run
capture "$WRITE" "$BASE_REF" privacy,compliance,supply-chain "$BASE" "$TIP" "$RUN" standard refused
[ "$RC" -eq 0 ] && auto_notice "$ERR" 'refused on this run' || fail 'writer takes a lookup fallback'
push_check "$REF"
[ "$RC" -eq 0 ] && [ -z "$OUT" ] && auto_notice "$ERR" 'refused on this run' || fail 'pre-push reminds for a lookup fallback'
for mode in expansion prompt-submit pretooluse; do
  case "$mode" in
    expansion) fields='"hook_event_name":"UserPromptExpansion","command_name":"ship","prompt":"/ship"' ;;
    prompt-submit) fields='"hook_event_name":"UserPromptSubmit","prompt":"$ship","session_id":"s","turn_id":"t"' ;;
    pretooluse) fields='"hook_event_name":"PreToolUse","tool_name":"Bash","tool_input":{"command":"git push"}' ;;
  esac
  capture "$CHECK" "$mode" <<< "{\"cwd\":$JSON_CWD,$fields}"
  [ "$RC" -eq 0 ] && auto_notice "$OUT" 'refused on this run' || fail "$mode reminds for a lookup fallback"
done
# The lane never widens what a marker may claim: security stays out of every STANDARD_PASS.
capture "$WRITE" "$BASE_REF" privacy,security,compliance,supply-chain "$BASE" "$TIP" "$RUN" standard refused
[ "$RC" -eq 64 ] && [[ "$ERR" == *'Only full requires and accepts security'* ]] || fail 'writer refuses security in a lookup fallback'

# Markers read across 0.44.0 and this release in both directions: the fields and the
# consistency check are unchanged, so neither side's hooks need the other's writer.
V044=e2da78f1769103775e9ad9956ccf15704dc744e3
git -C "$PLUGIN" cat-file -e "$V044^{commit}" 2>/dev/null \
  || { echo "gate-profiles-test: 0.44.0 ($V044) is missing from this clone: run git fetch --unshallow" >&2; exit 1; }
mkdir -p "$TMP/v044"
git -C "$PLUGIN" archive "$V044" scripts | tar -x -C "$TMP/v044" || fail 'extract the 0.44.0 scripts'
OLD="$TMP/v044/scripts"
for pair in "$OLD/forgeward-write-marker.sh|$PREPUSH|$CHECK|0.44.0 marker, current hooks" \
            "$WRITE|$OLD/forgeward-pre-push.sh|$OLD/forgeward-gate-check.sh|current marker, 0.44.0 hooks"; do
  IFS='|' read -r writer prepush check label <<< "$pair"
  for status in refused known-unavailable not-requested; do
    mint_run
    capture "$writer" "$BASE_REF" privacy,compliance,supply-chain "$BASE" "$TIP" "$RUN" standard "$status"
    [ "$RC" -eq 0 ] && [[ "$OUT" == *'STANDARD_PASS marker written'* ]] || fail "$label: write security=$status"
    FORGEWARD_SECRET_SCAN=skip capture "$prepush" origin example.invalid <<< "$REF"
    [ "$RC" -eq 0 ] && [ -z "$OUT" ] && [[ "$ERR" == *STANDARD_PASS* && "$ERR" != *'PUSH BLOCKED'* ]] \
      || fail "$label: pre-push allows security=$status"
    capture "$check" pretooluse <<< "{\"cwd\":$JSON_CWD,\"hook_event_name\":\"PreToolUse\",\"tool_name\":\"Bash\",\"tool_input\":{\"command\":\"git push\"}}"
    [ "$RC" -eq 0 ] && [[ "$OUT" == *STANDARD_PASS* && "$OUT" != *deny* ]] || fail "$label: editor hook allows security=$status"
  done
  mint_run
  capture "$writer" "$BASE_REF" privacy,security,compliance,supply-chain "$BASE" "$TIP" "$RUN" full
  [ "$RC" -eq 0 ] || fail "$label: write a full marker"
  FORGEWARD_SECRET_SCAN=skip capture "$prepush" origin example.invalid <<< "$REF"
  [ "$RC" -eq 0 ] && [[ "$ERR" != *STANDARD_PASS* ]] || fail "$label: pre-push allows a full marker quietly"
done

printf 'ok - standard and full gate profiles across writer, lifecycle hooks and pre-push, 0.44 and 0.45\n'
