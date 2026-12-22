#!/usr/bin/env bash
# forgeward-pre-push.sh — the ENFORCEMENT half of the gate, run as a git pre-push
# hook. Install with forgeward-install-pre-push.sh.
#
# Why this and not the PreToolUse hook: a PreToolUse hook only sees command TEXT,
# which cannot be reliably mapped to "what will be pushed" (git -C, quoting, $vars,
# xargs, aliases all defeat text parsing). A pre-push hook runs INSIDE git's push,
# after the shell has resolved everything, and git hands it the exact local refs +
# SHAs on stdin. There is nothing left to trick, so the gate binds to the real
# refs. This is where enforcement belongs.
#
# Contract: git passes `<remote-name> <remote-url>` as $1/$2 and, on stdin, one line
# per ref being pushed: `<local-ref> <local-sha> <remote-ref> <remote-sha>`. We block
# (exit 1) the whole push if ANY branch ref being pushed lacks a fresh STANDARD_PASS or PASS,
# unless that ref adds only backlog notes to its destination (see notes_only),
# or if Gitleaks finds a credential in the commits being published. The credential
# scan runs for branch and tag updates whether or not a marker is fresh; deletions
# publish no object and are skipped.
#
# Honest limits (this is strong, not indestructible):
#   - `git push --no-verify` skips all pre-push hooks (a deliberate, visible opt-out).
#   - `FORGEWARD_SECRET_SCAN=skip` skips only the credential scan. The hook records
#     that event under the repo's common git dir without recording refs or values.
#   - the marker is a local file; anyone with repo access could forge one.
#   - git hooks are not cloned; a fresh clone must re-run the installer.
#   - binaries, LFS payloads, submodule contents, encoded/split credentials, and
#     commits already reachable from the remote boundary are outside this local scan.
# For an unbypassable boundary, gate the MERGE server-side (GitHub required checks +
# branch protection — see /forgeward:ci-gate). This hook stops the common/accidental
# ungated push, robustly, on the developer's machine.
#
# `--covers <base-ref> <head>` is the one other way to call this script: a read-only
# question from the gate, answered on stdout whether or not enforcement is on.
#
# Fails OPEN only on missing tooling (no working jq/Python, no diff-hash script, or no
# Gitleaks) — never wedge a push because the gate's own dependencies are absent. It
# fails CLOSED on an ungated ref, an unresolvable scan range, or a scanner failure.
set -uo pipefail

# Locale-pinned repo-wide, not per-effect — see CLAUDE.md. A non-interactive script
# must not have its behaviour depend on the invoker's environment: character classes,
# collation and grep's handling of invalid UTF-8 all move with the locale, and the
# last one was a complete bypass of an ambiguity guard before it was pinned.
export LC_ALL=C
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DIFF_HASH="$here/forgeward-diff-hash.sh"
SCAN_WRAPPER="$here/forgeward-scan.sh"
GITLEAKS_CONFIG="$here/../rules/gitleaks-pre-push.toml"
GITLEAKS_IGNORE="$here/../rules/gitleaks-pre-push.ignore"

covers_no() { echo "COVERED=no"; exit 1; }
covers=0; [ "${1:-}" = --covers ] && covers=1

# OPT-IN. This hook may live in a shared/global hooks dir (core.hooksPath), where it
# runs for EVERY repo. Enforce only in repos that explicitly turned the gate on
# (`git config forgeward.gate enabled`, set by the installer). Anywhere else: no-op.
[ "$covers" = 1 ] || [ "$(git config --get forgeward.gate 2>/dev/null || true)" = "enabled" ] || exit 0

[ -x "$DIFF_HASH" ] || { [ "$covers" = 1 ] && covers_no; echo "forgeward pre-push: diff-hash helper missing ($DIFF_HASH) — allowing push (gate not enforced)." >&2; exit 0; }

_HAVE_JQ=0; _JQ_BIN=""; _probe=""
if _JQ_BIN="$(command -v jq 2>/dev/null)" \
  && _probe="$("$_JQ_BIN" -n -j '"forgeward-json-ok"' 2>/dev/null)" \
  && [ "$_probe" = "forgeward-json-ok" ]; then
  _HAVE_JQ=1
else
  _JQ_BIN=""
fi
_JSON_PY=""
for _py_name in python3 python; do
  _py_path="$(command -v "$_py_name" 2>/dev/null)" || continue
  [ -n "$_py_path" ] || continue
  _probe="$("$_py_path" -I -c 'import json,sys;sys.stdout.buffer.write(b"forgeward-json-ok")' 2>/dev/null)" || continue
  if [ "$_probe" = "forgeward-json-ok" ]; then
    _JSON_PY="$_py_path"
    break
  fi
done
[ "$_HAVE_JQ" = 0 ] && [ -z "$_JSON_PY" ] && { [ "$covers" = 1 ] && covers_no; echo "forgeward pre-push: no working jq/python3/python — allowing push (gate not enforced)." >&2; exit 0; }

# The twin of gate-check.sh's marker_get, and it had drifted from it in TWO ways.
#
# 1. jq's EXIT STATUS was discarded, so "jq failed to run" and "the field is absent"
#    were the same observation. Fails CLOSED here — an empty `base` makes `is_fresh()`
#    return 1, the ref reads as ungated, and the push is refused — so this is friction,
#    not a hole. But `command -v jq` succeeding means jq is INSTALLED, not that it RUNS,
#    and while it was installed-and-broken the python3 fallback beside it was
#    unreachable: every push was blocked with no way to fall back.
#
# 2. It still used `print()`. DECISIONS.md (2026-08-02) records that "marker_get got the
#    same byte-writing treatment as json_get" — that landed in gate-check.sh only, and
#    this copy was never touched, so the entry described the repo as it was intended
#    rather than as it was. `print()` appends "\n", which becomes "\r\n" on Windows, and
#    `$(...)` strips only the LF; the surviving CR rides along on `base`, is passed to
#    forgeward-diff-hash.sh as a ref, fails to resolve, and makes a genuinely fresh
#    marker read as stale. Same fail-safe direction, same wrongness, one file over.
#
# Both are the error-path class this repo keeps re-finding. Neither can open the gate:
# python3 parses the SAME file, so a malformed marker fails both branches.
marker_get() { # marker_get <file> <dotpath>
  local _out
  if [ "$_HAVE_JQ" = 1 ]; then
    if _out="$("$_JQ_BIN" -r "select(.schema == 6 and .passed == true) | $2 | strings" "$1" 2>/dev/null)"; then
      printf '%s' "$_out"
      return 0
    fi
    : # jq passed its probe but this read failed — let the verified Python answer
  fi
  [ -n "$_JSON_PY" ] || return 1
  "$_JSON_PY" -I -c 'import json,sys
path=sys.argv[1].lstrip(".").split(".")
try:
    d=json.load(open(sys.argv[2]))
    if d.get("schema") != 6 or d.get("passed") is not True: sys.exit(1)
    for k in path: d=d[k]
    sys.stdout.buffer.write((d if isinstance(d,str) else "").encode("utf-8","surrogateescape"))
except Exception: pass' "$2" "$1"
}

common_git_dir() {
  local d
  d="$(git rev-parse --path-format=absolute --git-common-dir 2>/dev/null || true)"
  if [ -z "$d" ]; then
    d="$(git rev-parse --git-common-dir 2>/dev/null)" || return 1
    [ -n "$d" ] || return 1
    case "$d" in /*) ;; *) d="$(cd "$d" 2>/dev/null && pwd)" || return 1 ;; esac
  fi
  printf '%s' "$d"
}

is_zero_sha() {
  [ -n "${1:-}" ] || return 1
  case "$1" in *[!0]*) return 1 ;; *) return 0 ;; esac
}

log_secret_scan_skip() {
  local common log_dir ts
  common="$(common_git_dir)" || return 0
  log_dir="$common/forgeward-security"
  mkdir -p "$log_dir" 2>/dev/null || return 0
  ts="$(date -u '+%Y-%m-%dT%H:%M:%SZ' 2>/dev/null || true)"
  # Fixed strings only. A free-form reason would turn this visibility log into a
  # second place a user could accidentally persist the credential being bypassed.
  printf '{"ts":"%s","reason":"FORGEWARD_SECRET_SCAN=skip"}\n' "$ts" \
    >> "$log_dir/prepush-skip.jsonl" 2>/dev/null || true
}

# Resolve the default branch of the remote Git says this hook is pushing to. gstack's
# reference implementation checks origin/HEAD, origin/main, origin/master; using the
# supplied remote first preserves that order for origin and also works for a differently
# named upstream. No answer is normal: the caller then scans every commit reachable from
# the local tip, the commit-history equivalent of diffing its tree from the empty tree.
default_remote_branch() { # default_remote_branch <remote-name>
  local remote="$1" sym candidate
  sym="$(git symbolic-ref --quiet --short -- "refs/remotes/$remote/HEAD" 2>/dev/null || true)"
  if [ -n "$sym" ] && git rev-parse --verify --quiet "$sym^{commit}" >/dev/null; then
    printf '%s' "$sym"
    return 0
  fi
  for candidate in "$remote/main" "$remote/master"; do
    git rev-parse --verify --quiet "$candidate^{commit}" >/dev/null || continue
    printf '%s' "$candidate"
    return 0
  done
  return 1
}

# Emit one tab-separated, terminal-safe record per finding. There are two parser
# implementations because user-machine hooks support jq OR Python; P22/P23 exercise
# both on the same JSON and require byte-identical records.
parse_gitleaks_findings() {
  if [ "$_HAVE_JQ" = 1 ]; then
    # shellcheck disable=SC2016  # jq program; $fallback is jq syntax, not shell expansion
    "$_JQ_BIN" -r '
      def clean: gsub("[\u0000-\u001f\u007f]"; "?") | .[0:240];
      def safe_string($fallback):
        if type == "string" and . != "" then clean else $fallback end;
      def safe_line:
        if type == "number" and . == floor then tostring
        elif type == "string" and test("^[0-9]+$") then clean
        else "?" end;
      if type != "array" then error("expected findings array") else . end
      | .[]
      | if type != "object" then error("expected finding object") else . end
      | [(.RuleID | safe_string("unknown-rule")),
         (.File | safe_string("(unknown-file)")),
         (.StartLine | safe_line)]
      | @tsv
    '
    return $?
  fi
  [ -n "$_JSON_PY" ] || return 1
  "$_JSON_PY" -I -c 'import json,math,re,sys
def clean(text):
    return "".join("?" if ord(c) < 32 or ord(c) == 127 else c for c in text)[:240]
def safe_string(value, fallback):
    return clean(value) if isinstance(value, str) and value else fallback
def safe_line(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value == math.floor(value):
        return str(int(value))
    if isinstance(value, str) and re.fullmatch(r"[0-9]+", value):
        return clean(value)
    return "?"
def reject_constant(_):
    raise ValueError("non-JSON numeric constant")
try:
    rows = json.load(sys.stdin, parse_constant=reject_constant)
    if not isinstance(rows, list): raise ValueError("expected findings array")
    out = []
    for row in rows:
        if not isinstance(row, dict): raise ValueError("expected finding object")
        out.append("\t".join((safe_string(row.get("RuleID"), "unknown-rule"),
                              safe_string(row.get("File"), "(unknown-file)"),
                              safe_line(row.get("StartLine")))))
    sys.stdout.buffer.write((("\n".join(out) + "\n") if out else "").encode("utf-8", "replace"))
except Exception:
    sys.exit(1)'
}

# Print only sanitized rule/file/line records. Gitleaks' JSON is held in memory and is
# never echoed or written to an artifact; --redact protects its Secret/Match fields,
# while deliberately discarding every other field keeps a credential-bearing commit
# message from becoming hook output.
scan_pushed_ref() { # scan_pushed_ref <local-sha> <remote-sha> <remote-name>
  local local_sha="$1" remote_sha="$2" remote_name="$3"
  local local_commit default_ref base log_opts scan_repo scan_json parsed scan_rc

  local_commit="$(git rev-parse --verify --quiet "$local_sha^{commit}" 2>/dev/null)" || return 2
  [ -n "$local_commit" ] || return 2

  if is_zero_sha "$remote_sha" || ! git cat-file -e "$remote_sha" 2>/dev/null; then
    default_ref="$(default_remote_branch "$remote_name" || true)"
    base=""
    if [ -n "$default_ref" ]; then
      base="$(git merge-base "$local_commit" "$default_ref" 2>/dev/null || true)"
    fi
    if [ -n "$base" ]; then
      log_opts="$base..$local_commit"
    else
      # `git log <tip>` includes the root diff and all reachable commits. For a
      # commit-wise scanner this is the empty-tree fallback: it scans all content
      # introduced in the history, including a secret later removed before the tip.
      log_opts="$local_commit"
    fi
  else
    log_opts="$remote_sha..$local_commit"
  fi

  git rev-list --max-count=1 "$log_opts" >/dev/null 2>&1 || return 2
  # Point Gitleaks at Git's object directory, not the worktree. Gitleaks otherwise
  # auto-loads a pushed root .gitleaksignore in addition to the explicit ignore
  # path, allowing repository content to suppress this independent guard.
  scan_repo="$(git rev-parse --absolute-git-dir 2>/dev/null)" || return 2
  case "$scan_repo" in
    [A-Za-z]:[\\/]*)
      command -v cygpath >/dev/null 2>&1 || return 2
      scan_repo="$(cygpath -u "$scan_repo" 2>/dev/null)" || return 2
      ;;
    /*) ;;
    *) return 2 ;;
  esac
  [ -d "$scan_repo" ] || return 2
  scan_json="$("$SCAN_WRAPPER" "$GITLEAKS_BIN" git \
    --log-opts="$log_opts" --config="$GITLEAKS_CONFIG" \
    --gitleaks-ignore-path="$GITLEAKS_IGNORE" --no-banner --no-color \
    --redact --exit-code=1 --report-format=json --report-path=- "$scan_repo" 2>/dev/null)"
  scan_rc=$?
  case "$scan_rc" in 0|1) ;; *) return 3 ;; esac

  parsed="$(printf '%s' "$scan_json" | parse_gitleaks_findings)" || return 3
  if [ -n "$parsed" ]; then
    printf '%s\n' "$parsed"
    return 1
  fi
  [ "$scan_rc" = 0 ] || return 3
  return 0
}

marker_path() {
  local common
  [ -n "$1" ] || return 1
  common="$(common_git_dir)" || return 1
  printf '%s/forgeward-gate-markers/%s.json' "$common" "$1"
}

# The gate run that wrote <marker> must still be the latest on the commit it reviewed, and
# no gate run may have started on <tip> itself unless <tip> is that commit (see the header
# of forgeward-write-marker.sh). Both values name a file, so each is checked to be a full
# lowercase id BEFORE it reaches a path. Every read or parse failure returns 1: on the
# gating path a failure re-gates, never passes. Byte-identical in forgeward-gate-check.sh
# and forgeward-pre-push.sh; F1 in test/gate-test.sh fails when the copies drift.
run_is_current() {
  local run head tipc runs v line=""
  run="$(marker_get "$1" '.run_id')" || return 1
  head="$(marker_get "$1" '.reviewed_head')" || return 1
  tipc="$(git rev-parse --verify --quiet "$2^{commit}" 2>/dev/null)" || return 1
  for v in "$run" "$head" "$tipc"; do
    case "${#v}:$v" in
      40:*[!0-9a-f]*|64:*[!0-9a-f]*) return 1 ;;
      40:*|64:*) ;;
      *) return 1 ;;
    esac
  done
  runs="$(common_git_dir)" || return 1
  runs="$runs/forgeward-gate-runs"
  [ -f "$runs/$head" ] || return 1
  { IFS= read -r line || [ -n "$line" ]; } 2>/dev/null < "$runs/$head" || return 1
  [ "$line" = "$run" ] || return 1
  if [ "$tipc" != "$head" ] && { [ -e "$runs/$tipc" ] || [ -L "$runs/$tipc" ]; }; then
    return 1
  fi
  return 0
}

# fresh == a marker for <branch> exists, the substantive-diff hash of <tip> vs the
# marker's recorded base still matches what was reviewed (version-bump-invariant), and the
# run that wrote it is still current (run_is_current). Every field is read from ONE private
# copy of the marker: read from the path, a marker replaced mid-check combined one PASS's
# diff hash with another PASS's run. A failed copy returns 1, the re-gate direction.
# is_fresh and snapshot_is_fresh are byte-identical in forgeward-gate-check.sh and
# forgeward-pre-push.sh; F11 in test/gate-test.sh fails when the copies drift.
is_fresh() { # is_fresh <branch> <tip>
  local marker snap rc
  marker="$(marker_path "$1")" || return 1
  [ -f "$marker" ] || return 1
  snap="$(mktemp "${TMPDIR:-/tmp}/forgeward-marker.XXXXXX" 2>/dev/null)" || return 1
  [ -n "$snap" ] || return 1
  cat -- "$marker" > "$snap" 2>/dev/null && snapshot_is_fresh "$snap" "$2"
  rc=$?
  rm -f -- "$snap" 2>/dev/null
  return "$rc"
}
snapshot_is_fresh() { # snapshot_is_fresh <marker-copy> <tip>
  local base stored cur fired result security
  result="$(marker_get "$1" '.result')" || return 1
  fired="$(marker_get "$1" '.fired')" || return 1
  security="$(marker_get "$1" '.security')" || return 1
  [[ "$fired" =~ ^[a-z][a-z0-9-]*(,[a-z][a-z0-9-]*)*$ ]] || return 1
  [[ ",$fired," = *,compliance,* ]] || return 1
  case "$result" in
    STANDARD_PASS) [[ ",$fired," != *,security,* ]] || return 1 ;;
    PASS) [[ ",$fired," = *,security,* ]] || return 1 ;;
    *) return 1 ;;
  esac
  # The advisory field is only cross-checked against the result. An absent one means the
  # marker predates the field, and it is allowed with the missing-review reminder.
  case "$security" in
    '') ;;
    passed) [ "$result" = PASS ] || return 1 ;;
    not-requested|known-unavailable|refused) [ "$result" = STANDARD_PASS ] || return 1 ;;
    *) return 1 ;;
  esac
  base="$(marker_get "$1" '.base')";        [ -n "$base" ]   || return 1
  stored="$(marker_get "$1" '.diff_hash')"; [ -n "$stored" ] || return 1
  cur="$("$DIFF_HASH" "$base" "$2" 2>/dev/null)" || return 1
  [ -n "$cur" ] && [ "$cur" = "$stored" ] || return 1
  run_is_current "$1" "$2" || return 1
  # Publish the tier only after checking this very same private snapshot.
  fresh_result="$result"
  fresh_security="$security"
  # shellcheck disable=SC2034  # read only by forgeward-pre-push.sh --covers; both copies match
  fresh_base="$base"
  # shellcheck disable=SC2034  # as above
  fresh_head="$(marker_get "$1" '.reviewed_head')" || return 1
}

# Backlog notes need no gate: `TODOS.md` and `TODOS-DONE.md` at the repository root. True
# when every commit the push adds to the destination is a plain edit of those files and
# nothing else. The list is fixed here and never read from the repository's config, which
# the branch under review controls. Must not fire on `DECISIONS.md` (reviewers read it as
# the record of rulings) or on a notes file in a subfolder. Cannot see personal data
# written into the notes, nor what a commit message says.
#
# "Adds" is measured against the destination branch, not against every branch on the
# remote: code sitting ungated on origin/wip would otherwise reach main behind one notes
# commit. A new branch has no tip to measure from, so the remote's default branch stands
# in, by its full ref name, because a tag called `origin/main` shadows the short one. An
# existing destination must be an ancestor of the tip, or the push also drops commits.
#
# Commit by commit, never the net diff: code added and then reverted is still published.
# Never the diff hash either, which leaves out VERSION and manifest versions, and those
# can trigger a release. A merge, a root or an empty commit, a symlink, a mode change, a
# deletion and any Git error all return 1, the ordinary marker check. So does a list Bash
# cannot feed to its loop: a here-string can need a temporary file, and on a full disk the
# loop would otherwise be skipped and nothing checked. So does a gate run started on <tip>:
# with no PASS from it, that run is unfinished or it failed.
#
# The default branch is the one the last fetch saw. A separate push address may lead to a
# repository holding other commits, so a new branch is refused there. Cannot see a default
# branch rewound on the server since that fetch.
# notes_only and notes_only_branch are byte-identical in forgeward-gate-check.sh and
# forgeward-pre-push.sh; F11b in test/gate-test.sh fails when the copies drift.
notes_only() { # notes_only <tip> <remote> <destination-commit, empty for a new branch>
  local tip base="" main ref runs list commit parent extra changes meta path
  # A replacement object changes what this machine reads, never what the push sends.
  local -x GIT_NO_REPLACE_OBJECTS=1
  tip="$(git rev-parse --verify --quiet "$1^{commit}" 2>/dev/null)" || return 1
  runs="$(common_git_dir)" || return 1
  runs="$runs/forgeward-gate-runs/$tip"
  if [ -e "$runs" ] || [ -L "$runs" ]; then return 1; fi
  if [ -n "$3" ]; then
    base="$(git rev-parse --verify --quiet "$3^{commit}" 2>/dev/null)" || return 1
    git merge-base --is-ancestor "$base" "$tip" 2>/dev/null || return 1
  else
    [ -z "$(git config --get-all "remote.$2.pushurl" 2>/dev/null)" ] || return 1
    ref="$(git symbolic-ref --quiet "refs/remotes/$2/HEAD" 2>/dev/null)" || ref=""
    if [ -z "$ref" ]; then
      # With no recorded default, `main` or `master` is one only when it is alone. Where
      # both exist, the wrong guess would treat the other's missing commits as published.
      main="$(git rev-parse --verify --quiet "refs/remotes/$2/main^{commit}" 2>/dev/null)" || main=""
      base="$(git rev-parse --verify --quiet "refs/remotes/$2/master^{commit}" 2>/dev/null)" || base=""
      if [ -n "$main" ] && [ -n "$base" ]; then return 1; fi
      base="$main$base"
    else
      base="$(git rev-parse --verify --quiet "$ref^{commit}" 2>/dev/null)" || return 1
    fi
  fi
  [ -n "$base" ] || return 1
  list="$(git rev-list --parents "$base..$tip" 2>/dev/null)" || return 1
  [ -n "$list" ] || return 1
  while read -r commit parent extra; do
    if [ -z "$parent" ] || [ -n "$extra" ]; then return 1; fi
    # `.gitmodules` can hide a submodule bump from a diff that does not say otherwise.
    changes="$(git diff-tree -r --raw --no-renames \
      --ignore-submodules=none "$parent" "$commit" -- 2>/dev/null)" || return 1
    [ -n "$changes" ] || return 1
    while IFS=$'\t' read -r meta path; do
      case "$path" in TODOS.md|TODOS-DONE.md) ;; *) return 1 ;; esac
      case "$meta" in ':100644 100644 '*' M'|':000000 100644 '*' A') ;; *) return 1 ;; esac
    done <<< "$changes" || return 1
  done <<< "$list" || return 1
  return 0
}
# The same question before a push exists: <branch> going to its own name on the remote Git
# would push it to, as far as the last fetch knows. Where the user's push settings name
# another destination, the two answers could differ, so that is a no. Everything since the
# remote's default branch must be notes as well: this also answers for opening a pull request
# from code pushed ungated earlier, and the enforced hook never sees a request being opened.
# Cannot see a request aimed at a branch other than the default one.
notes_only_branch() { # notes_only_branch <branch> <tip>
  local remote dest
  if [ -z "$1" ] || [ "$1" = HEAD ]; then return 1; fi
  remote="$(git config --get "branch.$1.pushRemote" 2>/dev/null \
    || git config --get remote.pushDefault 2>/dev/null \
    || git config --get "branch.$1.remote" 2>/dev/null)"
  # `.` is a branch that tracks a local one, which says nothing about where it is pushed.
  case "$remote" in ''|.) remote=origin ;; esac
  dest="$(git for-each-ref --format='%(push)' "refs/heads/$1" 2>/dev/null)" || return 1
  case "$dest" in ''|"refs/remotes/$remote/$1") ;; *) return 1 ;; esac
  dest="$(git rev-parse --verify --quiet "refs/remotes/$remote/$1^{commit}" 2>/dev/null)" || dest=""
  notes_only "$2" "$remote" "" || return 1
  [ -z "$dest" ] || notes_only "$2" "$remote" "$dest"
}

# --covers: would this push already be accepted, for <head> reviewed against <base-ref>?
# The gate asks before it starts a run. It is answered HERE, by this hook's own functions,
# because a second reader of a marker could call a commit covered that the hook then
# refuses. It grants nothing and records nothing. Every doubt is `no`, which costs one
# ordinary gate.
#
# It is stricter than the hook in two ways, so that its yes is never a dead end. It reads
# only the checked-out branch's marker, because that is the one the reminder reads. And
# NOTES needs both ranges to be notes: what the push adds to its destination, and
# everything since <base-ref>, which is what the gate was asked about.
if [ "$covers" = 1 ]; then
  [ "$#" = 3 ] || covers_no
  case "$2" in ''|-*) covers_no ;; esac
  branch="$(git rev-parse --abbrev-ref HEAD 2>/dev/null)" || covers_no
  head="$(git rev-parse --verify --quiet "HEAD^{commit}" 2>/dev/null)" || covers_no
  if [ "$branch" = HEAD ] || [ "$3" != "$head" ]; then covers_no; fi
  if is_fresh "$branch" "$head" && [ "$fresh_base" = "$2" ]; then
    printf 'COVERED=%s REVIEWED_HEAD=%s\n' "$fresh_result" "$fresh_head"
    exit 0
  fi
  boundary="$(git merge-base "$2" "$head" 2>/dev/null)" || covers_no
  [ -n "$boundary" ] || covers_no
  notes_only "$head" "" "$boundary" || covers_no
  notes_only_branch "$branch" "$head" || covers_no
  echo "COVERED=NOTES"
  exit 0
fi

blocked=()
secret_findings=()
scan_failures=()

SECRET_SCAN=enabled
GITLEAKS_BIN=""
if [ "${FORGEWARD_SECRET_SCAN:-}" = "skip" ]; then
  SECRET_SCAN=skipped
  log_secret_scan_skip
  echo "forgeward pre-push: credential scan skipped via FORGEWARD_SECRET_SCAN=skip (logged without refs or values)." >&2
elif [ ! -x "$SCAN_WRAPPER" ] || [ ! -f "$GITLEAKS_CONFIG" ] || [ ! -f "$GITLEAKS_IGNORE" ]; then
  SECRET_SCAN=missing
  echo "forgeward pre-push: credential-scan helper/config missing — allowing push without a credential scan; marker enforcement remains active." >&2
elif GITLEAKS_BIN="$(command -v gitleaks 2>/dev/null)" && [ -n "$GITLEAKS_BIN" ]; then
  :
else
  SECRET_SCAN=missing
  GITLEAKS_BIN=""
  echo "forgeward pre-push: gitleaks not installed — allowing push without a credential scan; marker enforcement remains active." >&2
fi

# shellcheck disable=SC2034  # git's pre-push protocol puts FOUR fields on stdin and the
# positions are fixed; `local_ref` and `remote_sha` are named so the read stays readable
# against the documented shape, and are deliberately unread. Collapsing them into `_`
# would make the next person check git's docs to know which field is which.
# gstack's managed wrapper captures stdin with command substitution, which removes
# Git's trailing newline before it pipes the payload to pre-push.local. The second
# condition processes that final unterminated record; without it the chained hook is a
# total no-op for the common one-ref push.
while read -r local_ref local_sha remote_ref remote_sha || [ -n "${remote_ref:-}" ]; do
  [ -n "${remote_ref:-}" ] || continue
  is_zero_sha "$local_sha" && continue             # deletion -> publishes no object

  # Scan every published branch/tag ref independently of marker freshness. Keep going
  # after a failure so a multi-ref push reports every safely reportable finding at once.
  if [ "$SECRET_SCAN" = enabled ]; then
    scan_out="$(scan_pushed_ref "$local_sha" "$remote_sha" "${1:-origin}")"
    scan_rc=$?
    case "$scan_rc" in
      0) ;;
      1)
        while IFS=$'\t' read -r rule file line; do
          [ -n "${rule:-}" ] || continue
          secret_findings+=("$rule"$'\t'"$file"$'\t'"$line"$'\t'"$remote_ref")
        done <<< "$scan_out"
        ;;
      2) scan_failures+=("$remote_ref (pushed range could not be resolved)") ;;
      *) scan_failures+=("$remote_ref (gitleaks failed or returned invalid output)") ;;
    esac
  fi

  # Decide from the ref actually being UPDATED on the remote, not from the local side
  # (the local side may be a bare SHA, HEAD, HEAD~1 — `git push origin <sha>:refs/heads/x`
  # is an ordinary idiom, and keying off it would silently skip gating = fail open).
  case "$remote_ref" in
    refs/heads/*) rbranch="${remote_ref#refs/heads/}" ;;
    *) continue ;;                                 # tags / other refs are not branch-gated here
  esac
  # The commit being published is <local_sha>, however its source was named. It is gated
  # iff some local branch's marker attests THIS commit: check every local branch whose tip
  # is <local_sha>, plus the destination branch name. No attesting marker -> fail closed.
  gated=
  gated_security=
  for b in $(git for-each-ref --format='%(refname:short)' --points-at "$local_sha" refs/heads/ 2>/dev/null) "$rbranch"; do
    [ -n "$b" ] || continue
    if is_fresh "$b" "$local_sha"; then
      gated="$fresh_result"
      gated_security="$fresh_security"
      # A full receipt on another eligible branch supersedes the reminder.
      [ "$gated" = PASS ] && break
    fi
  done
  case "$gated" in
    PASS) ;;
    STANDARD_PASS)
      case "$gated_security" in
        refused)
          printf 'forgeward: STANDARD_PASS only for %s @ %s. The vulnerability review could not run here (refused on this run). Run /forgeward:gate --full where it can.\n' "$remote_ref" "${local_sha:0:12}" >&2 ;;
        known-unavailable)
          printf 'forgeward: STANDARD_PASS only for %s @ %s. The vulnerability review could not run here (known unavailable). Run /forgeward:gate --full where it can.\n' "$remote_ref" "${local_sha:0:12}" >&2 ;;
        *)
          printf 'forgeward: STANDARD_PASS only for %s @ %s. The vulnerability review, dependency advisories included, is missing. Run /forgeward:gate --full ASAP.\n' "$remote_ref" "${local_sha:0:12}" >&2 ;;
      esac ;;
    *)
      dest="$remote_sha"; is_zero_sha "$dest" && dest=""
      notes_only "$local_sha" "${1:-origin}" "$dest" \
        || blocked+=("$rbranch @ ${local_sha:0:12}") ;;
  esac
done

if [ "${#secret_findings[@]}" -gt 0 ]; then
  {
    echo "forgeward pre-push: PUSH BLOCKED — credential(s) found in commits being published:"
    for finding in "${secret_findings[@]}"; do
      IFS=$'\t' read -r rule file line ref <<< "$finding"
      printf '  - %s  %s:%s  ref=%s  preview=[REDACTED]\n' "$rule" "$file" "$line" "$ref"
    done
    echo "Rotate the credential (a published secret is compromised) and remove it from every commit being pushed."
    echo "The preview is fully masked; no credential value was printed or logged."
  } >&2
fi

if [ "${#scan_failures[@]}" -gt 0 ]; then
  {
    echo "forgeward pre-push: PUSH BLOCKED — these ref(s) could not be scanned for credentials:"
    for failure in "${scan_failures[@]}"; do echo "  - $failure"; done
    echo "The scan fails closed when a pushed range is unresolvable or Gitleaks crashes."
  } >&2
fi

if [ "${#blocked[@]}" -eq 0 ] && [ "${#secret_findings[@]}" -eq 0 ] \
  && [ "${#scan_failures[@]}" -eq 0 ]; then
  exit 0
fi

if [ "${#blocked[@]}" -gt 0 ]; then
  {
    echo "forgeward gate: PUSH BLOCKED — these ref(s) have not passed /forgeward:gate:"
    for b in "${blocked[@]}"; do echo "  - $b"; done
    echo "Run /forgeward:gate on each (it reviews the diff and, on all-PASS, writes the marker), then re-push."
  } >&2
fi
echo "Bypass deliberately with git push --no-verify; skip only the credential scan with FORGEWARD_SECRET_SCAN=skip (logged)." >&2
exit 1
